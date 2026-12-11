"""Compare baseline and LLM triage models on the test split using real measured artifacts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from triage_app.data.dataset_builder import read_jsonl
from triage_app.eval.metrics import evaluate_model
from triage_app.models.registry import ModelRegistry


def _format_row(entry: dict[str, Any]) -> str:
    mem_label = entry.get("memory_label") or f"{entry.get('rss_memory_mb', 0):.1f} MB RSS"
    return (
        f"| {entry['model_version']} "
        f"| {entry['macro_f1']:.4f} "
        f"| {entry['category_macro_f1']:.4f} "
        f"| {entry['severity_macro_f1']:.4f} "
        f"| {entry['component_accuracy']:.4f} "
        f"| {entry['valid_json_rate']:.1%} "
        f"| {entry['latency_p50_ms']:.2f} / {entry['latency_p95_ms']:.2f} ms "
        f"| {mem_label} "
        f"| {entry['review_rate']:.1%} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark available triage models on test set.")
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--config", type=Path, default=Path("config/models.yaml"))
    parser.add_argument(
        "--llm-eval-json",
        type=Path,
        default=Path("data/artifacts/llm_eval_results.json"),
        help="Optional JSON exported from notebooks/train_lora_triage.ipynb.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("data/artifacts/comparison_report.json"),
    )
    args = parser.parse_args()

    test_records = read_jsonl(args.processed_dir / "test.jsonl")
    registry = ModelRegistry(args.config)

    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    # 1. Always evaluate local TF-IDF baseline if artifact exists.
    for version in ("tfidf-v1",):
        spec = registry.get_spec(version)
        try:
            model = registry.get_model(version)
            report, _ = evaluate_model(
                model,
                test_records,
                split="test",
                confidence_threshold=getattr(
                    model, "confidence_threshold", spec.confidence_threshold
                ),
            )
            entry = report.to_dict()
            entry["source"] = "local"
            entry["memory_label"] = f"{entry['rss_memory_mb']:.1f} MB RSS"
            rows.append(entry)
        except Exception as exc:
            skipped.append({"model_version": version, "reason": str(exc)})

    # 2. Load real Colab/Kaggle LLM evaluation results if exported.
    if args.llm_eval_json.exists():
        llm_data = json.loads(args.llm_eval_json.read_text(encoding="utf-8"))
        for entry in llm_data.get("test_results", []):
            entry = dict(entry)
            entry["source"] = "notebook_export"
            if "vram_peak_mb" in entry:
                entry["memory_label"] = f"{entry['vram_peak_mb']:.1f} MB VRAM"
            rows.append(entry)
    else:
        for version in ("llm-base", "llm-lora", "llm-quantized"):
            skipped.append(
                {
                    "model_version": version,
                    "reason": (
                        f"Not yet benchmarked locally or exported to {args.llm_eval_json}. "
                        "Run notebooks/train_lora_triage.ipynb on Colab/Kaggle GPU."
                    ),
                }
            )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"results": rows, "skipped": skipped}, indent=2),
        encoding="utf-8",
    )

    print(
        "| Model | Macro-F1 | Cat F1 | Sev F1 | Comp Acc | Valid JSON | "
        "p50 / p95 | Memory | Review Rate |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for entry in rows:
        print(_format_row(entry))
    for item in skipped:
        print(f"- Skipped `{item['model_version']}`: {item['reason']}")


if __name__ == "__main__":
    main()

