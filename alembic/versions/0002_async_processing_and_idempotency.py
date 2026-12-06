"""Add outbox lease/backoff columns and processed_events idempotency table.

Revision ID: 0002_async_processing_and_idempotency
Revises: 0001_initial_call_ingestion
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_async_processing_and_idempotency"
down_revision: Union[str, None] = "0001_initial_call_ingestion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "outbox_events",
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "processed_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PROCESSING', 'COMPLETED', 'FAILED')",
            name=op.f("ck_processed_events_processed_event_status_valid"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 1",
            name=op.f("ck_processed_events_attempt_count_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_processed_events_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processed_events")),
        sa.UniqueConstraint("call_id", name="uq_processed_events_call_id"),
        sa.UniqueConstraint("dedupe_key", name="uq_processed_events_dedupe_key"),
    )
    op.create_index(
        "ix_processed_events_status_updated",
        "processed_events",
        ["status", "updated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_processed_events_status_updated", table_name="processed_events")
    op.drop_table("processed_events")
    op.drop_column("outbox_events", "locked_until")
    op.drop_column("outbox_events", "next_attempt_at")
