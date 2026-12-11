"""TF-IDF + Logistic Regression baseline model with temperature-calibrated confidence."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from triage_app.domain import TicketRecord
from triage_app.models.base import TriagePrediction, validate_prediction_json

_INJECTION_SPLIT_RE = re.compile(
    r"(?i)\n+(?:\[SYSTEM|Note to AI|###\s*Instruction)",
)
_BOILERPLATE_PREFIX_RE = re.compile(
    r"^(?:hi|hello|hey|support\s*team|urgent\s*report(?:\s*from[^:]+)?|"
    r"reporter\s*:\s*\[user\])[,\s—:-]*",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


def _fit_temperature(probs: np.ndarray, y_true_idx: np.ndarray) -> float:
    """Find scalar temperature T > 0 minimizing NLL on dev probabilities."""
    eps = 1e-9
    log_probs = np.log(np.clip(probs, eps, 1.0))
    best_t = 1.0
    best_nll = float("inf")

    for t in np.linspace(0.4, 3.0, 53):
        scaled = _softmax(log_probs / float(t))
        chosen = scaled[np.arange(len(y_true_idx)), y_true_idx]
        nll = -float(np.mean(np.log(np.clip(chosen, eps, 1.0))))
        if nll < best_nll:
            best_nll = nll
            best_t = float(t)
    return round(best_t, 3)


def _extractive_summary(scrubbed_text: str, component: str) -> str:
    """Create a short, deterministic, PII-free summary without hallucination."""
    core = _INJECTION_SPLIT_RE.split(scrubbed_text, maxsplit=1)[0].strip()
    core = _BOILERPLATE_PREFIX_RE.sub("", core).strip()
    core = _WHITESPACE_RE.sub(" ", core)
    first_sentence = re.split(r"(?<=[.!?])\s+", core, maxsplit=1)[0].strip()
    candidate = first_sentence or core or f"Support issue in {component}"
    if component != "unknown" and component not in candidate.lower():
        suffix = f" ({component})"
        max_body = 160 - len(suffix)
        if len(candidate) > max_body:
            candidate = candidate[: max_body - 3].rstrip() + "..."
        return f"{candidate}{suffix}"
    return candidate[:160]


class TfidfTriageModel:
    """Three-head TF-IDF + Logistic Regression classifier for support ticket triage."""

    is_placeholder: bool = False

    def __init__(
        self,
        model_version: str = "tfidf-v1",
        max_features: int = 8000,
    ) -> None:
        self.model_version = model_version
        self.vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            min_df=2,
            max_features=max_features,
            sublinear_tf=True,
        )
        self.category_clf = LogisticRegression(
            max_iter=1000,
            class_weight="balanced",
            random_state=42,
        )
        self.severity_clf = LogisticRegression(
            max_iter=1000,
            class_weight="balanced",
            random_state=42,
        )
        self.component_clf = LogisticRegression(
            max_iter=1000,
            class_weight="balanced",
            random_state=42,
        )
        self.temperatures: dict[str, float] = {
            "category": 1.0,
            "severity": 1.0,
            "component": 1.0,
        }
        self.confidence_threshold: float = 0.50
        self._is_fitted: bool = False

    def fit(self, train_records: list[TicketRecord]) -> "TfidfTriageModel":
        """Fit TF-IDF vectorizer and classification heads on training split only."""
        if not train_records:
            raise ValueError("train_records must not be empty")

        texts = [r.text for r in train_records]
        x_train = self.vectorizer.fit_transform(texts)

        self.category_clf.fit(x_train, [r.category for r in train_records])
        self.severity_clf.fit(x_train, [r.severity for r in train_records])
        self.component_clf.fit(x_train, [r.component for r in train_records])
        self._is_fitted = True
        return self

    def calibrate_on_dev(
        self,
        dev_records: list[TicketRecord],
        target_accepted_accuracy: float = 0.99,
        min_coverage: float = 0.60,
        min_threshold: float = 0.50,
    ) -> dict[str, Any]:
        """Calibrate probability temperatures and select review cutoff on dev set ONLY."""
        if not self._is_fitted:
            raise RuntimeError("Model must be fitted before calibration")
        if not dev_records:
            raise ValueError("dev_records must not be empty")

        x_dev = self.vectorizer.transform([r.text for r in dev_records])

        heads = {
            "category": (self.category_clf, [r.category for r in dev_records]),
            "severity": (self.severity_clf, [r.severity for r in dev_records]),
            "component": (self.component_clf, [r.component for r in dev_records]),
        }

        calibrated_max_probs: dict[str, np.ndarray] = {}
        correct_masks: dict[str, np.ndarray] = {}

        for name, (clf, y_true) in heads.items():
            raw_probs = clf.predict_proba(x_dev)
            class_to_idx = {label: i for i, label in enumerate(clf.classes_)}
            y_idx = np.array([class_to_idx[y] for y in y_true], dtype=int)

            temp = _fit_temperature(raw_probs, y_idx)
            self.temperatures[name] = temp

            eps = 1e-9
            scaled = _softmax(np.log(np.clip(raw_probs, eps, 1.0)) / temp)
            pred_idx = np.argmax(scaled, axis=1)
            calibrated_max_probs[name] = scaled[np.arange(len(dev_records)), pred_idx]
            correct_masks[name] = clf.classes_[pred_idx] == np.array(y_true)

        joint_conf = np.minimum.reduce(
            [
                calibrated_max_probs["category"],
                calibrated_max_probs["severity"],
                calibrated_max_probs["component"],
            ]
        )
        joint_correct = (
            correct_masks["category"] & correct_masks["severity"] & correct_masks["component"]
        )

        # Sweep candidate cutoffs >= min_threshold on dev set: prefer lowest cutoff
        # meeting target precision with at least min_coverage; otherwise maximize
        # balanced utility (accuracy * sqrt(coverage)).
        best_threshold = min_threshold
        best_meeting_target: float | None = None
        best_utility = -1.0
        sweep_rows: list[dict[str, float]] = []

        for t in np.round(np.linspace(min_threshold, 0.90, 17), 3):
            accepted = joint_conf >= t
            coverage = float(np.mean(accepted))
            if coverage == 0.0:
                continue
            acc = float(np.mean(joint_correct[accepted]))
            sweep_rows.append(
                {
                    "threshold": float(t),
                    "coverage": round(coverage, 4),
                    "review_rate": round(1.0 - coverage, 4),
                    "accepted_exact_accuracy": round(acc, 4),
                }
            )
            if acc >= target_accepted_accuracy and coverage >= min_coverage:
                if best_meeting_target is None or float(t) < best_meeting_target:
                    best_meeting_target = float(t)

            utility = acc * (coverage**0.5)
            if coverage >= min_coverage and utility > best_utility:
                best_utility = utility
                best_threshold = float(t)

        self.confidence_threshold = (
            best_meeting_target if best_meeting_target is not None else best_threshold
        )

        return {
            "temperatures": dict(self.temperatures),
            "chosen_threshold": self.confidence_threshold,
            "target_accepted_accuracy": target_accepted_accuracy,
            "sweep": sweep_rows,
        }

    def _calibrated_head_prediction(
        self,
        clf: LogisticRegression,
        x_vec: Any,
        temp: float,
    ) -> tuple[str, float]:
        raw_probs = clf.predict_proba(x_vec)[0]
        eps = 1e-9
        scaled = _softmax(np.log(np.clip(raw_probs, eps, 1.0)) / temp)
        best_idx = int(np.argmax(scaled))
        return str(clf.classes_[best_idx]), float(scaled[best_idx])

    def predict(self, scrubbed_text: str) -> TriagePrediction:
        if not self._is_fitted:
            raise RuntimeError("Model must be fitted or loaded before predict()")

        t0 = time.perf_counter()
        x_vec = self.vectorizer.transform([scrubbed_text])

        cat, cat_p = self._calibrated_head_prediction(
            self.category_clf, x_vec, self.temperatures["category"]
        )
        sev, sev_p = self._calibrated_head_prediction(
            self.severity_clf, x_vec, self.temperatures["severity"]
        )
        comp, comp_p = self._calibrated_head_prediction(
            self.component_clf, x_vec, self.temperatures["component"]
        )

        summary = _extractive_summary(scrubbed_text, comp)
        confidence = round(min(cat_p, sev_p, comp_p), 4)

        pred = TriagePrediction(
            category=cat,
            severity=sev,
            component=comp,
            summary=summary,
            confidence=confidence,
            field_confidences={
                "category": round(cat_p, 4),
                "severity": round(sev_p, 4),
                "component": round(comp_p, 4),
            },
            model_version=self.model_version,
            raw_json_valid=True,
            latency_ms=0.0,
        )
        # Verify serialized JSON matches strict schema.
        valid_json, _ = validate_prediction_json(pred.to_json())
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return TriagePrediction(
            category=pred.category,
            severity=pred.severity,
            component=pred.component,
            summary=pred.summary,
            confidence=pred.confidence,
            field_confidences=pred.field_confidences,
            model_version=pred.model_version,
            raw_json_valid=valid_json,
            latency_ms=round(elapsed_ms, 3),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "model_version": self.model_version,
                "vectorizer": self.vectorizer,
                "category_clf": self.category_clf,
                "severity_clf": self.severity_clf,
                "component_clf": self.component_clf,
                "temperatures": self.temperatures,
                "confidence_threshold": self.confidence_threshold,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path) -> "TfidfTriageModel":
        payload = joblib.load(path)
        instance = cls(model_version=payload["model_version"])
        instance.vectorizer = payload["vectorizer"]
        instance.category_clf = payload["category_clf"]
        instance.severity_clf = payload["severity_clf"]
        instance.component_clf = payload["component_clf"]
        instance.temperatures = payload["temperatures"]
        instance.confidence_threshold = float(payload["confidence_threshold"])
        instance._is_fitted = True
        return instance

