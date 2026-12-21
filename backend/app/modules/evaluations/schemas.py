from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TargetIn(BaseModel):
    provider_connection_id: uuid.UUID
    model: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=120)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=64_000)


class MetricIn(BaseModel):
    name: str = Field(max_length=80)
    params: dict[str, Any] = {}
    threshold: float | None = Field(default=None, ge=0, le=1)
    weight: float | None = Field(default=None, ge=0, le=100, description="Only used for an explicit weighted score")


class JudgeIn(BaseModel):
    provider_connection_id: uuid.UUID
    model: str | None = Field(default=None, max_length=200)
    criteria: str | None = Field(default=None, max_length=5000)


class RegressionConfig(BaseModel):
    absolute: float = Field(default=0.05, ge=0, le=1)
    percentage: float = Field(default=10.0, ge=0, le=100)
    metrics: list[str] | None = None


class EvaluationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    dataset_id: uuid.UUID
    dataset_version: int | None = Field(default=None, description="Defaults to latest")
    prompt_version_ids: list[uuid.UUID] = Field(default=[], max_length=6, description="Empty: record input is sent as the user message")
    targets: list[TargetIn] = Field(min_length=1, max_length=6)
    metrics: list[MetricIn] = Field(min_length=1, max_length=30)
    judge: JudgeIn | None = None
    concurrency: int = Field(default=4, ge=1, le=16)
    max_records: int | None = Field(default=None, ge=1, le=100_000)
    baseline_run_id: uuid.UUID | None = None
    regression: RegressionConfig = RegressionConfig()
    experiment_id: uuid.UUID | None = None


class EvaluationOut(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    experiment_id: uuid.UUID | None
    dataset_id: uuid.UUID | None
    dataset_name: str | None
    dataset_version: int | None
    prompt_version_id: uuid.UUID | None
    variants: list[dict[str, Any]]
    metrics: list[dict[str, Any]]
    total_items: int
    completed_items: int
    failed_items: int
    is_simulated: bool
    baseline_run_id: uuid.UUID | None
    regressed: bool | None
    headline: dict[str, Any] | None
    created_by_email: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    error: str | None


class EvaluationDetail(EvaluationOut):
    configuration: dict[str, Any]
    summary: dict[str, Any]
    regression: dict[str, Any] | None


class ProgressOut(BaseModel):
    status: str
    total: int
    completed: int
    failed: int
    pending: int
    percent: float
    elapsed_seconds: float | None
    eta_seconds: float | None


class ResultOut(BaseModel):
    id: uuid.UUID
    dataset_record_id: uuid.UUID
    record_index: int
    record_key: str
    input: Any
    expected_output: str | None
    reference_context: list[str]
    variant_key: str
    variant_label: str | None
    provider: str
    model_identifier: str
    actual_output: str | None
    metric_results: dict[str, Any]
    weighted_score: float | None
    execution_latency_ms: int | None
    time_to_first_token_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost: float | None
    status: str
    error_details: dict[str, Any] | None
    rendered_messages: list[dict[str, str]] | None = None
