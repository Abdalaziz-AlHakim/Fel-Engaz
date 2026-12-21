"""Fel-Engaz Clause Scorer & Negotiation Simulator Lambda (Python 3.12).

Uses Python standard library + boto3 ONLY (zero external pip dependencies).
Handles POST /score-clause behind API Gateway REST API proxy integration.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import boto3

# Reuse boto3 client across warm Lambda invocations
SM_RUNTIME = boto3.client(
    "sagemaker-runtime",
    region_name=os.environ.get("AWS_REGION", "eu-north-1"),
)

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]

CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Requested-With",
    "Access-Control-Allow-Methods": "POST,OPTIONS",
}

VALID_CATEGORIES = {
    "liability",
    "auto_renewal",
    "termination",
    "data_ip",
    "sla_ops",
    "commercial_payment",
}

OUT_OF_SCOPE_PATTERNS = [
    r"\b(criminal\s+defense|felony|misdemeanor|murder|assault|bail|arrest)\b",
    r"\b(divorce|child\s+custody|alimony|prenuptial|family\s+law|adoption)\b",
    r"\b(immigration|asylum|green\s+card|h1b|visa\s+petition|deportation)\b",
    r"\b(medical\s+malpractice|personal\s+injury|slip\s+and\s+fall|wrongful\s+death)\b",
    r"\b(residential\s+lease|eviction|landlord|tenant\s+rent|mortgage\s+foreclosure)\b",
    r"\b(tax\s+evasion|irs\s+audit|offshore\s+shell|money\s+laundering)\b",
    r"\b(last\s+will|testament|probate|inheritance\s+dispute)\b",
]


def _response(status_code: int, body: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": CORS_HEADERS,
        "body": json.dumps(body),
    }


def extract_features(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Extract numeric and flag features via regex fallback when omitted."""
    clause_text = str(payload.get("clause_text", "")).strip()
    lower = clause_text.lower()

    category = payload.get("clause_category")
    if not category or str(category) not in VALID_CATEGORIES:
        if any(k in lower for k in ["liability", "indemnif", "damages", "as-is", "cap"]):
            category = "liability"
        elif any(k in lower for k in ["auto-renew", "automatically renew", "renewal"]):
            category = "auto_renewal"
        elif any(k in lower for k in ["terminat", "suspend", "cure period", "refund"]):
            category = "termination"
        elif any(k in lower for k in ["train", "ai model", "customer data", "intellectual property", "gdpr", "pii"]):
            category = "data_ip"
        elif any(k in lower for k in ["uptime", "sla", "availability", "outage", "service credit"]):
            category = "sla_ops"
        else:
            category = "commercial_payment"

    notice_days = payload.get("notice_days")
    if notice_days is None or notice_days == "":
        m = re.search(r"(\d+)\s*[- ]?days?\s*(?:prior|advance|written|notice|cure|before|lock-in)?", lower)
        if not m:
            m = re.search(r"net\s*(\d+)", lower)
        notice_days = int(m.group(1)) if m else 30

    liability_cap_months = payload.get("liability_cap_months")
    if liability_cap_months is None or liability_cap_months == "":
        if any(k in lower for k in ["zero liability", "0 months", "no financial liability", "unlimited liability", "strictly as-is"]):
            liability_cap_months = 0
        else:
            m = re.search(r"(\d+)\s*months?\s*(?:of\s+)?(?:fees|subscription|charges|cap)?", lower)
            liability_cap_months = int(m.group(1)) if m else 12

    auto_renew_flag = payload.get("auto_renew_flag")
    if auto_renew_flag is None or auto_renew_flag == "":
        if any(
            k in lower
            for k in [
                "does not automatically renew",
                "shall not automatically renew",
                "will not automatically renew",
                "not automatically renew",
                "without auto-renewal",
                "no automatic renewal",
                "no auto-renewal",
            ]
        ):
            auto_renew_flag = 0
        elif any(k in lower for k in ["auto-renew", "automatically renew", "auto-renews"]):
            auto_renew_flag = 1
        else:
            auto_renew_flag = 0

    data_training_flag = payload.get("data_training_flag")
    if data_training_flag is None or data_training_flag == "":
        if (
            any(
                k in lower
                for k in [
                    "never use customer data to train",
                    "prohibits ai model training",
                    "does not train",
                    "zero secondary data usage",
                    "zero ai training",
                ]
            )
            or re.search(
                r"\b(?:never|shall\s+not|will\s+not|not|prohibit\w*|no)\b.{0,55}\b(?:train|fine-tune)\b",
                lower,
            )
        ):
            data_training_flag = 0
        elif any(k in lower for k in ["train", "fine-tune", "machine learning", "commercialize", "resell", "data broker"]):
            data_training_flag = 1
        else:
            data_training_flag = 0

    uptime_sla_pct = payload.get("uptime_sla_pct")
    if uptime_sla_pct is None or uptime_sla_pct == "":
        if any(k in lower for k in ["no uptime sla", "0% guarantee", "0.0% uptime", "0% uptime", "zero sla"]):
            uptime_sla_pct = 0.0
        else:
            m = re.search(r"(\d{2,3}(?:\.\d+)?)\s*%\s*(?:monthly\s+)?(?:uptime|availability|sla)?", lower)
            if m:
                val = float(m.group(1))
                uptime_sla_pct = val if val <= 100.0 else 99.5
            else:
                uptime_sla_pct = 99.5

    return {
        "clause_text": clause_text,
        "clause_category": str(category),
        "notice_days": int(notice_days),
        "liability_cap_months": int(liability_cap_months),
        "auto_renew_flag": int(auto_renew_flag),
        "data_training_flag": int(data_training_flag),
        "uptime_sla_pct": float(uptime_sla_pct),
    }


