"""Dashboard metrics and health check routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from triage_app.api.deps import get_monitoring_service, get_registry, get_review_service
from triage_app.api.schemas import DashboardResponse, HealthResponse, MonitoringResponse
from triage_app.models.registry import ModelRegistry
from triage_app.services.monitoring import MonitoringService
from triage_app.services.review_service import ReviewService

router = APIRouter(tags=["dashboard"])


@router.get("/health", response_model=HealthResponse)
def health(registry: ModelRegistry = Depends(get_registry)) -> HealthResponse:
    is_placeholder = False
    try:
        is_placeholder = registry.get_model().is_placeholder
    except Exception:
        is_placeholder = False
    return HealthResponse(
        status="ok",
        active_model_version=registry.active_version,
        is_placeholder=is_placeholder,
    )


@router.get("/api/dashboard", response_model=DashboardResponse)
def dashboard_metrics(
    review_svc: ReviewService = Depends(get_review_service),
) -> dict:
    return review_svc.get_dashboard_summary()


@router.get("/api/monitoring", response_model=MonitoringResponse)
def monitoring_metrics(
    mon_svc: MonitoringService = Depends(get_monitoring_service),
) -> dict:
    return mon_svc.get_monitoring_report()

