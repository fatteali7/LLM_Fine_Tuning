"""Security tests: reviewer auth, rate limiting, input limits, and log redaction."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi.testclient import TestClient

from triage_app.api.app import create_app
from triage_app.config import Settings


def test_protected_routes_require_reviewer_login(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "auth.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
        reviewer_username="alice_rev",
        reviewer_password="super-secret-password-99",
        session_secret="super-secret-signing-key",
    )
    with TestClient(create_app(cfg)) as client:
        assert client.get("/api/reviews").status_code == 401
        assert client.delete("/api/tickets/tkt_123").status_code == 401
        assert (
            client.post("/api/models/switch", json={"model_version": "placeholder-dev"}).status_code
            == 401
        )
        assert client.post("/api/models/rollback").status_code == 401

        # Wrong password rejected
        bad_login = client.post(
            "/api/auth/login",
            json={"username": "alice_rev", "password": "wrong-password"},
        )
        assert bad_login.status_code == 401

        # Correct login succeeds and sets cookie + bearer token
        good_login = client.post(
            "/api/auth/login",
            json={"username": "alice_rev", "password": "super-secret-password-99"},
        )
        assert good_login.status_code == 200
        assert client.get("/api/auth/me").json()["username"] == "alice_rev"
        assert client.get("/api/reviews").status_code == 200

        # Logout invalidates session cookie
        client.post("/api/auth/logout")
        assert client.get("/api/reviews").status_code == 401


def test_rate_limit_and_input_size_limits_and_no_secret_logs(tmp_path: Path, caplog):
    secret_pw = "ultra-secret-pw-777"
    secret_key = "ultra-secret-hmac-888"
    cfg = Settings(
        database_url=tmp_path / "sec.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
        reviewer_password=secret_pw,
        session_secret=secret_key,
        max_ticket_chars=80,
        rate_limit_per_minute=3,
    )
    with caplog.at_level(logging.INFO, logger="triage_app"):
        with TestClient(create_app(cfg)) as client:
            # Oversized ticket rejected with 400 (counts toward 3-req/min rate limit)
            too_long = client.post("/api/triage", json={"text": "x" * 120})
            assert too_long.status_code == 400

            # Login + 1 triage call consume the remaining 2 slots; 4th call returns 429
            login_resp = client.post(
                "/api/auth/login",
                json={"username": "reviewer", "password": secret_pw},
            )
            assert login_resp.status_code == 200
            ok_resp = client.post("/api/triage", json={"text": "Login returns 401."})
            assert ok_resp.status_code == 200
            limited = client.post("/api/triage", json={"text": "Slow search."})
            assert limited.status_code == 429
            assert "Retry-After" in limited.headers

    joined_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert secret_pw not in joined_logs
    assert secret_key not in joined_logs
    assert "Login returns 401" not in joined_logs
