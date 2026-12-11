"""CSV batch upload and background job status routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status

from triage_app.api.deps import get_batch_service
from triage_app.api.rate_limit import rate_limit_dependency
from triage_app.api.schemas import BatchJobResponse
from triage_app.services.batch_service import BatchService

router = APIRouter(prefix="/api", tags=["batches"])


@router.post(
    "/batches",
    response_model=BatchJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit_dependency)],
)
async def upload_csv_batch(
    file: UploadFile = File(...),
    batch_svc: BatchService = Depends(get_batch_service),
) -> dict:
    # Read slightly beyond limit to reject oversized payloads safely.
    raw_bytes = await file.read(batch_svc.max_csv_bytes + 1)
    if len(raw_bytes) > batch_svc.max_csv_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"CSV file exceeds maximum size of {batch_svc.max_csv_bytes} bytes.",
        )
    try:
        return batch_svc.submit_csv(raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/batches", response_model=list[BatchJobResponse])
def list_batches(
    limit: int = Query(default=20, ge=1, le=100),
    batch_svc: BatchService = Depends(get_batch_service),
) -> list[dict]:
    return batch_svc.list_jobs(limit=limit)


@router.get("/batches/{batch_id}", response_model=BatchJobResponse)
def get_batch_status(
    batch_id: str,
    batch_svc: BatchService = Depends(get_batch_service),
) -> dict:
    job = batch_svc.get_job(batch_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch job not found")
    return job
