"""FastAPI application factory and lifespan wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from triage_app.api.rate_limit import SlidingWindowRateLimiter
from triage_app.api.routes_auth import router as auth_router
from triage_app.api.routes_batch import router as batch_router
from triage_app.api.routes_dashboard import router as dashboard_router
from triage_app.api.routes_review import router as review_router
from triage_app.api.routes_triage import router as triage_router
from triage_app.api.routes_ui import STATIC_DIR
from triage_app.api.routes_ui import router as ui_router
from triage_app.config import Settings
from triage_app.db.database import Database
from triage_app.db.repositories import TriageRepository
from triage_app.logging_config import configure_logging
from triage_app.models.registry import ModelRegistry
from triage_app.services.batch_service import BatchService
from triage_app.services.monitoring import MonitoringService
from triage_app.services.review_service import ReviewService
from triage_app.services.triage_service import TriageService


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    configure_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        db = Database(cfg.database_url)
        db.init_schema()
        repo = TriageRepository(db)
        registry = ModelRegistry(
            cfg.models_config_path,
            active_version_override=cfg.active_model_version,
        )

        triage_svc = TriageService(
            repo=repo,
            registry=registry,
            max_ticket_chars=cfg.max_ticket_chars,
            model_timeout_seconds=cfg.model_timeout_seconds,
        )
        review_svc = ReviewService(repo=repo)
        batch_svc = BatchService(
            repo=repo,
            triage_service=triage_svc,
            max_csv_bytes=cfg.max_csv_bytes,
            max_csv_rows=cfg.max_csv_rows,
        )
        monitoring_svc = MonitoringService(repo=repo)
        rate_limiter = SlidingWindowRateLimiter(max_requests_per_minute=cfg.rate_limit_per_minute)

        app_instance.state.settings = cfg
        app_instance.state.db = db
        app_instance.state.repo = repo
        app_instance.state.registry = registry
        app_instance.state.triage_service = triage_svc
        app_instance.state.review_service = review_svc
        app_instance.state.batch_service = batch_svc
        app_instance.state.monitoring_service = monitoring_svc
        app_instance.state.rate_limiter = rate_limiter
        try:
            yield
        finally:
            batch_svc.shutdown()
            triage_svc.shutdown()

    app_instance = FastAPI(
        title="Support Ticket Triage System",
        version="0.1.0",
        lifespan=lifespan,
    )
    app_instance.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app_instance.include_router(ui_router)
    app_instance.include_router(auth_router)
    app_instance.include_router(dashboard_router)
    app_instance.include_router(triage_router)
    app_instance.include_router(review_router)
    app_instance.include_router(batch_router)
    return app_instance


app = create_app()
