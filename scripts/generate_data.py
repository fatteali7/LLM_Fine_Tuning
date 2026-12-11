"""Generate synthetic tickets, scrub PII, deduplicate, and create group-aware splits."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from triage_app.data.dataset_builder import build_processed_dataset, read_jsonl
from triage_app.data.synthetic_generator import generate_synthetic_raw_tickets


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate and split synthetic support tickets.")
    parser.add_argument("--num-groups", type=int, default=260, help="Number of incident groups.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    parser.add_argument(
        "--raw-out",
        type=Path,
        default=Path("data/raw/synthetic_raw.jsonl"),
        help="Optional path to inspect raw synthetic tickets before scrubbing.",
    )
    parser.add_argument(
        "--processed-dir",
        type=Path,
        default=Path("data/processed"),
        help="Directory for scrubbed train/dev/test JSONL splits.",
    )
    args = parser.parse_args()

    raw_records = generate_synthetic_raw_tickets(num_groups=args.num_groups, seed=args.seed)
    args.raw_out.parent.mkdir(parents=True, exist_ok=True)
    with args.raw_out.open("w", encoding="utf-8") as fh:
        for rec in raw_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    report = build_processed_dataset(raw_records, args.processed_dir)
    print("Dataset generation complete:")
    print(f"  Raw tickets:          {report.raw_count}")
    print(f"  Duplicates removed:   {report.duplicates_removed}")
    print(f"  Clean unique tickets: {report.clean_count}")
    print(f"  Total PII redacted:   {report.total_pii_redactions}")
    print(
        f"  Splits (tickets/groups): "
        f"train={report.train_count}/{report.train_groups}, "
        f"dev={report.dev_count}/{report.dev_groups}, "
        f"test={report.test_count}/{report.test_groups}"
    )

    for split_name in ("train", "dev", "test"):
        recs = read_jsonl(args.processed_dir / f"{split_name}.jsonl")
        cats = dict(sorted(Counter(r.category for r in recs).items()))
        sevs = dict(sorted(Counter(r.severity for r in recs).items()))
        print(f"  {split_name} categories={cats} | severities={sevs}")


if __name__ == "__main__":
    main()

