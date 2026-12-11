"""Pydantic request and response schemas for the triage REST API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class TriageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=10000)


class TriageResponse(BaseModel):
    ticket_id: str
    result_id: str
    scrubbed_text: str
    category: str
    severity: str
    component: str
    summary: str
    confidence: float
    model_version: str
    raw_json_valid: bool
    needs_review: bool
    review_reason: str | None = None
    status: str
    latency_ms: float
    pii_redactions: int
    prompt_injection_detected: bool
    created_at: str


class ReviewQueueItem(BaseModel):
    ticket_id: str
    result_id: str
    scrubbed_text: str
    category: str
    severity: str
    component: str
    summary: str
    confidence: float
    model_version: str
    raw_json_valid: bool
    review_reason: str | None = None
    pii_redactions: int
    prompt_injection_detected: bool
    ticket_created_at: str


class ReviewDecisionRequest(BaseModel):
    category: Literal["authentication", "billing", "performance", "bug", "other"]
    severity: Literal["low", "medium", "high", "critical"]
    component: Literal[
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
    ]
    summary: str = Field(..., min_length=1, max_length=200)


class ReviewDecisionResponse(BaseModel):
    review_id: str
    ticket_id: str
    status: str
    was_modified: bool
    category: str
    severity: str
    component: str
    summary: str
    approved_at: str


class ModelSwitchRequest(BaseModel):
    model_version: str = Field(..., min_length=1, max_length=64)


class ModelsInfoResponse(BaseModel):
    active_version: str
    available_versions: list[str]


class DashboardResponse(BaseModel):
    total_tickets: int
    approved_count: int
    pending_review_count: int
    corrected_count: int
    severity_mix: dict[str, int]
    category_mix: dict[str, int]
    model_counts: dict[str, int]
    review_reason_counts: dict[str, int]
    latency_mean_ms: float
    latency_p50_ms: float
    latency_p95_ms: float
    total_reviews: int
    correction_rate: float


class HealthResponse(BaseModel):
    status: str
    active_model_version: str
    is_placeholder: bool


class BatchJobResponse(BaseModel):
    batch_id: str
    status: str
    total_rows: int
    processed_rows: int
    succeeded_rows: int
    failed_rows: int
    deduplicated_rows: int
    attempts: int
    error_message: str | None = None
    created_at: str
    updated_at: str


class CategoryShift(BaseModel):
    baseline_pct: float
    current_pct: float
    delta_pct: float


class MonitoringResponse(BaseModel):
    window_count: int
    error_count: int
    error_rate: float
    review_count: int
    review_rate: float
    prompt_injection_count: int
    latency_p50_ms: float
    latency_p95_ms: float
    drift_status: str
    category_psi: float
    severity_psi: float
    max_category_shift: float
    category_shifts: dict[str, CategoryShift]


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class LoginResponse(BaseModel):
    username: str
    access_token: str
    token_type: str = "bearer"

