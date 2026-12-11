"""Human review queue and correction endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from triage_app.api.auth import require_reviewer
from triage_app.api.deps import get_review_service
from triage_app.api.schemas import (
    ReviewDecisionRequest,
    ReviewDecisionResponse,
    ReviewQueueItem,
)
from triage_app.services.review_service import ReviewService

router = APIRouter(prefix="/api", tags=["reviews"])


@router.get("/reviews", response_model=list[ReviewQueueItem])
def list_pending_reviews(
    limit: int = Query(default=50, ge=1, le=200),
    reason: str | None = Query(default=None),
    _reviewer: str = Depends(require_reviewer),
    review_svc: ReviewService = Depends(get_review_service),
) -> list[dict]:
    return review_svc.get_pending_queue(limit=limit, reason=reason)


@router.post("/reviews/{ticket_id}", response_model=ReviewDecisionResponse)
def approve_or_correct_review(
    ticket_id: str,
    payload: ReviewDecisionRequest,
    reviewer: str = Depends(require_reviewer),
    review_svc: ReviewService = Depends(get_review_service),
) -> dict:
    try:
        return review_svc.submit_review(
            ticket_id=ticket_id,
            category=payload.category,
            severity=payload.severity,
            component=payload.component,
            summary=payload.summary,
            reviewer=reviewer,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

