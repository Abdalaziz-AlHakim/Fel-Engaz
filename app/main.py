"""Fel-Engaz 6-Page Contract Negotiation & Clause-Risk Simulator (FastAPI + Jinja2)."""

from __future__ import annotations

import difflib
import html
import json
import os
import re
import secrets
import time
import urllib.parse
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import (
    COOKIE_SECURE,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    cognito_enabled,
    create_session_token,
    login_with_cognito,
    register_with_cognito,
    validate_registration_inputs,
    verify_session_token,
)
from app.aws_clients import (
    ASSETS_BUCKET,
    CLOUDFRONT_URL,
    create_duel,
    find_duel_by_invite_code,
    get_duel,
    get_or_create_user,
    get_platform_stats,
    join_duo_participant_atomic,
    list_recent_duels,
    now_iso,
    sanitize_user_id,
    save_duel,
    save_duel_if_turn_matches,
    score_clause_via_api,
    seed_users_if_empty,
    update_user_progress,
    upload_draft_to_s3,
    upsert_authenticated_user,
)
from app.scenarios import (
    CATEGORIES,
    CATEGORY_LABELS,
    DRILL_PROMPTS,
    PLAYBOOK_HINTS,
    ROLES,
    SCENARIOS,
    SEED_USERS,
)

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

