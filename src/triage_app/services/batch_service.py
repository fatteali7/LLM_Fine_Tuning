"""Background CSV batch job runner with status tracking, retries, and deduplication."""

from __future__ import annotations

import csv
import io
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from triage_app.data.dataset_builder import text_fingerprint
from triage_app.db.repositories import TriageRepository
from triage_app.services.pii_scrubber import scrub_pii
from triage_app.services.triage_service import TriageService

logger = logging.getLogger("triage_app.batch")

_CANDIDATE_TEXT_COLS = ("text", "ticket", "description", "body", "message")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_csv_ticket_rows(
    csv_bytes: bytes,
    max_bytes: int,
    max_rows: int,
) -> list[str]:
    """Validate CSV size/row limits and extract ticket text column."""
    if not csv_bytes:
        raise ValueError("Uploaded CSV file is empty.")
    if len(csv_bytes) > max_bytes:
        raise ValueError(f"CSV file exceeds maximum allowed size of {max_bytes} bytes.")

    try:
        decoded = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV file must be UTF-8 encoded.") from exc

    reader = csv.DictReader(io.StringIO(decoded))
    if not reader.fieldnames:
        raise ValueError("CSV file has no header row.")

    col_map = {name.strip().lower(): name for name in reader.fieldnames if name}
    text_col = next((col_map[c] for c in _CANDIDATE_TEXT_COLS if c in col_map), None)
    if text_col is None:
        raise ValueError(
            "CSV must contain a 'text' column (or 'ticket', 'description', 'body')."
        )

    rows: list[str] = []
    for row in reader:
        rows.append(str(row.get(text_col) or ""))
        if len(rows) > max_rows:
            raise ValueError(f"CSV exceeds maximum of {max_rows} rows.")

    if not rows:
        raise ValueError("CSV file contains zero data rows.")
    return rows


class BatchService:
    """Runs CSV triage batches asynchronously in a bounded worker with retries & dedup."""

    def __init__(
        self,
        repo: TriageRepository,
        triage_service: TriageService,
        max_csv_bytes: int = 2_097_152,
        max_csv_rows: int = 500,
        max_retries: int = 2,
        retry_delay_seconds: float = 0.05,
    ) -> None:
        self.repo = repo
        self.triage_service = triage_service
        self.max_csv_bytes = max_csv_bytes
        self.max_csv_rows = max_csv_rows
        self.max_retries = max_retries
        self.retry_delay_seconds = retry_delay_seconds
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="csv-batch")
        # Optional hook for deterministic fault injection in integration tests.
        self._before_row_hook: Callable[[str, int, int], None] | None = None

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)

    def submit_csv(self, csv_bytes: bytes) -> dict[str, Any]:
        rows = parse_csv_ticket_rows(
            csv_bytes,
            max_bytes=self.max_csv_bytes,
            max_rows=self.max_csv_rows,
        )
        batch_id = f"bat_{uuid.uuid4().hex[:12]}"
        now_iso = _utc_now_iso()
        job = {
            "batch_id": batch_id,
            "status": "pending",
            "total_rows": len(rows),
            "processed_rows": 0,
            "succeeded_rows": 0,
            "failed_rows": 0,
            "deduplicated_rows": 0,
            "attempts": 0,
            "error_message": None,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        self.repo.create_batch_job(job)
        self._executor.submit(self._run_job_with_retries, batch_id, rows)
        logger.info("batch_submitted batch_id=%s total_rows=%d", batch_id, len(rows))
        return job

    def get_job(self, batch_id: str) -> dict[str, Any] | None:
        return self.repo.get_batch_job(batch_id)

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.repo.list_batch_jobs(limit=limit)

    def _run_job_with_retries(self, batch_id: str, rows: list[str]) -> None:
        processed = 0
        succeeded = 0
        failed = 0
        deduped = 0

        for attempt in range(1, self.max_retries + 2):
            self.repo.update_batch_job(
                batch_id,
                status="running",
                attempts=attempt,
                error_message=None,
                updated_at=_utc_now_iso(),
            )
            try:
                # Resume strictly from `processed` so retries never re-process earlier rows.
                for idx in range(processed, len(rows)):
                    if self._before_row_hook is not None:
                        self._before_row_hook(batch_id, attempt, idx)

                    raw_text = rows[idx]
                    scrubbed = scrub_pii(raw_text).scrubbed_text.strip()
                    if not scrubbed:
                        failed += 1
                    else:
                        fp = text_fingerprint(scrubbed)
                        if self.repo.get_ticket_by_hash(fp) is not None:
                            deduped += 1
                        else:
                            try:
                                self.triage_service.triage_ticket(raw_text, batch_id=batch_id)
                                succeeded += 1
                            except ValueError:
                                failed += 1

                    processed = idx + 1
                    self.repo.update_batch_job(
                        batch_id,
                        processed_rows=processed,
                        succeeded_rows=succeeded,
                        failed_rows=failed,
                        deduplicated_rows=deduped,
                        updated_at=_utc_now_iso(),
                    )

                self.repo.update_batch_job(
                    batch_id,
                    status="completed",
                    updated_at=_utc_now_iso(),
                )
                logger.info(
                    "batch_completed batch_id=%s attempts=%d succeeded=%d deduped=%d failed=%d",
                    batch_id,
                    attempt,
                    succeeded,
                    deduped,
                    failed,
                )
                return
            except Exception as exc:
                err_name = type(exc).__name__
                logger.warning(
                    "batch_attempt_failed batch_id=%s attempt=%d error_type=%s",
                    batch_id,
                    attempt,
                    err_name,
                )
                if attempt <= self.max_retries:
                    time.sleep(self.retry_delay_seconds * attempt)
                else:
                    self.repo.update_batch_job(
                        batch_id,
                        status="failed",
                        error_message=f"Batch failed after {attempt} attempts ({err_name})",
                        updated_at=_utc_now_iso(),
                    )
                    return
