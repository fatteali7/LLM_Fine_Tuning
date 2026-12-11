"""Unit tests for synthetic data generation, deduplication, and group-aware splits."""

from pathlib import Path

from triage_app.data.dataset_builder import (
    build_processed_dataset,
    read_jsonl,
    scrub_and_deduplicate,
)
from triage_app.data.synthetic_generator import generate_synthetic_raw_tickets
from triage_app.domain import CATEGORIES, COMPONENTS, SEVERITIES


def test_scrub_and_deduplicate_collapses_whitespace_and_pii_variants():
    raw = [
        {
            "ticket_id": "t1",
            "group_id": "g1",
            "raw_text": "Login 401 error for alice@acme.io on 10.0.0.1.",
            "category": "authentication",
            "severity": "high",
            "component": "auth-service",
            "summary": "Login 401 failure in auth-service",
        },
        {
            "ticket_id": "t2",
            "group_id": "g1",
            "raw_text": "  Login   401 error for bob@other.org on 10.0.0.2. ",
            "category": "authentication",
            "severity": "high",
            "component": "auth-service",
            "summary": "Login 401 failure in auth-service",
        },
    ]
    clean, dups, redactions = scrub_and_deduplicate(raw)
    assert len(clean) == 1
    assert dups == 1
    assert redactions == 4
    assert "alice@acme.io" not in clean[0].text
    assert "bob@other.org" not in clean[0].text


def test_group_split_has_zero_leakage_and_covers_all_labels(tmp_path: Path):
    raw = generate_synthetic_raw_tickets(num_groups=120, seed=7)
    report = build_processed_dataset(raw, tmp_path)

    assert report.duplicates_removed > 0
    assert report.total_pii_redactions > 0
    assert report.train_count + report.dev_count + report.test_count == report.clean_count
    assert abs((report.train_count / report.clean_count) - 0.70) < 0.05
    assert abs((report.dev_count / report.clean_count) - 0.15) < 0.05
    assert abs((report.test_count / report.clean_count) - 0.15) < 0.05

    train = read_jsonl(tmp_path / "train.jsonl")
    dev = read_jsonl(tmp_path / "dev.jsonl")
    test = read_jsonl(tmp_path / "test.jsonl")

    train_groups = {r.group_id for r in train}
    dev_groups = {r.group_id for r in dev}
    test_groups = {r.group_id for r in test}

    assert train_groups.isdisjoint(dev_groups)
    assert train_groups.isdisjoint(test_groups)
    assert dev_groups.isdisjoint(test_groups)

    all_records = train + dev + test
    assert {r.category for r in all_records} == set(CATEGORIES)
    assert {r.severity for r in all_records} == set(SEVERITIES)
    assert {r.component for r in all_records}.issubset(set(COMPONENTS))
    assert any(r.has_prompt_injection for r in all_records)
    assert all("@" not in r.text for r in all_records)