app = FastAPI(title="Fel-Engaz Contract Negotiation Simulator")
_STATIC_DIR = APP_DIR / "static"
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.middleware("http")
async def add_security_headers(request: Request, call_next: Any) -> Any:
    """Attach hardened browser security headers to every HTTP response."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    return response


def _load_model_card() -> Dict[str, Any]:
    for candidate in (APP_DIR / "eval_report.json", APP_DIR.parent / "ml" / "eval_report.json"):
        if candidate.exists():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {
        "model_version": "RF-v3",
        "dataset_size": 40000,
        "train_rows": 32000,
        "test_rows": 8000,
        "train_accuracy": 0.9967,
        "test_accuracy": 0.9437,
        "macro_f1": 0.9442,
        "adversarial_passed": 9,
        "adversarial_total": 10,
        "per_category_f1": {},
    }


MODEL_CARD = _load_model_card()


def _render_redline_diff(old_text: str, new_text: str) -> str:
    """Compute an HTML-escaped word-level inline redline diff using difflib."""
    old_words = (old_text or "").split()
    new_words = (new_text or "").split()
    if not old_words:
        return html.escape(new_text or "")
    matcher = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)
    parts: List[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            parts.append(html.escape(" ".join(old_words[i1:i2])))
        elif tag == "delete":
            removed = html.escape(" ".join(old_words[i1:i2]))
            parts.append(f'<del class="diff-del">{removed}</del>')
        elif tag == "insert":
            added = html.escape(" ".join(new_words[j1:j2]))
            parts.append(f'<ins class="diff-ins">{added}</ins>')
        elif tag == "replace":
            removed = html.escape(" ".join(old_words[i1:i2]))
            added = html.escape(" ".join(new_words[j1:j2]))
            parts.append(f'<del class="diff-del">{removed}</del> <ins class="diff-ins">{added}</ins>')
    return " ".join(p for p in parts if p)

MAX_TURNS = 5
MAX_CLAUSE_CHARS = 3000
MAX_PROPOSAL_CHARS = 1000
MAX_HUDDLE_CHARS = 500
MAX_DRAFT_CHARS = 25000
ALLOWED_UPLOAD_EXTS = (".txt", ".md")
ALLOWED_UPLOAD_MIMES = {"text/plain", "text/markdown", "application/octet-stream", ""}
SAFE_INTERNAL_PATH_RE = re.compile(r"^/[A-Za-z0-9/_-]{0,120}$")

# Lightweight per-IP sliding-window app rate limiter (complements Regional & Global AWS WAF)
_RATE_BUCKETS: Dict[str, Deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _enforce_rate_limit(
    request: Request, scope: str, max_requests: int = 30, window_seconds: int = 60, json_mode: bool = False
) -> Optional[JSONResponse]:
    now = time.monotonic()
    key = f"{scope}:{_client_ip(request)}"
    q = _RATE_BUCKETS[key]
    cutoff = now - window_seconds
    while q and q[0] < cutoff:
        q.popleft()
    if len(q) >= max_requests:
        if json_mode:
            return JSONResponse(
                {"error": "Too many requests. Please slow down and try again shortly."},
                status_code=429,
            )
        raise HTTPException(
            status_code=429,
            detail="Too many requests from your session. Please wait a moment and try again.",
        )
    q.append(now)
    return None


def _get_session(request: Request) -> Optional[Dict[str, Any]]:
    return verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))


def _generate_invite_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _is_duel_participant(duel: Dict[str, Any], user_id: str) -> bool:
    if not user_id:
        return False
    if duel.get("owner_id") == user_id:
        return True
    return any(p.get("user_id") == user_id for p in duel.get("participants", []))


def _require_duel_access(request: Request, duel: Dict[str, Any], json_mode: bool = False) -> Tuple[Optional[str], Optional[Any]]:
    """Enforce authentication + strict room isolation (owner or joined Duo participant)."""
    sess = _get_session(request)
    if sess is None:
        if json_mode:
            return None, JSONResponse({"error": "Authentication required"}, status_code=401)
        return None, _require_auth_redirect(request)
    uid = sanitize_user_id(sess["user_id"])
    if not _is_duel_participant(duel, uid):
        if json_mode:
            return None, JSONResponse(
                {"error": "Access denied: you are not a participant in this room."},
                status_code=403,
            )
        raise HTTPException(
            status_code=403,
            detail=(
                "Access Denied: This negotiation room is private to its owner/participants. "
                "Ask the host for the 6-character Duo invite code to join from the Lobby."
            ),
        )
    return uid, None


def _set_auth_cookies(
    response: Any,
    user_id: str,
    display_name: str,
    email: str = "",
    auth_mode: str = "demo",
) -> None:
    clean_id = sanitize_user_id(user_id)
    token = create_session_token(
        user_id=clean_id,
        display_name=display_name or clean_id,
        email=email,
        auth_mode=auth_mode,
    )
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        path="/",
    )


def _clear_auth_cookies(response: Any) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie("fel_engaz_user", path="/")


def _require_auth_redirect(request: Request) -> Optional[RedirectResponse]:
    """Redirect unauthenticated actions to /login?next=... using 303 PRG."""
    if _get_session(request) is not None:
        return None
    next_target = _sanitize_next_url(request.url.path)
    notice = urllib.parse.quote_plus(
        "Please sign in (or use One-Click Demo Login) to continue."
    )
    return RedirectResponse(
        url=f"/login?next={urllib.parse.quote_plus(next_target)}&notice={notice}",
        status_code=303,
    )


def _active_user_id(request: Request) -> Optional[str]:
    """Strictly derive active user from the HMAC-signed session cookie only."""
    sess = _get_session(request)
    if sess and sess.get("user_id"):
        return sanitize_user_id(sess["user_id"])
    return None


def _guest_user_stub() -> Dict[str, Any]:
    return {
        "user_id": "guest",
        "display_name": "Guest Negotiator",
        "email": "",
        "role_title": "Sign in to save progress",
        "streak_days": 0,
        "total_points": 0,
        "duels_completed": 0,
        "weakest_category": "data_ip",
        "category_scores": {cat: 65 for cat in CATEGORIES},
        "last_drill": None,
    }


def _resolve_display_user(request: Request) -> Dict[str, Any]:
    uid = _active_user_id(request)
    if uid:
        return get_or_create_user(uid)
    return _guest_user_stub()


def _sanitize_next_url(raw_url: str) -> str:
    """Strictly allow only safe internal relative GET paths (blocks open redirects & external URLs)."""
    url = (raw_url or "/").strip()
    if not url.startswith("/") or url.startswith("//") or "\\" in url or "\r" in url or "\n" in url:
        return "/"
    path_only = url.split("?", 1)[0].split("#", 1)[0]
    if not SAFE_INTERNAL_PATH_RE.fullmatch(path_only):
        return "/"
    if (
        path_only.endswith("/submit")
        or path_only.endswith("/undo")
        or path_only.endswith("/claim-seat")
        or path_only.endswith("/huddle")
        or path_only.endswith("/state")
    ):
        return path_only.rsplit("/", 1)[0] or "/"
    if path_only == "/duel/join":
        return "/"
    if path_only == "/progress/drill":
        return "/progress"
    if path_only == "/leaderboard/upload":
        return "/leaderboard"
    if path_only in ("/switch-user", "/set-user", "/login", "/login/demo", "/register", "/logout"):
        return "/"
    return path_only


COMMUNITY_EVENTS: Dict[str, Dict[str, str]] = {
    "winter_finals": {
        "id": "winter_finals",
        "badge": "WINTER FINALS SPRINT",
        "tagline": "Cloud Course Showcase · Drop clause risk below 40 in <=5 turns",
        "accent": "emerald",
    },
    "zero_trap_week": {
        "id": "zero_trap_week",
        "badge": "ZERO-TRAP CHALLENGE",
        "tagline": "Community Event · Clear all AI-training & auto-renewal traps",
        "accent": "crimson",
    },
    "duo_cup": {
        "id": "duo_cup",
        "badge": "DUO WAR-ROOM CUP",
        "tagline": "2-Player Event · Team up via 6-char invite code & huddle live",
        "accent": "indigo",
    },
    "spring_summit": {
        "id": "spring_summit",
        "badge": "SPRING FOUNDER SUMMIT",
        "tagline": "Seasonal Sprint · Master 12-month mutual caps & 99.9% SLAs",
        "accent": "amber",
    },
}


def _resolve_community_event(request: Request) -> Dict[str, str]:
    """Resolve active seasonal/community event via ?event= override, env var, or calendar season."""
    q_ev = (request.query_params.get("event") or "").strip().lower()
    if q_ev in COMMUNITY_EVENTS:
        return COMMUNITY_EVENTS[q_ev]
    env_ev = os.environ.get("FEL_ENGAZ_EVENT", "").strip().lower()
    if env_ev in COMMUNITY_EVENTS:
        return COMMUNITY_EVENTS[env_ev]
    month = time.gmtime().tm_mon
    if month in (12, 1, 2):
        return COMMUNITY_EVENTS["winter_finals"]
    if month in (3, 4, 5):
        return COMMUNITY_EVENTS["spring_summit"]
    if month in (6, 7, 8):
        return COMMUNITY_EVENTS["duo_cup"]
    return COMMUNITY_EVENTS["zero_trap_week"]


def _has_blind_spot_history(user: Dict[str, Any]) -> bool:
    """Return True only when a user has real duel or drill scoring history."""
    if not user or user.get("user_id") == "guest":
        return False
    if int(user.get("duels_completed", 0)) > 0:
        return True
    if user.get("last_drill"):
        return True
    scores = user.get("category_scores") or {}
    return any(int(v) != 65 for v in scores.values())


def _base_context(request: Request, active_nav: str, user: Dict[str, Any]) -> Dict[str, Any]:
    sess = _get_session(request)
    return {
        "request": request,
        "active_nav": active_nav,
        "cloudfront_url": CLOUDFRONT_URL,
        "current_user": user,
        "has_blind_spot_data": _has_blind_spot_history(user),
        "category_labels": CATEGORY_LABELS,
        "playbook_hints": PLAYBOOK_HINTS,
        "model_card": MODEL_CARD,
        "active_event": _resolve_community_event(request),
        "safe_next_url": _sanitize_next_url(request.url.path),
        "auth_session": sess,
        "is_authenticated": sess is not None,
        "cognito_active": cognito_enabled(),
    }


def _render(
    request: Request,
    template_name: str,
    context: Dict[str, Any],
    status_code: int = 200,
) -> HTMLResponse:
    return templates.TemplateResponse(
        request, template_name, context, status_code=status_code
    )


# ---------------------------------------------------------------------------
# Styled HTML Error Handlers (403 / 404 / 405 / 500)
# ---------------------------------------------------------------------------
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> HTMLResponse:
    try:
        user = _resolve_display_user(request)
    except Exception:
        user = _guest_user_stub()
    ctx = _base_context(request, "", user)
    ctx["status_code"] = exc.status_code
    ctx["error_title"] = {
        403: "Access Denied",
        404: "Page Not Found",
        405: "Action Not Allowed Directly",
        429: "Rate Limit Reached",
    }.get(exc.status_code, "Request Error")
    ctx["error_detail"] = str(exc.detail or "The requested page could not be loaded.")
    return _render(request, "error.html", ctx, status_code=exc.status_code)


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception) -> HTMLResponse:
    user = _guest_user_stub()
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


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Any:
    fav_path = APP_DIR / "static" / "FE-Favicon.png"
    if fav_path.exists():
        return FileResponse(str(fav_path), media_type="image/png")
    return RedirectResponse(url=f"{CLOUDFRONT_URL}/static/FE-Favicon.png?v=1", status_code=302)


# ---------------------------------------------------------------------------
# Authentication Routes (Amazon Cognito + One-Click Demo Negotiator Login)
# ---------------------------------------------------------------------------
@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    user = _resolve_display_user(request)
    ctx = _base_context(request, "login", user)
    ctx["next_url"] = _sanitize_next_url(request.query_params.get("next", "/"))
    ctx["error_msg"] = request.query_params.get("error")
    ctx["notice_msg"] = request.query_params.get("notice")
    ctx["seed_users"] = SEED_USERS
    return _render(request, "login.html", ctx)


@app.post("/login")
async def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next_url: str = Form("/"),
) -> Any:
    _enforce_rate_limit(request, "auth", max_requests=25, window_seconds=60)
    target = _sanitize_next_url(next_url)
    if len(username.strip()) > 120 or len(password) > 128:
        user = _resolve_display_user(request)
        ctx = _base_context(request, "login", user)
        ctx["next_url"] = target
        ctx["error_msg"] = "Invalid credentials length."
        ctx["notice_msg"] = None
        ctx["seed_users"] = SEED_USERS
        return _render(request, "login.html", ctx, status_code=400)
    ok, profile, err = login_with_cognito(username, password)
    if not ok:
        user = _resolve_display_user(request)
        ctx = _base_context(request, "login", user)
        ctx["next_url"] = target
        ctx["error_msg"] = err
        ctx["notice_msg"] = None
        ctx["seed_users"] = SEED_USERS
        return _render(request, "login.html", ctx, status_code=400)

    synced = upsert_authenticated_user(
        user_id=profile["user_id"],
        display_name=profile.get("display_name", profile["user_id"]),
        email=profile.get("email", ""),
    )
    resp = RedirectResponse(url=target, status_code=303)
    _set_auth_cookies(
        resp,
        user_id=synced["user_id"],
        display_name=synced["display_name"],
        email=synced.get("email", ""),
        auth_mode=profile.get("auth_mode", "cognito"),
    )
    return resp


@app.get("/login/demo")
async def login_demo_get_fallback() -> RedirectResponse:
    return RedirectResponse(url="/login", status_code=303)


@app.post("/login/demo")
async def login_demo_submit(
    request: Request,
    user_id: str = Form("youssef_swe"),
    next_url: str = Form("/"),
) -> RedirectResponse:
    _enforce_rate_limit(request, "auth", max_requests=25, window_seconds=60)
    clean_id = sanitize_user_id(user_id)
    target = _sanitize_next_url(next_url)
    user = get_or_create_user(clean_id)
    resp = RedirectResponse(url=target, status_code=303)
    _set_auth_cookies(
        resp,
        user_id=user["user_id"],
        display_name=user["display_name"],
        email=user.get("email", ""),
        auth_mode="demo",
    )
    return resp


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request) -> HTMLResponse:
    user = _resolve_display_user(request)
    ctx = _base_context(request, "register", user)
    ctx["next_url"] = _sanitize_next_url(request.query_params.get("next", "/"))
    ctx["error_msg"] = request.query_params.get("error")
    ctx["prev_username"] = ""
    ctx["prev_display_name"] = ""
    ctx["prev_email"] = ""
    return _render(request, "register.html", ctx)


@app.post("/register")
async def register_submit(
    request: Request,
    username: str = Form(""),
    display_name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    next_url: str = Form("/"),
) -> Any:
    _enforce_rate_limit(request, "auth", max_requests=20, window_seconds=60)
    target = _sanitize_next_url(next_url)
    clean_u = username.strip()
    clean_d = (display_name or clean_u).strip()[:60]
    clean_e = email.strip()
    if len(clean_e) > 120 or len(password) > 128:
        user = _resolve_display_user(request)
        ctx = _base_context(request, "register", user)
        ctx["next_url"] = target
        ctx["error_msg"] = "Email or password exceeds allowed length."
        ctx["prev_username"] = clean_u[:32]
        ctx["prev_display_name"] = clean_d
        ctx["prev_email"] = clean_e[:120]
        return _render(request, "register.html", ctx, status_code=400)

    val_err = validate_registration_inputs(clean_u, clean_e, password)
    if val_err:
        user = _resolve_display_user(request)
        ctx = _base_context(request, "register", user)
        ctx["next_url"] = target
        ctx["error_msg"] = val_err
        ctx["prev_username"] = clean_u
        ctx["prev_display_name"] = clean_d
        ctx["prev_email"] = clean_e
        return _render(request, "register.html", ctx, status_code=400)

    ok, mode_or_err = register_with_cognito(clean_u, clean_e, password, clean_d)
    if not ok:
        user = _resolve_display_user(request)
        ctx = _base_context(request, "register", user)
        ctx["next_url"] = target
        ctx["error_msg"] = mode_or_err
        ctx["prev_username"] = clean_u
        ctx["prev_display_name"] = clean_d
        ctx["prev_email"] = clean_e
        return _render(request, "register.html", ctx, status_code=400)

    synced = upsert_authenticated_user(
        user_id=clean_u, display_name=clean_d, email=clean_e
    )
    resp = RedirectResponse(url=target, status_code=303)
    _set_auth_cookies(
        resp,
        user_id=synced["user_id"],
        display_name=synced["display_name"],
        email=clean_e,
        auth_mode=mode_or_err,
    )
    return resp


@app.post("/logout")
@app.get("/logout")
async def logout_route() -> RedirectResponse:
    notice = urllib.parse.quote_plus("You have been signed out.")
    resp = RedirectResponse(url=f"/login?notice={notice}", status_code=303)
    _clear_auth_cookies(resp)
    return resp


# ---------------------------------------------------------------------------
# Page 1 — Deal Lobby (GET /) & Join Duo Room (POST /duel/join -> 303 PRG)
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def deal_lobby(request: Request) -> HTMLResponse:
    uid = _active_user_id(request)
    user = get_or_create_user(uid) if uid else _guest_user_stub()
    ctx = _base_context(request, "lobby", user)
    ctx["scenarios"] = list(SCENARIOS.values())
    ctx["platform_stats"] = get_platform_stats()
    ctx["recent_duels"] = list_recent_duels(limit=8, user_id=uid) if uid else []
    ctx["max_turns"] = MAX_TURNS
    ctx["join_error"] = request.query_params.get("join_error")
    return _render(request, "lobby.html", ctx)


@app.get("/duel/join")
async def join_duo_get_fallback() -> RedirectResponse:
    return RedirectResponse(url="/", status_code=303)


@app.post("/duel/join")
async def join_duo_room(
    request: Request,
    invite_code: str = Form(""),
) -> RedirectResponse:
    _enforce_rate_limit(request, "write", max_requests=40, window_seconds=60)
    auth_redir = _require_auth_redirect(request)
    if auth_redir:
        return auth_redir
    uid = _active_user_id(request) or "youssef_swe"
    clean_code = invite_code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{6}", clean_code):
        msg = urllib.parse.quote_plus("Invite code must be exactly 6 uppercase letters/numbers.")
        return RedirectResponse(url=f"/?join_error={msg}", status_code=303)
    duel = find_duel_by_invite_code(clean_code)
    if not duel:
        msg = urllib.parse.quote_plus(f"No active Duo room found for invite code '{clean_code}'.")
        return RedirectResponse(url=f"/?join_error={msg}", status_code=303)

    participants = list(duel.get("participants", []))
    if any(p.get("user_id") == uid for p in participants):
        return RedirectResponse(url=f"/duel/{duel['duel_id']}", status_code=303)

    if len(participants) >= 2:
        msg = urllib.parse.quote_plus("That Duo room is already full (2/2 negotiators).")
        return RedirectResponse(url=f"/?join_error={msg}", status_code=303)

    taken_roles = {p.get("role") for p in participants}
    teammate_role = next((r for r in ROLES if r not in taken_roles), ROLES[-1])
    joined = join_duo_participant_atomic(duel["duel_id"], uid, teammate_role)
    if not joined:
        msg = urllib.parse.quote_plus("That Duo room is already full (2/2 negotiators).")
        return RedirectResponse(url=f"/?join_error={msg}", status_code=303)

    notice = urllib.parse.quote_plus(
        f"Joined Duo room ({clean_code}) as {teammate_role}. Use Team Huddle to coordinate before submitting!"
    )
    return RedirectResponse(url=f"/duel/{duel['duel_id']}?notice={notice}", status_code=303)


# ---------------------------------------------------------------------------
# Page 2 — Team Role & Strategy Setup (GET/POST /setup/{scenario_id})
# ---------------------------------------------------------------------------
@app.get("/setup/{scenario_id}", response_class=HTMLResponse)
async def setup_page(request: Request, scenario_id: str) -> HTMLResponse:
    scenario = SCENARIOS.get(scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found.")
    user = _resolve_display_user(request)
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
    auth_redir = _require_auth_redirect(request)
    if auth_redir:
        return auth_redir
    scenario = SCENARIOS.get(scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found.")

    user_id = _active_user_id(request) or "youssef_swe"
    duel_id = f"duel-{uuid.uuid4().hex[:10]}"
    safe_mode = "duo" if mode in ("duo", "squad") else "solo"
    safe_role = assigned_role if assigned_role in ROLES else ROLES[0]
    invite_code = _generate_invite_code() if safe_mode == "duo" else ""

    duel_item = {
        "duel_id": duel_id,
        "owner_id": user_id,
        "user_id": user_id,
        "scenario_id": scenario_id,
        "scenario_title": scenario["title"],
        "counterparty": scenario["counterparty"],
        "mode": safe_mode,
        "invite_code": invite_code,
        "participants": [{"user_id": user_id, "role": safe_role}],
        "team_messages": [],
        "turn_holder": user_id,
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


@app.get("/duel/{duel_id}")
async def duel_room(request: Request, duel_id: str) -> Any:
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")
    uid, err_resp = _require_duel_access(request, duel)
    if err_resp:
        return err_resp
    user = get_or_create_user(uid or "youssef_swe")
    turns = duel.get("turns", [])
    latest_turn = turns[-1] if turns else None
    current_turn = int(duel.get("current_turn", len(turns)))

    latest_diff_html = ""
    if latest_turn and not latest_turn.get("abstention_triggered"):
        if len(turns) >= 2:
            prev_text = str(turns[-2].get("clause_text", ""))
        else:
            clause_map = {c.get("id"): c.get("clause_text", "") for c in duel.get("clauses", [])}
            prev_text = str(
                clause_map.get(latest_turn.get("clause_id"))
                or (duel["clauses"][0]["clause_text"] if duel.get("clauses") else "")
            )
        latest_diff_html = _render_redline_diff(prev_text, str(latest_turn.get("clause_text", "")))

    ctx = _base_context(request, "duel", user)
    ctx["duel"] = duel
    ctx["latest_turn"] = latest_turn
    ctx["latest_diff_html"] = latest_diff_html
    ctx["max_turns"] = MAX_TURNS
    ctx["is_round_complete"] = current_turn >= MAX_TURNS
    is_timer_frozen = (current_turn >= MAX_TURNS) or bool(duel.get("scored_user_update"))
    ctx["is_timer_frozen"] = is_timer_frozen
    started_ep = int(duel.get("started_epoch", int(time.time())))
    ended_ep = int(duel.get("ended_epoch") or int(time.time()))
    ctx["frozen_elapsed_sec"] = max(0, ended_ep - started_ep) if is_timer_frozen else None
    ctx["is_seat_owner"] = duel.get("owner_id") == user["user_id"]
    ctx["is_turn_holder"] = duel.get("turn_holder") == user["user_id"]
    ctx["guardrail_checks"] = _evaluate_guardrails(duel.get("fallback_rules", {}), latest_turn)
    ctx["error_msg"] = request.query_params.get("error")
    ctx["notice_msg"] = request.query_params.get("notice")
    resp = _render(request, "duel.html", ctx)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.get("/duel/{duel_id}/state")
async def duel_state_json(request: Request, duel_id: str) -> JSONResponse:
    """Lightweight 4s polling endpoint for Duo participants (zero extra AWS services)."""
    duel = get_duel(duel_id)
    if not duel:
        return JSONResponse({"error": "Duel not found"}, status_code=404)
    uid, err_resp = _require_duel_access(request, duel, json_mode=True)
    if err_resp:
        return err_resp
    turns = duel.get("turns", [])
    return JSONResponse(
        {
            "duel_id": duel["duel_id"],
            "mode": duel.get("mode", "solo"),
            "current_turn": int(duel.get("current_turn", len(turns))),
            "max_turns": MAX_TURNS,
            "turn_count": len(turns),
            "owner_id": duel.get("owner_id"),
            "turn_holder": duel.get("turn_holder", duel.get("owner_id")),
            "participants": duel.get("participants", []),
            "team_messages": duel.get("team_messages", [])[-30:],
            "status": duel.get("status", "active"),
            "viewer_id": uid,
        },
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.post("/duel/{duel_id}/huddle")
async def post_team_huddle(request: Request, duel_id: str) -> JSONResponse:
    """Private team discussion channel — never sent to Groq or SageMaker."""
    rl_resp = _enforce_rate_limit(request, "write", max_requests=40, window_seconds=60, json_mode=True)
    if rl_resp:
        return rl_resp
    duel = get_duel(duel_id)
    if not duel:
        return JSONResponse({"error": "Duel not found"}, status_code=404)
    uid, err_resp = _require_duel_access(request, duel, json_mode=True)
    if err_resp:
        return err_resp

    text = ""
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            body = await request.json()
            text = str(body.get("text") or "").strip()
        except Exception:
            text = ""
    else:
        form = await request.form()
        text = str(form.get("text") or "").strip()

    if not text:
        return JSONResponse({"error": "Message cannot be empty."}, status_code=400)
    if len(text) > MAX_HUDDLE_CHARS:
        return JSONResponse(
            {"error": f"Message exceeds {MAX_HUDDLE_CHARS}-character limit."},
            status_code=400,
        )

    msgs = list(duel.get("team_messages", []))
    msgs.append({"user_id": uid, "text": text, "ts": now_iso()})
    duel["team_messages"] = msgs[-50:]
    save_duel(duel)
    return JSONResponse({"ok": True, "team_messages": duel["team_messages"][-30:]})


@app.get("/duel/{duel_id}/undo")
@app.get("/duel/{duel_id}/claim-seat")
async def duel_action_get_fallback(duel_id: str) -> RedirectResponse:
    return RedirectResponse(url=f"/duel/{duel_id}", status_code=303)


@app.post("/duel/{duel_id}/undo")
async def undo_last_turn(request: Request, duel_id: str) -> Any:
    """Safely undo the last turn in an active duel so a wrong turn/score can be re-scored."""
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")
    uid, err_resp = _require_duel_access(request, duel)
    if err_resp:
        return err_resp
    if duel.get("scored_user_update"):
        msg = urllib.parse.quote_plus("Deal is already closed and scored — Undo is locked.")
        return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)
    turns = list(duel.get("turns", []))
    if len(turns) >= MAX_TURNS:
        msg = urllib.parse.quote_plus(f"Round complete ({MAX_TURNS}/{MAX_TURNS} turns) — Undo is locked.")
        return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)
    if not turns:
        msg = urllib.parse.quote_plus("No turns to undo yet.")
        return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)
    removed = turns.pop()
    duel["turns"] = turns
    duel["current_turn"] = len(turns)
    duel["status"] = "active"
    duel["turn_holder"] = uid
    duel.pop("ended_epoch", None)
    save_duel(duel)
    msg = urllib.parse.quote_plus(
        f"Undid Turn {removed.get('turn_number', len(turns) + 1)}. Edit your redline and re-submit."
    )
    return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)


@app.post("/duel/{duel_id}/claim-seat")
async def claim_duel_seat(request: Request, duel_id: str) -> Any:
    """Allow a joined Duo participant to take the active turn pen without hijacking room ownership."""
    _enforce_rate_limit(request, "write", max_requests=40, window_seconds=60)
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")
    uid, err_resp = _require_duel_access(request, duel)
    if err_resp:
        return err_resp
    if duel.get("scored_user_update"):
        msg = urllib.parse.quote_plus("Deal is already closed and scored.")
        return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)
    duel["turn_holder"] = uid
    save_duel(duel)
    msg = urllib.parse.quote_plus(f"{uid} now holds the active turn pen.")
    return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)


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
    expected_turn: Optional[int] = Form(None),
) -> Any:
    _enforce_rate_limit(request, "write", max_requests=40, window_seconds=60)
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")
    uid, err_resp = _require_duel_access(request, duel)
    if err_resp:
        return err_resp

    if duel.get("scored_user_update"):
        msg = urllib.parse.quote_plus("This deal is already closed and scored. Start a new duel from the Lobby.")
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)

    current_turn = int(duel.get("current_turn", len(duel.get("turns", []))))
    if expected_turn is not None and int(expected_turn) != current_turn:
        msg = urllib.parse.quote_plus(
            f"Room already advanced to Turn {current_turn}/{MAX_TURNS} — refreshed to latest state."
        )
        return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)
    if current_turn >= MAX_TURNS:
        msg = urllib.parse.quote_plus(
            f"Round complete ({MAX_TURNS}/{MAX_TURNS} turns). Close the deal to view your scorecard or start a new duel."
        )
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)

    clean_clause = clause_text.strip()
    if len(clean_clause) < 10:
        msg = urllib.parse.quote_plus("Please enter at least 10 characters of clause text before submitting.")
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)
    if len(clean_clause) > MAX_CLAUSE_CHARS:
        msg = urllib.parse.quote_plus(f"Clause text exceeds the {MAX_CLAUSE_CHARS}-character limit.")
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)
    if clause_category not in CATEGORIES:
        msg = urllib.parse.quote_plus("Invalid clause category selected.")
        return RedirectResponse(url=f"/duel/{duel_id}?error={msg}", status_code=303)

    clean_proposal = user_proposal.strip()[:MAX_PROPOSAL_CHARS]
    safe_category = clause_category

    next_turn = current_turn + 1
    existing_turns = list(duel.get("turns", []))
    prior_turn = existing_turns[-1] if existing_turns else None
    prior_context: Dict[str, Any] = {}
    if prior_turn and not prior_turn.get("abstention_triggered"):
        prior_context = {
            "previous_risk_score": int(prior_turn.get("ml_result", {}).get("risk_score", 50)),
            "previous_clause_text": str(prior_turn.get("clause_text", ""))[:600],
            "previous_flags": list(prior_turn.get("ml_result", {}).get("triggered_flags", [])),
            "turn_history_summary": [
                {
                    "turn": int(t.get("turn_number", 0)),
                    "risk_score": int(t.get("ml_result", {}).get("risk_score", 50)),
                    "status": str(t.get("negotiation", {}).get("concession_status", "")),
                }
                for t in existing_turns[-2:]
            ],
        }

    api_payload = {
        "clause_text": clean_clause,
        "clause_category": safe_category,
        "user_proposal": clean_proposal or "Requesting balanced enterprise terms.",
        "turn_number": next_turn,
        "prior_context": prior_context,
    }

    error_param = ""
    try:
        api_result = await score_clause_via_api(api_payload)
    except Exception:
        error_param = "?error=" + urllib.parse.quote_plus("Scoring service temporarily busy; deterministic fallback applied.")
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
        "submitted_by": uid,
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
    # Alternate turn_holder in Duo mode when 2 participants have joined
    participants = duel.get("participants", [])
    if duel.get("mode") == "duo" and len(participants) >= 2:
        other = next((p["user_id"] for p in participants if p["user_id"] != uid), uid)
        duel["turn_holder"] = other
    if next_turn >= MAX_TURNS:
        duel["status"] = "ready_for_scorecard"
        duel["ended_epoch"] = int(time.time())
    saved = save_duel_if_turn_matches(duel, current_turn)
    if not saved:
        msg = urllib.parse.quote_plus(
            "Your teammate just submitted this turn — room synced to the latest turn."
        )
        return RedirectResponse(url=f"/duel/{duel_id}?notice={msg}", status_code=303)

    return RedirectResponse(url=f"/duel/{duel_id}{error_param}", status_code=303)


# ---------------------------------------------------------------------------
# Page 4 — Post-Duel Scorecard (GET /results/{duel_id})
# ---------------------------------------------------------------------------
@app.get("/results/{duel_id}")
async def duel_results(request: Request, duel_id: str) -> Any:
    duel = get_duel(duel_id)
    if not duel:
        raise HTTPException(status_code=404, detail=f"Duel '{duel_id}' was not found.")
    uid, err_resp = _require_duel_access(request, duel)
    if err_resp:
        return err_resp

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
    started_ep = int(duel.get("started_epoch", int(time.time()) - 90))
    ended_ep = int(duel.get("ended_epoch") or int(time.time()))
    elapsed_sec = max(10, ended_ep - started_ep)
    # Fair grace window (5 min Solo, 8 min Duo for Team Huddle) + gentle decay + 55 floor
    grace_sec = 480 if duel.get("mode") == "duo" else 300
    saved_sc = duel.get("final_scorecard") or {}
    if duel.get("scored_user_update") and "speed_score" in saved_sc:
        speed_score = int(saved_sc["speed_score"])
    else:
        speed_score = int(max(55, min(100, round(100 - max(0, elapsed_sec - grace_sec) / 30))))

    overall_score = int(
        round((risk_shield + deal_value + trade_off_efficiency + speed_score) / 4)
    )

    if not duel.get("scored_user_update"):
        duel["ended_epoch"] = ended_ep
        category_deltas: Dict[str, int] = {}
        for t in valid_turns:
            cat = t.get("clause_category")
            r_score = int(t.get("ml_result", {}).get("risk_score", 50))
            if cat in CATEGORIES:
                category_deltas[cat] = int(max(10, min(100, 100 - r_score)))
        participant_ids = [
            sanitize_user_id(p.get("user_id"))
            for p in duel.get("participants", [])
            if p.get("user_id")
        ] or [sanitize_user_id(duel.get("owner_id") or uid)]
        for pid in dict.fromkeys(participant_ids):
            update_user_progress(
                user_id=pid,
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

    before_clause = (
        str(duel["clauses"][0]["clause_text"])
        if duel.get("clauses")
        else (str(valid_turns[0].get("clause_text", "")) if valid_turns else "")
    )
    after_clause = str(valid_turns[-1].get("clause_text", "")) if valid_turns else before_clause
    before_after_diff_html = (
        _render_redline_diff(before_clause, after_clause) if valid_turns else ""
    )

    active_user = get_or_create_user(uid or "youssef_swe")
    ctx = _base_context(request, "results", active_user)
    ctx["duel"] = duel
    ctx["before_clause"] = before_clause
    ctx["after_clause"] = after_clause
    ctx["before_after_diff_html"] = before_after_diff_html
    latencies = [int(t.get("latency_ms", 0)) for t in valid_turns if int(t.get("latency_ms", 0)) > 0]
    avg_latency_ms = int(round(sum(latencies) / len(latencies))) if latencies else 0
    last_model_used = (
        str(valid_turns[-1].get("model_used") or valid_turns[-1].get("negotiation", {}).get("model_used", ""))
        if valid_turns
        else ""
    )
    fallback_used = bool(valid_turns[-1].get("fallback_used", False)) if valid_turns else False

    # Identify highest-risk category from this duel to pre-focus the Blind-Spot Drill link
    duel_focus_category = active_user.get("weakest_category", "data_ip")
    if valid_turns:
        worst_turn = max(
            valid_turns,
            key=lambda t: int(t.get("ml_result", {}).get("risk_score", 0)),
        )
        wcat = worst_turn.get("clause_category")
        if wcat in CATEGORIES:
            duel_focus_category = wcat

    ctx["duel_focus_category"] = duel_focus_category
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
    resp = _render(request, "results.html", ctx)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


# ---------------------------------------------------------------------------
# Page 5 — Streaks & Blind-Spot Drills (GET /progress, POST /progress/drill -> 303 PRG)
# ---------------------------------------------------------------------------
@app.get("/progress", response_class=HTMLResponse)
async def progress_page(request: Request) -> HTMLResponse:
    user = _resolve_display_user(request)
    weakest = user.get("weakest_category", "data_ip")
    q_focus = (request.query_params.get("focus") or "").strip()
    active_drill_category = q_focus if q_focus in CATEGORIES else weakest

    q_duel = (request.query_params.get("from_duel") or "").strip()
    from_duel = q_duel if re.fullmatch(r"duel-[a-f0-9]{6,16}", q_duel) else ""

    ctx = _base_context(request, "progress", user)
    ctx["weakest_category"] = weakest
    ctx["active_drill_category"] = active_drill_category
    ctx["from_duel"] = from_duel
    ctx["drill_clause"] = DRILL_PROMPTS.get(active_drill_category, DRILL_PROMPTS["data_ip"])
    ctx["error_msg"] = request.query_params.get("error")
    show_last = request.query_params.get("drill") == "ok" and user.get("last_drill")
    ctx["drill_result"] = user["last_drill"].get("result") if show_last else None
    ctx["drill_points"] = user["last_drill"].get("points") if show_last else None
    ctx["submitted_redline"] = user["last_drill"].get("redline") if show_last else ""
    resp = _render(request, "progress.html", ctx)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.get("/progress/drill")
async def progress_drill_get_fallback() -> RedirectResponse:
    return RedirectResponse(url="/progress", status_code=303)


@app.post("/progress/drill")
async def submit_drill(
    request: Request,
    clause_category: str = Form("data_ip"),
    redline_text: str = Form(""),
    from_duel: str = Form(""),
) -> RedirectResponse:
    auth_redir = _require_auth_redirect(request)
    if auth_redir:
        return auth_redir
    safe_category = clause_category if clause_category in CATEGORIES else "data_ip"
    safe_duel = from_duel.strip() if re.fullmatch(r"duel-[a-f0-9]{6,16}", (from_duel or "").strip()) else ""
    base_qs = f"focus={safe_category}" + (f"&from_duel={safe_duel}" if safe_duel else "")

    clean_redline = redline_text.strip()
    if len(clean_redline) < 10:
        msg = urllib.parse.quote_plus("Please write at least 10 characters for your micro-drill redline.")
        return RedirectResponse(url=f"/progress?{base_qs}&error={msg}", status_code=303)

    clean_redline = clean_redline[:MAX_CLAUSE_CHARS]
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
    except Exception:
        msg = urllib.parse.quote_plus("Scoring service is temporarily busy. Please try again in a moment.")
        return RedirectResponse(url=f"/progress?{base_qs}&error={msg}", status_code=303)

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

    return RedirectResponse(url=f"/progress?{base_qs}&drill=ok", status_code=303)


# ---------------------------------------------------------------------------
# Page 6 — Leaderboard & Draft Upload Scanner (GET /leaderboard, POST /leaderboard/upload)
# ---------------------------------------------------------------------------
@app.get("/leaderboard", response_class=HTMLResponse)
async def leaderboard_page(request: Request) -> HTMLResponse:
    users = seed_users_if_empty()
    user = _resolve_display_user(request)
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


@app.post("/leaderboard/upload")
async def upload_and_scan_draft(
    request: Request,
    draft_text: str = Form(""),
    draft_file: Optional[UploadFile] = File(None),
) -> Any:
    _enforce_rate_limit(request, "write", max_requests=30, window_seconds=60)
    auth_redir = _require_auth_redirect(request)
    if auth_redir:
        return auth_redir
    user_id = _active_user_id(request) or "youssef_swe"
    users = seed_users_if_empty()
    user = get_or_create_user(user_id)

    content = draft_text.strip()
    scan_error: Optional[str] = None

    if draft_file and draft_file.filename:
        fname_lower = draft_file.filename.lower()
        ctype = (draft_file.content_type or "").split(";", 1)[0].strip().lower()
        if not fname_lower.endswith(ALLOWED_UPLOAD_EXTS) or ctype not in ALLOWED_UPLOAD_MIMES:
            scan_error = "Unsupported file type. Please upload a plain-text .txt or .md contract draft."
            content = ""
        else:
            raw_bytes = await draft_file.read(MAX_DRAFT_CHARS + 1)
            if len(raw_bytes) > MAX_DRAFT_CHARS:
                scan_error = f"Uploaded file exceeds the {MAX_DRAFT_CHARS:,}-byte limit."
                content = ""
            else:
                file_text = raw_bytes.decode("utf-8", errors="ignore").strip()
                if file_text:
                    content = file_text

    scan_results: List[Dict[str, Any]] = []
    uploaded_s3_key: Optional[str] = None

    if not scan_error and len(content) < 20:
        scan_error = "Please paste at least 20 characters of contract text or upload a .txt/.md file to scan."
    elif not scan_error:
        if len(content) > MAX_DRAFT_CHARS:
            scan_error = f"Draft text exceeds the {MAX_DRAFT_CHARS:,}-character limit."
            content = ""
        else:
            try:
                uploaded_s3_key = upload_draft_to_s3(user_id, content)
            except Exception:
                scan_error = "Could not archive draft to Private S3 right now; clause scan continued."

        if content:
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
                except Exception:
                    res = {
                        "ml_result": {
                            "risk_score": 50,
                            "risk_label": "Warning",
                            "triggered_flags": ["API_TIMEOUT_FALLBACK"],
                        },
                        "negotiation": {
                            "counterparty_reply": "Scoring service temporarily busy; please retry scan.",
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
