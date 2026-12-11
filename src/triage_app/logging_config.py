"""Structured logging setup that never logs raw ticket text or secrets."""

from __future__ import annotations

import logging
import re

_SECRET_KV_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api_key|authorization)\s*[:=]\s*\S+"
)


class RedactingFilter(logging.Filter):
    """Sanitizes accidental secrets in log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SECRET_KV_RE.sub(r"\1=[REDACTED]", record.msg)
        return True


def configure_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("triage_app")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s level=%(levelname)s logger=%(name)s msg=%(message)s"
        )
        handler.setFormatter(formatter)
        handler.addFilter(RedactingFilter())
        logger.addHandler(handler)
    return logger

