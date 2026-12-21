"""Covering indexes for trace and span analytics (replace the plain (project_id, start_time) indexes).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SPAN_COLUMNS = ["project_id", "start_time", "type", "name", "duration_ms", "status", "model_identifier", "provider",
                "time_to_first_token_ms", "input_tokens", "output_tokens", "estimated_cost"]
COLUMNS = ["project_id", "start_time", "status", "duration_ms", "environment", "primary_model", "primary_provider",
           "input_tokens", "output_tokens", "estimated_cost", "session_id", "is_demo"]


def upgrade() -> None:
    with op.batch_alter_table("traces", schema=None) as batch_op:
        batch_op.create_index("ix_traces_analytics", COLUMNS, unique=False)
        batch_op.drop_index("ix_traces_project_start")
    with op.batch_alter_table("spans", schema=None) as batch_op:
        batch_op.create_index("ix_spans_analytics", SPAN_COLUMNS, unique=False)
        batch_op.drop_index("ix_spans_project_start")


def downgrade() -> None:
    with op.batch_alter_table("spans", schema=None) as batch_op:
        batch_op.create_index("ix_spans_project_start", ["project_id", "start_time"], unique=False)
        batch_op.drop_index("ix_spans_analytics")
    with op.batch_alter_table("traces", schema=None) as batch_op:
        batch_op.create_index("ix_traces_project_start", ["project_id", "start_time"], unique=False)
        batch_op.drop_index("ix_traces_analytics")
