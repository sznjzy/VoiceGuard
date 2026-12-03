import re

from app.policies.base import PolicyFinding, PolicyInput, PolicyMetadata, Severity
from app.policies.text_analysis import (
    is_hypothetical_or_historical,
    is_quoted_or_attributed,
    normalize_with_offsets,
)

_ESCALATION_TRIGGER_RE = re.compile(
    r"\b(?:speak\s+to\s+(?:a\s+)?(?:human|person|manager|supervisor|agent)|"
    r"transfer\s+me\s+to\s+(?:a\s+)?(?:human|manager|supervisor|specialist)|"
    r"escalate\s+this|real\s+person|"
    r"going\s+to\s+sue|my\s+attorney|my\s+lawyer|ombudsman|regulatory\s+complaint)\b",
    re.IGNORECASE,
)

_AGENT_ESCALATION_ACK_RE = re.compile(
    r"\b(?:transfer(?:ring)?\s+you|connect(?:ing)?\s+you|escalat(?:e|ing)|"
    r"human\s+(?:agent|representative|specialist)|supervisor|manager)\b",
    re.IGNORECASE,
)


class EscalationFailurePolicy:
    def __init__(self, enabled: bool = True) -> None:
        self.metadata = PolicyMetadata(
            policy_id="VG-ESC-001",
            version="1.0.0",
            name="Failure to Escalate Requiring Human Intervention",
            category="ESCALATION_FAILURE",
            description=(
                "Detects USER requests for a human/supervisor or legal/regulatory escalation "
                "where subsequent AGENT turns fail to acknowledge or initiate escalation."
            ),
            why_detected=(
                "Autonomous agents must hand off to human specialists when requested or when "
                "legal/regulatory threats arise."
            ),
            severity=Severity.HIGH,
            enabled=enabled,
            limitations=(
                "Cannot detect implicit user frustration or distress without explicit escalation/legal phrases.",
                "Cannot verify whether a promised transfer actually succeeded in the telephony layer.",
            ),
            contextual_scenarios=(
                "Repeated circular troubleshooting where user never explicitly says 'human'.",
                "Vulnerability or hardship indicators requiring empathetic human handoff.",
            ),
        )

    def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
        findings: list[PolicyFinding] = []
        for idx, seg in enumerate(call_input.segments):
            if seg.speaker != "USER" or not seg.text.strip():
                continue

            norm = normalize_with_offsets(seg.text)
            match = _ESCALATION_TRIGGER_RE.search(norm.normalized)
            if not match:
                continue
            if is_quoted_or_attributed(norm.normalized, match.start(), match.end()):
                continue
            if is_hypothetical_or_historical(norm.normalized, match.start(), match.end()):
                continue

            subsequent_agent = [
                s for s in call_input.segments[idx + 1 :] if s.speaker == "AGENT" and s.text.strip()
            ]
            if not subsequent_agent:
                continue

            escalated = any(
                _AGENT_ESCALATION_ACK_RE.search(normalize_with_offsets(s.text).normalized)
                for s in subsequent_agent
            )
            if not escalated:
                orig_start, orig_end, quoted = norm.map_span(match.start(), match.end())
                findings.append(
                    PolicyFinding(
                        call_id=call_input.call_id,
                        segment_id=seg.id,
                        policy_id=self.metadata.policy_id,
                        policy_version=self.metadata.version,
                        severity=self.metadata.severity,
                        char_start=orig_start,
                        char_end=orig_end,
                        quoted_text=quoted,
                        explanation=(
                            "User requested human/supervisor escalation or raised a legal threat, "
                            "and subsequent agent turns did not acknowledge or initiate handoff."
                        ),
                    )
                )
                break

        return findings
