"""Unit tests for TF-IDF baseline, confidence calibration, and evaluation metrics."""

from pathlib import Path

from triage_app.data.dataset_builder import build_processed_dataset, read_jsonl
from triage_app.data.synthetic_generator import generate_synthetic_raw_tickets
from triage_app.domain import CATEGORIES, COMPONENTS, SEVERITIES, TicketRecord
from triage_app.eval.metrics import evaluate_model, evaluate_predictions
from triage_app.models.base import TriagePrediction
from triage_app.models.tfidf_model import TfidfTriageModel


def test_tfidf_train_calibrate_predict_and_save_roundtrip(tmp_path: Path):
    raw = generate_synthetic_raw_tickets(num_groups=90, seed=11)
    data_dir = tmp_path / "processed"
    build_processed_dataset(raw, data_dir)

    train = read_jsonl(data_dir / "train.jsonl")
    dev = read_jsonl(data_dir / "dev.jsonl")
    test = read_jsonl(data_dir / "test.jsonl")

    model = TfidfTriageModel(model_version="tfidf-test")
    model.fit(train)
    cal = model.calibrate_on_dev(dev)

    assert 0.5 <= cal["chosen_threshold"] <= 0.9
    assert set(cal["temperatures"].keys()) == {"category", "severity", "component"}

    # Determinism & valid output schema
    sample = test[0].text
    p1 = model.predict(sample)
    p2 = model.predict(sample)
    assert p1.category == p2.category
    assert p1.severity == p2.severity
    assert p1.component == p2.component
    assert p1.confidence == p2.confidence
    assert p1.confidence == min(p1.field_confidences.values())
    assert p1.is_schema_valid()
    assert p1.category in CATEGORIES
    assert p1.severity in SEVERITIES
    assert p1.component in COMPONENTS

    # Save & reload preserves cutoff and predictions
    artifact = tmp_path / "tfidf.joblib"
    model.save(artifact)
    reloaded = TfidfTriageModel.load(artifact)
    assert reloaded.confidence_threshold == model.confidence_threshold
    p3 = reloaded.predict(sample)
    assert (p3.category, p3.severity, p3.component, p3.confidence) == (
        p1.category,
        p1.severity,
        p1.component,
        p1.confidence,
    )

    report, _ = evaluate_model(
        reloaded, test, split="test", confidence_threshold=reloaded.confidence_threshold
    )
    assert report.valid_json_rate == 1.0
    assert report.macro_f1 > 0.5


def test_evaluate_predictions_counts_invalid_json_in_review_rate():
    records = [
        TicketRecord("t1", "g1", "Login 401", "authentication", "high", "auth-service", "s1"),
        TicketRecord("t2", "g2", "Card 502", "billing", "critical", "payments-api", "s2"),
    ]
    preds = [
        TriagePrediction(
            category="authentication",
            severity="high",
            component="auth-service",
            summary="s1",
            confidence=0.95,
            field_confidences={"category": 0.95, "severity": 0.95, "component": 0.95},
            model_version="m1",
            raw_json_valid=True,
            latency_ms=1.0,
        ),
        TriagePrediction(
            category="billing",
            severity="critical",
            component="payments-api",
            summary="s2",
            confidence=0.99,
            field_confidences={"category": 0.99, "severity": 0.99, "component": 0.99},
            model_version="m1",
            raw_json_valid=False,
            latency_ms=2.0,
        ),
    ]
    report = evaluate_predictions("m1", "dev", records, preds, confidence_threshold=0.7)
    assert report.valid_json_rate == 0.5
    assert report.review_rate == 0.5
    assert report.accepted_exact_accuracy == 1.0

