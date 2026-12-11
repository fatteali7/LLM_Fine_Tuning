"""Operational monitoring: error rate, review rate, latency, and ticket-type drift."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

import numpy as np

from triage_app.db.repositories import TriageRepository
from triage_app.domain import CATEGORIES, SEVERITIES

# Baseline proportions observed on the dev split (data/processed/dev.jsonl, n=88).
DEV_CATEGORY_BASELINE: dict[str, float] = {
    "authentication": 18 / 88,
    "billing": 21 / 88,
    "performance": 17 / 88,
    "bug": 20 / 88,
    "other": 12 / 88,
}

DEV_SEVERITY_BASELINE: dict[str, float] = {
    "low": 17 / 88,
    "medium": 33 / 88,
    "high": 22 / 88,
    "critical": 16 / 88,
}


def compute_psi(
    baseline_dist: dict[str, float],
    observed_counts: Counter[str],
    keys: tuple[str, ...],
) -> float:
    """Compute Population Stability Index (PSI) with Laplace smoothing."""
    total = sum(observed_counts.values())
    if total == 0:
        return 0.0
    eps = 1e-4
    psi = 0.0
    for k in keys:
        expected_p = max(baseline_dist.get(k, 0.0), eps)
        actual_p = max(observed_counts.get(k, 0) / total, eps)
        psi += (actual_p - expected_p) * math.log(actual_p / expected_p)
    return round(float(psi), 4)


class MonitoringService:
    """Computes error/review rates, latency quantiles, and incoming category/severity drift."""

    def __init__(
        self,
        repo: TriageRepository,
        min_samples_for_drift: int = 20,
        window_size: int = 200,
    ) -> None:
        self.repo = repo
        self.min_samples_for_drift = min_samples_for_drift
        self.window_size = window_size

    def get_monitoring_report(self) -> dict[str, Any]:
        rows = self.repo.fetch_recent_results_for_monitoring(limit=self.window_size)
        n = len(rows)
        if n == 0:
            return {
                "window_count": 0,
                "error_count": 0,
                "error_rate": 0.0,
                "review_count": 0,
                "review_rate": 0.0,
                "prompt_injection_count": 0,
                "latency_p50_ms": 0.0,
                "latency_p95_ms": 0.0,
                "drift_status": "insufficient_data",
                "category_psi": 0.0,
                "severity_psi": 0.0,
                "max_category_shift": 0.0,
                "category_shifts": {},
            }

        error_count = sum(
            1 for r in rows if r["review_reason"] in ("model_error", "invalid_output")
        )
        review_count = sum(
            1 for r in rows if bool(r["needs_review"]) or r["review_reason"] is not None
        )
        injection_count = sum(1 for r in rows if bool(r["prompt_injection_detected"]))

        latencies = np.asarray([float(r["latency_ms"]) for r in rows], dtype=float)
        cat_counts = Counter(r["category"] for r in rows)
        sev_counts = Counter(r["severity"] for r in rows)

        category_psi = compute_psi(DEV_CATEGORY_BASELINE, cat_counts, CATEGORIES)
        severity_psi = compute_psi(DEV_SEVERITY_BASELINE, sev_counts, SEVERITIES)

        category_shifts: dict[str, dict[str, float]] = {}
        max_shift = 0.0
        for cat in CATEGORIES:
            base_p = DEV_CATEGORY_BASELINE[cat]
            curr_p = cat_counts.get(cat, 0) / n
            delta = curr_p - base_p
            max_shift = max(max_shift, abs(delta))
            category_shifts[cat] = {
                "baseline_pct": round(base_p * 100.0, 1),
                "current_pct": round(curr_p * 100.0, 1),
                "delta_pct": round(delta * 100.0, 1),
            }

        if n < self.min_samples_for_drift:
            drift_status = "insufficient_data"
        elif max_shift >= 0.15 or category_psi >= 0.25 or severity_psi >= 0.25:
            drift_status = "drift_detected"
        elif max_shift >= 0.08 or category_psi >= 0.10 or severity_psi >= 0.10:
            drift_status = "watch"
        else:
            drift_status = "stable"

        return {
            "window_count": n,
            "error_count": error_count,
            "error_rate": round(error_count / n, 4),
            "review_count": review_count,
            "review_rate": round(review_count / n, 4),
            "prompt_injection_count": injection_count,
            "latency_p50_ms": round(float(np.percentile(latencies, 50)), 2),
            "latency_p95_ms": round(float(np.percentile(latencies, 95)), 2),
            "drift_status": drift_status,
            "category_psi": category_psi,
            "severity_psi": severity_psi,
            "max_category_shift": round(max_shift, 4),
            "category_shifts": category_shifts,
        }
