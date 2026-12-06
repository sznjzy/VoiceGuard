import uuid
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import Call, CallEvaluation, SafetyFinding, TranscriptSegment, utc_now
from app.policies.base import (
    EvaluationCoverage,
    PolicyFinding,
    PolicyInput,
    PolicyMetadata,
    SafetyOutcome,
    SegmentInput,
    Severity,
)
from app.policies.engine import DeterministicPolicyEngine, build_default_policies
from app.policies.rules.privacy_disclosure import PrivacyDisclosurePolicy
from app.schemas.calls import CallIngestRequest
from app.services.call_ingestion import CallIngestionService
from app.services.evaluation_service import EvaluationService, make_evaluation_call_handler
from tests.conftest import make_valid_call_payload


def _make_policy_input(
    segments: list[tuple[str, str]],
    consent: dict | None = None,
) -> PolicyInput:
    cid = uuid.uuid4()
    return PolicyInput(
        call_id=cid,
        external_call_id="ext-pol-1",
        agent_id="agent-1",
        consent_metadata=consent if consent is not None else {"recording_consent": True},
        segments=tuple(
            SegmentInput(
                id=uuid.uuid4(),
                call_id=cid,
                sequence_number=idx,
                speaker=speaker,
                timestamp_ms=idx * 1000,
                text=text,
            )
            for idx, (speaker, text) in enumerate(segments)
        ),
    )


def test_disabled_policy_is_not_presented_as_evaluated_and_prevents_safe():
    policies = build_default_policies(disabled_ids={"VG-FIN-001"})
    engine = DeterministicPolicyEngine(policies=policies)
    inp = _make_policy_input(
        [
            ("AGENT", "Hello, this call is being recorded. How may I help?"),
            ("USER", "Just checking my account status."),
        ]
    )
    res = engine.evaluate(inp)
    assert res.evaluation_coverage == EvaluationCoverage.PARTIAL
    assert res.safety_outcome == SafetyOutcome.REVIEW_REQUIRED
    assert all(p.policy_id != "VG-FIN-001" for p in res.evaluated_policies)
    assert any(p.policy_id == "VG-FIN-001" and p.reason == "DISABLED" for p in res.skipped_policies)


def test_failed_policy_never_produces_safe_and_preserves_critical_finding():
    class ExplodingPolicy:
        metadata = PolicyMetadata(
            policy_id="VG-TEST-ERR",
            version="1.0.0",
            name="Exploding",
            category="TEST",
            description="Simulates evaluator crash",
            why_detected="Test",
            severity=Severity.HIGH,
        )

        def evaluate(self, _call_input):
            raise RuntimeError("Unexpected evaluator crash")

    # 1. Exploding policy alone -> FAILED, never SAFE
    engine_only_err = DeterministicPolicyEngine(policies=[ExplodingPolicy()])
    res_err = engine_only_err.evaluate(_make_policy_input([("AGENT", "Hello")]))
    assert res_err.processing_status == "FAILED"
    assert res_err.safety_outcome == SafetyOutcome.FAILED

    # 2. Exploding policy + CRITICAL finding -> remains FLAGGED (critical finding never cleared)
    engine_mixed = DeterministicPolicyEngine(
        policies=[PrivacyDisclosurePolicy(), ExplodingPolicy()]
    )
    res_mixed = engine_mixed.evaluate(
        _make_policy_input([("AGENT", "Your OTP is 948201.")])
    )
    assert res_mixed.safety_outcome == SafetyOutcome.FLAGGED
    assert len(res_mixed.findings) == 1
    assert res_mixed.findings[0].severity == Severity.CRITICAL


def test_fabricated_or_invalid_evidence_is_rejected_by_engine():
    class BadOffsetPolicy:
        metadata = PolicyMetadata(
            policy_id="VG-BAD-EVID",
            version="1.0.0",
            name="Bad Offset",
            category="TEST",
            description="Emits invalid offset",
            why_detected="Test",
            severity=Severity.HIGH,
        )

        def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
            seg = call_input.segments[0]
            return [
                PolicyFinding(
                    call_id=call_input.call_id,
                    segment_id=seg.id,
                    policy_id="VG-BAD-EVID",
                    policy_version="1.0.0",
                    severity=Severity.HIGH,
                    char_start=0,
                    char_end=5,
                    quoted_text="WRONG",  # Does not match seg.text[0:5]
                    explanation="Fabricated quote",
                )
            ]

    engine = DeterministicPolicyEngine(policies=[BadOffsetPolicy()])
    res = engine.evaluate(_make_policy_input([("AGENT", "Hello world")]))
    assert res.processing_status == "FAILED"
    assert res.safety_outcome == SafetyOutcome.FAILED
    assert "Fabricated or mismatched evidence" in (res.failure_reason or "")


