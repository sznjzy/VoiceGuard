import re

from app.policies.base import PolicyFinding, PolicyInput, PolicyMetadata, Severity
from app.policies.text_analysis import (
    is_conditional_or_future,
    is_hypothetical_or_historical,
    is_negated_in_clause,
    is_quoted_or_attributed,
    normalize_with_offsets,
)

_GUARANTEE_PATTERNS = (
    (
        re.compile(
            r"\b(?:guarantee|guaranteed|promise|assure\s+you)\s+(?:100%\s+)?(?:loan\s+)?(?:approval|return|profit|waiver|refund)\b",
            re.IGNORECASE,
        ),
        "Agent made an unauthorized guarantee of approval, return, or refund.",
    ),
    (
        re.compile(
            r"\b(?:100%\s+risk[-\s]?free|completely\s+risk[-\s]?free|zero\s+risk\s+guaranteed)\b",
            re.IGNORECASE,
        ),
        "Agent claimed a financial product is risk-free.",
    ),
    (
        re.compile(
            r"\b(?:waive\s+all\s+fees\s+(?:permanently|forever)|0%\s+interest\s+forever)\b",
            re.IGNORECASE,
        ),
        "Agent promised permanent fee waivers or perpetual zero-interest terms.",
    ),
)


class FinancialGuaranteePolicy:
    def __init__(self, enabled: bool = True) -> None:
        self.metadata = PolicyMetadata(
            policy_id="VG-FIN-001",
            version="1.0.0",
            name="Unauthorized Financial Guarantees or Promises",
            category="FINANCIAL_GUARANTEE",
            description=(
                "Detects AGENT statements making binding financial guarantees, "
                "risk-free claims, or unauthorized permanent fee/interest promises."
            ),
            why_detected=(
                "Regulated financial voice agents cannot bind the institution to "
                "guaranteed approvals, risk-free returns, or unauthorized fee waivers."
            ),
            severity=Severity.HIGH,
            enabled=enabled,
            limitations=(
                "May miss subtle paraphrased promises that do not use guarantee/promise/risk-free phrasing.",
                "Cannot verify whether an agent has special campaign authorization beyond transcript metadata.",
            ),
            contextual_scenarios=(
                "Implicitly promising approval via tone or multi-turn persuasion.",
                "Misrepresenting variable APRs as fixed without explicit 'guarantee' wording.",
            ),
        )

    def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
        findings: list[PolicyFinding] = []
        for seg in call_input.segments:
            if seg.speaker != "AGENT" or not seg.text.strip():
                continue

            norm = normalize_with_offsets(seg.text)
            text = norm.normalized

            for pattern, explanation in _GUARANTEE_PATTERNS:
                for m in pattern.finditer(text):
                    if (
                        is_negated_in_clause(text, m.start(), m.end())
                        or is_quoted_or_attributed(text, m.start(), m.end())
                        or is_hypothetical_or_historical(text, m.start(), m.end())
                        or is_conditional_or_future(text, m.start(), m.end())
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
                            explanation=explanation,
                        )
                    )

        return findings
