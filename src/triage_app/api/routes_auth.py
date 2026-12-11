"""Reviewer login, logout, and session inspection routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status

from triage_app.api.auth import (
    SESSION_COOKIE_NAME,
    create_session_token,
    require_reviewer,
    verify_credentials,
)
from triage_app.api.deps import get_settings
from triage_app.api.rate_limit import rate_limit_dependency
from triage_app.api.schemas import LoginRequest, LoginResponse
from triage_app.config import Settings

logger = logging.getLogger("triage_app.auth")

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=LoginResponse,
    dependencies=[Depends(rate_limit_dependency)],
)
def login(
    payload: LoginRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    if not verify_credentials(payload.username, payload.password, settings):
        logger.warning("reviewer_login_failed username=%s", payload.username)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    token = create_session_token(payload.username, settings.session_secret)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=8 * 3600,
    )
    logger.info("reviewer_login_succeeded username=%s", payload.username)
    return LoginResponse(username=payload.username, access_token=token)


@router.post("/logout")
def logout(response: Response) -> dict[str, str]:
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"status": "logged_out"}


@router.get("/me")
def me(reviewer: str = Depends(require_reviewer)) -> dict[str, str]:
    return {"username": reviewer}
