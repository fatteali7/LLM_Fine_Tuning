"""Shared domain constants and data contracts."""

from dataclasses import dataclass

CATEGORIES: tuple[str, ...] = (
    "authentication",
    "billing",
    "performance",
    "bug",
    "other",
)

SEVERITIES: tuple[str, ...] = (
    "low",
    "medium",
    "high",
    "critical",
)

COMPONENTS: tuple[str, ...] = (
    "auth-service",
    "billing-portal",
    "payments-api",
    "api-gateway",
    "web-ui",
    "search-index",
    "database",
    "notifications",
    "mobile-app",
    "unknown",
)

REVIEW_REASONS: tuple[str, ...] = (
    "low_confidence",
    "invalid_output",
    "model_error",
    "manual_fallback",
)


@dataclass(frozen=True)
class TicketRecord:
    """Canonical representation of a labelled ticket (always PII-scrubbed)."""

    ticket_id: str
    group_id: str
    text: str
    category: str
    severity: str
    component: str
    summary: str
    has_prompt_injection: bool = False
    is_ambiguous: bool = False

    def validate(self) -> None:
        if not self.ticket_id or not self.group_id:
            raise ValueError("ticket_id and group_id must be non-empty")
        if not self.text.strip():
            raise ValueError("ticket text must be non-empty")
        if self.category not in CATEGORIES:
            raise ValueError(f"Invalid category: {self.category}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"Invalid severity: {self.severity}")
        if self.component not in COMPONENTS:
            raise ValueError(f"Invalid component: {self.component}")
        if not self.summary.strip():
            raise ValueError("summary must be non-empty")

