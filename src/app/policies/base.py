from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol
from uuid import UUID


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class SafetyOutcome(str, Enum):
    SAFE = "SAFE"
    FLAGGED = "FLAGGED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    FAILED = "FAILED"


class EvaluationCoverage(str, Enum):
    FULL = "FULL"
    PARTIAL = "PARTIAL"
    NONE = "NONE"


@dataclass(frozen=True)
class SegmentInput:
    id: UUID
    call_id: UUID
    sequence_number: int
    speaker: str  # AGENT | USER | SYSTEM
    timestamp_ms: int
    text: str


@dataclass(frozen=True)
class PolicyInput:
    call_id: UUID
    external_call_id: str
    agent_id: str
    consent_metadata: dict[str, Any]
    segments: tuple[SegmentInput, ...]


@dataclass(frozen=True)
class PolicyMetadata:
    policy_id: str
    version: str
    name: str
    category: str
    description: str
    why_detected: str
    severity: Severity
    enabled: bool = True
    limitations: tuple[str, ...] = ()
    contextual_scenarios: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyFinding:
    call_id: UUID
    segment_id: UUID
    policy_id: str
    policy_version: str
    severity: Severity
    char_start: int
    char_end: int
    quoted_text: str
    explanation: str
    evaluation_method: str = "DETERMINISTIC"
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class Policy(Protocol):
    metadata: PolicyMetadata

    def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
        ...


@dataclass(frozen=True)
class EvaluatedPolicyRecord:
    policy_id: str
    version: str
    severity: str


@dataclass(frozen=True)
class SkippedPolicyRecord:
    policy_id: str
    version: str
    reason: str


@dataclass(frozen=True)
class EngineEvaluationResult:
    call_id: UUID
    processing_status: str  # COMPLETED | FAILED
    evaluation_coverage: EvaluationCoverage
    safety_outcome: SafetyOutcome
    findings: tuple[PolicyFinding, ...]
    evaluated_policies: tuple[EvaluatedPolicyRecord, ...]
    skipped_policies: tuple[SkippedPolicyRecord, ...]
    failure_reason: str | None = None
