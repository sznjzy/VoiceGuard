from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.config import get_settings
from app.db.models import ProcessingStatus, SpeakerRole


class ConsentMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recording_consent: bool
    consent_captured_at: datetime | None = None
    jurisdiction: str | None = Field(default=None, max_length=64)
    extra: dict[str, Any] = Field(default_factory=dict)


class TranscriptSegmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sequence_number: int = Field(ge=0)
    speaker: SpeakerRole
    timestamp_ms: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=32768)

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Transcript segment text must not be blank")
        return v


class CallIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_call_id: str = Field(min_length=1, max_length=128)
    agent_id: str = Field(min_length=1, max_length=128)
    source_id: str = Field(min_length=1, max_length=128)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    consent_metadata: ConsentMetadata
    segments: list[TranscriptSegmentIn] = Field(min_length=1)

    @field_validator("external_call_id", "agent_id", "source_id")
    @classmethod
    def identifiers_must_not_be_blank(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Identifier must not be blank")
        return stripped

    @model_validator(mode="after")
    def validate_call_invariants(self) -> "CallIngestRequest":
        max_segments = get_settings().max_transcript_segments
        if len(self.segments) > max_segments:
            raise ValueError(f"Transcript exceeds maximum of {max_segments} segments")

        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValueError("ended_at must be greater than or equal to started_at")

        prev_seq = -1
        prev_ts = -1
        for seg in self.segments:
            if seg.sequence_number <= prev_seq:
                raise ValueError(
                    "segments must be ordered with strictly increasing sequence_number"
                )
            if seg.timestamp_ms < prev_ts:
                raise ValueError(
                    "segments must have non-decreasing timestamp_ms in sequence order"
                )
            prev_seq = seg.sequence_number
            prev_ts = seg.timestamp_ms

        return self


class CallIngestResponse(BaseModel):
    call_id: UUID
    external_call_id: str
    agent_id: str
    processing_status: ProcessingStatus
    outbox_event_id: UUID | None = None
    outbox_status: str
    deduplicated: bool
    received_at: datetime
