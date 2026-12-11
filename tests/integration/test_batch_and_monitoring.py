"""Integration tests for CSV batch jobs (retries, dedup, limits) and monitoring/drift."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from triage_app.api.app import create_app
from triage_app.config import Settings


def _poll_until_done(client: TestClient, batch_id: str, timeout_s: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/batches/{batch_id}")
        assert resp.status_code == 200
        job = resp.json()
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"Batch {batch_id} did not finish within {timeout_s}s")


def test_csv_batch_deduplicates_within_file_and_across_reuploads(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "batch_dedup.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
    )
    csv_payload = (
        "text\n"
        "\"SSO SAML callback returns 401 for alice@acme.io on 10.0.0.1\"\n"
        "\"SSO SAML callback returns 401 for bob@other.org on 10.0.0.2\"\n"
        "\"Double charged on monthly invoice in billing portal.\"\n"
    ).encode("utf-8")

    with TestClient(create_app(cfg)) as client:
        r1 = client.post("/api/batches", files={"file": ("tickets.csv", csv_payload, "text/csv")})
        assert r1.status_code == 202
        job1 = _poll_until_done(client, r1.json()["batch_id"])
        assert job1["status"] == "completed"
        assert job1["total_rows"] == 3
        assert job1["succeeded_rows"] == 2
        assert job1["deduplicated_rows"] == 1
        assert job1["attempts"] == 1

        # Re-uploading the same CSV creates zero new duplicate tickets.
        r2 = client.post("/api/batches", files={"file": ("tickets.csv", csv_payload, "text/csv")})
        assert r2.status_code == 202
        job2 = _poll_until_done(client, r2.json()["batch_id"])
        assert job2["status"] == "completed"
        assert job2["succeeded_rows"] == 0
        assert job2["deduplicated_rows"] == 3

        assert client.get("/api/dashboard").json()["total_tickets"] == 2
        assert len(client.get("/api/batches").json()) == 2


def test_csv_batch_retries_after_transient_error_without_duplicating_rows(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "batch_retry.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
    )
    csv_payload = (
        "ticket\n"
        "\"OAuth login fails with 401.\"\n"
        "\"Search queries hang for 18 seconds.\"\n"
        "\"Clicking save throws 500 error in web UI.\"\n"
    ).encode("utf-8")

    app = create_app(cfg)
    with TestClient(app) as client:
        def _fail_once(_batch_id: str, attempt: int, row_idx: int) -> None:
            if attempt == 1 and row_idx == 1:
                raise OSError("Simulated transient failure mid-batch")

        app.state.batch_service._before_row_hook = _fail_once
        resp = client.post("/api/batches", files={"file": ("retry.csv", csv_payload, "text/csv")})
        assert resp.status_code == 202
        job = _poll_until_done(client, resp.json()["batch_id"])
        assert job["status"] == "completed"
        assert job["attempts"] == 2
        assert job["succeeded_rows"] == 3
        assert job["deduplicated_rows"] == 0
        assert client.get("/api/dashboard").json()["total_tickets"] == 3


def test_csv_batch_enforces_size_row_and_column_limits(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "batch_limits.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
        max_csv_bytes=120,
        max_csv_rows=2,
    )
    with TestClient(create_app(cfg)) as client:
        # Exceeds max_csv_bytes -> 413
        big = b"text\n" + (b"a" * 200)
        r_big = client.post("/api/batches", files={"file": ("big.csv", big, "text/csv")})
        assert r_big.status_code == 413

        # Exceeds max_csv_rows -> 400
        too_many = b"text\nrow one\nrow two\nrow three\n"
        r_rows = client.post("/api/batches", files={"file": ("many.csv", too_many, "text/csv")})
        assert r_rows.status_code == 400

        # Missing text column -> 400
        bad_col = b"subject\nhello\n"
        r_col = client.post("/api/batches", files={"file": ("bad.csv", bad_col, "text/csv")})
        assert r_col.status_code == 400


def test_monitoring_detects_category_drift_and_tracks_rates(tmp_path: Path):
    cfg = Settings(
        database_url=tmp_path / "monitoring.db",
        models_config_path=Path("config/models.yaml"),
        active_model_version="tfidf-v1",
    )
    with TestClient(create_app(cfg)) as client:
        # Below min_samples_for_drift (20) -> insufficient_data
        client.post("/api/triage", json={"text": "SSO callback returns 401."})
        m1 = client.get("/api/monitoring").json()
        assert m1["drift_status"] == "insufficient_data"

        # Send 22 distinct billing tickets -> strong shift toward billing (> 80% vs ~24% dev)
        for idx in range(22):
            client.post(
                "/api/triage",
                json={"text": f"Double charged on monthly invoice #{idx + 100} in billing portal."},
            )

        m2 = client.get("/api/monitoring").json()
        assert m2["window_count"] == 23
        assert m2["drift_status"] == "drift_detected"
        assert m2["category_shifts"]["billing"]["delta_pct"] > 50.0
        assert m2["category_psi"] > 0.25
