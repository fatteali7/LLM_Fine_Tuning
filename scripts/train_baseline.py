"""Train TF-IDF + Logistic Regression baseline, calibrate on dev, and report test metrics."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from triage_app.data.dataset_builder import read_jsonl
from triage_app.eval.metrics import evaluate_model
from triage_app.models.tfidf_model import TfidfTriageModel


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and evaluate TF-IDF baseline.")
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--artifacts-dir", type=Path, default=Path("data/artifacts"))
    parser.add_argument("--target-acc", type=float, default=0.99)
    args = parser.parse_args()

    train_records = read_jsonl(args.processed_dir / "train.jsonl")
    dev_records = read_jsonl(args.processed_dir / "dev.jsonl")
    test_records = read_jsonl(args.processed_dir / "test.jsonl")

    model = TfidfTriageModel(model_version="tfidf-v1")
    model.fit(train_records)
    calibration = model.calibrate_on_dev(
        dev_records,
        target_accepted_accuracy=args.target_acc,
    )

    dev_report, _ = evaluate_model(
        model, dev_records, split="dev", confidence_threshold=model.confidence_threshold
    )
    test_report, test_preds = evaluate_model(
        model, test_records, split="test", confidence_threshold=model.confidence_threshold
    )

    model_path = args.artifacts_dir / "tfidf_v1.joblib"
    model.save(model_path)

    inj_pairs = [
        (rec, pred)
        for rec, pred in zip(test_records, test_preds)
        if rec.has_prompt_injection
    ]
    inj_exact = (
        round(
            sum(
                r.category == p.category and r.severity == p.severity and r.component == p.component
                for r, p in inj_pairs
            )
            / len(inj_pairs),
            4,
        )
        if inj_pairs
        else None
    )

    summary_payload = {
        "model_version": model.model_version,
        "calibration": calibration,
        "dev": dev_report.to_dict(),
        "test": test_report.to_dict(),
        "test_injection_subset": {
            "count": len(inj_pairs),
            "exact_match_accuracy": inj_exact,
        },
    }

    eval_path = args.artifacts_dir / "baseline_eval.json"
    eval_path.parent.mkdir(parents=True, exist_ok=True)
    eval_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    print(f"Saved model to {model_path}")
    print(f"Dev calibration: temperatures={calibration['temperatures']}, "
          f"cutoff={calibration['chosen_threshold']}")
    for report in (dev_report, test_report):
        print(
            f"[{report.split.upper()}] macro_f1={report.macro_f1:.4f} "
            f"(cat={report.category_macro_f1:.4f}, sev={report.severity_macro_f1:.4f}), "
            f"comp_acc={report.component_accuracy:.4f}, "
            f"exact_acc={report.exact_match_accuracy:.4f}, "
            f"valid_json={report.valid_json_rate:.4f}, "
            f"p50={report.latency_p50_ms:.2f}ms, p95={report.latency_p95_ms:.2f}ms, "
            f"rss={report.rss_memory_mb:.1f}MB, "
            f"review_rate={report.review_rate:.2%}, "
            f"accepted_exact_acc={report.accepted_exact_accuracy}"
        )
    print(f"Prompt-injection subset in test: count={len(inj_pairs)}, exact_acc={inj_exact}")


if __name__ == "__main__":
    main()

