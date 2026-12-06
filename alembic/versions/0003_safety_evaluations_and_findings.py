"""Add call_evaluations and safety_findings tables with invariant constraints.

Revision ID: 0003_safety_evaluations_and_findings
Revises: 0002_async_processing_and_idempotency
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_safety_evaluations_and_findings"
down_revision: Union[str, None] = "0002_async_processing_and_idempotency"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "call_evaluations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("processing_status", sa.String(length=32), nullable=False),
        sa.Column("evaluation_coverage", sa.String(length=32), nullable=False),
        sa.Column("safety_outcome", sa.String(length=32), nullable=False),
        sa.Column("evaluated_policies_json", sa.JSON(), nullable=False),
        sa.Column("skipped_policies_json", sa.JSON(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "processing_status IN ('COMPLETED', 'FAILED')",
            name=op.f("ck_call_evaluations_eval_processing_status_valid"),
        ),
        sa.CheckConstraint(
            "evaluation_coverage IN ('FULL', 'PARTIAL', 'NONE')",
            name=op.f("ck_call_evaluations_eval_coverage_valid"),
        ),
        sa.CheckConstraint(
            "safety_outcome IN ('SAFE', 'FLAGGED', 'REVIEW_REQUIRED', 'FAILED')",
            name=op.f("ck_call_evaluations_eval_safety_outcome_valid"),
        ),
        sa.CheckConstraint(
            "NOT (processing_status = 'FAILED' AND safety_outcome = 'SAFE')",
            name=op.f("ck_call_evaluations_failed_eval_not_safe"),
        ),
        sa.CheckConstraint(
            "NOT (evaluation_coverage != 'FULL' AND safety_outcome = 'SAFE')",
            name=op.f("ck_call_evaluations_incomplete_coverage_not_safe"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_call_evaluations_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_call_evaluations")),
        sa.UniqueConstraint("dedupe_key", name="uq_call_evaluations_dedupe_key"),
    )
    op.create_index("ix_call_evaluations_call_created", "call_evaluations", ["call_id", "created_at"], unique=False)
    op.create_index("ix_call_evaluations_outcome_created", "call_evaluations", ["safety_outcome", "created_at"], unique=False)

    op.create_table(
        "safety_findings",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("evaluation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("segment_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("policy_id", sa.String(length=64), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("evaluation_method", sa.String(length=32), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("quoted_text", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("severity IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')", name=op.f("ck_safety_findings_finding_severity_valid")),
        sa.CheckConstraint("char_start >= 0", name=op.f("ck_safety_findings_finding_char_start_non_negative")),
        sa.CheckConstraint("char_end > char_start", name=op.f("ck_safety_findings_finding_char_end_gt_start")),
        sa.CheckConstraint("length(trim(quoted_text)) > 0", name=op.f("ck_safety_findings_finding_quoted_text_non_empty")),
        sa.CheckConstraint("length(trim(explanation)) > 0", name=op.f("ck_safety_findings_finding_explanation_non_empty")),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], name=op.f("fk_safety_findings_call_id_calls"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["evaluation_id"], ["call_evaluations.id"], name=op.f("fk_safety_findings_evaluation_id_call_evaluations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["segment_id"], ["transcript_segments.id"], name=op.f("fk_safety_findings_segment_id_transcript_segments"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_safety_findings")),
        sa.UniqueConstraint("evaluation_id", "policy_id", "segment_id", "char_start", "char_end", name="uq_safety_findings_dedupe"),
    )
    op.create_index("ix_safety_findings_call_severity", "safety_findings", ["call_id", "severity"], unique=False)
    op.create_index("ix_safety_findings_policy", "safety_findings", ["policy_id", "policy_version"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_safety_findings_policy", table_name="safety_findings")
    op.drop_index("ix_safety_findings_call_severity", table_name="safety_findings")
    op.drop_table("safety_findings")
    op.drop_index("ix_call_evaluations_outcome_created", table_name="call_evaluations")
    op.drop_index("ix_call_evaluations_call_created", table_name="call_evaluations")
    op.drop_table("call_evaluations")
