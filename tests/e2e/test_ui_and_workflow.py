"""End-to-end tests for the HTML/CSS/JS screens and full triage->review->dashboard flow."""

from pathlib import Path

from fastapi.testclient import TestClient

from triage_app.api.app import create_app
from triage_app.config import Settings


def test_ui_pages_and_static_assets_serve_cleanly(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "ui_test.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
    )
    with TestClient(create_app(cfg)) as client:
        for route, marker in (
            ("/", "Triage Record"),
            ("/", "sev-meter"),
            ("/", "batch-form"),
            ("/review", "review-controls"),
            ("/dashboard", "dashboard-root"),
            ("/static/styles.css", ".topbar"),
            ("/static/app.js", "initTriagePage"),
        ):
            resp = client.get(route)
            assert resp.status_code == 200
            assert marker in resp.text


def test_end_to_end_triage_review_and_dashboard_flow(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "e2e.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
    )
    with TestClient(create_app(cfg)) as client:
        login = client.post(
            "/api/auth/login",
            json={"username": "reviewer", "password": "change-me-in-prod"},
        )
        assert login.status_code == 200

        # 1. Auto-approved ticket with PII
        r1 = client.post(
            "/api/triage",
            json={
                "text": "User alice@acme.io reports SSO SAML callback returns 401 for all users."
            },
        )
        assert r1.status_code == 200
        assert "alice@acme.io" not in r1.json()["scrubbed_text"]

        # 2. Switch to placeholder-dev to exercise human review queue & correction
        assert (
            client.post("/api/models/switch", json={"model_version": "placeholder-dev"}).status_code
            == 200
        )
        r2 = client.post(
            "/api/triage",
            json={"text": "Production checkout declines all credit cards with 502."},
        )
        assert r2.status_code == 200
        t2 = r2.json()
        assert t2["needs_review"] is True

        queue = client.get("/api/reviews").json()
        assert len(queue) == 1
        assert queue[0]["ticket_id"] == t2["ticket_id"]

        # 3. Reviewer approves with correction
        rev = client.post(
            f"/api/reviews/{t2['ticket_id']}",
            json={
                "category": "billing",
                "severity": "critical",
                "component": "payments-api",
                "summary": "Production card checkout failing with 502",
            },
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "corrected"

        # 4. Dashboard reflects counts, severity mix, correction rate
        dash = client.get("/api/dashboard").json()
        assert dash["total_tickets"] == 2
        assert dash["pending_review_count"] == 0
        assert dash["corrected_count"] == 1
        assert dash["correction_rate"] == 1.0
        assert dash["severity_mix"]["critical"] >= 1

