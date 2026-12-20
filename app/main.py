"""Fel-Engaz 6-Page Contract Negotiation & Clause-Risk Simulator (FastAPI + Jinja2)."""

from __future__ import annotations

import re
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.aws_clients import (
    ASSETS_BUCKET,
    CLOUDFRONT_URL,
    create_duel,
    get_duel,
    get_or_create_user,
    now_iso,
    sanitize_user_id,
    save_duel,
    score_clause_via_api,
    seed_users_if_empty,
    update_user_progress,
    upload_draft_to_s3,
)
from app.scenarios import (
    CATEGORIES,
    CATEGORY_LABELS,
    DRILL_PROMPTS,
    ROLES,
    SCENARIOS,
    SEED_USERS,
)

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

app = FastAPI(title="Fel-Engaz Contract Negotiation Simulator")

MAX_TURNS = 5
MAX_CLAUSE_CHARS = 3000
MAX_PROPOSAL_CHARS = 1000
MAX_DRAFT_CHARS = 25000
ALLOWED_UPLOAD_EXTS = (".txt", ".md")


def _active_user_id(request: Request) -> str:
    q_user = request.query_params.get("user")
    if q_user and q_user.strip():
        return sanitize_user_id(q_user)
    c_user = request.cookies.get("fel_engaz_user")
    if c_user and c_user.strip():
        return sanitize_user_id(c_user)
    return "youssef_swe"


def _sanitize_next_url(raw_url: str) -> str:
    """Ensure redirects stay on safe local GET pages (never POST-only endpoints)."""
    url = (raw_url or "/").strip()
    if url.startswith("http://") or url.startswith("https://"):
        parsed = urllib.parse.urlparse(url)
        url = parsed.path or "/"
    if not url.startswith("/") or url.startswith("//"):
        return "/"
    path_only = url.split("?", 1)[0]
    if path_only.endswith("/submit"):
        return path_only[: -len("/submit")] or "/"
    if path_only == "/progress/drill":
        return "/progress"
    if path_only == "/leaderboard/upload":
        return "/leaderboard"
    if path_only in ("/switch-user", "/set-user"):
        return "/"
    return path_only


def _base_context(request: Request, active_nav: str, user: Dict[str, Any]) -> Dict[str, Any]:
    available_users = [u["user_id"] for u in SEED_USERS]
    if user["user_id"] not in available_users:
        available_users.insert(0, user["user_id"])
    return {
        "request": request,
        "active_nav": active_nav,
        "cloudfront_url": CLOUDFRONT_URL,
        "current_user": user,
        "available_users": available_users,
        "category_labels": CATEGORY_LABELS,
        "safe_next_url": _sanitize_next_url(request.url.path),
    }


def _render(
    request: Request,
    template_name: str,
    context: Dict[str, Any],
    set_user_cookie: Optional[str] = None,
    status_code: int = 200,
) -> HTMLResponse:
    response = templates.TemplateResponse(
        request, template_name, context, status_code=status_code
    )
    if set_user_cookie:
        response.set_cookie(
            "fel_engaz_user",
            sanitize_user_id(set_user_cookie),
            max_age=86400 * 30,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return response


# ---------------------------------------------------------------------------
# Styled HTML Error Handlers (404 / 405 / 500)
# ---------------------------------------------------------------------------
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> HTMLResponse:
    try:
        user = get_or_create_user(_active_user_id(request))
    except Exception:
        user = SEED_USERS[0]
    ctx = _base_context(request, "", user)
    ctx["status_code"] = exc.status_code
    ctx["error_title"] = {
        404: "Page Not Found",
        405: "Action Not Allowed Directly",
    }.get(exc.status_code, "Request Error")
    ctx["error_detail"] = str(exc.detail or "The requested page could not be loaded.")
    return _render(request, "error.html", ctx, status_code=exc.status_code)


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception) -> HTMLResponse:
    user = SEED_USERS[0]
    ctx = _base_context(request, "", user)
    ctx["status_code"] = 500
    ctx["error_title"] = "Temporary Server Error"
    ctx["error_detail"] = (
        "Something went wrong while processing your request. "
        "Please return to the Deal Lobby and try again."
    )
    return _render(request, "error.html", ctx, status_code=500)


