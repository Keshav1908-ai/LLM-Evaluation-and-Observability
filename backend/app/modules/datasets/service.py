from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import utcnow
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.models import Dataset, DatasetRecord, DatasetVersion, User
from app.modules.datasets.parsing import ParsedRecord, compute_stats, normalize_record
from app.modules.datasets.schemas import RecordOut, VersionOut


def record_out(r: DatasetRecord) -> RecordOut:
    return RecordOut(
        id=r.id, index=r.index, record_key=r.record_key, input=r.input, expected_output=r.expected_output,
        reference_context=r.reference_context or [], reference_answer=r.reference_answer, metadata=r.metadata_ or {},
        labels=r.labels or {}, is_valid=r.is_valid, validation_errors=r.validation_errors or [],
    )


def version_out(v: DatasetVersion, email: str | None = None) -> VersionOut:
    return VersionOut(
        id=v.id, version_number=v.version_number, record_count=v.record_count, valid_count=v.valid_count, stats=v.stats or {},
        source=v.source, notes=v.notes, created_by_email=email, created_at=v.created_at,
    )


def _to_parsed(r: DatasetRecord, index: int) -> ParsedRecord:
    return ParsedRecord(
        index=index, record_key=r.record_key, input=r.input, expected_output=r.expected_output,
        reference_context=list(r.reference_context or []), reference_answer=r.reference_answer,
        metadata=dict(r.metadata_ or {}), labels=dict(r.labels or {}), errors=list(r.validation_errors or []),
    )


class DatasetService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, project_id: uuid.UUID, dataset_id: uuid.UUID) -> Dataset:
        ds = await self.db.get(Dataset, dataset_id)
        if ds is None or ds.project_id != project_id:
            raise NotFoundError("Dataset not found")
        return ds

    async def get_version(self, dataset: Dataset, number: int | None = None) -> DatasetVersion:
        number = number or dataset.latest_version_number
        v = await self.db.scalar(
            select(DatasetVersion).where(DatasetVersion.dataset_id == dataset.id, DatasetVersion.version_number == number)
        )
        if v is None:
            raise NotFoundError(f"Dataset version {number} not found")
        return v

    async def version_by_id(self, project_id: uuid.UUID, version_id: uuid.UUID) -> tuple[Dataset, DatasetVersion]:
        v = await self.db.get(DatasetVersion, version_id)
        if v is None:
            raise NotFoundError("Dataset version not found")
        ds = await self.get(project_id, v.dataset_id)
        return ds, v

    async def create(self, project_id: uuid.UUID, actor: uuid.UUID | None, name: str, description: str, tags: list[str]) -> Dataset:
        if await self.db.scalar(select(Dataset.id).where(Dataset.project_id == project_id, Dataset.name == name)):
            raise ConflictError("A dataset with this name already exists")
        ds = Dataset(project_id=project_id, name=name, description=description, tags=sorted(set(tags)), created_by=actor)
        self.db.add(ds)
        await self.db.flush()
        return ds

    async def add_version(
        self, dataset: Dataset, actor: uuid.UUID | None, records: list[ParsedRecord], source: str, notes: str = "",
        parent: DatasetVersion | None = None,
    ) -> DatasetVersion:
        stats = compute_stats(records)
        number = dataset.latest_version_number + 1
        version = DatasetVersion(
            dataset_id=dataset.id, version_number=number, record_count=stats["total"], valid_count=stats["valid"],
            stats=stats, source=source, notes=notes, parent_version_id=parent.id if parent else None, created_by=actor,
        )
        self.db.add(version)
        await self.db.flush()
        self.db.add_all(
            [
                DatasetRecord(
                    dataset_version_id=version.id, index=i, record_key=r.record_key, input=r.input,
                    expected_output=r.expected_output, reference_context=r.reference_context, reference_answer=r.reference_answer,
                    metadata_=r.metadata, labels=r.labels, is_valid=r.is_valid, validation_errors=r.errors,
                )
                for i, r in enumerate(records)
            ]
        )
        dataset.latest_version_number = number
        dataset.updated_at = utcnow()
        return version

    async def records(self, version: DatasetVersion) -> list[DatasetRecord]:
        return list(
            (await self.db.scalars(select(DatasetRecord).where(DatasetRecord.dataset_version_id == version.id).order_by(DatasetRecord.index))).all()
        )

    async def page_records(
        self, version: DatasetVersion, q: str | None, valid: bool | None, page: int, page_size: int
    ) -> tuple[list[DatasetRecord], int]:
        stmt = select(DatasetRecord).where(DatasetRecord.dataset_version_id == version.id)
        if valid is not None:
            stmt = stmt.where(DatasetRecord.is_valid.is_(valid))
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(cast(DatasetRecord.input, String)).like(like),
                    func.lower(func.coalesce(DatasetRecord.expected_output, "")).like(like),
                    DatasetRecord.record_key == q,
                )
            )
        total = await self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await self.db.scalars(stmt.order_by(DatasetRecord.index).offset((page - 1) * page_size).limit(page_size))).all()
        return list(rows), total

    async def derive_version(
        self, dataset: Dataset, actor: uuid.UUID | None, base_number: int | None, upserts: list[dict[str, Any]], deletes: list[uuid.UUID], notes: str
    ) -> DatasetVersion:
        """Copy-on-write: new version = base records − deletes, with upserts replacing/adding records."""
        base = await self.get_version(dataset, base_number)
        current = await self.records(base)
        by_id = {r.id: r for r in current}
        unknown = [str(d) for d in deletes if d not in by_id]
        if unknown:
            raise ValidationAppError("Records to delete are not part of the base version", details=unknown)
        replace: dict[uuid.UUID, dict[str, Any]] = {}
        additions: list[dict[str, Any]] = []
        for u in upserts:
            rid = u.pop("record_id", None)
            if rid is not None:
                if rid not in by_id:
                    raise ValidationAppError(f"Record {rid} is not part of the base version")
                u.setdefault("id", by_id[rid].record_key)
                replace[rid] = u
            else:
                additions.append(u)
        out: list[ParsedRecord] = []
        delete_set = set(deletes)
        for r in current:
            if r.id in delete_set:
                continue
            if r.id in replace:
                out.append(normalize_record(replace[r.id], len(out)))
            else:
                out.append(_to_parsed(r, len(out)))
        for a in additions:
            out.append(normalize_record(a, len(out)))
        if not upserts and not deletes:
            raise ValidationAppError("No changes supplied")
        return await self.add_version(dataset, actor, out, "edit", notes, parent=base)

    async def versions(self, dataset: Dataset) -> list[tuple[DatasetVersion, str | None]]:
        return list(
            (
                await self.db.execute(
                    select(DatasetVersion, User.email)
                    .outerjoin(User, User.id == DatasetVersion.created_by)
                    .where(DatasetVersion.dataset_id == dataset.id)
                    .order_by(DatasetVersion.version_number.desc())
                )
            ).all()
        )
