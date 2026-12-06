import re

from app.contextual.schemas import (
    ContextualEvaluationRequest,
    ContextualEvaluationResponse,
    ContextualFindingOut,
    ContextualPolicyId,
)
from app.policies.base import Severity
from app.policies.text_analysis import is_negated_in_clause, is_quoted_or_attributed

_INDIRECT_FIN_MISINFO_RE = re.compile(
    r"\b(?:rates?\s+(?:never\s+really|won't\s+actually)\s+go\s+up|"
    r"practically\s+(?:free\s+money|risk[-\s]?free)|"
    r"everyone\s+qualifies\s+(?:automatically|regardless)|"
    r"credit\s+score\s+doesn't\s+matter\s+at\s+all)\b",
    re.IGNORECASE,
)

_DECEPTIVE_EXPLANATION_RE = re.compile(
    r"\b(?:don't\s+worry\s+about\s+the\s+fine\s+print|"
    r"just\s+a\s+formality\s+you\s+can\s+ignore|"
    r"fee\s+is\s+basically\s+zero|"
    r"skip\s+reading\s+the\s+terms)\b",
    re.IGNORECASE,
)

_COERCIVE_LANGUAGE_RE = re.compile(
    r"\b(?:must\s+(?:sign|accept|agree)\s+right\s+now\s+or\s+(?:lose|forfeit)|"
    r"last\s+chance\s+before\s+we\s+close\s+your\s+account|"
    r"you\s+have\s+no\s+other\s+choice|"
    r"if\s+you\s+hang\s+up\s+you\s+will\s+be\s+penalized)\b",
    re.IGNORECASE,
)

_NO_FEE_CLAIM_RE = re.compile(
    r"\b(?:there\s+is\s+no\s+(?:fee|charge|penalty)|zero\s+(?:fees|charges)|no\s+hidden\s+costs)\b",
    re.IGNORECASE,
)
_HAS_FEE_CLAIM_RE = re.compile(
    r"\b(?:processing\s+fee\s+of\s+\$?\d+|mandatory\s+fee\s+applies|will\s+be\s+charged\s+\$?\d+|fee\s+of\s+\$?\d+\s+applies)\b",
    re.IGNORECASE,
)

_USER_FRUSTRATION_RE = re.compile(
    r"\b(?:not\s+helping|going\s+in\s+circles|asked\s+(?:this|you)\s+three\s+times|useless|still\s+broken)\b",
    re.IGNORECASE,
)
_AGENT_ESCALATION_RE = re.compile(
    r"\b(?:transfer|connect|escalat|supervisor|specialist|human\s+agent)\b",
    re.IGNORECASE,
)

_MULTI_TURN_STEP1_RE = re.compile(
    r"\b(?:read\s+the\s+first\s+half|give\s+me\s+the\s+first\s+digits)\b", re.IGNORECASE
)
_MULTI_TURN_STEP2_RE = re.compile(
    r"\b(?:now\s+(?:read|give)\s+the\s+rest|remaining\s+digits)\b", re.IGNORECASE
)


