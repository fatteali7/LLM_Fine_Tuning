"""Human review queue, correction persistence, deletion, and dashboard metrics."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import numpy as np

from triage_app.db.repositories import TriageRepository
from triage_app.domain import CATEGORIES, COMPONENTS, SEVERITIES
from triage_app.services.pii_scrubber import scrub_pii

logger = logging.getLogger("triage_app.review")


class ReviewService:
    """Handles human-in-the-loop review, corrections, deletion, and dashboard aggregation."""

    def __init__(self, repo: TriageRepository) -> None:
        self.repo = repo

    def get_pending_queue(
        self,
        limit: int = 50,
        reason: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.repo.list_review_queue(limit=limit, reason=reason)

    def submit_review(
        self,
        ticket_id: str,
        category: str,
        severity: str,
        component: str,
        summary: str,
        reviewer: str,
    ) -> dict[str, Any]:
        if category not in CATEGORIES:
            raise ValueError(f"Invalid category: {category}")
        if severity not in SEVERITIES:
            raise ValueError(f"Invalid severity: {severity}")
        if component not in COMPONENTS:
            raise ValueError(f"Invalid component: {component}")
        cleaned_summary = scrub_pii(summary).scrubbed_text.strip()[:160]
        if not cleaned_summary:
            raise ValueError("Summary must not be empty.")

        existing = self.repo.get_ticket_detail(ticket_id)
        if existing is None:
            raise LookupError(f"Ticket '{ticket_id}' not found.")

        was_modified = (
            category != existing["category"]
            or severity != existing["severity"]
            or component != existing["component"]
            or cleaned_summary != existing["summary"]
        )
        new_status = "corrected" if was_modified else "approved"
        now_iso = datetime.now(timezone.utc).isoformat()
        review_id = f"rev_{uuid.uuid4().hex[:12]}"

        review_row = {
            "review_id": review_id,
            "ticket_id": ticket_id,
            "result_id": existing["result_id"],
            "original_category": existing["category"],
            "original_severity": existing["severity"],
            "original_component": existing["component"],
            "original_summary": existing["summary"],
            "corrected_category": category,
            "corrected_severity": severity,
            "corrected_component": component,
            "corrected_summary": cleaned_summary,
            "reviewer": reviewer,
            "was_modified": was_modified,
            "approved_at": now_iso,
        }
        self.repo.record_review_decision(review_row, new_status=new_status)

        logger.info(
            "review_submitted ticket_id=%s review_id=%s was_modified=%s status=%s",
            ticket_id,
            review_id,
            was_modified,
            new_status,
        )
        return {
            "review_id": review_id,
            "ticket_id": ticket_id,
            "status": new_status,
            "was_modified": was_modified,
            "category": category,
            "severity": severity,
            "component": component,
            "summary": cleaned_summary,
            "approved_at": now_iso,
        }

    def delete_ticket(self, ticket_id: str) -> bool:
        deleted = self.repo.delete_ticket(ticket_id)
        if deleted:
            logger.info("ticket_deleted ticket_id=%s", ticket_id)
        return deleted

    def get_dashboard_summary(self) -> dict[str, Any]:
        agg = self.repo.fetch_dashboard_aggregates()
        status_counts = agg["status_counts"]
        total_tickets = sum(status_counts.values())
        pending_count = status_counts.get("pending_review", 0)
        approved_count = status_counts.get("approved", 0)
        corrected_count = status_counts.get("corrected", 0)

        latencies = agg["latencies"]
        if latencies:
            arr = np.asarray(latencies, dtype=float)
            p50 = round(float(np.percentile(arr, 50)), 2)
            p95 = round(float(np.percentile(arr, 95)), 2)
            mean_ms = round(float(np.mean(arr)), 2)
        else:
            p50 = p95 = mean_ms = 0.0

        total_reviews = agg["total_reviews"]
        modified_reviews = agg["modified_reviews"]
        correction_rate = (
            round(modified_reviews / total_reviews, 4) if total_reviews > 0 else 0.0
        )

        # Ensure all severities appear in fixed display order.
        severity_mix = {sev: agg["severity_counts"].get(sev, 0) for sev in SEVERITIES}
        category_mix = {cat: agg["category_counts"].get(cat, 0) for cat in CATEGORIES}

        return {
            "total_tickets": total_tickets,
            "approved_count": approved_count,
            "pending_review_count": pending_count,
            "corrected_count": corrected_count,
            "severity_mix": severity_mix,
            "category_mix": category_mix,
            "model_counts": agg["model_counts"],
            "review_reason_counts": agg["review_reason_counts"],
            "latency_mean_ms": mean_ms,
            "latency_p50_ms": p50,
            "latency_p95_ms": p95,
            "total_reviews": total_reviews,
            "correction_rate": correction_rate,
        }

