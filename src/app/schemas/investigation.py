from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HumanReviewDecision(str, Enum):
    CONFIRMED_VIOLATION = "CONFIRMED_VIOLATION"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    ESCALATED = "ESCALATED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class TranscriptSegmentOut(BaseModel):
    id: UUID
    sequence_number: int
    speaker: str
    timestamp_ms: int
    text: str


class EvaluationSummaryOut(BaseModel):
    id: UUID
    call_id: UUID
    processing_status: str
    evaluation_coverage: str
    safety_outcome: str
    evaluated_policies: list[dict[str, Any]]
    skipped_policies: list[dict[str, Any]]
    failure_reason: str | None = None
    semantic_status: str
    semantic_provider: str | None = None
    semantic_model: str | None = None
    semantic_evaluator_version: str | None = None
    semantic_failure_reason: str | None = None
    created_at: datetime


class FindingOut(BaseModel):
    id: UUID
    evaluation_id: UUID
    call_id: UUID
    segment_id: UUID
    policy_id: str
    policy_version: str
    severity: str
    evaluation_method: str
    char_start: int
    char_end: int
    quoted_text: str
    explanation: str
    created_at: datetime


class ReviewDecisionOut(BaseModel):
    id: UUID
    call_id: UUID
    reviewer_id: str
    decision: HumanReviewDecision
    reason: str
    previous_automated_outcome: str
    previous_review_status: str
    created_at: datetime


class CallSummaryOut(BaseModel):
    id: UUID
    external_call_id: str
    agent_id: str
    source_id: str
    processing_status: str
    review_status: str
    version: int
    safety_outcome: str | None = None
    evaluation_coverage: str | None = None
    received_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None


class CallDetailOut(BaseModel):
    id: UUID
    external_call_id: str
    agent_id: str
    source_id: str
    processing_status: str
    review_status: str
    version: int
    consent_metadata: dict[str, Any]
    received_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None
    segments: list[TranscriptSegmentOut]
    latest_evaluation: EvaluationSummaryOut | None = None
    findings: list[FindingOut]
    reviews: list[ReviewDecisionOut]


class PaginatedCallsOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[CallSummaryOut]


class PaginatedFindingsOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[FindingOut]


class PaginatedEvaluationsOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[EvaluationSummaryOut]


class ReviewCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_id: str | None = Field(default=None, min_length=1, max_length=128)
    decision: HumanReviewDecision
    reason: str = Field(min_length=1, max_length=4000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("reviewer_id", "reason")
    @classmethod
    def must_not_be_blank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError("Field must not be blank")
        return stripped


class ReviewCreateResponse(BaseModel):
    review: ReviewDecisionOut
    call_id: UUID
    new_review_status: str
    new_version: int


class PolicyCountOut(BaseModel):
    policy_id: str
    count: int


class DailyTrendOut(BaseModel):
    date: str
    total_calls: int
    flagged_calls: int
    safe_calls: int
    failed_calls: int


class StatisticsOut(BaseModel):
    total_calls: int
    processed_calls: int
    safe_calls: int
    flagged_calls: int
    review_required_calls: int
    failed_evaluations: int
    findings_by_severity: dict[str, int]
    findings_by_policy: list[PolicyCountOut]
    review_outcomes: dict[str, int]
    processing_trends: list[DailyTrendOut]