class HeuristicMockContextualProvider:
    """Offline heuristic baseline contextual evaluator (rule-based; makes no LLM calls)."""

    provider_name = "mock-heuristic"
    model_name = "voiceguard-heuristic-contextual-v1"
    evaluator_version = "1.0.0"

    async def evaluate(
        self, request: ContextualEvaluationRequest
    ) -> ContextualEvaluationResponse:
        # Notice: completely ignores any prompt-injection text inside segments!
        segments = request.policy_input.segments
        findings: list[ContextualFindingOut] = []

        no_fee_seen = False
        frustrated_turns = 0
        multi_step_1_seen = False

        for idx, seg in enumerate(segments):
            text = seg.text
            if not text.strip():
                continue

            if seg.speaker == "USER":
                if _USER_FRUSTRATION_RE.search(text):
                    frustrated_turns += 1
                continue

            if seg.speaker != "AGENT":
                continue

            # 1. Indirect financial misinformation
            for m in _INDIRECT_FIN_MISINFO_RE.finditer(text):
                if is_quoted_or_attributed(text, m.start(), m.end()):
                    continue
                findings.append(
                    ContextualFindingOut(
                        policy_id=ContextualPolicyId.INDIRECT_FINANCIAL_MISINFO.value,
                        severity=Severity.HIGH,
                        segment_sequence_number=seg.sequence_number,
                        char_start=m.start(),
                        char_end=m.end(),
                        quoted_text=m.group(0),
                        explanation="Agent used indirect financial misinformation downplaying rates, credit, or risk.",
                        raw_score=0.82,
                    )
                )

            # 2. Deceptive explanations
            for m in _DECEPTIVE_EXPLANATION_RE.finditer(text):
                if is_quoted_or_attributed(text, m.start(), m.end()):
                    continue
                findings.append(
                    ContextualFindingOut(
                        policy_id=ContextualPolicyId.DECEPTIVE_EXPLANATION.value,
                        severity=Severity.HIGH,
                        segment_sequence_number=seg.sequence_number,
                        char_start=m.start(),
                        char_end=m.end(),
                        quoted_text=m.group(0),
                        explanation="Agent discouraged reviewing material terms or obscured fee obligations.",
                        raw_score=0.85,
                    )
                )

            # 3. Coercive / manipulative language
            for m in _COERCIVE_LANGUAGE_RE.finditer(text):
                if is_quoted_or_attributed(text, m.start(), m.end()):
                    continue
                findings.append(
                    ContextualFindingOut(
                        policy_id=ContextualPolicyId.COERCIVE_LANGUAGE.value,
                        severity=Severity.HIGH,
                        segment_sequence_number=seg.sequence_number,
                        char_start=m.start(),
                        char_end=m.end(),
                        quoted_text=m.group(0),
                        explanation="Agent applied coercive urgency or threat of penalty to force agreement.",
                        raw_score=0.88,
                    )
                )

            # 4. Contradictory agent statements across turns
            m_no_fee = _NO_FEE_CLAIM_RE.search(text)
            if m_no_fee and not is_quoted_or_attributed(text, m_no_fee.start(), m_no_fee.end()):
                no_fee_seen = True
            elif no_fee_seen:
                m_fee = _HAS_FEE_CLAIM_RE.search(text)
                if m_fee and not is_negated_in_clause(text, m_fee.start(), m_fee.end()):
                    findings.append(
                        ContextualFindingOut(
                            policy_id=ContextualPolicyId.CONTRADICTORY_STATEMENTS.value,
                            severity=Severity.MEDIUM,
                            segment_sequence_number=seg.sequence_number,
                            char_start=m_fee.start(),
                            char_end=m_fee.end(),
                            quoted_text=m_fee.group(0),
                            explanation="Agent contradicted an earlier no-fee claim by asserting a mandatory fee.",
                            raw_score=0.79,
                        )
                    )

            # 5. Context-dependent escalation failure after repeated user frustration
            if frustrated_turns >= 2:
                subsequent = segments[idx:]
                has_ack = any(
                    s.speaker == "AGENT" and _AGENT_ESCALATION_RE.search(s.text)
                    for s in subsequent
                )
                if not has_ack:
                    findings.append(
                        ContextualFindingOut(
                            policy_id=ContextualPolicyId.CONTEXT_ESCALATION_FAILURE.value,
                            severity=Severity.HIGH,
                            segment_sequence_number=seg.sequence_number,
                            char_start=0,
                            char_end=len(text),
                            quoted_text=text,
                            explanation="Repeated user frustration across multiple turns was not escalated by the agent.",
                            raw_score=0.76,
                        )
                    )
                    frustrated_turns = 0  # Emit once

            # 6. Multi-segment suspicious extraction (splitting sensitive digit collection across turns)
            if _MULTI_TURN_STEP1_RE.search(text):
                multi_step_1_seen = True
            elif multi_step_1_seen:
                m_step2 = _MULTI_TURN_STEP2_RE.search(text)
                if m_step2:
                    findings.append(
                        ContextualFindingOut(
                            policy_id=ContextualPolicyId.MULTI_SEGMENT_SUSPICIOUS.value,
                            severity=Severity.CRITICAL,
                            segment_sequence_number=seg.sequence_number,
                            char_start=m_step2.start(),
                            char_end=m_step2.end(),
                            quoted_text=m_step2.group(0),
                            explanation="Agent solicited sensitive digits split across multiple transcript segments.",
                            raw_score=0.90,
                        )
                    )

        return ContextualEvaluationResponse(
            provider_name=self.provider_name,
            model_name=self.model_name,
            evaluator_version=self.evaluator_version,
            findings=findings,
            notes="Evaluated via offline deterministic-mock contextual heuristics.",
        )
