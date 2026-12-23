"""AWS DynamoDB, Private S3, and API Gateway client helpers for Fel-Engaz.

Uses decimal.Decimal safely on all DynamoDB reads/writes (never passes raw Python float)
and backfills safe defaults on all reads so templates never crash on missing attributes.
"""

from __future__ import annotations

import math
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

import boto3
from botocore.exceptions import ClientError
import httpx

from app.scenarios import CATEGORIES, SEED_USERS

AWS_REGION = os.environ.get("AWS_REGION", "eu-north-1")
DUELS_TABLE_NAME = os.environ.get("DUELS_TABLE", "FelEngaz_Duels")
USERS_TABLE_NAME = os.environ.get("USERS_TABLE", "FelEngaz_Users")
ASSETS_BUCKET = os.environ.get(
    "ASSETS_BUCKET", "felengazstack-assetsbucket5cb76180-ajq0zxqxes27"
)
CLOUDFRONT_URL = os.environ.get(
    "CLOUDFRONT_URL", "https://d1veu9pf67p60w.cloudfront.net"
).rstrip("/")
API_GATEWAY_URL = os.environ.get(
    "API_GATEWAY_URL",
    "https://x8anlnh63g.execute-api.eu-north-1.amazonaws.com/prod/",
).rstrip("/")

_DDB = boto3.resource("dynamodb", region_name=AWS_REGION)
_S3 = boto3.client("s3", region_name=AWS_REGION)

DUELS_TABLE = _DDB.Table(DUELS_TABLE_NAME)
USERS_TABLE = _DDB.Table(USERS_TABLE_NAME)

USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")


def sanitize_user_id(raw_id: Optional[str]) -> str:
    """Validate user_id against strict allowlist; default safely to youssef_swe."""
    clean = (raw_id or "").strip()
    if USER_ID_RE.match(clean):
        return clean
    return "youssef_swe"


def to_decimal(obj: Any) -> Any:
    """Recursively convert floats/ints into DynamoDB-safe Decimal values."""
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return Decimal(0)
        return Decimal(str(round(obj, 4)))
    if isinstance(obj, int):
        return Decimal(obj)
    if isinstance(obj, list):
        return [to_decimal(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): to_decimal(v) for k, v in obj.items()}
    return obj


