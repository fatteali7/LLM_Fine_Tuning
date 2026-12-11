"""Integration tests for FastAPI endpoints, SQLite persistence, fallback, and deletion."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from fastapi.testclient import TestClient

from triage_app.api.app import create_app
from triage_app.config import Settings


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    params = {
        "database_url": tmp_path / "test_triage.db",
        "models_config_path": Path("config/models.yaml"),
        "active_model_version": "tfidf-v1",
        "model_timeout_seconds": 5.0,
    }
    params.update(overrides)
    return Settings(**params)


def test_triage_scrubs_pii_records_model_version_and_avoids_logging_ticket_text(
    tmp_path: Path, caplog
):
    app = create_app(_make_settings(tmp_path))
    raw_secret = "sk_live_secret1234567890"
    raw_email = "alice.doe@acme.io"
    raw_ticket = (
        f"Hi, I'm Alice Doe ({raw_email}). SSO SAML callback fails with 401 "
        f"on host 10.1.2.3 using key {raw_secret}."
    )

    with caplog.at_level(logging.INFO, logger="triage_app"):
        with TestClient(app) as client:
            health = client.get("/health")
            assert health.status_code == 200
            assert health.json()["active_model_version"] == "tfidf-v1"

            resp = client.post("/api/triage", json={"text": raw_ticket})
            assert resp.status_code == 200
            data = resp.json()

            assert data["model_version"] == "tfidf-v1"
            assert data["category"] == "authentication"
            assert data["pii_redactions"] >= 3
            assert raw_email not in data["scrubbed_text"]
            assert raw_secret not in data["scrubbed_text"]
            assert "10.1.2.3" not in data["scrubbed_text"]

            # Verify stored DB row contains zero raw PII.
            fetched = client.get(f"/api/tickets/{data['ticket_id']}")
            assert fetched.status_code == 200
            assert raw_email not in fetched.json()["scrubbed_text"]

    # Logs must never contain raw PII or ticket body text.
    joined_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert raw_email not in joined_logs
    assert raw_secret not in joined_logs
    assert "SSO SAML callback" not in joined_logs


def _login_as_reviewer(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/login",
        json={"username": "reviewer", "password": "change-me-in-prod"},
    )
    assert resp.status_code == 200


def test_review_queue_correction_dashboard_and_model_switch_rollback(tmp_path: Path):
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        _login_as_reviewer(client)
        # Switch to explicitly labelled placeholder model (always routes to review)
        sw = client.post("/api/models/switch", json={"model_version": "placeholder-dev"})
        assert sw.status_code == 200
        assert sw.json()["active_version"] == "placeholder-dev"

        triage_resp = client.post(
            "/api/triage",
            json={"text": "Enterprise checkout declines all credit cards with 502 error."},
        )
        assert triage_resp.status_code == 200
        tkt = triage_resp.json()
        assert tkt["model_version"] == "placeholder-dev"
        assert tkt["needs_review"] is True
        assert tkt["review_reason"] == "low_confidence"
        assert tkt["status"] == "pending_review"

        queue = client.get("/api/reviews")
        assert queue.status_code == 200
        items = queue.json()
        assert len(items) == 1
        assert items[0]["ticket_id"] == tkt["ticket_id"]

        # Reviewer corrects severity to critical and updates summary
        rev = client.post(
            f"/api/reviews/{tkt['ticket_id']}",
            json={
                "category": "billing",
                "severity": "critical",
                "component": "payments-api",
                "summary": "Production card checkout failing with 502 in payments-api",
            },
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "corrected"
        assert rev.json()["was_modified"] is True

        # Queue is now drained
        assert client.get("/api/reviews").json() == []

        dash = client.get("/api/dashboard").json()
        assert dash["total_tickets"] == 1
        assert dash["corrected_count"] == 1
        assert dash["pending_review_count"] == 0
        assert dash["severity_mix"]["critical"] == 1
        assert dash["correction_rate"] == 1.0

        # Roll back to tfidf-v1
        rb = client.post("/api/models/rollback")
        assert rb.status_code == 200
        assert rb.json()["active_version"] == "tfidf-v1"


def test_model_crash_and_timeout_fall_back_to_manual_review(tmp_path: Path):
    app = create_app(_make_settings(tmp_path, model_timeout_seconds=0.05))
    with TestClient(app) as client:
        class _CrashingModel:
            model_version = "broken-v1"
            is_placeholder = False
            confidence_threshold = 0.5

            def predict(self, _text: str):
                raise RuntimeError("Simulated OOM")

        app.state.registry._cache["tfidf-v1"] = _CrashingModel()
        resp = client.post("/api/triage", json={"text": "Database locked across regions."})
        assert resp.status_code == 200
        body = resp.json()
        assert body["needs_review"] is True
        assert body["review_reason"] == "model_error"
        assert body["status"] == "pending_review"
        assert body["model_version"] == "tfidf-v1"

        class _SlowModel:
            model_version = "slow-v1"
            is_placeholder = False
            confidence_threshold = 0.5

            def predict(self, _text: str):
                time.sleep(0.25)
                raise AssertionError("Should have timed out")

        app.state.registry._cache["tfidf-v1"] = _SlowModel()
        resp_timeout = client.post("/api/triage", json={"text": "Search timing out."})
        assert resp_timeout.status_code == 200
        assert resp_timeout.json()["review_reason"] == "model_error"
        assert resp_timeout.json()["needs_review"] is True


def test_delete_ticket_removes_data_completely(tmp_path: Path):
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        _login_as_reviewer(client)
        tkt = client.post(
            "/api/triage",
            json={"text": "CSV export throws 500 error in web UI."},
        ).json()
        ticket_id = tkt["ticket_id"]

        del_resp = client.delete(f"/api/tickets/{ticket_id}")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"deleted": ticket_id}

        get_after = client.get(f"/api/tickets/{ticket_id}")
        assert get_after.status_code == 404
        assert client.get("/api/dashboard").json()["total_tickets"] == 0

