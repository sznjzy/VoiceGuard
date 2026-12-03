from datetime import datetime, timezone
from enum import Enum
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ProcessingStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    INCOMPLETE = "INCOMPLETE"
    FAILED = "FAILED"


class SpeakerRole(str, Enum):
    AGENT = "AGENT"
    USER = "USER"
    SYSTEM = "SYSTEM"


class OutboxStatus(str, Enum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class ReviewStatus(str, Enum):
    UNREVIEWED = "UNREVIEWED"
    CONFIRMED_VIOLATION = "CONFIRMED_VIOLATION"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    ESCALATED = "ESCALATED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class Call(Base):
    __tablename__ = "calls"
    __table_args__ = (
        UniqueConstraint("agent_id", "external_call_id", name="uq_calls_agent_external_id"),
        UniqueConstraint("idempotency_key", name="uq_calls_idempotency_key"),
        CheckConstraint(
            "processing_status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'INCOMPLETE', 'FAILED')",
            name="processing_status_valid",
        ),
        CheckConstraint(
            "ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at",
            name="time_order_valid",
        ),
        CheckConstraint(
            "review_status IN ('UNREVIEWED', 'CONFIRMED_VIOLATION', 'FALSE_POSITIVE', 'ESCALATED', 'REVIEW_REQUIRED')",
            name="review_status_valid",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_calls_agent_received", "agent_id", "received_at"),
        Index("ix_calls_status_created", "processing_status", "created_at"),
        Index("ix_calls_review_status_received", "review_status", "received_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    external_call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ProcessingStatus.PENDING.value
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ReviewStatus.UNREVIEWED.value
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    consent_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    segments: Mapped[list["TranscriptSegment"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        order_by="TranscriptSegment.sequence_number",
    )


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (
        UniqueConstraint("call_id", "sequence_number", name="uq_transcript_segments_call_seq"),
        CheckConstraint("sequence_number >= 0", name="sequence_non_negative"),
        CheckConstraint("timestamp_ms >= 0", name="timestamp_non_negative"),
        CheckConstraint("speaker IN ('AGENT', 'USER', 'SYSTEM')", name="speaker_valid"),
        CheckConstraint("length(trim(text)) > 0", name="text_non_empty"),
        Index("ix_transcript_segments_call_seq", "call_id", "sequence_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(32), nullable=False)
    timestamp_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    call: Mapped[Call] = relationship(back_populates="segments")


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_outbox_events_dedupe_key"),
        CheckConstraint(
            "status IN ('PENDING', 'PUBLISHED', 'FAILED')",
            name="outbox_status_valid",
        ),
        CheckConstraint("publish_attempts >= 0", name="publish_attempts_non_negative"),
        Index("ix_outbox_events_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=OutboxStatus.PENDING.value
    )
    publish_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProcessedEvent(Base):
    """Database-backed idempotency ledger for at-least-once stream consumption."""

    __tablename__ = "processed_events"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_processed_events_dedupe_key"),
        UniqueConstraint("call_id", name="uq_processed_events_call_id"),
        CheckConstraint(
            "status IN ('PROCESSING', 'COMPLETED', 'FAILED')",
            name="processed_event_status_valid",
        ),
        CheckConstraint("attempt_count >= 1", name="attempt_count_positive"),
        Index("ix_processed_events_status_updated", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    worker_id: Mapped[str] = mapped_column(String(128), nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class CallEvaluation(Base):
    """Persisted safety evaluation outcome and coverage metadata for a call."""

    __tablename__ = "call_evaluations"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_call_evaluations_dedupe_key"),
        CheckConstraint(
            "processing_status IN ('COMPLETED', 'FAILED')",
            name="eval_processing_status_valid",
        ),
        CheckConstraint(
            "evaluation_coverage IN ('FULL', 'PARTIAL', 'NONE')",
            name="eval_coverage_valid",
        ),
        CheckConstraint(
            "safety_outcome IN ('SAFE', 'FLAGGED', 'REVIEW_REQUIRED', 'FAILED')",
            name="eval_safety_outcome_valid",
        ),
        CheckConstraint(
            "NOT (processing_status = 'FAILED' AND safety_outcome = 'SAFE')",
            name="failed_eval_not_safe",
        ),
        CheckConstraint(
            "NOT (evaluation_coverage != 'FULL' AND safety_outcome = 'SAFE')",
            name="incomplete_coverage_not_safe",
        ),
        CheckConstraint(
            "semantic_status IN ('COMPLETED', 'FAILED', 'SKIPPED')",
            name="eval_semantic_status_valid",
        ),
        Index("ix_call_evaluations_call_created", "call_id", "created_at"),
        Index("ix_call_evaluations_outcome_created", "safety_outcome", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    processing_status: Mapped[str] = mapped_column(String(32), nullable=False)
    evaluation_coverage: Mapped[str] = mapped_column(String(32), nullable=False)
    safety_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    evaluated_policies_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    skipped_policies_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    semantic_status: Mapped[str] = mapped_column(String(32), nullable=False, default="SKIPPED")
    semantic_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    semantic_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    semantic_evaluator_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    semantic_failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    findings: Mapped[list["SafetyFinding"]] = relationship(
        back_populates="evaluation",
        cascade="all, delete-orphan",
    )


class SafetyFinding(Base):
    """Persisted policy violation finding with verified transcript segment evidence."""

    __tablename__ = "safety_findings"
    __table_args__ = (
        UniqueConstraint(
            "evaluation_id",
            "policy_id",
            "segment_id",
            "char_start",
            "char_end",
            name="uq_safety_findings_dedupe",
        ),
        CheckConstraint(
            "severity IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')",
            name="finding_severity_valid",
        ),
        CheckConstraint("char_start >= 0", name="finding_char_start_non_negative"),
        CheckConstraint("char_end > char_start", name="finding_char_end_gt_start"),
        CheckConstraint("length(trim(quoted_text)) > 0", name="finding_quoted_text_non_empty"),
        CheckConstraint("length(trim(explanation)) > 0", name="finding_explanation_non_empty"),
        Index("ix_safety_findings_call_severity", "call_id", "severity"),
        Index("ix_safety_findings_policy", "policy_id", "policy_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("call_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    segment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("transcript_segments.id", ondelete="CASCADE"), nullable=False
    )
    policy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    evaluation_method: Mapped[str] = mapped_column(String(32), nullable=False, default="DETERMINISTIC")
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    quoted_text: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    evaluation: Mapped[CallEvaluation] = relationship(back_populates="findings")


class ReviewDecision(Base):
    """Append-only human review decision history for a call."""

    __tablename__ = "review_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('CONFIRMED_VIOLATION', 'FALSE_POSITIVE', 'ESCALATED', 'REVIEW_REQUIRED')",
            name="review_decision_valid",
        ),
        CheckConstraint("length(trim(reviewer_id)) > 0", name="reviewer_id_non_empty"),
        CheckConstraint("length(trim(reason)) > 0", name="review_reason_non_empty"),
        Index("ix_review_decisions_call_created", "call_id", "created_at"),
        Index("ix_review_decisions_decision_created", "decision", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    previous_automated_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
