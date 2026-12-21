"""Amazon Cognito authentication and HMAC-SHA256 signed session cookies for Fel-Engaz.

Uses Python standard library + boto3 only (zero extra pip dependencies).
Supports real Amazon Cognito User Pool sign-up/login in eu-north-1, plus a clean
one-click Demo Negotiator login path for fast grading and offline checks.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any, Dict, Optional, Tuple

import boto3
from botocore.exceptions import ClientError

from app.aws_clients import AWS_REGION, sanitize_user_id

COGNITO_USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "").strip()
COGNITO_CLIENT_ID = os.environ.get("COGNITO_CLIENT_ID", "").strip()
_RAW_SECRET = os.environ.get("SESSION_SECRET", "").strip()
SESSION_SECRET = (_RAW_SECRET if len(_RAW_SECRET) >= 32 else secrets.token_hex(32)).encode("utf-8")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").strip().lower() == "true"

SESSION_COOKIE_NAME = "fel_engaz_session"
SESSION_TTL_SECONDS = 86400 * 7  # 7 days

_COGNITO = boto3.client("cognito-idp", region_name=AWS_REGION)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def cognito_enabled() -> bool:
    return bool(COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(val: str) -> bytes:
    pad = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode((val + pad).encode("ascii"))


def create_session_token(
    user_id: str,
    display_name: str,
    email: str = "",
    auth_mode: str = "cognito",
) -> str:
    """Create an HMAC-SHA256 signed session cookie token."""
    payload = {
        "user_id": sanitize_user_id(user_id),
        "display_name": (display_name or user_id)[:60],
        "email": (email or "")[:120],
        "auth_mode": auth_mode if auth_mode in ("cognito", "demo") else "demo",
        "iat": int(time.time()),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = _b64url_encode(raw)
    sig = _b64url_encode(
        hmac.new(SESSION_SECRET, b64.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{b64}.{sig}"


def verify_session_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Verify HMAC signature and expiry of a signed session token."""
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected = _b64url_encode(
            hmac.new(SESSION_SECRET, b64.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64url_decode(b64).decode("utf-8"))
        iat = int(payload.get("iat", 0))
        if int(time.time()) - iat > SESSION_TTL_SECONDS:
            return None
        payload["user_id"] = sanitize_user_id(payload.get("user_id"))
        return payload
    except Exception:
        return None


def validate_registration_inputs(
    username: str, email: str, password: str
) -> Optional[str]:
    clean_u = (username or "").strip()
    clean_e = (email or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", clean_u):
        return "Username must be 3–32 characters (letters, numbers, underscore, or hyphen)."
    if not EMAIL_RE.match(clean_e):
        return "Please enter a valid email address."
    if (
        len(password) < 8
        or not re.search(r"[A-Z]", password)
        or not re.search(r"[a-z]", password)
        or not re.search(r"\d", password)
    ):
        return "Password must be at least 8 characters and include uppercase, lowercase, and a number."
    return None


def register_with_cognito(
    username: str,
    email: str,
    password: str,
    display_name: str,
) -> Tuple[bool, str]:
    """Register a user in Amazon Cognito and auto-confirm for instant demo sign-in."""
    if not cognito_enabled():
        return True, "demo"

    try:
        _COGNITO.sign_up(
            ClientId=COGNITO_CLIENT_ID,
            Username=username,
            Password=password,
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "name", "Value": display_name or username},
            ],
        )
        # Auto-confirm via least-privilege AdminConfirmSignUp so demo sign-ups work immediately
        _COGNITO.admin_confirm_sign_up(
            UserPoolId=COGNITO_USER_POOL_ID,
            Username=username,
        )
        return True, "cognito"
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "AuthError")
        msg = exc.response.get("Error", {}).get("Message", str(exc))
        if code == "UsernameExistsException":
            return False, "An account with that username already exists. Try signing in instead."
        if code == "InvalidPasswordException":
            return False, "Password does not meet Cognito complexity requirements (8+ chars, upper, lower, digit)."
        return False, f"Cognito registration could not be completed ({code}). Please check your inputs."
    except Exception:
        return False, "Registration is temporarily unavailable. Please try again shortly."


def login_with_cognito(
    username_or_email: str, password: str
) -> Tuple[bool, Dict[str, Any], str]:
    """Authenticate a user via Cognito USER_PASSWORD_AUTH flow."""
    if not cognito_enabled():
        return False, {}, "Amazon Cognito is not configured in this environment. Use Demo Negotiator Login below."

    try:
        resp = _COGNITO.initiate_auth(
            ClientId=COGNITO_CLIENT_ID,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={
                "USERNAME": username_or_email.strip(),
                "PASSWORD": password,
            },
        )
        # Resolve canonical username & attributes via AdminGetUser
        resolved_username = username_or_email.strip()
        resolved_email = ""
        resolved_name = resolved_username
        try:
            u_info = _COGNITO.admin_get_user(
                UserPoolId=COGNITO_USER_POOL_ID,
                Username=resolved_username,
            )
            resolved_username = u_info.get("Username", resolved_username)
            attrs = {a["Name"]: a["Value"] for a in u_info.get("UserAttributes", [])}
            resolved_email = attrs.get("email", "")
            resolved_name = attrs.get("name") or resolved_username
        except Exception:
            pass

        return (
            True,
            {
                "user_id": sanitize_user_id(resolved_username),
                "email": resolved_email,
                "display_name": resolved_name,
                "auth_mode": "cognito",
                "has_id_token": bool(resp.get("AuthenticationResult", {}).get("IdToken")),
            },
            "",
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "AuthError")
        if code in ("NotAuthorizedException", "UserNotFoundException"):
            return False, {}, "Invalid username/email or password."
        if code == "UserNotConfirmedException":
            return False, {}, "User account is not confirmed yet."
        return False, {}, f"Sign-in error ({code}). Please try again."
    except Exception:
        return False, {}, "Authentication service is temporarily unavailable. Please try again."
