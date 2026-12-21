from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class RecordIn(BaseModel):
    id: str | None = Field(default=None, max_length=64, description="Optional stable key")
    input: Any
    expected_output: str | None = None
    reference_context: list[str] = []
    reference_answer: str | None = None
    metadata: dict[str, Any] = {}
    labels: dict[str, Any] = {}


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default=[], max_length=20)
    records: list[RecordIn] = Field(default=[], max_length=10_000)


class DatasetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = None


class VersionOut(BaseModel):
    id: uuid.UUID
    version_number: int
    record_count: int
    valid_count: int
    stats: dict[str, Any]
    source: str
    notes: str
    created_by_email: str | None
    created_at: datetime


class DatasetOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    tags: list[str]
    latest_version_number: int
    latest_version_id: uuid.UUID | None
    record_count: int
    valid_count: int
    created_at: datetime
    updated_at: datetime


class DatasetDetail(DatasetOut):
    versions: list[VersionOut]
    stats: dict[str, Any]


class RecordOut(BaseModel):
    id: uuid.UUID
    index: int
    record_key: str
    input: Any
    expected_output: str | None
    reference_context: list[str]
    reference_answer: str | None
    metadata: dict[str, Any]
    labels: dict[str, Any]
    is_valid: bool
    validation_errors: list[str]


class RowError(BaseModel):
    row: int
    errors: list[str]


class ImportReport(BaseModel):
    dataset_id: uuid.UUID | None
    version: VersionOut | None
    dry_run: bool
    total_rows: int
    valid_rows: int
    invalid_rows: int
    row_errors: list[RowError]
    stats: dict[str, Any]


class RecordUpsert(RecordIn):
    record_id: uuid.UUID | None = Field(default=None, description="Existing record (in base version) to replace")


class NewVersionRequest(BaseModel):
    base_version: int | None = Field(default=None, description="Defaults to latest")
    upserts: list[RecordUpsert] = Field(default=[], max_length=10_000)
    deletes: list[uuid.UUID] = Field(default=[], max_length=10_000)
    notes: str = Field(default="", max_length=2000)
