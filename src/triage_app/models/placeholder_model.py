"""Explicitly labelled placeholder model for smoke tests when real artifacts are absent."""

from __future__ import annotations

import time

from triage_app.models.base import TriagePrediction


class PlaceholderTriageModel:
    """Deterministic keyword stub. Always flagged with is_placeholder=True."""

    is_placeholder: bool = True

    def __init__(self, model_version: str = "placeholder-dev") -> None:
        self.model_version = model_version
        self.confidence_threshold = 0.70

    def predict(self, scrubbed_text: str) -> TriagePrediction:
        t0 = time.perf_counter()
        lower = scrubbed_text.lower()

        if any(w in lower for w in ("login", "sso", "mfa", "2fa", "oauth", "401")):
            cat, comp = "authentication", "auth-service"
        elif any(w in lower for w in ("invoice", "card", "billing", "stripe", "refund")):
            cat, comp = "billing", "billing-portal"
        elif any(w in lower for w in ("slow", "timeout", "latency", "504", "hang")):
            cat, comp = "performance", "database"
        elif any(w in lower for w in ("crash", "500", "broken", "typo", "fails")):
            cat, comp = "bug", "web-ui"
        else:
            cat, comp = "other", "unknown"

        sev = "high" if any(w in lower for w in ("outage", "all", "critical", "down")) else "medium"
        summary = f"[PLACEHOLDER] {scrubbed_text.strip()[:120]}"
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        # Intentionally low confidence (0.55 < 0.70) so placeholder outputs default to review.
        return TriagePrediction(
            category=cat,
            severity=sev,
            component=comp,
            summary=summary,
            confidence=0.55,
            field_confidences={"category": 0.55, "severity": 0.55, "component": 0.55},
            model_version=self.model_version,
            raw_json_valid=True,
            latency_ms=round(elapsed_ms, 3),
        )

