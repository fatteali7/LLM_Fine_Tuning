"""Shared evaluation harness across baseline and LLM triage models."""

from __future__ import annotations

import os
import tracemalloc
from dataclasses import asdict, dataclass

import numpy as np
import psutil
from sklearn.metrics import f1_score

from triage_app.domain import TicketRecord
from triage_app.models.base import TriageModel, TriagePrediction


@dataclass(frozen=True)
class EvalReport:
    model_version: str
    split: str
    num_samples: int
    is_placeholder: bool
    category_macro_f1: float
    severity_macro_f1: float
    macro_f1: float
    component_accuracy: float
    exact_match_accuracy: float
    valid_json_rate: float
    latency_mean_ms: float
    latency_p50_ms: float
    latency_p95_ms: float
    rss_memory_mb: float
    peak_alloc_mb: float
    confidence_threshold: float
    review_rate: float
    accepted_exact_accuracy: float | None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def compute_ece(confidences: list[float], correct: list[bool], n_bins: int = 10) -> float:
    """Compute Expected Calibration Error across confidence bins."""
    if not confidences:
        return 0.0
    confs = np.asarray(confidences, dtype=float)
    accs = np.asarray(correct, dtype=float)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(confs)
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (confs >= lo) & (confs <= hi if i == n_bins - 1 else confs < hi)
        if np.any(mask):
            ece += (float(np.sum(mask)) / n) * abs(
                float(np.mean(accs[mask])) - float(np.mean(confs[mask]))
            )
    return round(float(ece), 4)


def evaluate_predictions(
    model_version: str,
    split: str,
    records: list[TicketRecord],
    predictions: list[TriagePrediction],
    confidence_threshold: float,
    rss_memory_mb: float = 0.0,
    peak_alloc_mb: float = 0.0,
    is_placeholder: bool = False,
) -> EvalReport:
    """Compute standardized triage metrics from gold records and model predictions."""
    if len(records) != len(predictions) or not records:
        raise ValueError("records and predictions must be non-empty and equal length")

    y_cat_true = [r.category for r in records]
    y_sev_true = [r.severity for r in records]
    y_comp_true = [r.component for r in records]

    y_cat_pred = [p.category for p in predictions]
    y_sev_pred = [p.severity for p in predictions]
    y_comp_pred = [p.component for p in predictions]

    cat_f1 = float(f1_score(y_cat_true, y_cat_pred, average="macro", zero_division=0))
    sev_f1 = float(f1_score(y_sev_true, y_sev_pred, average="macro", zero_division=0))
    macro_f1 = (cat_f1 + sev_f1) / 2.0

    comp_acc = float(np.mean([yt == yp for yt, yp in zip(y_comp_true, y_comp_pred)]))
    exact_matches = [
        (r.category == p.category and r.severity == p.severity and r.component == p.component)
        for r, p in zip(records, predictions)
    ]
    exact_acc = float(np.mean(exact_matches))
    valid_json_rate = float(np.mean([p.is_schema_valid() for p in predictions]))

    latencies = np.asarray([p.latency_ms for p in predictions], dtype=float)
    needs_review = [
        (not p.is_schema_valid()) or (p.confidence < confidence_threshold) for p in predictions
    ]
    review_rate = float(np.mean(needs_review))

    accepted_correct = [
        em for em, rev in zip(exact_matches, needs_review) if not rev
    ]
    accepted_exact_acc = (
        round(float(np.mean(accepted_correct)), 4) if accepted_correct else None
    )

    return EvalReport(
        model_version=model_version,
        split=split,
        num_samples=len(records),
        is_placeholder=is_placeholder,
        category_macro_f1=round(cat_f1, 4),
        severity_macro_f1=round(sev_f1, 4),
        macro_f1=round(macro_f1, 4),
        component_accuracy=round(comp_acc, 4),
        exact_match_accuracy=round(exact_acc, 4),
        valid_json_rate=round(valid_json_rate, 4),
        latency_mean_ms=round(float(np.mean(latencies)), 3),
        latency_p50_ms=round(float(np.percentile(latencies, 50)), 3),
        latency_p95_ms=round(float(np.percentile(latencies, 95)), 3),
        rss_memory_mb=round(rss_memory_mb, 2),
        peak_alloc_mb=round(peak_alloc_mb, 2),
        confidence_threshold=round(confidence_threshold, 3),
        review_rate=round(review_rate, 4),
        accepted_exact_accuracy=accepted_exact_acc,
    )


def evaluate_model(
    model: TriageModel,
    records: list[TicketRecord],
    split: str,
    confidence_threshold: float,
) -> tuple[EvalReport, list[TriagePrediction]]:
    """Run inference across a split while measuring latency and memory."""
    proc = psutil.Process(os.getpid())
    tracemalloc.start()
    predictions = [model.predict(rec.text) for rec in records]
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_mb = proc.memory_info().rss / (1024 * 1024)
    peak_alloc_mb = peak_bytes / (1024 * 1024)

    report = evaluate_predictions(
        model_version=model.model_version,
        split=split,
        records=records,
        predictions=predictions,
        confidence_threshold=confidence_threshold,
        rss_memory_mb=rss_mb,
        peak_alloc_mb=peak_alloc_mb,
        is_placeholder=model.is_placeholder,
    )
    return report, predictions

