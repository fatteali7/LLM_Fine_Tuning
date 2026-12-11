"""Triage, ticket retrieval/deletion, and model switching routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from triage_app.api.auth import require_reviewer
from triage_app.api.deps import get_registry, get_review_service, get_triage_service
from triage_app.api.rate_limit import rate_limit_dependency
from triage_app.api.schemas import (
    ModelsInfoResponse,
    ModelSwitchRequest,
    TriageRequest,
    TriageResponse,
)
from triage_app.models.registry import ModelRegistry
from triage_app.services.review_service import ReviewService
from triage_app.services.triage_service import TriageService

router = APIRouter(prefix="/api", tags=["triage"])


@router.post(
    "/triage",
    response_model=TriageResponse,
    dependencies=[Depends(rate_limit_dependency)],
)
def triage_single_ticket(
    payload: TriageRequest,
    triage_svc: TriageService = Depends(get_triage_service),
) -> dict:
    try:
        return triage_svc.triage_ticket(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/tickets/{ticket_id}", response_model=TriageResponse)
def get_ticket(
    ticket_id: str,
    triage_svc: TriageService = Depends(get_triage_service),
) -> dict:
    detail = triage_svc.repo.get_ticket_detail(ticket_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return {
        "ticket_id": detail["ticket_id"],
        "result_id": detail["result_id"],
        "scrubbed_text": detail["scrubbed_text"],
        "category": detail["category"],
        "severity": detail["severity"],
        "component": detail["component"],
        "summary": detail["summary"],
        "confidence": detail["confidence"],
        "model_version": detail["model_version"],
        "raw_json_valid": bool(detail["raw_json_valid"]),
        "needs_review": bool(detail["needs_review"]),
        "review_reason": detail["review_reason"],
        "status": detail["status"],
        "latency_ms": detail["latency_ms"],
        "pii_redactions": detail["pii_redactions"],
        "prompt_injection_detected": bool(detail["prompt_injection_detected"]),
        "created_at": detail["result_created_at"],
    }


@router.delete("/tickets/{ticket_id}", status_code=status.HTTP_200_OK)
def delete_ticket(
    ticket_id: str,
    _reviewer: str = Depends(require_reviewer),
    review_svc: ReviewService = Depends(get_review_service),
) -> dict[str, str]:
    deleted = review_svc.delete_ticket(ticket_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return {"deleted": ticket_id}


@router.get("/models", response_model=ModelsInfoResponse)
def list_models(registry: ModelRegistry = Depends(get_registry)) -> ModelsInfoResponse:
    return ModelsInfoResponse(
        active_version=registry.active_version,
        available_versions=registry.available_versions,
    )


@router.post("/models/switch", response_model=ModelsInfoResponse)
def switch_model(
    payload: ModelSwitchRequest,
    _reviewer: str = Depends(require_reviewer),
    registry: ModelRegistry = Depends(get_registry),
) -> ModelsInfoResponse:
    try:
        registry.switch_version(payload.model_version)
    except (KeyError, FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ModelsInfoResponse(
        active_version=registry.active_version,
        available_versions=registry.available_versions,
    )


@router.post("/models/rollback", response_model=ModelsInfoResponse)
def rollback_model(
    _reviewer: str = Depends(require_reviewer),
    registry: ModelRegistry = Depends(get_registry),
) -> ModelsInfoResponse:
    try:
        registry.rollback()
    except (KeyError, FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ModelsInfoResponse(
        active_version=registry.active_version,
        available_versions=registry.available_versions,
    )

