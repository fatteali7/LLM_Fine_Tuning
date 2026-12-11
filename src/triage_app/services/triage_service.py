"""Ticket triage orchestration: PII scrubbing, prompt guard, model fallback, persistence."""

from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import datetime, timezone
from typing import Any

from triage_app.data.dataset_builder import text_fingerprint
from triage_app.db.repositories import TriageRepository
from triage_app.models.base import TriagePrediction
from triage_app.models.registry import ModelRegistry
from triage_app.services.pii_scrubber import scrub_pii
from triage_app.services.prompt_guard import detect_prompt_injection

logger = logging.getLogger("triage_app.triage")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TriageService:
    """Orchestrates single-ticket triage with scrubbing, confidence gating, and fallback."""

    def __init__(
        self,
        repo: TriageRepository,
        registry: ModelRegistry,
        max_ticket_chars: int = 4000,
        model_timeout_seconds: float = 10.0,
    ) -> None:
        self.repo = repo
        self.registry = registry
        self.max_ticket_chars = max_ticket_chars
        self.model_timeout_seconds = model_timeout_seconds
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="triage-model")

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)

    def _run_model_with_timeout(self, scrubbed_text: str) -> tuple[TriagePrediction, float]:
        model = self.registry.get_model()
        spec = self.registry.get_spec(model.model_version)
        threshold = float(getattr(model, "confidence_threshold", spec.confidence_threshold))

        future = self._executor.submit(model.predict, scrubbed_text)
        pred = future.result(timeout=self.model_timeout_seconds)
        return pred, threshold

    def triage_ticket(
        self,
        raw_text: str,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Scrub PII, classify via active model, route uncertain/failed items to review."""
        if not raw_text or not raw_text.strip():
            raise ValueError("Ticket text must not be empty.")
        if len(raw_text) > self.max_ticket_chars:
            raise ValueError(
                f"Ticket text exceeds limit of {self.max_ticket_chars} characters."
            )

        scrub = scrub_pii(raw_text)
        scrubbed_text = scrub.scrubbed_text.strip()
        if not scrubbed_text:
            raise ValueError("Ticket text is empty after scrubbing.")

        injection_detected = detect_prompt_injection(scrubbed_text)
        ticket_id = f"tkt_{uuid.uuid4().hex[:12]}"
        result_id = f"res_{uuid.uuid4().hex[:12]}"
        now_iso = _utc_now_iso()
        active_version = self.registry.active_version

        t0 = time.perf_counter()
        needs_review = False
        review_reason: str | None = None
        status = "approved"

        try:
            pred, threshold = self._run_model_with_timeout(scrubbed_text)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            if not pred.is_schema_valid():
                needs_review = True
                review_reason = "invalid_output"
                status = "pending_review"
            elif pred.confidence < threshold:
                needs_review = True
                review_reason = "low_confidence"
                status = "pending_review"

            result_record = {
                "result_id": result_id,
                "ticket_id": ticket_id,
                "category": pred.category,
                "severity": pred.severity,
                "component": pred.component,
                "summary": scrub_pii(pred.summary).scrubbed_text[:160],
                "confidence": round(float(pred.confidence), 4),
                "model_version": pred.model_version,
                "raw_json_valid": pred.raw_json_valid,
                "needs_review": needs_review,
                "review_reason": review_reason,
                "status": status,
                "latency_ms": elapsed_ms,
                "created_at": now_iso,
            }
        except (FutureTimeoutError, Exception) as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            logger.warning(
                "triage_model_fallback ticket_id=%s model_version=%s error_type=%s",
                ticket_id,
                active_version,
                type(exc).__name__,
            )
            needs_review = True
            review_reason = "model_error"
            status = "pending_review"
            result_record = {
                "result_id": result_id,
                "ticket_id": ticket_id,
                "category": "other",
                "severity": "medium",
                "component": "unknown",
                "summary": "Manual review required: model inference failed.",
                "confidence": 0.0,
                "model_version": active_version,
                "raw_json_valid": False,
                "needs_review": True,
                "review_reason": "model_error",
                "status": "pending_review",
                "latency_ms": elapsed_ms,
                "created_at": now_iso,
            }

        ticket_record = {
            "ticket_id": ticket_id,
            "scrubbed_text": scrubbed_text,
            "text_hash": text_fingerprint(scrubbed_text),
            "pii_redactions": scrub.total_redactions,
            "prompt_injection_detected": injection_detected,
            "batch_id": batch_id,
            "created_at": now_iso,
        }
        self.repo.save_ticket_and_result(ticket_record, result_record)

        logger.info(
            "triage_completed ticket_id=%s model_version=%s status=%s "
            "needs_review=%s pii_redactions=%d latency_ms=%.2f",
            ticket_id,
            result_record["model_version"],
            status,
            needs_review,
            scrub.total_redactions,
            result_record["latency_ms"],
        )

        return {
            **result_record,
            "scrubbed_text": scrubbed_text,
            "pii_redactions": scrub.total_redactions,
            "prompt_injection_detected": injection_detected,
        }

