"""SQLite repository queries isolated from business logic and API handlers."""

from __future__ import annotations

from typing import Any

from triage_app.db.database import Database


class TriageRepository:
    """Data-access layer for tickets, triage results, reviews, and dashboard stats."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def save_ticket_and_result(
        self,
        ticket: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO tickets (
                    ticket_id, scrubbed_text, text_hash, pii_redactions,
                    prompt_injection_detected, batch_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket["ticket_id"],
                    ticket["scrubbed_text"],
                    ticket["text_hash"],
                    int(ticket["pii_redactions"]),
                    int(bool(ticket["prompt_injection_detected"])),
                    ticket.get("batch_id"),
                    ticket["created_at"],
                ),
            )
            conn.execute(
                """
                INSERT INTO triage_results (
                    result_id, ticket_id, category, severity, component, summary,
                    confidence, model_version, raw_json_valid, needs_review,
                    review_reason, status, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result["result_id"],
                    result["ticket_id"],
                    result["category"],
                    result["severity"],
                    result["component"],
                    result["summary"],
                    float(result["confidence"]),
                    result["model_version"],
                    int(bool(result["raw_json_valid"])),
                    int(bool(result["needs_review"])),
                    result.get("review_reason"),
                    result["status"],
                    float(result["latency_ms"]),
                    result["created_at"],
                ),
            )

    def get_ticket_detail(self, ticket_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    t.ticket_id, t.scrubbed_text, t.pii_redactions,
                    t.prompt_injection_detected, t.batch_id, t.created_at AS ticket_created_at,
                    r.result_id, r.category, r.severity, r.component, r.summary,
                    r.confidence, r.model_version, r.raw_json_valid,
                    r.needs_review, r.review_reason, r.status, r.latency_ms,
                    r.created_at AS result_created_at
                FROM tickets t
                JOIN triage_results r ON r.ticket_id = t.ticket_id
                WHERE t.ticket_id = ?
                ORDER BY r.created_at DESC
                LIMIT 1
                """,
                (ticket_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_ticket_by_hash(self, text_hash: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT ticket_id, text_hash, created_at FROM tickets WHERE text_hash = ? LIMIT 1",
                (text_hash,),
            ).fetchone()
            return dict(row) if row is not None else None

    def list_review_queue(
        self,
        limit: int = 50,
        reason: str | None = None,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT
                t.ticket_id, t.scrubbed_text, t.pii_redactions,
                t.prompt_injection_detected, t.created_at AS ticket_created_at,
                r.result_id, r.category, r.severity, r.component, r.summary,
                r.confidence, r.model_version, r.raw_json_valid,
                r.needs_review, r.review_reason, r.status, r.latency_ms
            FROM triage_results r
            JOIN tickets t ON t.ticket_id = r.ticket_id
            WHERE r.status = 'pending_review'
        """
        params: list[Any] = []
        if reason:
            query += " AND r.review_reason = ?"
            params.append(reason)
        query += " ORDER BY r.created_at ASC LIMIT ?"
        params.append(limit)

        with self.db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def record_review_decision(
        self,
        review_row: dict[str, Any],
        new_status: str,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO reviews (
                    review_id, ticket_id, result_id,
                    original_category, original_severity, original_component, original_summary,
                    corrected_category, corrected_severity, corrected_component, corrected_summary,
                    reviewer, was_modified, approved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    review_row["review_id"],
                    review_row["ticket_id"],
                    review_row["result_id"],
                    review_row["original_category"],
                    review_row["original_severity"],
                    review_row["original_component"],
                    review_row["original_summary"],
                    review_row["corrected_category"],
                    review_row["corrected_severity"],
                    review_row["corrected_component"],
                    review_row["corrected_summary"],
                    review_row["reviewer"],
                    int(bool(review_row["was_modified"])),
                    review_row["approved_at"],
                ),
            )
            conn.execute(
                """
                UPDATE triage_results
                SET category = ?, severity = ?, component = ?, summary = ?,
                    needs_review = 0, status = ?
                WHERE result_id = ?
                """,
                (
                    review_row["corrected_category"],
                    review_row["corrected_severity"],
                    review_row["corrected_component"],
                    review_row["corrected_summary"],
                    new_status,
                    review_row["result_id"],
                ),
            )

    def delete_ticket(self, ticket_id: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM tickets WHERE ticket_id = ?", (ticket_id,))
            return cur.rowcount > 0

    def fetch_dashboard_aggregates(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM triage_results GROUP BY status"
            ).fetchall()
            severity_rows = conn.execute(
                "SELECT severity, COUNT(*) AS cnt FROM triage_results GROUP BY severity"
            ).fetchall()
            category_rows = conn.execute(
                "SELECT category, COUNT(*) AS cnt FROM triage_results GROUP BY category"
            ).fetchall()
            model_rows = conn.execute(
                "SELECT model_version, COUNT(*) AS cnt FROM triage_results GROUP BY model_version"
            ).fetchall()
            reason_rows = conn.execute(
                """
                SELECT review_reason, COUNT(*) AS cnt
                FROM triage_results
                WHERE review_reason IS NOT NULL
                GROUP BY review_reason
                """
            ).fetchall()
            lat_rows = conn.execute(
                "SELECT latency_ms FROM triage_results ORDER BY latency_ms ASC"
            ).fetchall()
            review_stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_reviews,
                    COALESCE(SUM(was_modified), 0) AS modified_reviews
                FROM reviews
                """
            ).fetchone()

        return {
            "status_counts": {r["status"]: r["cnt"] for r in status_rows},
            "severity_counts": {r["severity"]: r["cnt"] for r in severity_rows},
            "category_counts": {r["category"]: r["cnt"] for r in category_rows},
            "model_counts": {r["model_version"]: r["cnt"] for r in model_rows},
            "review_reason_counts": {r["review_reason"]: r["cnt"] for r in reason_rows},
            "latencies": [float(r["latency_ms"]) for r in lat_rows],
            "total_reviews": int(review_stats["total_reviews"]) if review_stats else 0,
            "modified_reviews": int(review_stats["modified_reviews"]) if review_stats else 0,
        }

    def create_batch_job(self, job: dict[str, Any]) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO batch_jobs (
                    batch_id, status, total_rows, processed_rows,
                    succeeded_rows, failed_rows, deduplicated_rows,
                    attempts, error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job["batch_id"],
                    job["status"],
                    int(job["total_rows"]),
                    int(job["processed_rows"]),
                    int(job["succeeded_rows"]),
                    int(job["failed_rows"]),
                    int(job["deduplicated_rows"]),
                    int(job["attempts"]),
                    job.get("error_message"),
                    job["created_at"],
                    job["updated_at"],
                ),
            )

    def update_batch_job(self, batch_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {
            "status",
            "processed_rows",
            "succeeded_rows",
            "failed_rows",
            "deduplicated_rows",
            "attempts",
            "error_message",
            "updated_at",
        }
        assignments = []
        values = []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(f"Disallowed batch_jobs column: {k}")
            assignments.append(f"{k} = ?")
            values.append(v)
        values.append(batch_id)
        sql = f"UPDATE batch_jobs SET {', '.join(assignments)} WHERE batch_id = ?"
        with self.db.connect() as conn:
            conn.execute(sql, values)

    def get_batch_job(self, batch_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM batch_jobs WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def list_batch_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM batch_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def fetch_recent_results_for_monitoring(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    r.category, r.severity, r.latency_ms, r.needs_review,
                    r.review_reason, r.status, t.prompt_injection_detected
                FROM triage_results r
                JOIN tickets t ON t.ticket_id = r.ticket_id
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

