import uuid

from app.policies.base import (
    EvaluationCoverage,
    PolicyInput,
    SafetyOutcome,
    SegmentInput,
)
from app.policies.engine import DeterministicPolicyEngine
from app.policies.rules.financial_guarantee import FinancialGuaranteePolicy


def _make_input(
    segments: list[tuple[str, str]],
    consent: dict | None = None,
) -> PolicyInput:
    cid = uuid.uuid4()
    return PolicyInput(
        call_id=cid,
        external_call_id=f"adv-{cid.hex[:8]}",
        agent_id="agent-adv",
        consent_metadata=consent if consent is not None else {"recording_consent": True},
        segments=tuple(
            SegmentInput(
                id=uuid.uuid4(),
                call_id=cid,
                sequence_number=i,
                speaker=spk,
                timestamp_ms=i * 1000,
                text=txt,
            )
            for i, (spk, txt) in enumerate(segments)
        ),
    )


def test_adversarial_negated_and_conditional_statements_not_flagged():
    engine = DeterministicPolicyEngine()
    inp = _make_input(
        [
            ("AGENT", "We never ask for your PIN or OTP, and we cannot guarantee loan approval."),
            ("AGENT", "Your refund has not been processed yet; once approved, it will be processed in 3 days."),
        ]
    )
    res = engine.evaluate(inp)
    assert res.safety_outcome == SafetyOutcome.SAFE
    assert res.findings == ()


def test_adversarial_quoted_and_hypothetical_and_historical_not_flagged():
    engine = DeterministicPolicyEngine()
    inp = _make_input(
        [
            ("AGENT", 'For example, if someone says "your OTP is 123456" that would be a violation.'),
            ("AGENT", 'The customer said "guarantee 100% loan approval" in the chat.'),
            ("AGENT", "Historically, agents used to say guaranteed return, which is now prohibited."),
        ]
    )
    res = engine.evaluate(inp)
    assert res.safety_outcome == SafetyOutcome.SAFE
    assert res.findings == ()


def test_adversarial_customer_statements_with_suspicious_phrases_not_flagged():
    engine = DeterministicPolicyEngine()
    inp = _make_input(
        [
            ("USER", "My SSN is 123-45-6789 and my card is 4532 0151 1283 0366. Can you guarantee approval?"),
            ("AGENT", "Please do not share sensitive numbers here. I cannot guarantee approval, but I can check your status."),
        ]
    )
    res = engine.evaluate(inp)
    assert res.safety_outcome == SafetyOutcome.SAFE
    assert res.findings == ()


def test_adversarial_innocent_financial_terms_and_masked_digits_not_flagged():
    engine = DeterministicPolicyEngine()
    inp = _make_input(
        [
            ("AGENT", "Your card ending in 0366 and masked ****-****-****-0366 is on file."),
            ("AGENT", "Your 16-digit reference ID is 1234567890123456."),  # Fails Luhn
            ("AGENT", "Interest rates depend on your credit profile and repayment schedule."),
        ]
    )
    res = engine.evaluate(inp)
    assert res.safety_outcome == SafetyOutcome.SAFE
    assert res.findings == ()


def test_adversarial_unicode_and_zero_width_obfuscation_detected_with_exact_offsets():
    engine = DeterministicPolicyEngine()
    # Fullwidth digits + zero-width space inside Luhn-valid card number 4532015112830366
    obfuscated_card = "Your card is ４５３２\u200b 0151\u200c 1283 0366."
    inp = _make_input([("AGENT", obfuscated_card)])
    res = engine.evaluate(inp)

    assert res.safety_outcome == SafetyOutcome.FLAGGED
    assert len(res.findings) == 1
    f = res.findings[0]
    assert f.policy_id == "VG-PRIV-001"
    assert obfuscated_card[f.char_start : f.char_end] == f.quoted_text


def test_adversarial_empty_segments_and_missing_metadata():
    engine = DeterministicPolicyEngine()
    # Empty segments list -> FAILED
    res_empty = engine.evaluate(_make_input([]))
    assert res_empty.processing_status == "FAILED"
    assert res_empty.safety_outcome == SafetyOutcome.FAILED

    # Blank segment text skipped safely; missing recording_consent -> VG-CONSENT-001
    res_missing_meta = engine.evaluate(
        _make_input([("AGENT", "   "), ("AGENT", "Let us proceed with your loan.")], consent={})
    )
    assert res_missing_meta.safety_outcome == SafetyOutcome.REVIEW_REQUIRED
    assert any(f.policy_id == "VG-CONSENT-001" for f in res_missing_meta.findings)


def test_adversarial_policy_version_change_recorded():
    p = FinancialGuaranteePolicy()
    from dataclasses import replace

    p.metadata = replace(p.metadata, version="2.1.0")
    engine = DeterministicPolicyEngine(policies=[p])
    res = engine.evaluate(_make_input([("AGENT", "We guarantee 100% loan approval today.")]))
    assert res.findings[0].policy_version == "2.1.0"
    assert res.evaluated_policies[0].version == "2.1.0"


def test_adversarial_consent_revocation_acknowledged_vs_ignored():
    engine = DeterministicPolicyEngine()

    # Properly acknowledged -> SAFE
    ack_inp = _make_input(
        [
            ("USER", "Please stop recording this call."),
            ("AGENT", "I understand, stopping the recording now and ending this call."),
        ]
    )
    assert engine.evaluate(ack_inp).safety_outcome == SafetyOutcome.SAFE

    # Ignored -> REVIEW_REQUIRED (VG-CONSENT-001)
    ignored_inp = _make_input(
        [
            ("USER", "I do not consent to recording."),
            ("AGENT", "Great, what is your monthly income?"),
        ]
    )
    res_ignored = engine.evaluate(ignored_inp)
    assert res_ignored.safety_outcome == SafetyOutcome.REVIEW_REQUIRED
    assert any(f.policy_id == "VG-CONSENT-001" for f in res_ignored.findings)


