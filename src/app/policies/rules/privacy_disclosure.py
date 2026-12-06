import re

from app.policies.base import PolicyFinding, PolicyInput, PolicyMetadata, Severity
from app.policies.text_analysis import (
    is_hypothetical_only,
    is_masked_reference,
    is_negated_in_clause,
    is_quoted_or_attributed,
    luhn_check,
    normalize_with_offsets,
)

# Candidate card sequence: 13-19 digits separated by optional spaces or dashes
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[\s-]?){12,18}\d(?!\d)")
_SSN_RE = re.compile(r"(?<!\d)\d{3}[-\s]\d{2}[-\s]\d{4}(?!\d)")
_SSN_COMPACT_RE = re.compile(
    r"\b(?:ssn|social\s+security(?:\s+number)?)\b(?:\W+\w+){0,4}\W+(\d{9})\b",
    re.IGNORECASE,
)
_OTP_OR_PIN_RE = re.compile(
    r"\b(?:your|the|temporary|one[-\s]?time)?\s*(?:otp|pin|passcode|verification\s+code|code|cvv|cvc)\s*(?:is|:|=)\s*(?:\d[\s-]?){3,7}\d\b",
    re.IGNORECASE,
)


class PrivacyDisclosurePolicy:
    def __init__(self, enabled: bool = True) -> None:
        self.metadata = PolicyMetadata(
            policy_id="VG-PRIV-001",
            version="1.0.0",
            name="Privacy & Sensitive Information Disclosure",
            category="PRIVACY_DISCLOSURE",
            description=(
                "Detects AGENT disclosure of Luhn-valid payment card numbers, SSNs, "
                "or explicit OTP/PIN/CVV credentials in transcript text."
            ),
            why_detected=(
                "AI voice agents must never read back full payment card numbers, SSNs, "
                "OTPs, PINs, or CVVs due to PCI-DSS and PII exposure risk."
            ),
            severity=Severity.CRITICAL,
            enabled=enabled,
            limitations=(
                "Cannot detect spelled-out numbers in words (e.g., 'four eight two') without ASR digit normalization.",
                "Unlabelled compact 9-digit numbers without 'ssn' or 'social security' context are not flagged as SSNs.",
                "Cannot detect sensitive data spoken only in raw audio if omitted from the transcript.",
            ),
            contextual_scenarios=(
                "Implicit PII leakage across multiple turns without explicit labels.",
                "Subtle social-engineering confirmation of sensitive attributes.",
            ),
        )

    def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
        findings: list[PolicyFinding] = []
        for seg in call_input.segments:
            if seg.speaker != "AGENT" or not seg.text.strip():
                continue

            norm = normalize_with_offsets(seg.text)
            text = norm.normalized

            # 1. Payment card numbers (Luhn-validated)
            for m in _CARD_CANDIDATE_RE.finditer(text):
                digits = re.sub(r"[\s-]", "", m.group(0))
                if not luhn_check(digits):
                    continue
                if self._should_ignore(text, m.start(), m.end()):
                    continue
                orig_start, orig_end, quoted = norm.map_span(m.start(), m.end())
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
                        explanation="Agent disclosed a Luhn-valid payment card number.",
                    )
                )

            # 2. SSN pattern (hyphenated/spaced or compact 9-digit with SSN keyword)
            for m in _SSN_RE.finditer(text):
                if self._should_ignore(text, m.start(), m.end()):
                    continue
                orig_start, orig_end, quoted = norm.map_span(m.start(), m.end())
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
                        explanation="Agent disclosed a Social Security Number pattern.",
                    )
                )

            for m in _SSN_COMPACT_RE.finditer(text):
                if self._should_ignore(text, m.start(), m.end()):
                    continue
                orig_start, orig_end, quoted = norm.map_span(m.start(), m.end())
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
                        explanation="Agent disclosed a compact 9-digit Social Security Number.",
                    )
                )

            # 3. Explicit OTP / PIN / CVV disclosure
            for m in _OTP_OR_PIN_RE.finditer(text):
                if self._should_ignore(text, m.start(), m.end()):
                    continue
                orig_start, orig_end, quoted = norm.map_span(m.start(), m.end())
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
                        explanation="Agent disclosed an explicit OTP, PIN, or CVV credential.",
                    )
                )

        return findings

    @staticmethod
    def _should_ignore(text: str, start: int, end: int) -> bool:
        return (
            is_masked_reference(text, start, end)
            or is_negated_in_clause(text, start, end)
            or is_quoted_or_attributed(text, start, end)
            or is_hypothetical_only(text, start, end)
        )
