"""HMAC-signed session authentication for reviewer and admin endpoints."""

from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import Depends, HTTPException, Request, status

from triage_app.config import Settings

SESSION_COOKIE_NAME = "triage_session"
SESSION_TTL_SECONDS = 8 * 3600


def _sign_payload(payload: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def create_session_token(username: str, secret: str, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    expires = int(time.time()) + ttl_seconds
    payload = f"{username}:{expires}"
    sig = _sign_payload(payload, secret)
    return f"{payload}:{sig}"


def verify_session_token(token: str, secret: str) -> str | None:
    parts = token.split(":")
    if len(parts) != 3:
        return None
    username, expires_str, provided_sig = parts
    if not username:
        return None
    try:
        expires = int(expires_str)
    except ValueError:
        return None
    if expires < int(time.time()):
        return None

    expected_sig = _sign_payload(f"{username}:{expires_str}", secret)
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None
    return username


def verify_credentials(username: str, password: str, settings: Settings) -> bool:
    user_ok = hmac.compare_digest(username, settings.reviewer_username)
    pass_ok = hmac.compare_digest(password, settings.reviewer_password)
    return user_ok and pass_ok


def extract_token_from_request(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip()
    return None


def require_reviewer(request: Request) -> str:
    settings: Settings = request.app.state.settings
    token = extract_token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Reviewer authentication required.",
        )
    username = verify_session_token(token, settings.session_secret)
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired reviewer session.",
        )
    return username


def get_optional_reviewer(
    request: Request,
    settings: Settings = Depends(lambda req: req.app.state.settings),
) -> str | None:
    token = extract_token_from_request(request)
    if not token:
        return None
    return verify_session_token(token, settings.session_secret)
