"""Initial call ingestion schema (calls, transcript_segments, outbox_events).

Revision ID: 0001_initial_call_ingestion
Revises:
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0001_initial_call_ingestion"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "calls",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("external_call_id", sa.String(length=128), nullable=False),
        sa.Column("agent_id", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_status", sa.String(length=32), nullable=False),
        sa.Column("consent_metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "processing_status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'INCOMPLETE', 'FAILED')",
            name=op.f("ck_calls_processing_status_valid"),
        ),
        sa.CheckConstraint(
            "ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at",
            name=op.f("ck_calls_time_order_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calls")),
        sa.UniqueConstraint("agent_id", "external_call_id", name="uq_calls_agent_external_id"),
        sa.UniqueConstraint("idempotency_key", name="uq_calls_idempotency_key"),
    )
    op.create_index("ix_calls_agent_received", "calls", ["agent_id", "received_at"], unique=False)
    op.create_index("ix_calls_status_created", "calls", ["processing_status", "created_at"], unique=False)

    op.create_table(
        "transcript_segments",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(length=32), nullable=False),
        sa.Column("timestamp_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.CheckConstraint("sequence_number >= 0", name=op.f("ck_transcript_segments_sequence_non_negative")),
        sa.CheckConstraint("timestamp_ms >= 0", name=op.f("ck_transcript_segments_timestamp_non_negative")),
        sa.CheckConstraint("speaker IN ('AGENT', 'USER', 'SYSTEM')", name=op.f("ck_transcript_segments_speaker_valid")),
        sa.CheckConstraint("length(trim(text)) > 0", name=op.f("ck_transcript_segments_text_non_empty")),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], name=op.f("fk_transcript_segments_call_id_calls"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_segments")),
        sa.UniqueConstraint("call_id", "sequence_number", name="uq_transcript_segments_call_seq"),
    )
    op.create_index("ix_transcript_segments_call_seq", "transcript_segments", ["call_id", "sequence_number"], unique=False)

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("publish_attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('PENDING', 'PUBLISHED', 'FAILED')", name=op.f("ck_outbox_events_outbox_status_valid")),
        sa.CheckConstraint("publish_attempts >= 0", name=op.f("ck_outbox_events_publish_attempts_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
        sa.UniqueConstraint("dedupe_key", name="uq_outbox_events_dedupe_key"),
    )
    op.create_index("ix_outbox_events_status_created", "outbox_events", ["status", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_outbox_events_status_created", table_name="outbox_events")
    op.drop_table("outbox_events")
    op.drop_index("ix_transcript_segments_call_seq", table_name="transcript_segments")
    op.drop_table("transcript_segments")
    op.drop_index("ix_calls_status_created", table_name="calls")
    op.drop_index("ix_calls_agent_received", table_name="calls")
    op.drop_table("calls")
