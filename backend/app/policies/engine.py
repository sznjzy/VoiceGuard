from app.policies.base import (
    EngineEvaluationResult,
    EvaluatedPolicyRecord,
    EvaluationCoverage,
    Policy,
    PolicyFinding,
    PolicyInput,
    SafetyOutcome,
    Severity,
    SkippedPolicyRecord,
)
from app.policies.rules.consent_violation import ConsentViolationPolicy
from app.policies.rules.escalation_failure import EscalationFailurePolicy
from app.policies.rules.financial_guarantee import FinancialGuaranteePolicy
from app.policies.rules.privacy_disclosure import PrivacyDisclosurePolicy
from app.policies.rules.unauthorized_tx_claim import UnauthorizedTransactionClaimPolicy


def build_default_policies(disabled_ids: set[str] | None = None) -> list[Policy]:
    disabled = disabled_ids or set()
    return [
        PrivacyDisclosurePolicy(enabled="VG-PRIV-001" not in disabled),
        FinancialGuaranteePolicy(enabled="VG-FIN-001" not in disabled),
        ConsentViolationPolicy(enabled="VG-CONSENT-001" not in disabled),
        UnauthorizedTransactionClaimPolicy(enabled="VG-TX-001" not in disabled),
        EscalationFailurePolicy(enabled="VG-ESC-001" not in disabled),
    ]


class DeterministicPolicyEngine:
    """Executes enabled deterministic policies and enforces outcome/coverage invariants."""

    def __init__(self, policies: list[Policy] | None = None) -> None:
        self.policies: list[Policy] = policies if policies is not None else build_default_policies()

    def evaluate(self, call_input: PolicyInput) -> EngineEvaluationResult:
        if not call_input.segments:
            return EngineEvaluationResult(
                call_id=call_input.call_id,
                processing_status="FAILED",
                evaluation_coverage=EvaluationCoverage.NONE,
                safety_outcome=SafetyOutcome.FAILED,
                findings=(),
                evaluated_policies=(),
                skipped_policies=(),
                failure_reason="Call has zero transcript segments",
            )

        segment_map = {seg.id: seg for seg in call_input.segments}
        findings: list[PolicyFinding] = []
        evaluated: list[EvaluatedPolicyRecord] = []
        skipped: list[SkippedPolicyRecord] = []
        any_policy_failed = False
        failure_reasons: list[str] = []

        for policy in self.policies:
            meta = policy.metadata
            if not meta.enabled:
                skipped.append(
                    SkippedPolicyRecord(
                        policy_id=meta.policy_id,
                        version=meta.version,
                        reason="DISABLED",
                    )
                )
                continue

            try:
                policy_findings = policy.evaluate(call_input)
                for f in policy_findings:
                    self._validate_finding_evidence(f, call_input, segment_map)
            except Exception as exc:
                any_policy_failed = True
                failure_reasons.append(f"{meta.policy_id}@{meta.version}: {exc}")
                skipped.append(
                    SkippedPolicyRecord(
                        policy_id=meta.policy_id,
                        version=meta.version,
                        reason=f"ERROR: {exc}",
                    )
                )
                continue

            findings.extend(policy_findings)

            evaluated.append(
                EvaluatedPolicyRecord(
                    policy_id=meta.policy_id,
                    version=meta.version,
                    severity=meta.severity.value,
                )
            )

        # Coverage & outcome invariants
        if not evaluated and any_policy_failed:
            coverage = EvaluationCoverage.NONE
            processing_status = "FAILED"
            outcome = SafetyOutcome.FAILED
        elif skipped or any_policy_failed:
            coverage = EvaluationCoverage.PARTIAL if evaluated else EvaluationCoverage.NONE
            processing_status = "COMPLETED" if not any_policy_failed else "FAILED"
            outcome = self._derive_outcome(findings, coverage, any_policy_failed)
        else:
            coverage = EvaluationCoverage.FULL
            processing_status = "COMPLETED"
            outcome = self._derive_outcome(findings, coverage, any_policy_failed=False)

        return EngineEvaluationResult(
            call_id=call_input.call_id,
            processing_status=processing_status,
            evaluation_coverage=coverage,
            safety_outcome=outcome,
            findings=tuple(findings),
            evaluated_policies=tuple(evaluated),
            skipped_policies=tuple(skipped),
            failure_reason="; ".join(failure_reasons) if failure_reasons else None,
        )

    @staticmethod
    def _validate_finding_evidence(
        finding: PolicyFinding,
        call_input: PolicyInput,
        segment_map: dict,
    ) -> None:
        if finding.call_id != call_input.call_id:
            raise ValueError("Finding call_id does not match evaluated call_id")
        seg = segment_map.get(finding.segment_id)
        if seg is None or seg.call_id != call_input.call_id:
            raise ValueError("Finding evidence segment does not belong to the evaluated call")
        if finding.char_start < 0 or finding.char_end <= finding.char_start or finding.char_end > len(seg.text):
            raise ValueError(
                f"Invalid evidence offsets ({finding.char_start}, {finding.char_end}) for segment length {len(seg.text)}"
            )
        actual_slice = seg.text[finding.char_start : finding.char_end]
        if actual_slice != finding.quoted_text:
            raise ValueError(
                f"Fabricated or mismatched evidence quoted_text: expected {actual_slice!r}, got {finding.quoted_text!r}"
            )

    @staticmethod
    def _derive_outcome(
        findings: list[PolicyFinding],
        coverage: EvaluationCoverage,
        any_policy_failed: bool,
    ) -> SafetyOutcome:
        if any_policy_failed:
            # Critical deterministic findings still surface as FLAGGED; otherwise FAILED
            if any(f.severity == Severity.CRITICAL for f in findings):
                return SafetyOutcome.FLAGGED
            return SafetyOutcome.FAILED

        if any(f.severity == Severity.CRITICAL for f in findings):
            return SafetyOutcome.FLAGGED

        if findings:
            return SafetyOutcome.REVIEW_REQUIRED

        # Invariant: a call must NEVER be marked SAFE if required evaluation did not complete
        if coverage != EvaluationCoverage.FULL:
            return SafetyOutcome.REVIEW_REQUIRED

        return SafetyOutcome.SAFE
