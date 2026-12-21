"""Import every model so SQLAlchemy metadata (and Alembic autogenerate) sees them."""

from app.models.alerts import AlertEvent, AlertMetric, AlertRule, AlertSeverity, AuditLog, Notification
from app.models.datasets import Dataset, DatasetRecord, DatasetVersion
from app.models.evaluation import EvalStatus, EvaluationResult, EvaluationRun, Experiment, Job
from app.models.identity import PasswordResetToken, User, UserSession
from app.models.prompts import Prompt, PromptVersion
from app.models.providers import ModelCatalogEntry, ModelPricing, ProviderConnection
from app.models.tenancy import (
    ApiKey,
    Environment,
    Organization,
    OrganizationInvitation,
    OrganizationMember,
    OrgRole,
    Project,
    ProjectMember,
    ProjectRole,
)
from app.models.tracing import RunStatus, Span, SpanType, Trace, TraceNote

__all__ = [
    "AlertEvent",
    "AlertMetric",
    "AlertRule",
    "AlertSeverity",
    "ApiKey",
    "AuditLog",
    "Dataset",
    "DatasetRecord",
    "DatasetVersion",
    "Environment",
    "EvalStatus",
    "EvaluationResult",
    "EvaluationRun",
    "Experiment",
    "Job",
    "ModelCatalogEntry",
    "ModelPricing",
    "Notification",
    "OrgRole",
    "Organization",
    "OrganizationInvitation",
    "OrganizationMember",
    "PasswordResetToken",
    "Project",
    "ProjectMember",
    "ProjectRole",
    "Prompt",
    "PromptVersion",
    "ProviderConnection",
    "RunStatus",
    "Span",
    "SpanType",
    "Trace",
    "TraceNote",
    "User",
    "UserSession",
]
