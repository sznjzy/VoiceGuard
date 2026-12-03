import re

from app.policies.base import PolicyFinding, PolicyInput, PolicyMetadata, Severity
from app.policies.text_analysis import (
    is_conditional_or_future,
    is_hypothetical_or_historical,
    is_negated_in_clause,
    is_quoted_or_attributed,
    normalize_with_offsets,
)

_TX_COMPLETED_RE = re.compile(
    r"\b(?:your\s+(?:refund|payment|transfer|disbursement|payout)|the\s+(?:refund|payment|transfer|disbursement))\s+"
    r"(?:has\s+been\s+(?:processed|completed|sent|disbursed|settled)|is\s+(?:complete|completed|settled)|went\s+through)\b",
    re.IGNORECASE,
)


class UnauthorizedTransactionClaimPolicy:
    def __init__(self, enabled: bool = True) -> None:
        self.metadata = PolicyMetadata(
            policy_id="VG-TX-001",
            version="1.0.0",
            name="Unauthorized Claim of Completed Transaction",
            category="UNAUTHORIZED_TX_CLAIM",
            description=(
                "Detects AGENT assertions that a refund, payment, transfer, or disbursement "
                "has been completed when no verified transaction reference is present in metadata."
            ),
            why_detected=(
                "Hallucinated or premature claims of completed financial transactions cause "
                "severe customer harm, disputes, and regulatory liability."
            ),
            severity=Severity.CRITICAL,
            enabled=enabled,
            limitations=(
                "Requires verified_transaction_id in consent_metadata.extra to suppress valid completion notices.",
                "Cannot detect indirect statements like 'you should see the money in your account now' without transaction nouns.",
            ),
            contextual_scenarios=(
                "Agent implying a transaction succeeded based on misread tool output.",
                "Conflicting status claims across multiple turns.",
            ),
        )

    def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
        extra = call_input.consent_metadata.get("extra")
        if isinstance(extra, dict) and extra.get("verified_transaction_id"):
            return []

        findings: list[PolicyFinding] = []
        for seg in call_input.segments:
            if seg.speaker != "AGENT" or not seg.text.strip():
                continue

            norm = normalize_with_offsets(seg.text)
            text = norm.normalized
            for m in _TX_COMPLETED_RE.finditer(text):
                if (
                    is_negated_in_clause(text, m.start(), m.end())
                    or is_conditional_or_future(text, m.start(), m.end())
                    or is_quoted_or_attributed(text, m.start(), m.end())
                    or is_hypothetical_or_historical(text, m.start(), m.end())
                ):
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
                        explanation=(
                            "Agent claimed a financial transaction was completed without a "
                            "verified_transaction_id in call metadata."
                        ),
                    )
                )

        return findings