def from_decimal(obj: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to Python int/float for Jinja & JSON."""
    if isinstance(obj, Decimal):
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    if isinstance(obj, list):
        return [from_decimal(v) for v in obj]
    if isinstance(obj, dict):
        return {k: from_decimal(v) for k, v in obj.items()}
    return obj


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_user(raw: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """Guarantee all expected user attributes exist with safe defaults."""
    data = from_decimal(raw)
    cat_scores = dict(data.get("category_scores") or {})
    for cat in CATEGORIES:
        if cat not in cat_scores:
            cat_scores[cat] = 65
    weakest = data.get("weakest_category")
    if weakest not in cat_scores:
        weakest = min(cat_scores, key=lambda c: cat_scores[c])

    return {
        "user_id": sanitize_user_id(data.get("user_id") or user_id),
        "display_name": str(data.get("display_name") or user_id),
        "email": str(data.get("email") or ""),
        "role_title": str(data.get("role_title") or "Negotiator"),
        "streak_days": int(data.get("streak_days", 1)),
        "total_points": int(data.get("total_points", 100)),
        "duels_completed": int(data.get("duels_completed", 0)),
        "weakest_category": weakest,
        "category_scores": cat_scores,
        "last_drill": data.get("last_drill"),
        "updated_at": str(data.get("updated_at") or now_iso()),
    }


def _normalize_duel(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Guarantee all expected duel attributes exist with safe defaults."""
    data = from_decimal(raw)
    fallbacks = dict(data.get("fallback_rules") or {})
    data["fallback_rules"] = {
        "max_risk_score": int(fallbacks.get("max_risk_score", 45)),
        "min_liability_cap_months": int(fallbacks.get("min_liability_cap_months", 12)),
        "max_notice_days": int(fallbacks.get("max_notice_days", 30)),
        "min_uptime_sla_pct": float(fallbacks.get("min_uptime_sla_pct", 99.9)),
    }
    owner_id = sanitize_user_id(data.get("owner_id") or data.get("user_id"))
    data["owner_id"] = owner_id
    data["user_id"] = owner_id
    raw_mode = str(data.get("mode") or "solo").lower()
    data["mode"] = "duo" if raw_mode in ("duo", "squad") else "solo"
    data["invite_code"] = str(data.get("invite_code") or "").upper()
    data.setdefault("assigned_role", "Risk & Liability Lead")

    raw_participants = data.get("participants")
    if not isinstance(raw_participants, list) or not raw_participants:
        data["participants"] = [{"user_id": owner_id, "role": data["assigned_role"]}]
    else:
        norm_p = []
        seen = set()
        for p in raw_participants:
            if isinstance(p, dict) and p.get("user_id"):
                pid = sanitize_user_id(p["user_id"])
                if pid not in seen:
                    seen.add(pid)
                    norm_p.append({"user_id": pid, "role": str(p.get("role") or "Co-Negotiator")})
        data["participants"] = norm_p or [{"user_id": owner_id, "role": data["assigned_role"]}]

    raw_msgs = data.get("team_messages")
    data["team_messages"] = list(raw_msgs) if isinstance(raw_msgs, list) else []
    data["turn_holder"] = sanitize_user_id(data.get("turn_holder") or owner_id)

    data.setdefault("turns", [])
    data.setdefault("clauses", [])
    data.setdefault("current_turn", len(data["turns"]))
    data.setdefault("scenario_title", "Contract Duel")
    data.setdefault("counterparty", "Vendor")
    data.setdefault("started_epoch", int(datetime.now(timezone.utc).timestamp()))
    data.setdefault("scored_user_update", False)
    return data


def seed_users_if_empty() -> List[Dict[str, Any]]:
    """Seed 4 demo users into FelEngaz_Users if the table is empty, then return all users."""
    resp = USERS_TABLE.scan()
    items = resp.get("Items", [])
    if not items:
        for u in SEED_USERS:
            item = dict(u)
            item["updated_at"] = now_iso()
            USERS_TABLE.put_item(Item=to_decimal(item))
        items = USERS_TABLE.scan().get("Items", [])

    users = [_normalize_user(i, str(i.get("user_id", "youssef_swe"))) for i in items]
    users.sort(key=lambda u: int(u.get("total_points", 0)), reverse=True)
    return users


def get_or_create_user(user_id: str) -> Dict[str, Any]:
    """Fetch user from FelEngaz_Users, seeding defaults if missing."""
    clean_id = sanitize_user_id(user_id)
    resp = USERS_TABLE.get_item(Key={"user_id": clean_id})
    item = resp.get("Item")
    if item:
        return _normalize_user(item, clean_id)

    for seed in SEED_USERS:
        if seed["user_id"] == clean_id:
            new_item = dict(seed)
            new_item["updated_at"] = now_iso()
            USERS_TABLE.put_item(Item=to_decimal(new_item))
            return _normalize_user(new_item, clean_id)

    new_user = {
        "user_id": clean_id,
        "display_name": clean_id,
        "role_title": "Negotiator",
        "streak_days": 1,
        "total_points": 100,
        "duels_completed": 0,
        "weakest_category": "data_ip",
        "category_scores": {cat: 65 for cat in CATEGORIES},
        "updated_at": now_iso(),
    }
    USERS_TABLE.put_item(Item=to_decimal(new_user))
    return _normalize_user(new_user, clean_id)


def upsert_authenticated_user(
    user_id: str, display_name: str = "", email: str = ""
) -> Dict[str, Any]:
    """Sync a Cognito or Demo authenticated user into FelEngaz_Users without losing stats."""
    clean_id = sanitize_user_id(user_id)
    user = get_or_create_user(clean_id)
    changed = False
    if display_name and display_name.strip() and user.get("display_name") in ("", clean_id):
        user["display_name"] = display_name.strip()[:60]
        changed = True
    if email and email.strip() and user.get("email") != email.strip():
        user["email"] = email.strip()[:120]
        changed = True
    if changed:
        user["updated_at"] = now_iso()
        USERS_TABLE.put_item(Item=to_decimal(user))
    return _normalize_user(user, clean_id)


def update_user_progress(
    user_id: str,
    points_delta: int,
    category_deltas: Dict[str, int],
    increment_duel: bool = True,
    last_drill: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Update streak, total_points, category mastery scores, and weakest_category."""
    clean_id = sanitize_user_id(user_id)
    user = get_or_create_user(clean_id)
    user["total_points"] = int(user.get("total_points", 0)) + int(points_delta)
    user["streak_days"] = int(user.get("streak_days", 0)) + 1
    if increment_duel:
        user["duels_completed"] = int(user.get("duels_completed", 0)) + 1

    cat_scores = dict(user.get("category_scores") or {c: 65 for c in CATEGORIES})
    for cat, score in category_deltas.items():
        if cat in cat_scores:
            prev = float(cat_scores[cat])
            cat_scores[cat] = int(round(max(10, min(100, prev * 0.6 + score * 0.4))))

    weakest = min(cat_scores, key=lambda c: cat_scores[c])
    user["category_scores"] = cat_scores
    user["weakest_category"] = weakest
    if last_drill is not None:
        user["last_drill"] = last_drill
    user["updated_at"] = now_iso()

    USERS_TABLE.put_item(Item=to_decimal(user))
    return _normalize_user(user, clean_id)


def get_platform_stats() -> Dict[str, Any]:
    """Compute live aggregate telemetry from FelEngaz_Duels and FelEngaz_Users for Page 1."""
    try:
        duels_raw = DUELS_TABLE.scan().get("Items", [])
    except Exception:
        duels_raw = []
    try:
        users_raw = USERS_TABLE.scan().get("Items", [])
    except Exception:
        users_raw = []

    total_duels = len(duels_raw)
    risk_reductions: List[int] = []
    for raw in duels_raw:
        d = from_decimal(raw)
        turns = [t for t in d.get("turns", []) if not t.get("abstention_triggered")]
        if len(turns) >= 2:
            first_r = int(turns[0].get("ml_result", {}).get("risk_score", 50))
            last_r = int(turns[-1].get("ml_result", {}).get("risk_score", 50))
            if first_r > last_r:
                risk_reductions.append(first_r - last_r)

    avg_reduction = (
        int(round(sum(risk_reductions) / len(risk_reductions)))
        if risk_reductions
        else 28
    )
    return {
        "total_duels": total_duels,
        "avg_risk_reduction": avg_reduction,
        "active_scenarios": 3,
        "total_users": max(len(users_raw), len(SEED_USERS)),
    }


def list_recent_duels(limit: int = 6, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return recent duels sorted by updated_at desc, strictly filtered to user_id when given."""
    try:
        items = DUELS_TABLE.scan().get("Items", [])
    except Exception:
        return []
    duels = [_normalize_duel(i) for i in items]
    if user_id:
        clean_uid = sanitize_user_id(user_id)
        duels = [
            d
            for d in duels
            if d.get("owner_id") == clean_uid
            or any(p.get("user_id") == clean_uid for p in d.get("participants", []))
        ]
    duels.sort(key=lambda d: str(d.get("updated_at") or d.get("created_at") or ""), reverse=True)
    return duels[:limit]


def find_duel_by_invite_code(invite_code: str) -> Optional[Dict[str, Any]]:
    """Find an active Duo room by its 6-character uppercase invite code."""
    clean_code = (invite_code or "").strip().upper()
    if not clean_code or len(clean_code) != 6:
        return None
    try:
        items = DUELS_TABLE.scan().get("Items", [])
    except Exception:
        return None
    for raw in items:
        d = _normalize_duel(raw)
        if d.get("mode") == "duo" and d.get("invite_code") == clean_code:
            return d
    return None


def create_duel(duel_item: Dict[str, Any]) -> Dict[str, Any]:
    DUELS_TABLE.put_item(Item=to_decimal(duel_item))
    return _normalize_duel(duel_item)


def get_duel(duel_id: str) -> Optional[Dict[str, Any]]:
    clean_duel = (duel_id or "").strip()
    if not clean_duel or len(clean_duel) > 64:
        return None
    resp = DUELS_TABLE.get_item(Key={"duel_id": clean_duel})
    item = resp.get("Item")
    return _normalize_duel(item) if item else None


def save_duel(duel_item: Dict[str, Any]) -> None:
    duel_item["updated_at"] = now_iso()
    DUELS_TABLE.put_item(Item=to_decimal(duel_item))


def save_duel_if_turn_matches(duel_item: Dict[str, Any], expected_turn: int) -> bool:
    """Optimistic-lock write ensuring concurrent Duo submits cannot collide or overwrite turns."""
    duel_item["updated_at"] = now_iso()
    try:
        DUELS_TABLE.put_item(
            Item=to_decimal(duel_item),
            ConditionExpression="current_turn = :exp_turn AND (attribute_not_exists(scored_user_update) OR scored_user_update = :f)",
            ExpressionAttributeValues={
                ":exp_turn": Decimal(int(expected_turn)),
                ":f": False,
            },
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def join_duo_participant_atomic(duel_id: str, user_id: str, role: str) -> bool:
    """Atomically append a 2nd Duo participant only while seat count < 2."""
    try:
        DUELS_TABLE.update_item(
            Key={"duel_id": duel_id},
            UpdateExpression="SET participants = list_append(participants, :new_p), updated_at = :now",
            ConditionExpression="size(participants) < :max_seats AND #m = :duo",
            ExpressionAttributeNames={"#m": "mode"},
            ExpressionAttributeValues={
                ":new_p": [{"user_id": sanitize_user_id(user_id), "role": role}],
                ":max_seats": 2,
                ":duo": "duo",
                ":now": now_iso(),
            },
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def upload_draft_to_s3(user_id: str, content: str) -> str:
    """Upload a contract draft to Private S3 under uploads/{user_id}/{uuid}.txt."""
    clean_user = sanitize_user_id(user_id)
    key = f"uploads/{clean_user}/{uuid.uuid4().hex}.txt"
    _S3.put_object(
        Bucket=ASSETS_BUCKET,
        Key=key,
        Body=content.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
        ServerSideEncryption="AES256",
    )
    return key


async def score_clause_via_api(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Call POST <API_GATEWAY_URL>/score-clause with 30s timeout for Serverless cold starts."""
    url = f"{API_GATEWAY_URL}/score-clause"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()
