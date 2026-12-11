"""Application configuration loaded from environment variables."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    database_url: Path = Path("data/triage.db")

    models_config_path: Path = Path("config/models.yaml")
    active_model_version: str = ""
    model_timeout_seconds: float = 10.0

    reviewer_username: str = "reviewer"
    reviewer_password: str = "change-me-in-prod"
    session_secret: str = "change-me-random-secret-key"

    max_ticket_chars: int = 4000
    max_csv_bytes: int = 2_097_152
    max_csv_rows: int = 500
    rate_limit_per_minute: int = 60