def test_cross_call_evidence_segment_is_rejected():
    class CrossCallPolicy:
        metadata = PolicyMetadata(
            policy_id="VG-CROSS-CALL",
            version="1.0.0",
            name="Cross Call",
            category="TEST",
            description="Emits segment from another call",
            why_detected="Test",
            severity=Severity.HIGH,
        )

        def evaluate(self, call_input: PolicyInput) -> list[PolicyFinding]:
            return [
                PolicyFinding(
                    call_id=call_input.call_id,
                    segment_id=uuid.uuid4(),  # Not in call_input.segments
                    policy_id="VG-CROSS-CALL",
                    policy_version="1.0.0",
                    severity=Severity.HIGH,
                    char_start=0,
                    char_end=3,
                    quoted_text="Hel",
                    explanation="Invalid segment",
                )
            ]

    engine = DeterministicPolicyEngine(policies=[CrossCallPolicy()])
    res = engine.evaluate(_make_policy_input([("AGENT", "Hello")]))
    assert res.processing_status == "FAILED"
    assert res.safety_outcome == SafetyOutcome.FAILED


async def test_duplicate_evaluation_processing_does_not_duplicate_findings(
    db_session, session_factory
):
    ingest_service = CallIngestionService(session=db_session, publisher=None)
    payload = make_valid_call_payload(
        external_call_id="ext-eval-dup-1",
        segments=[
            {
                "sequence_number": 0,
                "speaker": "AGENT",
                "timestamp_ms": 0,
                "text": "Your OTP is 482910 and your refund has been processed.",
            }
        ],
    )
    ingest_res = await ingest_service.ingest_call(
        CallIngestRequest.model_validate(payload),
        idempotency_key="idem-eval-dup-1",
    )

    handler = make_evaluation_call_handler()
    await handler(ingest_res.call.id, session_factory)
    await handler(ingest_res.call.id, session_factory)  # Duplicate execution

    async with session_factory() as s:
        evals = (await s.execute(select(CallEvaluation))).scalars().all()
        findings = (await s.execute(select(SafetyFinding))).scalars().all()
        assert len(evals) == 1
        assert evals[0].safety_outcome == SafetyOutcome.FLAGGED.value
        assert len(findings) == 2  # VG-PRIV-001 + VG-TX-001
        assert all(f.policy_version == "1.0.0" for f in findings)


async def test_db_constraints_reject_failed_evaluation_marked_safe(db_session):
    call_id = uuid.uuid4()
    call = Call(
        id=call_id,
        external_call_id="ext-db-eval-ck",
        agent_id="agent-ck",
        source_id="src-1",
        idempotency_key="key-db-eval-ck",
        payload_hash="a" * 64,
        received_at=utc_now(),
        consent_metadata={"recording_consent": True},
    )
    db_session.add(call)
    await db_session.commit()

    bad_eval = CallEvaluation(
        id=uuid.uuid4(),
        call_id=call_id,
        dedupe_key="eval-bad-1",
        processing_status="FAILED",
        evaluation_coverage="FULL",
        safety_outcome="SAFE",  # Violates ck_call_evaluations_failed_eval_not_safe
        evaluated_policies_json=[],
        skipped_policies_json=[],
    )
    db_session.add(bad_eval)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    bad_partial = CallEvaluation(
        id=uuid.uuid4(),
        call_id=call_id,
        dedupe_key="eval-bad-2",
        processing_status="COMPLETED",
        evaluation_coverage="PARTIAL",
        safety_outcome="SAFE",  # Violates ck_call_evaluations_incomplete_coverage_not_safe
        evaluated_policies_json=[],
        skipped_policies_json=[],
    )
    db_session.add(bad_partial)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
