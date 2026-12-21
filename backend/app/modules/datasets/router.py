from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select

from app.core.audit import audit_from_ctx
from app.core.config import get_settings
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.errors import ValidationAppError
from app.core.pagination import Page
from app.core.permissions import Permission
from app.models import Dataset, DatasetVersion
from app.modules.datasets.parsing import DatasetParseError, normalize_record, parse_file
from app.modules.datasets.schemas import (
    DatasetCreate,
    DatasetDetail,
    DatasetOut,
    DatasetUpdate,
    ImportReport,
    NewVersionRequest,
    RecordOut,
    RowError,
    VersionOut,
)
from app.modules.datasets.service import DatasetService, record_out, version_out

router = APIRouter(prefix="/datasets", tags=["datasets"])

Write = Annotated[ProjectContext, Depends(require(Permission.DATASETS_WRITE))]

ALLOWED_EXTENSIONS = (".csv", ".json", ".jsonl", ".ndjson")


async def _dataset_out(db: DbSession, ds: Dataset) -> DatasetOut:
    latest = None
    if ds.latest_version_number:
        latest = await db.scalar(
            select(DatasetVersion).where(DatasetVersion.dataset_id == ds.id, DatasetVersion.version_number == ds.latest_version_number)
        )
    return DatasetOut(
        id=ds.id, name=ds.name, description=ds.description, tags=ds.tags or [], latest_version_number=ds.latest_version_number,
        latest_version_id=latest.id if latest else None, record_count=latest.record_count if latest else 0,
        valid_count=latest.valid_count if latest else 0, created_at=ds.created_at, updated_at=ds.updated_at,
    )


async def _detail(db: DbSession, svc: DatasetService, ds: Dataset) -> DatasetDetail:
    base = await _dataset_out(db, ds)
    versions = [version_out(v, e) for v, e in await svc.versions(ds)]
    return DatasetDetail(**base.model_dump(), versions=versions, stats=versions[0].stats if versions else {})


@router.get("", response_model=list[DatasetOut])
async def list_datasets(ctx: ProjectCtx, db: DbSession, q: str | None = None) -> list[DatasetOut]:
    stmt = select(Dataset).where(Dataset.project_id == ctx.project_id).order_by(Dataset.updated_at.desc())
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Dataset.name).like(like), func.lower(Dataset.description).like(like)))
    return [await _dataset_out(db, d) for d in (await db.scalars(stmt)).all()]


@router.post("", response_model=DatasetDetail, status_code=201)
async def create_dataset(body: DatasetCreate, ctx: Write, db: DbSession) -> DatasetDetail:
    svc = DatasetService(db)
    ds = await svc.create(ctx.project_id, ctx.principal.user_id, body.name, body.description, body.tags)
    records = [normalize_record(r.model_dump(), i) for i, r in enumerate(body.records)]
    await svc.add_version(ds, ctx.principal.user_id, records, "manual", "Initial version")
    audit_from_ctx(db, ctx, "dataset.create", "dataset", ds.id, name=ds.name, records=len(records))
    await db.commit()
    return await _detail(db, svc, ds)


@router.post("/import", response_model=ImportReport)
async def import_dataset(
    ctx: Write,
    db: DbSession,
    file: Annotated[UploadFile, File(description=".csv, .json or .jsonl, UTF-8")],
    dataset_id: Annotated[uuid.UUID | None, Form()] = None,
    name: Annotated[str | None, Form(max_length=160)] = None,
    description: Annotated[str, Form(max_length=5000)] = "",
    skip_invalid: Annotated[bool, Form()] = False,
    dry_run: Annotated[bool, Form()] = False,
) -> ImportReport:
    filename = file.filename or ""
    if not filename.lower().endswith(ALLOWED_EXTENSIONS):
        raise ValidationAppError(f"Unsupported file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}", code="unsupported_file")
    limit = get_settings().max_upload_bytes
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise ValidationAppError(f"File exceeds {limit // (1024 * 1024)} MB limit", code="file_too_large")
    if not dataset_id and not name:
        raise ValidationAppError("Provide dataset_id (new version) or name (new dataset)")
    try:
        records = parse_file(content, filename)
    except DatasetParseError as exc:
        raise ValidationAppError(str(exc), code="parse_error") from exc
    if not records:
        raise ValidationAppError("File contains no records")
    row_errors = [RowError(row=r.index + 1, errors=r.errors) for r in records if r.errors]
    kept = [r for r in records if r.is_valid] if skip_invalid else records
    for i, r in enumerate(kept):
        r.index = i
    from app.modules.datasets.parsing import compute_stats

    stats = compute_stats(kept)
    report = ImportReport(
        dataset_id=dataset_id, version=None, dry_run=dry_run, total_rows=len(records), valid_rows=len(records) - len(row_errors),
        invalid_rows=len(row_errors), row_errors=row_errors[:500], stats=stats,
    )
    if dry_run:
        return report
    if not kept:
        raise ValidationAppError("No valid rows to import", details=[e.model_dump() for e in row_errors[:50]])
    svc = DatasetService(db)
    if dataset_id:
        ds = await svc.get(ctx.project_id, dataset_id)
    else:
        ds = await svc.create(ctx.project_id, ctx.principal.user_id, name or filename, description, [])
    fmt = filename.rsplit(".", 1)[-1].lower()
    version = await svc.add_version(ds, ctx.principal.user_id, kept, f"import:{fmt}", f"Imported {filename}")
    audit_from_ctx(db, ctx, "dataset.import", "dataset", ds.id, file=filename, rows=len(kept), invalid=len(row_errors))
    await db.commit()
    report.dataset_id = ds.id
    report.version = version_out(version)
    return report


