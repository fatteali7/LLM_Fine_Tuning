"""Deterministic PII scrubber applied before processing, storage, or logging."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ScrubResult:
    """Result of scrubbing PII from text without retaining raw sensitive values."""

    scrubbed_text: str
    redaction_counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_redactions(self) -> int:
        return sum(self.redaction_counts.values())


# Ordered from most specific/structured secrets to general identifiers.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # JWTs
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    # Common API key / token prefixes
    re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|glpat)_[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    # Bearer headers
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{12,}=*"),
    # Explicit key/token/password assignments (preserve key name, redact value)
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd)"
        r"(\s*[:=]\s*)([^\s,;'\"]{4,})"
    ),
)

_CARD_PATTERN = re.compile(
    r"\b(?:\d{4}[-\s]?){3}\d{4}\b|\b\d{13,19}\b"
)

_EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

_IPV4_PATTERN = re.compile(
    r"(?<![vV\d.])"
    r"(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
    r"(?!(?:\.\d|\d))"
)

_IPV6_PATTERN = re.compile(
    r"\b(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{1,4}\b"
)

_PHONE_PATTERN = re.compile(
    r"(?<!\w)(?:"
    r"\+\d{1,3}[-.\s]?(?:\(\d{2,4}\)|\d{2,4})[-.\s]?\d{3,4}[-.\s]?\d{3,4}"
    r"|"
    r"\(\d{3}\)[-.\s]?\d{3}[-.\s]?\d{4}"
    r"|"
    r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b"
    r")"
)

_SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_ID_PATTERN = re.compile(
    r"\b(?:acct|usr|cust|user|tenant)_[A-Za-z0-9]{4,}\b"
    r"|(?i:\b(?:account|customer)\s*(?:id|#|:)\s*[A-Za-z0-9-]{4,}\b)"
)

_NAME_LINE_PATTERN = re.compile(
    r"(?im)^((?:name|full\s*name|reporter|customer|from|signed|regards|thanks|best)"
    r"\s*[:,-]\s*)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s*$"
)
_NON_NAME_WORDS = frozenset({
    "getting", "seeing", "unable", "having", "locked", "blocked", "trying",
    "experiencing", "running", "using", "still", "facing", "receiving",
    "waiting", "looking", "asking", "writing", "reporting", "getting",
    "stuck", "logged", "charged", "redirected", "getting", "testing",
})

_INTRO_NAME_PATTERN = re.compile(
    r"\b((?i:hi|hello|hey)[,!\s]+I(?:'m| am)\s+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)"
    r"|\b(I(?:'m| am)\s+)([A-Z][a-z]+\s+[A-Z][a-z]+)(?=[.,!\s]|$)"
)


def _scrub_intro_names(text: str, counts: dict[str, int]) -> str:
    def _repl(match: re.Match[str]) -> str:
        prefix = match.group(1) or match.group(3) or ""
        name = match.group(2) or match.group(4) or ""
        first_word = name.split()[0].lower()
        if first_word in _NON_NAME_WORDS:
            return match.group(0)
        counts["user"] = counts.get("user", 0) + 1
        return f"{prefix}[USER]"

    return _INTRO_NAME_PATTERN.sub(_repl, text)
_AT_HANDLE_PATTERN = re.compile(r"(?<![A-Za-z0-9._%+-])@[A-Za-z0-9_]{3,}\b")


def _sub_with_count(
    pattern: re.Pattern[str],
    repl: str | callable,
    text: str,
    key: str,
    counts: dict[str, int],
) -> str:
    text, n = pattern.subn(repl, text)
    if n:
        counts[key] = counts.get(key, 0) + n
    return text


def scrub_pii(text: str) -> ScrubResult:
    """Replace PII and secrets with deterministic placeholders.

    Applied before storage, model inference, or logging.
    """
    if not text:
        return ScrubResult(scrubbed_text="", redaction_counts={})

    counts: dict[str, int] = {}
    cleaned = text

    # 1. Secrets & credentials
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx == len(_SECRET_PATTERNS) - 1:
            cleaned = _sub_with_count(
                pat,
                lambda m: f"{m.group(1)}{m.group(2)}[SECRET]",
                cleaned,
                "secret",
                counts,
            )
        else:
            cleaned = _sub_with_count(pat, "[SECRET]", cleaned, "secret", counts)

    # 2. Emails (before @handle so domain part isn't confused)
    cleaned = _sub_with_count(_EMAIL_PATTERN, "[EMAIL]", cleaned, "email", counts)

    # 3. SSNs (before phone numbers)
    cleaned = _sub_with_count(_SSN_PATTERN, "[ID]", cleaned, "id", counts)

    # 4. Card numbers
    cleaned = _sub_with_count(_CARD_PATTERN, "[CARD]", cleaned, "card", counts)

    # 5. IP addresses
    cleaned = _sub_with_count(_IPV4_PATTERN, "[IP]", cleaned, "ip", counts)
    cleaned = _sub_with_count(_IPV6_PATTERN, "[IP]", cleaned, "ip", counts)

    # 6. Phone numbers
    cleaned = _sub_with_count(_PHONE_PATTERN, "[PHONE]", cleaned, "phone", counts)

    # 7. Account/user IDs
    cleaned = _sub_with_count(_ID_PATTERN, "[ID]", cleaned, "id", counts)

    # 8. Personal names & handles in explicit contexts
    cleaned = _sub_with_count(
        _NAME_LINE_PATTERN,
        lambda m: f"{m.group(1)}[USER]",
        cleaned,
        "user",
        counts,
    )
    cleaned = _scrub_intro_names(cleaned, counts)
    cleaned = _sub_with_count(_AT_HANDLE_PATTERN, "[USER]", cleaned, "user", counts)

    return ScrubResult(scrubbed_text=cleaned, redaction_counts=counts)
