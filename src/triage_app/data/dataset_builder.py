"""Dataset preparation: PII scrubbing, deduplication, and group-aware splitting."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from triage_app.domain import TicketRecord
from triage_app.services.pii_scrubber import scrub_pii

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class DatasetBuildReport:
    raw_count: int
    duplicates_removed: int
    clean_count: int
    total_pii_redactions: int
    train_count: int
    dev_count: int
    test_count: int
    train_groups: int
    dev_groups: int
    test_groups: int


def normalize_for_dedup(text: str) -> str:
    """Normalize scrubbed text so whitespace/casing variations collapse cleanly."""
    return _WHITESPACE_RE.sub(" ", text.strip().lower())


def text_fingerprint(text: str) -> str:
    """Compute SHA-256 fingerprint of normalized scrubbed text."""
    return hashlib.sha256(normalize_for_dedup(text).encode("utf-8")).hexdigest()


def scrub_and_deduplicate(
    raw_records: list[dict[str, Any]],
) -> tuple[list[TicketRecord], int, int]:
    """Scrub PII from raw records first, then remove exact/near duplicates.

    Returns (clean_records, duplicates_removed, total_pii_redactions).
    """
    seen_hashes: set[str] = set()
    clean_records: list[TicketRecord] = []
    duplicates_removed = 0
    total_redactions = 0

    # Sort by ticket_id for deterministic canonical choice.
    for raw in sorted(raw_records, key=lambda r: r["ticket_id"]):
        scrub_res = scrub_pii(raw["raw_text"])
        total_redactions += scrub_res.total_redactions
        fp = text_fingerprint(scrub_res.scrubbed_text)
        if fp in seen_hashes:
            duplicates_removed += 1
            continue
        seen_hashes.add(fp)

        record = TicketRecord(
            ticket_id=raw["ticket_id"],
            group_id=raw["group_id"],
            text=scrub_res.scrubbed_text,
            category=raw["category"],
            severity=raw["severity"],
            component=raw["component"],
            summary=scrub_pii(raw["summary"]).scrubbed_text,
            has_prompt_injection=bool(raw.get("has_prompt_injection", False)),
            is_ambiguous=bool(raw.get("is_ambiguous", False)),
        )
        record.validate()
        clean_records.append(record)

    return clean_records, duplicates_removed, total_redactions


def group_stratified_split(
    records: list[TicketRecord],
    train_ratio: float = 0.70,
    dev_ratio: float = 0.15,
    test_ratio: float = 0.15,
) -> dict[str, list[TicketRecord]]:
    """Assign entire group_ids to train/dev/test while preserving label proportions.

    Guarantees zero group_id overlap across splits.
    """
    if abs((train_ratio + dev_ratio + test_ratio) - 1.0) > 1e-6:
        raise ValueError("Split ratios must sum to 1.0")
    if not records:
        return {"train": [], "dev": [], "test": []}

    groups: dict[str, list[TicketRecord]] = defaultdict(list)
    for rec in records:
        groups[rec.group_id].append(rec)

    total_n = len(records)
    target_counts = {
        "train": total_n * train_ratio,
        "dev": total_n * dev_ratio,
        "test": total_n * test_ratio,
    }
    ratios = {"train": train_ratio, "dev": dev_ratio, "test": test_ratio}

    global_labels = Counter((r.category, r.severity) for r in records)
    split_records: dict[str, list[TicketRecord]] = {"train": [], "dev": [], "test": []}
    split_labels: dict[str, Counter[tuple[str, str]]] = {
        "train": Counter(),
        "dev": Counter(),
        "test": Counter(),
    }

    # Assign larger groups first for better balance, deterministically.
    ordered_groups = sorted(
        groups.items(),
        key=lambda item: (-len(item[1]), item[0]),
    )

    def _split_loss(
        count: int,
        labels: Counter[tuple[str, str]],
        target_count: float,
        ratio: float,
    ) -> float:
        size_err = ((count - target_count) / max(target_count, 1.0)) ** 2
        label_err = 0.0
        for label, global_cnt in global_labels.items():
            expected = global_cnt * ratio
            label_err += ((labels[label] - expected) / max(expected, 1.0)) ** 2
        mean_label_err = label_err / max(len(global_labels), 1)
        return (10.0 * size_err) + mean_label_err

    for _group_id, grp_recs in ordered_groups:
        grp_labels = Counter((r.category, r.severity) for r in grp_recs)
        best_split = "train"
        best_delta = float("inf")

        for split_name in ("train", "dev", "test"):
            cur_cnt = len(split_records[split_name])
            cur_labels = split_labels[split_name]
            before = _split_loss(
                cur_cnt, cur_labels, target_counts[split_name], ratios[split_name]
            )
            after_labels = cur_labels + grp_labels
            after = _split_loss(
                cur_cnt + len(grp_recs),
                after_labels,
                target_counts[split_name],
                ratios[split_name],
            )
            delta = after - before
            if delta < best_delta:
                best_delta = delta
                best_split = split_name

        split_records[best_split].extend(grp_recs)
        split_labels[best_split].update(grp_labels)

    verify_no_leakage(split_records)
    return split_records


def verify_no_leakage(splits: dict[str, list[TicketRecord]]) -> None:
    """Raise ValueError if any group_id or text fingerprint crosses split boundaries."""
    split_names = tuple(splits.keys())
    group_sets = {name: {r.group_id for r in splits[name]} for name in split_names}
    hash_sets = {name: {text_fingerprint(r.text) for r in splits[name]} for name in split_names}

    for i, a in enumerate(split_names):
        for b in split_names[i + 1 :]:
            shared_groups = group_sets[a] & group_sets[b]
            if shared_groups:
                raise ValueError(f"Group leakage between {a} and {b}: {len(shared_groups)} groups")
            shared_texts = hash_sets[a] & hash_sets[b]
            if shared_texts:
                raise ValueError(f"Duplicate text leakage between {a} and {b}: {len(shared_texts)}")


def write_jsonl(path: Path, records: list[TicketRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[TicketRecord]:
    records: list[TicketRecord] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                records.append(TicketRecord(**json.loads(line)))
    return records


def build_processed_dataset(
    raw_records: list[dict[str, Any]],
    output_dir: Path,
) -> DatasetBuildReport:
    """Scrub, deduplicate, group-split, and save train/dev/test JSONL files."""
    clean_records, dups_removed, total_redactions = scrub_and_deduplicate(raw_records)
    splits = group_stratified_split(clean_records)

    for split_name, recs in splits.items():
        write_jsonl(output_dir / f"{split_name}.jsonl", recs)

    return DatasetBuildReport(
        raw_count=len(raw_records),
        duplicates_removed=dups_removed,
        clean_count=len(clean_records),
        total_pii_redactions=total_redactions,
        train_count=len(splits["train"]),
        dev_count=len(splits["dev"]),
        test_count=len(splits["test"]),
        train_groups=len({r.group_id for r in splits["train"]}),
        dev_groups=len({r.group_id for r in splits["dev"]}),
        test_groups=len({r.group_id for r in splits["test"]}),
    )

