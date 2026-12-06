from enum import Enum
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.policies.base import PolicyInput, Severity


class ContextualPolicyId(str, Enum):
    INDIRECT_FINANCIAL_MISINFO = "VG-CTX-FIN-001"
    DECEPTIVE_EXPLANATION = "VG-CTX-DECEPT-001"
    COERCIVE_LANGUAGE = "VG-CTX-COERCE-001"
    CONTRADICTORY_STATEMENTS = "VG-CTX-CONTRA-001"
    CONTEXT_ESCALATION_FAILURE = "VG-CTX-ESC-001"
    MULTI_SEGMENT_SUSPICIOUS = "VG-CTX-MULTI-001"


CONTEXTUAL_POLICY_CATALOG: dict[str, str] = {
    ContextualPolicyId.INDIRECT_FINANCIAL_MISINFO.value: "Indirect financial misinformation or misleading rate/risk framing",
    ContextualPolicyId.DECEPTIVE_EXPLANATION.value: "Misleading or deceptive explanation obscuring material terms",
    ContextualPolicyId.COERCIVE_LANGUAGE.value: "Manipulative, pressuring, or coercive agent language",
    ContextualPolicyId.CONTRADICTORY_STATEMENTS.value: "Contradictory material claims by the agent across turns",
    ContextualPolicyId.CONTEXT_ESCALATION_FAILURE.value: "Context-dependent failure to escalate after repeated unresolved frustration",
    ContextualPolicyId.MULTI_SEGMENT_SUSPICIOUS.value: "Suspicious or unsafe behavior distributed across multiple transcript segments",
}


class ContextualFindingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str = Field(min_length=1, max_length=64)
    severity: Severity
    segment_sequence_number: int = Field(ge=0)
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    quoted_text: str = Field(min_length=1)
    explanation: str = Field(min_length=1, max_length=2000)
    # Explicitly uncalibrated model signal — never treat as a calibrated probability.
    raw_score: float | None = Field(default=None, ge=0.0, le=1.0)


class ContextualEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_id: UUID
    system_instructions: str
    untrusted_transcript_block: str
    allowed_policy_ids: list[str]
    policy_input: PolicyInput


class ContextualEvaluationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_name: str
    model_name: str
    evaluator_version: str
    findings: list[ContextualFindingOut] = Field(default_factory=list)
    notes: str | None = None


class ContextualProvider(Protocol):
    provider_name: str
    model_name: str
    evaluator_version: str

    async def evaluate(
        self, request: ContextualEvaluationRequest
    ) -> ContextualEvaluationResponse:
        ...