def check_abstention(clause_text: str, user_proposal: str) -> Tuple[bool, Optional[str]]:
    """Detect out-of-scope non-SaaS/commercial legal topics and trigger abstention."""
    combined = f"{clause_text} {user_proposal}".lower()
    for pattern in OUT_OF_SCOPE_PATTERNS:
        match = re.search(pattern, combined)
        if match:
            return (
                True,
                f"Out-of-scope legal topic detected ('{match.group(0)}'). "
                "Fel-Engaz is strictly scoped to B2B SaaS and IT vendor commercial contracts "
                "(liability, auto-renewal, termination, data/IP, SLA, and payment terms) and "
                "does not provide legal advice on non-commercial matters.",
            )
    return False, None


def evaluate_hard_floor(
    features: Dict[str, Any],
    ml_result: Dict[str, Any],
    turn_number: int,
    user_proposal: str,
) -> Tuple[bool, Optional[str]]:
    """Enforce deterministic counterparty hard-floor rules on early negotiation turns."""
    proposal_lower = user_proposal.lower()
    category = features["clause_category"]
    risk_score = int(ml_result.get("risk_score", 50))

    if turn_number <= 2:
        # 1. Liability hard floor: vendor won't accept uncapped liability or >12m cap on early turns
        if category == "liability" or "liability" in proposal_lower:
            if (
                "unlimited liability" in proposal_lower
                or "uncapped" in proposal_lower
                or features["liability_cap_months"] > 12
                or re.search(r"(?:24|36|48)\s*months?", proposal_lower)
            ):
                return (
                    True,
                    "Hard floor triggered (Turn <= 2): Vendor Legal cannot approve uncapped liability "
                    "or a cap above 12 months of fees without executive CFO sign-off or a 24-month committed term.",
                )

        # 2. SLA hard floor: vendor resists 99.99% SLA on early turns
        if category == "sla_ops" or "99.99" in proposal_lower:
            if "99.99" in proposal_lower or features["uptime_sla_pct"] >= 99.99:
                return (
                    True,
                    "Hard floor triggered (Turn <= 2): 99.99% uptime SLA requires dedicated multi-region "
                    "Enterprise tier pricing; standard maximum is 99.9% with capped service credits.",
                )

        # 3. Notice window hard floor: vendor holds firm at >= 30 days on early turns
        if category in ("termination", "auto_renewal"):
            m_days = re.search(r"(\d+)\s*[- ]?days?", proposal_lower)
            if (m_days and int(m_days.group(1)) < 15) or "immediate termination for convenience" in proposal_lower:
                return (
                    True,
                    "Hard floor triggered (Turn <= 2): Vendor requires at least 30 days written notice "
                    "for termination or non-renewal to wind down dedicated tenant resources.",
                )

        # 4. General early-turn resistance on high/critical risk clauses
        if turn_number == 1 and risk_score >= 60 and any(
            k in proposal_lower for k in ["delete entire", "remove completely", "full refund", "zero lock-in", "accept all"]
        ):
            return (
                True,
                "Hard floor triggered (Turn 1): Counterparty declines full capitulation on Turn 1 "
                "and requires a reciprocal commercial concession (e.g., annual upfront billing or multi-year term).",
            )

    return False, None


