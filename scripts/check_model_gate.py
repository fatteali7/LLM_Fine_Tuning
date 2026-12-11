"""CI model quality gate: blocks candidate models worse than baseline or thresholds."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml


def check_candidate_against_gate(
    candidate: dict[str, Any],
    gate_cfg: dict[str, Any],
    baseline: dict[str, Any] | None = None,
) -> list[str]:
    """Return list of human-readable failure reasons (empty list means gate passed)."""
    failures: list[str] = []

    if gate_cfg.get("disallow_placeholder", True) and candidate.get("is_placeholder", False):
        failures.append(
            f"Candidate '{candidate.get('model_version')}' is marked is_placeholder=True."
        )

    macro_f1 = float(candidate.get("macro_f1", 0.0))
    comp_acc = float(candidate.get("component_accuracy", 0.0))
    valid_json = float(candidate.get("valid_json_rate", 0.0))

    min_f1 = float(gate_cfg.get("min_macro_f1", 0.85))
    min_comp = float(gate_cfg.get("min_component_accuracy", 0.85))
    min_json = float(gate_cfg.get("min_valid_json_rate", 0.95))

    if macro_f1 < min_f1:
        failures.append(f"macro_f1 {macro_f1:.4f} < min_macro_f1 {min_f1:.4f}")
    if comp_acc < min_comp:
        failures.append(
            f"component_accuracy {comp_acc:.4f} < min_component_accuracy {min_comp:.4f}"
        )
    if valid_json < min_json:
        failures.append(f"valid_json_rate {valid_json:.4f} < min_valid_json_rate {min_json:.4f}")

    if baseline is not None:
        base_f1 = float(baseline.get("macro_f1", 0.0))
        max_drop = float(gate_cfg.get("max_macro_f1_drop_vs_baseline", 0.02))
        if macro_f1 < (base_f1 - max_drop):
            failures.append(
                f"macro_f1 {macro_f1:.4f} regressed more than {max_drop:.4f} "
                f"below baseline {base_f1:.4f}"
            )

    return failures


def _extract_test_block(eval_payload: dict[str, Any], version: str | None = None) -> dict[str, Any]:
    if "test" in eval_payload and isinstance(eval_payload["test"], dict):
        return eval_payload["test"]
    if "results" in eval_payload and isinstance(eval_payload["results"], list):
        items = eval_payload["results"]
        if version:
            for item in items:
                if item.get("model_version") == version:
                    return item
        if items:
            return items[0]
    return eval_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run CI model quality gate.")
    parser.add_argument(
        "--candidate-eval",
        type=Path,
        default=Path("data/artifacts/baseline_eval.json"),
    )
    parser.add_argument("--candidate-version", type=str, default=None)
    parser.add_argument(
        "--gate-config",
        type=Path,
        default=Path("config/quality_gate.yaml"),
    )
    args = parser.parse_args()

    gate_cfg = yaml.safe_load(args.gate_config.read_text(encoding="utf-8"))
    cand_raw = json.loads(args.candidate_eval.read_text(encoding="utf-8"))
    candidate = _extract_test_block(cand_raw, args.candidate_version)

    baseline = None
    baseline_path = Path(gate_cfg.get("baseline_eval_path", "data/artifacts/baseline_eval.json"))
    if baseline_path.exists() and baseline_path.resolve() != args.candidate_eval.resolve():
        base_raw = json.loads(baseline_path.read_text(encoding="utf-8"))
        baseline = _extract_test_block(base_raw)

    failures = check_candidate_against_gate(candidate, gate_cfg, baseline=baseline)
    if failures:
        print("MODEL QUALITY GATE FAILED:")
        for reason in failures:
            print(f"  - {reason}")
        return 1

    print(
        f"MODEL QUALITY GATE PASSED: {candidate.get('model_version')} "
        f"(macro_f1={candidate.get('macro_f1'):.4f}, "
        f"comp_acc={candidate.get('component_accuracy'):.4f}, "
        f"valid_json={candidate.get('valid_json_rate'):.4f})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