# ---------------------------------------------------------------------------
# Health Check (ALB target health check on TCP 8000)
# ---------------------------------------------------------------------------
@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "fel-engaz"}, status_code=200)


# ---------------------------------------------------------------------------
# User Switcher (supports BOTH POST and GET cleanly, PRG 303 redirect)
# ---------------------------------------------------------------------------
@app.post("/switch-user")
@app.post("/set-user")
async def switch_user_post(
    request: Request,
    user_id: str = Form("youssef_swe"),
    next_url: str = Form("/"),
) -> RedirectResponse:
    clean_user = sanitize_user_id(user_id)
    target = _sanitize_next_url(next_url or request.headers.get("referer", "/"))
    resp = RedirectResponse(url=target, status_code=303)
    resp.set_cookie(
        "fel_engaz_user",
        clean_user,
        max_age=86400 * 30,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


@app.get("/switch-user")
@app.get("/set-user")
async def switch_user_get(
    request: Request,
    user_id: str = "youssef_swe",
    next_url: str = "/",
) -> RedirectResponse:
    clean_user = sanitize_user_id(user_id)
    target = _sanitize_next_url(next_url)
    resp = RedirectResponse(url=target, status_code=303)
    resp.set_cookie(
        "fel_engaz_user",
        clean_user,
        max_age=86400 * 30,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


# ---------------------------------------------------------------------------
# Page 1 — Deal Lobby (GET /)
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def deal_lobby(request: Request) -> HTMLResponse:
    user_id = _active_user_id(request)
    user = get_or_create_user(user_id)
    ctx = _base_context(request, "lobby", user)
    ctx["scenarios"] = list(SCENARIOS.values())
    return _render(request, "lobby.html", ctx, set_user_cookie=user_id)


# ---------------------------------------------------------------------------
# Page 2 — Team Role & Strategy Setup (GET/POST /setup/{scenario_id})
# ---------------------------------------------------------------------------
@app.get("/setup/{scenario_id}", response_class=HTMLResponse)
async def setup_page(request: Request, scenario_id: str) -> HTMLResponse:
    scenario = SCENARIOS.get(scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found.")
    user = get_or_create_user(_active_user_id(request))
    ctx = _base_context(request, "setup", user)
    ctx["scenario"] = scenario
    ctx["roles"] = ROLES
    return _render(request, "setup.html", ctx)


@app.post("/setup/{scenario_id}")
async def create_duel_session(
    request: Request,
    scenario_id: str,
    mode: str = Form("solo"),
    assigned_role: str = Form("Risk & Liability Lead"),
    squad_notes: str = Form(""),
    max_risk_score: int = Form(45),
    min_liability_cap_months: int = Form(12),
    max_notice_days: int = Form(30),
    min_uptime_sla_pct: float = Form(99.9),
) -> RedirectResponse:
    scenario = SCENARIOS.get(scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found.")

    user_id = _active_user_id(request)
    duel_id = f"duel-{uuid.uuid4().hex[:10]}"
    safe_mode = mode if mode in ("solo", "squad") else "solo"
    safe_role = assigned_role if assigned_role in ROLES else ROLES[0]

    duel_item = {
        "duel_id": duel_id,
        "user_id": user_id,
        "scenario_id": scenario_id,
        "scenario_title": scenario["title"],
        "counterparty": scenario["counterparty"],
        "mode": safe_mode,
        "assigned_role": safe_role,
        "squad_notes": squad_notes.strip()[:500],
        "fallback_rules": {
            "max_risk_score": max(10, min(90, int(max_risk_score))),
            "min_liability_cap_months": max(1, min(36, int(min_liability_cap_months))),
            "max_notice_days": max(7, min(120, int(max_notice_days))),
            "min_uptime_sla_pct": max(90.0, min(99.99, float(min_uptime_sla_pct))),
        },
        "clauses": scenario["clauses"],
        "turns": [],
        "current_turn": 0,
        "started_epoch": int(time.time()),
        "status": "active",
        "scored_user_update": False,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    create_duel(duel_item)
    return RedirectResponse(url=f"/duel/{duel_id}", status_code=303)


# ---------------------------------------------------------------------------
# Page 3 — Live Negotiation Room (GET /duel/{duel_id}, POST /duel/{duel_id}/submit -> 303 PRG)
# ---------------------------------------------------------------------------
def _evaluate_guardrails(
    fallback_rules: Dict[str, Any],
    latest_turn: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Compare latest turn ML score and extracted features against user fallback thresholds."""
    max_risk = int(fallback_rules.get("max_risk_score", 45))
    min_cap = int(fallback_rules.get("min_liability_cap_months", 12))
    max_notice = int(fallback_rules.get("max_notice_days", 30))
    min_sla = float(fallback_rules.get("min_uptime_sla_pct", 99.9))

    if not latest_turn or latest_turn.get("abstention_triggered"):
        return [
            {"label": "Max Risk Score", "target": f"<= {max_risk}", "actual": "Pending", "status": "pending"},
            {"label": "Min Liability Cap", "target": f">= {min_cap} mos", "actual": "Pending", "status": "pending"},
            {"label": "Max Notice Window", "target": f"<= {max_notice} days", "actual": "Pending", "status": "pending"},
            {"label": "Min Uptime SLA", "target": f">= {min_sla}%", "actual": "Pending", "status": "pending"},
        ]

    ml = latest_turn.get("ml_result", {})
    feat = latest_turn.get("extracted_features", {})
    risk_val = int(ml.get("risk_score", 50))
    cap_val = feat.get("liability_cap_months")
    notice_val = feat.get("notice_days")
    sla_val = feat.get("uptime_sla_pct")

    checks = [
        {
            "label": "Max Risk Score",
            "target": f"<= {max_risk}",
            "actual": f"{risk_val}/100",
            "status": "pass" if risk_val <= max_risk else "breach",
        },
        {
            "label": "Min Liability Cap",
            "target": f">= {min_cap} mos",
            "actual": f"{int(cap_val)} mos" if cap_val is not None else "N/A",
            "status": ("pass" if int(cap_val) >= min_cap else "breach") if cap_val is not None else "pending",
        },
        {
            "label": "Max Notice Window",
            "target": f"<= {max_notice} days",
            "actual": f"{int(notice_val)} days" if notice_val is not None else "N/A",
            "status": ("pass" if int(notice_val) <= max_notice else "breach") if notice_val is not None else "pending",
        },
        {
            "label": "Min Uptime SLA",
            "target": f">= {min_sla}%",
            "actual": f"{float(sla_val):g}%" if sla_val is not None else "N/A",
            "status": ("pass" if float(sla_val) >= min_sla else "breach") if sla_val is not None else "pending",
        },
    ]
    return checks


@app.get("/duel/{duel_id}", response_class=HTMLResponse)
async def duel_room(request: Request, duel_id: str) -> HTMLResponse:
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")
    user = get_or_create_user(_active_user_id(request))
    latest_turn = duel["turns"][-1] if duel.get("turns") else None
    current_turn = int(duel.get("current_turn", len(duel.get("turns", []))))
    ctx = _base_context(request, "duel", user)
    ctx["duel"] = duel
    ctx["latest_turn"] = latest_turn
    ctx["max_turns"] = MAX_TURNS
    ctx["is_round_complete"] = current_turn >= MAX_TURNS
    ctx["guardrail_checks"] = _evaluate_guardrails(duel.get("fallback_rules", {}), latest_turn)
    ctx["error_msg"] = request.query_params.get("error")
    return _render(request, "duel.html", ctx)


@app.get("/duel/{duel_id}/submit")
async def duel_submit_get_fallback(duel_id: str) -> RedirectResponse:
    return RedirectResponse(url=f"/duel/{duel_id}", status_code=303)


@app.post("/duel/{duel_id}/submit")
async def submit_duel_turn(
    request: Request,
    duel_id: str,
    clause_id: str = Form("c1"),
    clause_category: str = Form("liability"),
    clause_text: str = Form(""),
    user_proposal: str = Form(""),
) -> RedirectResponse:
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")

    current_turn = int(duel.get("current_turn", len(duel.get("turns", []))))
    if current_turn >= MAX_TURNS:
        msg = urllib.parse.quote_plus(
            f"Round complete ({MAX_TURNS}/{MAX_TURNS} turns). Close the deal to view your scorecard or start a new duel."
        )
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)

    clean_clause = clause_text.strip()
    if len(clean_clause) < 10:
        msg = urllib.parse.quote_plus("Please enter at least 10 characters of clause text before submitting.")
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)

    clean_clause = clean_clause[:MAX_CLAUSE_CHARS]
    clean_proposal = user_proposal.strip()[:MAX_PROPOSAL_CHARS]
    safe_category = clause_category if clause_category in CATEGORIES else "liability"

    next_turn = current_turn + 1
    api_payload = {
        "clause_text": clean_clause,
        "clause_category": safe_category,
        "user_proposal": clean_proposal or "Requesting balanced enterprise terms.",
        "turn_number": next_turn,
    }

    error_param = ""
    try:
        api_result = await score_clause_via_api(api_payload)
    except Exception as exc:
        error_param = "?error=" + urllib.parse.quote_plus(f"Scoring API fallback used: {exc}")
        api_result = {
            "ml_result": {
                "risk_score": 50,
                "risk_label": "Warning",
                "probabilities": {},
                "triggered_flags": ["API_TIMEOUT_FALLBACK"],
            },
            "negotiation": {
                "counterparty_reply": "Temporary network hiccup contacting scorer. Please resubmit your redline.",
                "proposed_redline": clean_clause,
                "concession_status": "held_firm",
                "negotiation_tips": ["Retry submission once the Serverless endpoint warms up."],
                "model_used": "local-fallback",
            },
            "hard_floor_hit": False,
            "abstention_triggered": False,
        }

    turns = list(duel.get("turns", []))
    prev_turn = turns[-1] if turns else None
    new_ml = api_result.get("ml_result", {})
    new_risk = int(new_ml.get("risk_score", 50))
    new_flags = list(new_ml.get("triggered_flags", []))

    if prev_turn and not prev_turn.get("abstention_triggered"):
        prev_ml = prev_turn.get("ml_result", {})
        prev_risk_score = int(prev_ml.get("risk_score", 50))
        prev_flags = list(prev_ml.get("triggered_flags", []))
        risk_delta = new_risk - prev_risk_score
        resolved_flags = sorted(set(prev_flags) - set(new_flags))
    else:
        prev_risk_score = None
        risk_delta = None
        resolved_flags = []

    turn_record = {
        "turn_number": next_turn,
        "clause_id": clause_id[:32],
        "clause_category": safe_category,
        "clause_text": clean_clause,
        "user_proposal": clean_proposal,
        "ml_result": new_ml,
        "negotiation": api_result.get("negotiation", {}),
        "hard_floor_hit": bool(api_result.get("hard_floor_hit", False)),
        "abstention_triggered": bool(api_result.get("abstention_triggered", False)),
        "prev_risk_score": prev_risk_score,
        "risk_delta": risk_delta,
        "resolved_flags": resolved_flags,
        "remaining_flags": new_flags,
        "extracted_features": api_result.get("extracted_features", {}),
        "latency_ms": int(api_result.get("latency_ms", 0)),
        "model_used": str(
            api_result.get("model_used")
            or api_result.get("negotiation", {}).get("model_used", "unknown")
        ),
        "fallback_used": bool(api_result.get("fallback_used", False)),
        "timestamp": now_iso(),
    }

    turns.append(turn_record)
    duel["turns"] = turns
    duel["current_turn"] = next_turn
    if next_turn >= MAX_TURNS:
        duel["status"] = "ready_for_scorecard"
    save_duel(duel)

    return RedirectResponse(url=f"/duel/{duel_id}{error_param}", status_code=303)


# ---------------------------------------------------------------------------
# Page 4 — Post-Duel Scorecard (GET /results/{duel_id})
# ---------------------------------------------------------------------------
@app.get("/results/{duel_id}", response_class=HTMLResponse)
async def duel_results(request: Request, duel_id: str) -> HTMLResponse:
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")

    turns = duel.get("turns", [])
    valid_turns = [t for t in turns if not t.get("abstention_triggered")]

    if valid_turns:
        risk_scores = [int(t.get("ml_result", {}).get("risk_score", 50)) for t in valid_turns]
        avg_risk = sum(risk_scores) / len(risk_scores)
        initial_risk = risk_scores[0]
        final_risk = risk_scores[-1]
        initial_flags = set(valid_turns[0].get("ml_result", {}).get("triggered_flags", []))
        final_flags = list(valid_turns[-1].get("ml_result", {}).get("triggered_flags", []))
        total_resolved_flags = sorted(initial_flags - set(final_flags))
        hard_floors = sum(1 for t in valid_turns if t.get("hard_floor_hit"))
        concessions = sum(
            1
            for t in valid_turns
            if t.get("negotiation", {}).get("concession_status")
            in ("partial_concession", "accepted_with_minor_edits")
        )
    else:
        avg_risk = 55.0
        initial_risk = 55
        final_risk = 55
        final_flags = []
        total_resolved_flags = []
        hard_floors = 0
        concessions = 0

    risk_shield = int(max(15, min(100, round(100 - final_risk * 0.85))))
    deal_value = int(max(20, min(100, round(60 + concessions * 14 - hard_floors * 6))))
    trade_off_efficiency = int(
        max(25, min(100, round(100 - avg_risk * 0.55 + (10 if len(valid_turns) >= 2 else 0))))
    )
    elapsed_sec = max(10, int(time.time()) - int(duel.get("started_epoch", int(time.time()) - 90)))
    speed_score = int(max(35, min(100, round(100 - max(0, elapsed_sec - 120) / 15))))

    overall_score = int(
        round((risk_shield + deal_value + trade_off_efficiency + speed_score) / 4)
    )

    owner_user_id = sanitize_user_id(duel.get("user_id") or _active_user_id(request))
    if not duel.get("scored_user_update"):
        category_deltas: Dict[str, int] = {}
        for t in valid_turns:
            cat = t.get("clause_category")
            r_score = int(t.get("ml_result", {}).get("risk_score", 50))
            if cat in CATEGORIES:
                category_deltas[cat] = int(max(10, min(100, 100 - r_score)))
        update_user_progress(
            user_id=owner_user_id,
            points_delta=overall_score,
            category_deltas=category_deltas,
            increment_duel=True,
        )
        duel["scored_user_update"] = True
        duel["status"] = "completed"
        duel["final_scorecard"] = {
            "overall_score": overall_score,
            "risk_shield": risk_shield,
            "deal_value": deal_value,
            "trade_off_efficiency": trade_off_efficiency,
            "speed_score": speed_score,
        }
        save_duel(duel)

    active_user = get_or_create_user(_active_user_id(request))
    ctx = _base_context(request, "results", active_user)
    ctx["duel"] = duel
    latencies = [int(t.get("latency_ms", 0)) for t in valid_turns if int(t.get("latency_ms", 0)) > 0]
    avg_latency_ms = int(round(sum(latencies) / len(latencies))) if latencies else 0
    last_model_used = (
        str(valid_turns[-1].get("model_used") or valid_turns[-1].get("negotiation", {}).get("model_used", ""))
        if valid_turns
        else ""
    )
    fallback_used = bool(valid_turns[-1].get("fallback_used", False)) if valid_turns else False

    ctx["scorecard"] = {
        "overall_score": overall_score,
        "risk_shield": risk_shield,
        "deal_value": deal_value,
        "trade_off_efficiency": trade_off_efficiency,
        "speed_score": speed_score,
        "initial_risk": initial_risk,
        "final_risk": final_risk,
        "risk_delta": final_risk - initial_risk,
        "resolved_flags": total_resolved_flags,
        "remaining_flags": final_flags,
        "avg_latency_ms": avg_latency_ms,
        "last_model_used": last_model_used,
        "fallback_used": fallback_used,
    }
    return _render(request, "results.html", ctx)


# ---------------------------------------------------------------------------
# Page 5 — Streaks & Blind-Spot Drills (GET /progress, POST /progress/drill -> 303 PRG)
# ---------------------------------------------------------------------------
@app.get("/progress", response_class=HTMLResponse)
async def progress_page(request: Request) -> HTMLResponse:
    user = get_or_create_user(_active_user_id(request))
    weakest = user.get("weakest_category", "data_ip")
    ctx = _base_context(request, "progress", user)
    ctx["weakest_category"] = weakest
    ctx["drill_clause"] = DRILL_PROMPTS.get(weakest, DRILL_PROMPTS["data_ip"])
    ctx["error_msg"] = request.query_params.get("error")
    show_last = request.query_params.get("drill") == "ok" and user.get("last_drill")
    ctx["drill_result"] = user["last_drill"].get("result") if show_last else None
    ctx["drill_points"] = user["last_drill"].get("points") if show_last else None
    ctx["submitted_redline"] = user["last_drill"].get("redline") if show_last else ""
    return _render(request, "progress.html", ctx)


@app.get("/progress/drill")
async def progress_drill_get_fallback() -> RedirectResponse:
    return RedirectResponse(url="/progress", status_code=303)


@app.post("/progress/drill")
async def submit_drill(
    request: Request,
    clause_category: str = Form("data_ip"),
    redline_text: str = Form(""),
) -> RedirectResponse:
    clean_redline = redline_text.strip()
    if len(clean_redline) < 10:
        msg = urllib.parse.quote_plus("Please write at least 10 characters for your micro-drill redline.")
        return RedirectResponse(url=f"/progress?error={msg}", status_code=303)

    clean_redline = clean_redline[:MAX_CLAUSE_CHARS]
    safe_category = clause_category if clause_category in CATEGORIES else "data_ip"
    user_id = _active_user_id(request)

    try:
        api_result = await score_clause_via_api(
            {
                "clause_text": clean_redline,
                "clause_category": safe_category,
                "user_proposal": clean_redline,
                "turn_number": 3,
            }
        )
    except Exception as exc:
        msg = urllib.parse.quote_plus(f"Scoring API temporary error: {exc}")
        return RedirectResponse(url=f"/progress?error={msg}", status_code=303)

    risk_score = int(api_result.get("ml_result", {}).get("risk_score", 50))
    drill_points = max(15, 100 - risk_score)
    update_user_progress(
        user_id=user_id,
        points_delta=drill_points,
        category_deltas={safe_category: drill_points},
        increment_duel=False,
        last_drill={
            "points": drill_points,
            "redline": clean_redline,
            "result": api_result,
        },
    )

    return RedirectResponse(url="/progress?drill=ok", status_code=303)


# ---------------------------------------------------------------------------
# Page 6 — Leaderboard & Draft Upload Scanner (GET /leaderboard, POST /leaderboard/upload)
# ---------------------------------------------------------------------------
@app.get("/leaderboard", response_class=HTMLResponse)
async def leaderboard_page(request: Request) -> HTMLResponse:
    users = seed_users_if_empty()
    user = get_or_create_user(_active_user_id(request))
    ctx = _base_context(request, "leaderboard", user)
    ctx["leaderboard"] = users
    ctx["scan_results"] = None
    ctx["uploaded_s3_key"] = None
    ctx["assets_bucket"] = ASSETS_BUCKET
    ctx["scan_error"] = request.query_params.get("error")
    return _render(request, "leaderboard.html", ctx)


@app.get("/leaderboard/upload")
async def leaderboard_upload_get_fallback() -> RedirectResponse:
    return RedirectResponse(url="/leaderboard", status_code=303)


@app.post("/leaderboard/upload", response_class=HTMLResponse)
async def upload_and_scan_draft(
    request: Request,
    draft_text: str = Form(""),
    draft_file: Optional[UploadFile] = File(None),
) -> HTMLResponse:
    user_id = _active_user_id(request)
    users = seed_users_if_empty()
    user = get_or_create_user(user_id)

    content = draft_text.strip()
    scan_error: Optional[str] = None

    if draft_file and draft_file.filename:
        fname_lower = draft_file.filename.lower()
        if not fname_lower.endswith(ALLOWED_UPLOAD_EXTS):
            scan_error = "Unsupported file type. Please upload a plain-text .txt or .md contract draft."
            content = ""
        else:
            raw_bytes = await draft_file.read(MAX_DRAFT_CHARS + 1024)
            file_text = raw_bytes.decode("utf-8", errors="ignore").strip()
            if file_text:
                content = file_text

    scan_results: List[Dict[str, Any]] = []
    uploaded_s3_key: Optional[str] = None

    if not scan_error and not content:
        scan_error = "Please paste at least 20 characters of contract text or upload a .txt file to scan."
    elif not scan_error:
        if len(content) > MAX_DRAFT_CHARS:
            content = content[:MAX_DRAFT_CHARS]
            scan_error = f"Draft truncated to {MAX_DRAFT_CHARS:,} characters to stay within safe scan limits."

        try:
            uploaded_s3_key = upload_draft_to_s3(user_id, content)
        except Exception as exc:
            scan_error = f"S3 upload warning: {exc}"

        raw_chunks = [
            c.strip()
            for c in re.split(r"\n\s*\n+|\r\n\r\n+", content)
            if len(c.strip()) >= 20
        ]
        if not raw_chunks:
            raw_chunks = [content[:1500]]

        for idx, chunk in enumerate(raw_chunks[:3], start=1):
            try:
                res = await score_clause_via_api(
                    {
                        "clause_text": chunk[:1500],
                        "user_proposal": "Automated contract draft risk scan.",
                        "turn_number": 1,
                    }
                )
            except Exception as exc:
                res = {
                    "ml_result": {
                        "risk_score": 50,
                        "risk_label": "Warning",
                        "triggered_flags": ["API_TIMEOUT_FALLBACK"],
                    },
                    "negotiation": {
                        "counterparty_reply": f"Temporary scoring error: {exc}",
                    },
                }
            scan_results.append(
                {
                    "index": idx,
                    "excerpt": chunk[:260] + ("..." if len(chunk) > 260 else ""),
                    "result": res,
                }
            )

    ctx = _base_context(request, "leaderboard", user)
    ctx["leaderboard"] = users
    ctx["scan_results"] = scan_results
    ctx["uploaded_s3_key"] = uploaded_s3_key
    ctx["assets_bucket"] = ASSETS_BUCKET
    ctx["scan_error"] = scan_error
    return _render(request, "leaderboard.html", ctx)