@router.get("/{dataset_id}", response_model=DatasetDetail)
async def get_dataset(dataset_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> DatasetDetail:
    svc = DatasetService(db)
    return await _detail(db, svc, await svc.get(ctx.project_id, dataset_id))


@router.patch("/{dataset_id}", response_model=DatasetDetail)
async def update_dataset(dataset_id: uuid.UUID, body: DatasetUpdate, ctx: Write, db: DbSession) -> DatasetDetail:
    svc = DatasetService(db)
    ds = await svc.get(ctx.project_id, dataset_id)
    if body.name is not None:
        ds.name = body.name
    if body.description is not None:
        ds.description = body.description
    if body.tags is not None:
        ds.tags = sorted(set(body.tags))
    await db.commit()
    return await _detail(db, svc, ds)


@router.delete("/{dataset_id}", status_code=204)
async def delete_dataset(dataset_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> Response:
    ctx.require(Permission.DATASETS_DELETE)
    ds = await DatasetService(db).get(ctx.project_id, dataset_id)
    from app.models import EvaluationRun

    in_use = await db.scalar(
        select(func.count(EvaluationRun.id)).join(DatasetVersion, DatasetVersion.id == EvaluationRun.dataset_version_id).where(DatasetVersion.dataset_id == ds.id)
    )
    if in_use:
        raise ValidationAppError(f"Dataset is referenced by {in_use} evaluation run(s); delete those runs first", code="in_use")
    audit_from_ctx(db, ctx, "dataset.delete", "dataset", ds.id, name=ds.name)
    await db.delete(ds)
    await db.commit()
    return Response(status_code=204)


@router.get("/{dataset_id}/versions", response_model=list[VersionOut])
async def list_versions(dataset_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> list[VersionOut]:
    svc = DatasetService(db)
    return [version_out(v, e) for v, e in await svc.versions(await svc.get(ctx.project_id, dataset_id))]


@router.post("/{dataset_id}/versions", response_model=VersionOut, status_code=201)
async def create_version(dataset_id: uuid.UUID, body: NewVersionRequest, ctx: Write, db: DbSession) -> VersionOut:
    svc = DatasetService(db)
    ds = await svc.get(ctx.project_id, dataset_id)
    v = await svc.derive_version(ds, ctx.principal.user_id, body.base_version, [u.model_dump() for u in body.upserts], body.deletes, body.notes)
    audit_from_ctx(db, ctx, "dataset.version_create", "dataset_version", v.id, dataset=ds.name, version=v.version_number)
    await db.commit()
    return version_out(v)


@router.get("/{dataset_id}/records", response_model=Page[RecordOut])
async def list_records(
    dataset_id: uuid.UUID,
    ctx: ProjectCtx,
    db: DbSession,
    version: int | None = None,
    q: str | None = Query(None, max_length=200),
    valid: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
) -> Page[RecordOut]:
    svc = DatasetService(db)
    ds = await svc.get(ctx.project_id, dataset_id)
    if not ds.latest_version_number:
        return Page(items=[], total=0, page=page, page_size=page_size)
    v = await svc.get_version(ds, version)
    rows, total = await svc.page_records(v, q, valid, page, page_size)
    return Page(items=[record_out(r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/{dataset_id}/export")
async def export_dataset(
    dataset_id: uuid.UUID, ctx: ProjectCtx, db: DbSession, version: int | None = None, format: Literal["jsonl", "csv"] = "jsonl"
) -> StreamingResponse:
    svc = DatasetService(db)
    ds = await svc.get(ctx.project_id, dataset_id)
    v = await svc.get_version(ds, version)
    records = await svc.records(v)
    audit_from_ctx(db, ctx, "dataset.export", "dataset", ds.id, version=v.version_number, format=format)
    await db.commit()

    def row(r) -> dict:  # type: ignore[no-untyped-def]
        return {
            "id": r.record_key, "input": r.input, "expected_output": r.expected_output, "reference_context": r.reference_context or [],
            "reference_answer": r.reference_answer, "metadata": r.metadata_ or {}, "labels": r.labels or {},
        }

    if format == "jsonl":
        body = "\n".join(json.dumps(row(r), ensure_ascii=False) for r in records) + "\n"
        media = "application/x-ndjson"
    else:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=["id", "input", "expected_output", "reference_context", "reference_answer", "metadata", "labels"])
        w.writeheader()
        for r in records:
            d = row(r)
            w.writerow({**d, "input": d["input"] if isinstance(d["input"], str) else json.dumps(d["input"]),
                        "reference_context": json.dumps(d["reference_context"]), "metadata": json.dumps(d["metadata"]), "labels": json.dumps(d["labels"])})
        body = buf.getvalue()
        media = "text/csv"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return StreamingResponse(iter([body]), media_type=media, headers={"Content-Disposition": f'attachment; filename="{safe}-v{v.version_number}.{format}"'})
