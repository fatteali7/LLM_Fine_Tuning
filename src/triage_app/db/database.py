"""SQLite connection manager (WAL mode) and schema initialization."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    scrubbed_text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    pii_redactions INTEGER NOT NULL DEFAULT 0,
    prompt_injection_detected INTEGER NOT NULL DEFAULT 0,
    batch_id TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tickets_created_at ON tickets(created_at);
CREATE INDEX IF NOT EXISTS idx_tickets_text_hash ON tickets(text_hash);

CREATE TABLE IF NOT EXISTS triage_results (
    result_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    component TEXT NOT NULL,
    summary TEXT NOT NULL,
    confidence REAL NOT NULL,
    model_version TEXT NOT NULL,
    raw_json_valid INTEGER NOT NULL DEFAULT 1,
    needs_review INTEGER NOT NULL DEFAULT 0,
    review_reason TEXT NULL,
    status TEXT NOT NULL,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_triage_status ON triage_results(status);
CREATE INDEX IF NOT EXISTS idx_triage_needs_review ON triage_results(needs_review);
CREATE INDEX IF NOT EXISTS idx_triage_created_at ON triage_results(created_at);

CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    result_id TEXT NOT NULL,
    original_category TEXT NOT NULL,
    original_severity TEXT NOT NULL,
    original_component TEXT NOT NULL,
    original_summary TEXT NOT NULL,
    corrected_category TEXT NOT NULL,
    corrected_severity TEXT NOT NULL,
    corrected_component TEXT NOT NULL,
    corrected_summary TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    was_modified INTEGER NOT NULL DEFAULT 0,
    approved_at TEXT NOT NULL,
    FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    FOREIGN KEY (result_id) REFERENCES triage_results(result_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS batch_jobs (
    batch_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    total_rows INTEGER NOT NULL DEFAULT 0,
    processed_rows INTEGER NOT NULL DEFAULT 0,
    succeeded_rows INTEGER NOT NULL DEFAULT 0,
    failed_rows INTEGER NOT NULL DEFAULT 0,
    deduplicated_rows INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class Database:
    """Thin SQLite wrapper configuring WAL mode and foreign keys per connection."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    def init_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

