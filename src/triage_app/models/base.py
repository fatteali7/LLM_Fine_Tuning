"""Core model contract and structured prediction schema."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from triage_app.domain import CATEGORIES, COMPONENTS, SEVERITIES


@dataclass(frozen=True)
class TriagePrediction:
    """Structured prediction returned by any triage model adapter."""

    category: str
    severity: str
    component: str
    summary: str
    confidence: float
    field_confidences: dict[str, float]
    model_version: str
    raw_json_valid: bool = True
    latency_ms: float = 0.0

    def is_schema_valid(self) -> bool:
        return (
            self.raw_json_valid
            and self.category in CATEGORIES
            and self.severity in SEVERITIES
            and self.component in COMPONENTS
            and bool(self.summary.strip())
            and 0.0 <= self.confidence <= 1.0
        )

    def to_json(self) -> str:
        """Serialize core triage fields as strict JSON."""
        return json.dumps(
            {
                "category": self.category,
                "severity": self.severity,
                "component": self.component,
                "summary": self.summary,
            },
            ensure_ascii=False,
        )


def validate_prediction_json(raw_json: str) -> tuple[bool, dict[str, str] | None]:
    """Parse and strictly validate model JSON output against allowed enums."""
    try:
        payload = json.loads(raw_json)
    except json.JSONDecodeError:
        return False, None

    if not isinstance(payload, dict):
        return False, None

    required = ("category", "severity", "component", "summary")
    if any(k not in payload for k in required):
        return False, None

    cat = payload.get("category")
    sev = payload.get("severity")
    comp = payload.get("component")
    summary = payload.get("summary")

    if cat not in CATEGORIES or sev not in SEVERITIES or comp not in COMPONENTS:
        return False, None
    if not isinstance(summary, str) or not summary.strip():
        return False, None

    return True, {
        "category": cat,
        "severity": sev,
        "component": comp,
        "summary": summary.strip()[:160],
    }


class TriageModel(Protocol):
    """Interface implemented by baseline, LLM, and placeholder model adapters."""

    model_version: str
    is_placeholder: bool

    def predict(self, scrubbed_text: str) -> TriagePrediction:
        """Predict triage fields from already PII-scrubbed ticket text."""
        ...

