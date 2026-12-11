"""FastAPI dependency providers reading from application state."""

from __future__ import annotations

from fastapi import Request

from triage_app.config import Settings
from triage_app.models.registry import ModelRegistry
from triage_app.services.batch_service import BatchService
from triage_app.services.monitoring import MonitoringService
from triage_app.services.review_service import ReviewService
from triage_app.services.triage_service import TriageService


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_registry(request: Request) -> ModelRegistry:
    return request.app.state.registry


def get_triage_service(request: Request) -> TriageService:
    return request.app.state.triage_service


def get_review_service(request: Request) -> ReviewService:
    return request.app.state.review_service


def get_batch_service(request: Request) -> BatchService:
    return request.app.state.batch_service


def get_monitoring_service(request: Request) -> MonitoringService:
    return request.app.state.monitoring_service