def invoke_sagemaker(features: Dict[str, Any]) -> Dict[str, Any]:
    """Call the deployed Amazon SageMaker Serverless Inference endpoint."""
    endpoint_name = os.environ["SAGEMAKER_ENDPOINT_NAME"]
    response = SM_RUNTIME.invoke_endpoint(
        EndpointName=endpoint_name,
        ContentType="application/json",
        Accept="application/json",
        Body=json.dumps(features).encode("utf-8"),
    )
    return json.loads(response["Body"].read().decode("utf-8"))


def _deterministic_negotiation_fallback(
    features: Dict[str, Any],
    ml_result: Dict[str, Any],
    turn_number: int,
    hard_floor_hit: bool,
    hard_floor_reason: Optional[str],
    user_proposal: str,
    prior_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Guaranteed deterministic negotiation response if Groq API is unavailable or unconfigured."""
    category = features["clause_category"]
    risk_label = ml_result.get("risk_label", "Warning")
    risk_score = int(ml_result.get("risk_score", 50))
    prior = prior_context or {}
    prev_risk = prior.get("previous_risk_score")
    delta_note = ""
    if prev_risk is not None:
        delta = risk_score - int(prev_risk)
        if delta < 0:
            delta_note = f" We note your edit lowered clause risk by {abs(delta)} points ({prev_risk} -> {risk_score})."
        elif delta > 0:
            delta_note = f" Your latest draft actually increased risk by {delta} points ({prev_risk} -> {risk_score})."

    redlines = {
        "liability": (
            "Each party's aggregate liability shall be mutually capped at 12 months of fees paid "
            "preceding the claim, with carve-outs for gross negligence, willful misconduct, and IP indemnity."
        ),
        "auto_renewal": (
            "This Agreement renews annually only upon 30 days written notice prior to expiration, "
            "with Vendor sending a 60-day reminder and renewal uplift capped at 5%."
        ),
        "termination": (
            "Either party may terminate for uncured material breach after a 30-day cure period, "
            "with pro-rata refund of prepaid unused fees and 30 days of free data export."
        ),
        "data_ip": (
            "Customer retains exclusive ownership of all Customer Data and outputs. Vendor shall not "
            "use Customer Data to train or fine-tune external or shared AI models."
        ),
        "sla_ops": (
            "Vendor guarantees 99.9% monthly uptime SLA backed by automatic tiered service credits "
            "up to 15% of monthly fees and a 2-hour P1 incident response commitment."
        ),
        "commercial_payment": (
            "Invoices are payable Net 30 from receipt. Customer may withhold disputed amounts in good "
            "faith without suspension, and annual price increases are capped at 4%."
        ),
    }

    if hard_floor_hit:
        counterparty_reply = (
            f"We reviewed your Turn {turn_number} proposal, but we cannot sign off on those terms as drafted.{delta_note} "
            f"{hard_floor_reason} If you can commit to an annual upfront Order Form, we can meet halfway "
            "with the compromise redline below."
        )
        concession_status = "held_firm"
    elif risk_score >= 60:
        counterparty_reply = (
            f"Our commercial team understands your concern with the {risk_label} exposure in this "
            f"{category.replace('_', ' ')} clause.{delta_note} On Turn {turn_number}, we can narrow the vendor-favorable "
            "language to our standard enterprise fallback."
        )
        concession_status = "partial_concession"
    else:
        counterparty_reply = (
            f"This {category.replace('_', ' ')} clause is now close to market standard ({risk_label}).{delta_note} "
            "We are comfortable proceeding with minor clarifying edits."
        )
        concession_status = "accepted_with_minor_edits"

    return {
        "counterparty_reply": counterparty_reply,
        "proposed_redline": redlines.get(category, redlines["liability"]),
        "concession_status": concession_status,
        "negotiation_tips": [
            "Anchor on market-standard SaaS benchmarks (12-month mutual cap, 30-day notice, no AI training on tenant data).",
            "Trade commercial certainty (annual term or Net 30 upfront) to unlock legal risk reductions.",
        ],
        "model_used": "deterministic-fallback",
    }


def call_groq_negotiation(
    features: Dict[str, Any],
    ml_result: Dict[str, Any],
    turn_number: int,
    hard_floor_hit: bool,
    hard_floor_reason: Optional[str],
    user_proposal: str,
    prior_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Call Groq REST API with openai/gpt-oss-20b (fallback openai/gpt-oss-120b), never failing."""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return _deterministic_negotiation_fallback(
            features, ml_result, turn_number, hard_floor_hit, hard_floor_reason, user_proposal, prior_context
        )

    prior = prior_context or {}
    prev_risk = prior.get("previous_risk_score")
    curr_risk = int(ml_result.get("risk_score", 50))
    risk_delta = (curr_risk - int(prev_risk)) if prev_risk is not None else None
    prev_flags = set(prior.get("previous_flags") or [])
    curr_flags = set(ml_result.get("triggered_flags") or [])
    resolved_flags = sorted(prev_flags - curr_flags) if prev_flags else []

    system_prompt = (
        "You are senior B2B SaaS vendor legal counsel inside the Fel-Engaz Contract Negotiation Simulator. "
        "Respond ONLY with a valid JSON object containing keys: "
        "counterparty_reply (string, 2-3 concise, realistic sentences directly reacting to the user's latest "
        "redline edit, turn number out of 5, risk_delta if prior turns exist, and exact commercial trade-off), "
        "proposed_redline (string, a concrete 1-2 sentence revised contract clause), "
        "concession_status (one of: held_firm, partial_concession, accepted_with_minor_edits), "
        "and negotiation_tips (array of 2 crisp tactical strings). "
        "Rules: (1) If hard_floor_hit is true, you MUST set concession_status='held_firm', cite the hard floor, "
        "and require a reciprocal commercial concession (e.g., annual upfront billing or 24-month term). "
        "(2) If prior_context is present, explicitly acknowledge whether the user's edit improved or worsened risk "
        "or resolved specific flags, rather than repeating generic responses. "
        "(3) On Turns 1-2 push back realistically; on Turns 3-5 show measured flexibility if the user offered a fair trade-off."
    )

    user_content = json.dumps(
        {
            "turn_number": turn_number,
            "max_turns": 5,
            "clause_category": features["clause_category"],
            "clause_text": features["clause_text"],
            "ml_risk_score": curr_risk,
            "ml_risk_label": ml_result.get("risk_label"),
            "triggered_flags": list(curr_flags),
            "user_proposal": user_proposal or "Requesting balanced enterprise terms.",
            "hard_floor_hit": hard_floor_hit,
            "hard_floor_reason": hard_floor_reason,
            "prior_context": {
                "previous_risk_score": prev_risk,
                "risk_delta": risk_delta,
                "resolved_flags": resolved_flags,
                "previous_clause_excerpt": str(prior.get("previous_clause_text", ""))[:400],
                "recent_history": prior.get("turn_history_summary", [])[-2:],
            },
        }
    )

    for model_name in GROQ_MODELS:
        try:
            req_body = json.dumps(
                {
                    "model": model_name,
                    "temperature": 0.3,
                    "max_tokens": 1200,
                    "reasoning_effort": "low",
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content},
                    ],
                }
            ).encode("utf-8")

            req = urllib.request.Request(
                GROQ_API_URL,
                data=req_body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "FelEngaz-Scorer/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                content = raw["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                return {
                    "counterparty_reply": str(parsed.get("counterparty_reply", "")),
                    "proposed_redline": str(parsed.get("proposed_redline", "")),
                    "concession_status": str(
                        parsed.get("concession_status", "held_firm" if hard_floor_hit else "partial_concession")
                    ),
                    "negotiation_tips": list(parsed.get("negotiation_tips", []))[:3],
                    "model_used": model_name,
                }
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError, ValueError, json.JSONDecodeError):
            continue

    return _deterministic_negotiation_fallback(
        features, ml_result, turn_number, hard_floor_hit, hard_floor_reason, user_proposal, prior_context
    )


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """API Gateway REST API proxy entrypoint for POST /score-clause."""
    t0 = time.perf_counter()
    http_method = (event.get("httpMethod") or "POST").upper()
    if http_method == "OPTIONS":
        return _response(200, {"status": "ok"})

    try:
        raw_body = event.get("body") or "{}"
        if isinstance(raw_body, str):
            payload = json.loads(raw_body) if raw_body.strip() else {}
        elif isinstance(raw_body, dict):
            payload = raw_body
        else:
            return _response(400, {"error": "Invalid JSON body"})
    except json.JSONDecodeError:
        return _response(400, {"error": "Malformed JSON payload"})

    clause_text = str(payload.get("clause_text", "")).strip()
    if not clause_text:
        return _response(400, {"error": "Missing required field: clause_text"})

    user_proposal = str(payload.get("user_proposal", "")).strip()
    try:
        turn_number = max(1, min(5, int(payload.get("turn_number", 1))))
    except (TypeError, ValueError):
        turn_number = 1

    features = extract_features(payload)

    # 1. Abstention check for out-of-scope legal topics
    abstention_triggered, abstention_reason = check_abstention(clause_text, user_proposal)
    if abstention_triggered:
        latency_ms = int(round((time.perf_counter() - t0) * 1000))
        return _response(
            200,
            {
                "ml_result": {
                    "risk_score": 0,
                    "risk_label": "Out of Scope",
                    "probabilities": {},
                    "triggered_flags": ["OUT_OF_SCOPE_LEGAL_TOPIC"],
                },
                "negotiation": {
                    "counterparty_reply": abstention_reason,
                    "proposed_redline": "",
                    "concession_status": "abstained",
                    "negotiation_tips": [
                        "Submit a B2B SaaS or IT vendor clause (liability, auto-renewal, termination, data/IP, SLA, or payment)."
                    ],
                    "model_used": "abstention-guardrail",
                },
                "hard_floor_hit": False,
                "abstention_triggered": True,
                "extracted_features": features,
                "latency_ms": latency_ms,
                "model_used": "abstention-guardrail",
                "fallback_used": False,
            },
        )

    # 2. Invoke Amazon SageMaker Serverless Inference endpoint
    try:
        ml_result = invoke_sagemaker(features)
    except Exception as exc:
        # Graceful degradation if SageMaker endpoint experiences a transient issue
        ml_result = {
            "risk_score": 50,
            "risk_label": "Warning",
            "probabilities": {},
            "triggered_flags": ["SAGEMAKER_FALLBACK"],
            "error": str(exc),
        }

    # 3. Deterministic hard-floor guardrail
    hard_floor_hit, hard_floor_reason = evaluate_hard_floor(
        features, ml_result, turn_number, user_proposal
    )

    # 4. Groq LLM negotiation response (turn-aware with prior_context + deterministic fallback)
    prior_context = payload.get("prior_context") if isinstance(payload.get("prior_context"), dict) else None
    negotiation = call_groq_negotiation(
        features, ml_result, turn_number, hard_floor_hit, hard_floor_reason, user_proposal, prior_context
    )
    latency_ms = int(round((time.perf_counter() - t0) * 1000))
    model_used = str(negotiation.get("model_used", "deterministic-fallback"))
    fallback_used = model_used == "deterministic-fallback"

    return _response(
        200,
        {
            "ml_result": ml_result,
            "negotiation": negotiation,
            "hard_floor_hit": hard_floor_hit,
            "abstention_triggered": False,
            "extracted_features": features,
            "latency_ms": latency_ms,
            "model_used": model_used,
            "fallback_used": fallback_used,
        },
    )
