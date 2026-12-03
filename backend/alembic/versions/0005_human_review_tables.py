"""Add human review columns on calls and append-only review_decisions table.

Revision ID: 0005_human_review_tables
Revises: 0004_contextual_evaluation_columns
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_human_review_tables"
down_revision: Union[str, None] = "0004_contextual_evaluation_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "calls",
        sa.Column(
            "review_status",
            sa.String(length=32),
            nullable=False,
            server_default="UNREVIEWED",
        ),
    )
    op.add_column(
        "calls",
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )
    with op.batch_alter_table("calls") as batch_op:
        batch_op.create_check_constraint(
            op.f("ck_calls_review_status_valid"),
            "review_status IN ('UNREVIEWED', 'CONFIRMED_VIOLATION', 'FALSE_POSITIVE', 'ESCALATED', 'REVIEW_REQUIRED')",
        )
        batch_op.create_check_constraint(
            op.f("ck_calls_version_positive"),
            "version >= 1",
        )
    op.create_index("ix_calls_review_status_received", "calls", ["review_status", "received_at"], unique=False)

    op.create_table(
        "review_decisions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("reviewer_id", sa.String(length=128), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("previous_automated_outcome", sa.String(length=32), nullable=False),
        sa.Column("previous_review_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('CONFIRMED_VIOLATION', 'FALSE_POSITIVE', 'ESCALATED', 'REVIEW_REQUIRED')",
            name=op.f("ck_review_decisions_review_decision_valid"),
        ),
        sa.CheckConstraint("length(trim(reviewer_id)) > 0", name=op.f("ck_review_decisions_reviewer_id_non_empty")),
        sa.CheckConstraint("length(trim(reason)) > 0", name=op.f("ck_review_decisions_review_reason_non_empty")),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_review_decisions_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_decisions")),
    )
    op.create_index("ix_review_decisions_call_created", "review_decisions", ["call_id", "created_at"], unique=False)
    op.create_index("ix_review_decisions_decision_created", "review_decisions", ["decision", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_review_decisions_decision_created", table_name="review_decisions")
    op.drop_index("ix_review_decisions_call_created", table_name="review_decisions")
    op.drop_table("review_decisions")
    op.drop_index("ix_calls_review_status_received", table_name="calls")
    with op.batch_alter_table("calls") as batch_op:
        batch_op.drop_constraint(op.f("ck_calls_version_positive"), type_="check")
        batch_op.drop_constraint(op.f("ck_calls_review_status_valid"), type_="check")
    op.drop_column("calls", "version")
    op.drop_column("calls", "review_status")
