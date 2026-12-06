"""Add contextual semantic evaluation metadata columns to call_evaluations.

Revision ID: 0004_contextual_evaluation_columns
Revises: 0003_safety_evaluations_and_findings
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_contextual_evaluation_columns"
down_revision: Union[str, None] = "0003_safety_evaluations_and_findings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call_evaluations",
        sa.Column(
            "semantic_status",
            sa.String(length=32),
            nullable=False,
            server_default="SKIPPED",
        ),
    )
    op.add_column(
        "call_evaluations",
        sa.Column("semantic_provider", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "call_evaluations",
        sa.Column("semantic_model", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "call_evaluations",
        sa.Column("semantic_evaluator_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "call_evaluations",
        sa.Column("semantic_failure_reason", sa.Text(), nullable=True),
    )
    with op.batch_alter_table("call_evaluations") as batch_op:
        batch_op.create_check_constraint(
            op.f("ck_call_evaluations_eval_semantic_status_valid"),
            "semantic_status IN ('COMPLETED', 'FAILED', 'SKIPPED')",
        )


def downgrade() -> None:
    with op.batch_alter_table("call_evaluations") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_call_evaluations_eval_semantic_status_valid"),
            type_="check",
        )
    op.drop_column("call_evaluations", "semantic_failure_reason")
    op.drop_column("call_evaluations", "semantic_evaluator_version")
    op.drop_column("call_evaluations", "semantic_model")
    op.drop_column("call_evaluations", "semantic_provider")
    op.drop_column("call_evaluations", "semantic_status")
