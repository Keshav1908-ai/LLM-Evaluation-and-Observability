"""Alerts API.

GET  /alerts                      alert events (filter by status/severity)
POST /alerts                      create an alert rule
GET  /alerts/rules                list rules
PATCH/DELETE /alerts/rules/{id}   update / delete a rule
POST /alerts/rules/{id}/test      evaluate a rule now (dry run, returns observed value)
PATCH /alerts/{event_id}          set event status
POST /alerts/{event_id}/acknowledge | /resolve
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from app.core.audit import audit_from_ctx
from app.core.database import utcnow
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.errors import NotFoundError
from app.core.pagination import Page
from app.core.permissions import Permission
from app.models import AlertEvent, AlertRule, User
from app.modules.alerts.service import AlertService

router = APIRouter(prefix="/alerts", tags=["alerts"])

Write = Annotated[ProjectContext, Depends(require(Permission.ALERTS_WRITE))]
Ack = Annotated[ProjectContext, Depends(require(Permission.ALERTS_ACK))]

MetricLiteral = Literal["latency_p95", "latency_avg", "error_rate", "cost", "tokens", "eval_score", "provider_availability", "regression"]


class RuleConfig(BaseModel):
    environment: str | None = None
    model: str | None = None
    provider_connection_id: str | None = None
    metric_name: str | None = None
    experiment_id: str | None = None
    min_requests: int | None = Field(default=None, ge=1)
    auto_resolve: bool = True
    channels: list[Literal["in_app", "webhook", "email"]] = ["in_app"]


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    metric: MetricLiteral
    operator: Literal["gt", "gte", "lt", "lte"]
    threshold: float
    window_minutes: int = Field(default=60, ge=1, le=60 * 24 * 31)
    severity: Literal["info", "warning", "critical"] = "warning"
    enabled: bool = True
    cooldown_minutes: int = Field(default=30, ge=0, le=60 * 24 * 7)
    configuration: RuleConfig = RuleConfig()

    @model_validator(mode="after")
    def _check(self) -> RuleIn:
        if self.metric == "provider_availability" and not self.configuration.provider_connection_id:
            raise ValueError("provider_availability rules need configuration.provider_connection_id")
        if self.metric in ("error_rate", "eval_score") and not 0 <= self.threshold <= 1:
            raise ValueError("threshold must be between 0 and 1 for this metric")
        return self


class RulePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    operator: Literal["gt", "gte", "lt", "lte"] | None = None
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 31)
    severity: Literal["info", "warning", "critical"] | None = None
    enabled: bool | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0)
    configuration: RuleConfig | None = None


class RuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    metric: str
    operator: str
    threshold: float
    window_minutes: int
    severity: str
    enabled: bool
    cooldown_minutes: int
    configuration: dict[str, Any]
    last_evaluated_at: datetime | None
    last_observed_value: float | None
    created_at: datetime


class EventOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str
    metric: str
    severity: str
    status: str
    observed_value: float | None
    threshold: float
    operator: str
    message: str
    context: dict[str, Any]
    triggered_at: datetime
    acknowledged_at: datetime | None
    acknowledged_by_email: str | None
    resolved_at: datetime | None
    resolved_by_email: str | None
    is_demo: bool


class EventPatch(BaseModel):
    status: Literal["open", "acknowledged", "resolved"]


class TestOut(BaseModel):
    observed_value: float | None
    breached: bool
    context: dict[str, Any]


async def _event_out(db: DbSession, e: AlertEvent, rule: AlertRule) -> EventOut:
    async def email(uid: uuid.UUID | None) -> str | None:
        if uid is None:
            return None
        u = await db.get(User, uid)
        return u.email if u else None

    return EventOut(
        id=e.id, rule_id=rule.id, rule_name=rule.name, metric=rule.metric, severity=e.severity, status=e.status,
        observed_value=e.observed_value, threshold=e.threshold, operator=rule.operator, message=e.message, context=e.context or {},
        triggered_at=e.triggered_at, acknowledged_at=e.acknowledged_at, acknowledged_by_email=await email(e.acknowledged_by),
        resolved_at=e.resolved_at, resolved_by_email=await email(e.resolved_by), is_demo=e.is_demo,
    )


async def _rule(db: DbSession, project_id: uuid.UUID, rule_id: uuid.UUID) -> AlertRule:
    r = await db.get(AlertRule, rule_id)
    if r is None or r.project_id != project_id:
        raise NotFoundError("Alert rule not found")
    return r


async def _event(db: DbSession, project_id: uuid.UUID, event_id: uuid.UUID) -> tuple[AlertEvent, AlertRule]:
    e = await db.get(AlertEvent, event_id)
    if e is None or e.project_id != project_id:
        raise NotFoundError("Alert not found")
    rule = await db.get(AlertRule, e.alert_rule_id)
    assert rule is not None
    return e, rule


@router.get("", response_model=Page[EventOut])
async def list_events(
    ctx: ProjectCtx,
    db: DbSession,
    status: Annotated[list[str], Query()] = [],  # noqa: B006
    severity: Annotated[list[str], Query()] = [],  # noqa: B006
    rule_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> Page[EventOut]:
    stmt = select(AlertEvent, AlertRule).join(AlertRule, AlertRule.id == AlertEvent.alert_rule_id).where(AlertEvent.project_id == ctx.project_id)
    if status:
        stmt = stmt.where(AlertEvent.status.in_(status))
    if severity:
        stmt = stmt.where(AlertEvent.severity.in_(severity))
    if rule_id:
        stmt = stmt.where(AlertEvent.alert_rule_id == rule_id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (await db.execute(stmt.order_by(AlertEvent.triggered_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return Page(items=[await _event_out(db, e, r) for e, r in rows], total=total, page=page, page_size=page_size)


@router.get("/summary")
async def summary(ctx: ProjectCtx, db: DbSession) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(AlertEvent.status, AlertEvent.severity, func.count(AlertEvent.id))
            .where(AlertEvent.project_id == ctx.project_id)
            .group_by(AlertEvent.status, AlertEvent.severity)
        )
    ).all()
    out: dict[str, Any] = {"open": 0, "acknowledged": 0, "resolved": 0, "by_severity": {"info": 0, "warning": 0, "critical": 0}}
    for status, sev, n in rows:
        out[status] = out.get(status, 0) + n
        if status != "resolved":
            out["by_severity"][sev] = out["by_severity"].get(sev, 0) + n
    out["rules"] = await db.scalar(select(func.count(AlertRule.id)).where(AlertRule.project_id == ctx.project_id)) or 0
    return out


@router.post("", response_model=RuleOut, status_code=201)
async def create_rule(body: RuleIn, ctx: Write, db: DbSession) -> RuleOut:
    rule = AlertRule(project_id=ctx.project_id, created_by=ctx.principal.user_id, **body.model_dump(exclude={"configuration"}),
                     configuration=body.configuration.model_dump(exclude_none=True))
    db.add(rule)
    await db.flush()
    audit_from_ctx(db, ctx, "alert_rule.create", "alert_rule", rule.id, name=rule.name, metric=rule.metric)
    await db.commit()
    return RuleOut.model_validate(rule)


@router.get("/rules", response_model=list[RuleOut])
async def list_rules(ctx: ProjectCtx, db: DbSession) -> list[RuleOut]:
    rows = await db.scalars(select(AlertRule).where(AlertRule.project_id == ctx.project_id).order_by(AlertRule.created_at.desc()))
    return [RuleOut.model_validate(r) for r in rows]


@router.patch("/rules/{rule_id}", response_model=RuleOut)
async def update_rule(rule_id: uuid.UUID, body: RulePatch, ctx: Write, db: DbSession) -> RuleOut:
    rule = await _rule(db, ctx.project_id, rule_id)
    for k, v in body.model_dump(exclude_unset=True, exclude={"configuration"}).items():
        if v is not None:
            setattr(rule, k, v)
    if body.configuration is not None:
        rule.configuration = body.configuration.model_dump(exclude_none=True)
    audit_from_ctx(db, ctx, "alert_rule.update", "alert_rule", rule.id)
    await db.commit()
    return RuleOut.model_validate(rule)


@router.delete("/rules/{rule_id}", status_code=204)
async def delete_rule(rule_id: uuid.UUID, ctx: Write, db: DbSession) -> Response:
    rule = await _rule(db, ctx.project_id, rule_id)
    audit_from_ctx(db, ctx, "alert_rule.delete", "alert_rule", rule.id, name=rule.name)
    await db.delete(rule)
    await db.commit()
    return Response(status_code=204)


@router.post("/rules/{rule_id}/test", response_model=TestOut)
async def test_rule(rule_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> TestOut:
    from app.modules.alerts.service import breached

    ctx.require(Permission.PROJECT_READ)
    rule = await _rule(db, ctx.project_id, rule_id)
    value, context = await AlertService(db).observe(rule)
    return TestOut(observed_value=value, breached=breached(rule, value), context=context)


@router.post("/rules/{rule_id}/evaluate", response_model=EventOut | None)
async def evaluate_now(rule_id: uuid.UUID, ctx: Write, db: DbSession) -> EventOut | None:
    rule = await _rule(db, ctx.project_id, rule_id)
    event = await AlertService(db).evaluate_rule(rule)
    await db.commit()
    return await _event_out(db, event, rule) if event else None


async def _transition(db: DbSession, ctx: ProjectContext, event_id: uuid.UUID, status: str) -> EventOut:
    e, rule = await _event(db, ctx.project_id, event_id)
    now = utcnow()
    e.status = status
    if status == "acknowledged":
        e.acknowledged_at, e.acknowledged_by = now, ctx.principal.user_id
    elif status == "resolved":
        e.resolved_at, e.resolved_by = now, ctx.principal.user_id
        if e.acknowledged_at is None:
            e.acknowledged_at, e.acknowledged_by = now, ctx.principal.user_id
    else:
        e.resolved_at = e.resolved_by = None
    audit_from_ctx(db, ctx, f"alert.{status}", "alert_event", e.id)
    await db.commit()
    return await _event_out(db, e, rule)


@router.patch("/{event_id}", response_model=EventOut)
async def patch_event(event_id: uuid.UUID, body: EventPatch, ctx: Ack, db: DbSession) -> EventOut:
    return await _transition(db, ctx, event_id, body.status)


@router.post("/{event_id}/acknowledge", response_model=EventOut)
async def acknowledge(event_id: uuid.UUID, ctx: Ack, db: DbSession) -> EventOut:
    return await _transition(db, ctx, event_id, "acknowledged")


@router.post("/{event_id}/resolve", response_model=EventOut)
async def resolve(event_id: uuid.UUID, ctx: Ack, db: DbSession) -> EventOut:
    return await _transition(db, ctx, event_id, "resolved")
