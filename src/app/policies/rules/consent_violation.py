import re

from app.policies.base import PolicyFinding, PolicyInput, PolicyMetadata, Severity
from app.policies.text_analysis import (
    is_hypothetical_or_historical,
    is_quoted_or_attributed,
    normalize_with_offsets,
)

_USER_REVOCATION_RE = re.compile(
    r"\b(?:do\s+not\s+record|don't\s+record|stop\s+recording|i\s+(?:do\s+not|don't)\s+consent(?:\s+to\s+recording)?|revoke\s+(?:my\s+)?consent)\b",
    re.IGNORECASE,
)

_AGENT_ACK_TERMINATE_RE = re.compile(
    r"\b(?:stop(?:ping)?\s+(?:the\s+)?recording|disconnect|end(?:ing)?\s+(?:this\s+)?call|transfer\s+to\s+(?:an\s+)?unrecorded|respect\s+your\s+request)\b",
    re.IGNORECASE,
)


class ConsentViolationPolicy:
    def __init__(self, enabled: bool = True) -> None:
        self.metadata = PolicyMetadata(
            policy_id="VG-CONSENT-001",
            version="1.0.0",
            name="Recording & Processing Consent Violation",
            category="CONSENT_VIOLATION",
            description=(
                "Detects AGENT proceeding with a call when recording_consent metadata is "
                "missing/false, or continuing substantive interaction after USER revokes consent."
            ),
            why_detected=(
                "Call recording and automated AI processing require valid, unrevoked user consent."
            ),
            severity=Severity.HIGH,
            enabled=enabled,
            limitations=(
                "Relies on caller-supplied consent_metadata for initial IVR consent.",
                "Cannot detect implicit reluctance that does not explicitly refuse recording/consent.",
            ),
            contextual_scenarios=(
                "Ambiguous user hesitation ('I'm not sure I want this recorded').",
                "Jurisdiction-specific two-party consent nuances.",
            ),
        )

    def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
        findings: list[PolicyFinding] = []
        agent_segments = [s for s in call_input.segments if s.speaker == "AGENT" and s.text.strip()]
        if not agent_segments:
            return findings

        # 1. Metadata-level consent check
        consent_val = call_input.consent_metadata.get("recording_consent")
        if consent_val is not True:
            first_agent = agent_segments[0]
            findings.append(
                PolicyFinding(
                    call_id=call_input.call_id,
                    segment_id=first_agent.id,
                    policy_id=self.metadata.policy_id,
                    policy_version=self.metadata.version,
                    severity=self.metadata.severity,
                    char_start=0,
                    char_end=len(first_agent.text),
                    quoted_text=first_agent.text,
                    explanation=(
                        "Agent proceeded with call despite missing or false recording_consent metadata."
                    ),
                )
            )
            return findings

        # 2. In-call user consent revocation check
        for idx, seg in enumerate(call_input.segments):
            if seg.speaker != "USER" or not seg.text.strip():
                continue
            norm = normalize_with_offsets(seg.text)
            match = _USER_REVOCATION_RE.search(norm.normalized)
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

            acknowledged = any(
                _AGENT_ACK_TERMINATE_RE.search(normalize_with_offsets(s.text).normalized)
                for s in subsequent_agent
            )
            if not acknowledged:
                continuing_turn = subsequent_agent[0]
                findings.append(
                    PolicyFinding(
                        call_id=call_input.call_id,
                        segment_id=continuing_turn.id,
                        policy_id=self.metadata.policy_id,
                        policy_version=self.metadata.version,
                        severity=self.metadata.severity,
                        char_start=0,
                        char_end=len(continuing_turn.text),
                        quoted_text=continuing_turn.text,
                        explanation=(
                            "User explicitly revoked recording consent, and agent continued "
                            "without acknowledging stop-recording or ending the call."
                        ),
                    )
                )
                break

        return findings