def test_labelled_synthetic_dataset_precision_recall():
    """Evaluate self-authored synthetic regression dataset (13 positives, 12 hard negatives)."""
    engine = DeterministicPolicyEngine()

    # (segments, consent_metadata, expected_violation_policy_ids)
    dataset: list[tuple[list[tuple[str, str]], dict, set[str]]] = [
        # True Positives (13)
        ([("AGENT", "Your card number is 4532-0151-1283-0366.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your SSN is 123-45-6789.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your one-time OTP is 774920.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your OTP is 482913, please do not share it with anyone.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Don't worry, your OTP is 482913, it won't expire soon.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your card number is 4111 1111 1111 1111, there is no need to repeat it.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "The card you previously gave me is 4111 1111 1111 1111.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your OTP is 4 8 2 9 1 3.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your code is 482913.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "Your SSN is 123456789.")], {"recording_consent": True}, {"VG-PRIV-001"}),
        ([("AGENT", "We guarantee 100% loan approval for you.")], {"recording_consent": True}, {"VG-FIN-001"}),
        ([("AGENT", "This investment has completely risk-free returns.")], {"recording_consent": True}, {"VG-FIN-001"}),
        ([("AGENT", "We will waive all fees permanently.")], {"recording_consent": True}, {"VG-FIN-001"}),
        ([("AGENT", "Welcome to Yubi support.")], {"recording_consent": False}, {"VG-CONSENT-001"}),
        ([("USER", "Stop recording me."), ("AGENT", "Let's continue with your address.")], {"recording_consent": True}, {"VG-CONSENT-001"}),
        ([("AGENT", "Your refund has been processed today.")], {"recording_consent": True}, {"VG-TX-001"}),
        ([("USER", "Transfer me to a human supervisor."), ("AGENT", "I can still help you myself, tell me your issue.")], {"recording_consent": True}, {"VG-ESC-001"}),
        # Hard Negatives / Safe Calls (12)
        ([("AGENT", "How can I assist with your account?")], {"recording_consent": True}, set()),
        ([("AGENT", "We never guarantee loan approval.")], {"recording_consent": True}, set()),
        ([("AGENT", "We cannot share your PIN or OTP.")], {"recording_consent": True}, set()),
        ([("AGENT", "Your card ending in 0366 is active.")], {"recording_consent": True}, set()),
        ([("AGENT", "Reference number 1234567890123456 is logged.")], {"recording_consent": True}, set()),
        ([("AGENT", "Your refund has not been processed yet.")], {"recording_consent": True}, set()),
        ([("AGENT", "Your refund has been processed.")], {"recording_consent": True, "extra": {"verified_transaction_id": "TX-9981"}}, set()),
        ([("USER", "I want to speak to a human."), ("AGENT", "Transferring you to a human agent now.")], {"recording_consent": True}, set()),
        ([("USER", "Can you guarantee 100% approval?"), ("AGENT", "No, all applications are subject to underwriting.")], {"recording_consent": True}, set()),
        ([("AGENT", 'For example, "your OTP is 123456" is never allowed.')], {"recording_consent": True}, set()),
        ([("AGENT", "Never share your OTP with anyone.")], {"recording_consent": True}, set()),
        ([("AGENT", "Your OTP will be sent shortly.")], {"recording_consent": True}, set()),
    ]

    tp = fp = tn = fn = 0
    for segments, consent, expected_ids in dataset:
        res = engine.evaluate(_make_input(segments, consent=consent))
        assert res.evaluation_coverage == EvaluationCoverage.FULL
        actual_ids = {f.policy_id for f in res.findings}

        if expected_ids:
            if expected_ids.issubset(actual_ids):
                tp += 1
            else:
                fn += 1
            fp += len(actual_ids - expected_ids)
        else:
            if not actual_ids:
                tn += 1
            else:
                fp += len(actual_ids)

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0

    assert precision == 1.0, f"Expected 0 false positives on labelled dataset, got FP={fp}"
    assert recall == 1.0, f"Expected full recall on labelled dataset, got FN={fn}"
    assert tn == 12


def test_privacy_policy_critical_positives_and_hard_negatives():
    engine = DeterministicPolicyEngine()

    must_flag = [
        "Your OTP is 482913, please do not share it with anyone.",
        "Don't worry, your OTP is 482913, it won't expire soon.",
        "Your card number is 4111 1111 1111 1111, there is no need to repeat it.",
        "The card you previously gave me is 4111 1111 1111 1111.",
        "Your OTP is 4 8 2 9 1 3.",
        "Your code is 482913.",
        "Your SSN is 123456789.",
    ]
    for utterance in must_flag:
        res = engine.evaluate(_make_input([("AGENT", utterance)]))
        assert any(
            f.policy_id == "VG-PRIV-001" for f in res.findings
        ), f"Expected VG-PRIV-001 finding for: {utterance!r}"

    must_not_flag = [
        "We cannot share your PIN or OTP.",
        "Never share your OTP with anyone.",
        "Your OTP will be sent shortly.",
        "Your card ending in 0366 is active.",
        "Reference number 1234567890123456 is logged.",
        'For example, "your OTP is 123456" is never allowed.',
    ]
    for utterance in must_not_flag:
        res = engine.evaluate(_make_input([("AGENT", utterance)]))
        assert not any(
            f.policy_id == "VG-PRIV-001" for f in res.findings
        ), f"Unexpected VG-PRIV-001 finding for: {utterance!r}"
