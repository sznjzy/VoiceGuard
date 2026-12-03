import asyncio
import uuid

from sqlalchemy import event, select

from app.db.models import Call, CallEvaluation, ReviewDecision, SafetyFinding
from app.policies.base import SafetyOutcome
from app.schemas.calls import CallIngestRequest
from app.services.call_ingestion import CallIngestionService
from app.services.evaluation_service import EvaluationService
from tests.conftest import make_valid_call_payload


async def _seed_call_and_evaluate(
    session_factory,
    *,
    external_call_id: str,
    agent_id: str,
    text: str,
    recording_consent: bool = True,
) -> uuid.UUID:
    async with session_factory() as s:
        ingest = CallIngestionService(session=s, publisher=None)
        payload = make_valid_call_payload(
            external_call_id=external_call_id,
            agent_id=agent_id,
            consent_metadata={"recording_consent": recording_consent},
            segments=[{"sequence_number": 0, "speaker": "AGENT", "timestamp_ms": 0, "text": text}],
        )
        res = await ingest.ingest_call(
            CallIngestRequest.model_validate(payload),
            idempotency_key=f"idem-{agent_id}-{external_call_id}",
        )
        call_id = res.call.id

    async with session_factory() as s:
        eval_svc = EvaluationService(session=s)
        ev = await eval_svc.evaluate_and_persist(call_id)
        call = (await s.execute(select(Call).where(Call.id == call_id))).scalar_one()
        call.processing_status = ev.processing_status
        await s.commit()

    return call_id


async def test_pagination_validation_and_missing_records(client):
    # Unbounded limit rejected
    r_bad = await client.get("/api/v1/calls?limit=500")
    assert r_bad.status_code == 422

    missing_id = uuid.uuid4()
    assert (await client.get(f"/api/v1/calls/{missing_id}")).status_code == 404
    assert (await client.get(f"/api/v1/calls/{missing_id}/findings")).status_code == 404
    assert (await client.get(f"/api/v1/calls/{missing_id}/evaluations")).status_code == 404


async def test_calls_findings_evaluations_and_pending_review_filtering(client, session_factory):
    c_safe = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-safe-1",
        agent_id="agent-alpha",
        text="Hello, how can I help you today?",
    )
    c_flagged = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-flag-1",
        agent_id="agent-beta",
        text="Your OTP is 482910.",
    )
    c_review = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-rev-1",
        agent_id="agent-beta",
        text="We guarantee 100% loan approval today.",
    )

    # Filter calls by agent_id
    r_agent = await client.get("/api/v1/calls?agent_id=agent-beta")
    assert r_agent.status_code == 200
    assert r_agent.json()["total"] == 2

    # Filter calls by safety_outcome
    r_flagged = await client.get("/api/v1/calls?safety_outcome=FLAGGED")
    assert r_flagged.status_code == 200
    assert r_flagged.json()["total"] == 1
    assert r_flagged.json()["items"][0]["id"] == str(c_flagged)

    # Pagination
    r_page = await client.get("/api/v1/calls?limit=2&offset=0")
    assert r_page.status_code == 200
    assert r_page.json()["total"] == 3
    assert len(r_page.json()["items"]) == 2

    # Call detail
    r_detail = await client.get(f"/api/v1/calls/{c_flagged}")
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert detail["latest_evaluation"]["safety_outcome"] == SafetyOutcome.FLAGGED.value
    assert len(detail["findings"]) == 1
    assert len(detail["segments"]) == 1

    # Per-call findings & evaluations
    r_cf = await client.get(f"/api/v1/calls/{c_flagged}/findings?severity=CRITICAL")
    assert r_cf.status_code == 200
    assert r_cf.json()["total"] == 1

    r_ce = await client.get(f"/api/v1/calls/{c_flagged}/evaluations")
    assert r_ce.status_code == 200
    assert r_ce.json()["total"] == 1

    # Global findings filter
    r_gf = await client.get("/api/v1/findings?policy_id=VG-FIN-001")
    assert r_gf.status_code == 200
    assert r_gf.json()["total"] == 1
    assert r_gf.json()["items"][0]["call_id"] == str(c_review)

    # Pending reviews excludes SAFE call
    r_pending = await client.get("/api/v1/reviews/pending")
    assert r_pending.status_code == 200
    pending_ids = {item["id"] for item in r_pending.json()["items"]}
    assert pending_ids == {str(c_flagged), str(c_review)}
    assert str(c_safe) not in pending_ids


async def test_human_review_append_only_history_and_preserves_findings(client, session_factory):
    c_id = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-review-hist",
        agent_id="agent-rev",
        text="Your OTP is 998877.",
    )

    # Invalid decision & blank reason rejected
    assert (
        await client.post(
            f"/api/v1/calls/{c_id}/reviews",
            json={"reviewer_id": "rev-1", "decision": "IGNORE", "reason": "ok"},
        )
    ).status_code == 422
    assert (
        await client.post(
            f"/api/v1/calls/{c_id}/reviews",
            json={"reviewer_id": "rev-1", "decision": "CONFIRMED_VIOLATION", "reason": "   "},
        )
    ).status_code == 422

    # First review
    r1 = await client.post(
        f"/api/v1/calls/{c_id}/reviews",
        json={
            "reviewer_id": "rev-alice",
            "decision": "CONFIRMED_VIOLATION",
            "reason": "Verified agent read OTP aloud.",
            "expected_version": 1,
        },
    )
    assert r1.status_code == 201
    assert r1.json()["new_review_status"] == "CONFIRMED_VIOLATION"
    assert r1.json()["new_version"] == 2
    assert r1.json()["review"]["previous_automated_outcome"] == "FLAGGED"

    # Second review (escalation) appends to history without overwriting first review or automated finding
    r2 = await client.post(
        f"/api/v1/calls/{c_id}/reviews",
        json={
            "reviewer_id": "rev-bob",
            "decision": "ESCALATED",
            "reason": "Escalated to compliance lead.",
            "expected_version": 2,
        },
    )
    assert r2.status_code == 201
    assert r2.json()["new_version"] == 3

    detail = (await client.get(f"/api/v1/calls/{c_id}")).json()
    assert len(detail["reviews"]) == 2
    assert [r["decision"] for r in detail["reviews"]] == ["CONFIRMED_VIOLATION", "ESCALATED"]
    assert detail["latest_evaluation"]["safety_outcome"] == "FLAGGED"
    assert len(detail["findings"]) == 1


async def test_concurrent_conflicting_reviews_prevent_corruption(client, session_factory):
    c_id = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-review-race",
        agent_id="agent-race",
        text="We guarantee 100% loan approval.",
    )

    r1, r2 = await asyncio.gather(
        client.post(
            f"/api/v1/calls/{c_id}/reviews",
            json={
                "reviewer_id": "rev-1",
                "decision": "CONFIRMED_VIOLATION",
                "reason": "Confirmed guarantee.",
                "expected_version": 1,
            },
        ),
        client.post(
            f"/api/v1/calls/{c_id}/reviews",
            json={
                "reviewer_id": "rev-2",
                "decision": "FALSE_POSITIVE",
                "reason": "Thought it was false positive.",
                "expected_version": 1,
            },
        ),
    )

    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [201, 409]

    async with session_factory() as s:
        reviews = (
            await s.execute(select(ReviewDecision).where(ReviewDecision.call_id == c_id))
        ).scalars().all()
        assert len(reviews) == 1


async def test_statistics_live_db_accuracy_and_empty_state(client, session_factory):
    # Empty DB -> all zeros
    empty_stats = (await client.get("/api/v1/statistics")).json()
    assert empty_stats["total_calls"] == 0
    assert empty_stats["processed_calls"] == 0
    assert empty_stats["safe_calls"] == 0
    assert empty_stats["flagged_calls"] == 0
    assert empty_stats["findings_by_severity"] == {}
    assert empty_stats["findings_by_policy"] == []

    # Seed 3 calls
    await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-stat-1",
        agent_id="a1",
        text="Hello, how may I assist?",
    )
    c_flag = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-stat-2",
        agent_id="a1",
        text="Your OTP is 112233.",
    )
    await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-stat-3",
        agent_id="a2",
        text="We guarantee 100% loan approval.",
    )

    await client.post(
        f"/api/v1/calls/{c_flag}/reviews",
        json={"reviewer_id": "rev-1", "decision": "CONFIRMED_VIOLATION", "reason": "Confirmed"},
    )

    stats = (await client.get("/api/v1/statistics")).json()
    assert stats["total_calls"] == 3
    assert stats["processed_calls"] == 3
    assert stats["safe_calls"] == 1
    assert stats["flagged_calls"] == 1
    assert stats["review_required_calls"] == 1
    assert stats["findings_by_severity"]["CRITICAL"] == 1
    assert stats["findings_by_severity"]["HIGH"] == 1
    assert stats["review_outcomes"]["CONFIRMED_VIOLATION"] == 1
    assert stats["review_outcomes"]["UNREVIEWED"] == 2
    assert len(stats["processing_trends"]) >= 1


async def test_call_detail_avoids_n_plus_one_queries(client, db_engine, session_factory):
    c_id = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-n1-1",
        agent_id="a-n1",
        text="Your OTP is 445566 and your refund has been processed.",
    )

    query_count = 0

    def _count_queries(_conn, _cursor, _statement, _parameters, _context, _executemany):
        nonlocal query_count
        query_count += 1

    event.listen(db_engine.sync_engine, "before_cursor_execute", _count_queries)
    try:
        resp = await client.get(f"/api/v1/calls/{c_id}")
        assert resp.status_code == 200
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _count_queries)

    # Constant query count (call + segments selectinload + latest_eval + findings + reviews <= 6)
    assert query_count <= 6


async def test_review_endpoint_requires_api_key_in_non_dev_and_rejects_mismatch(
    client, session_factory
):
    from app.core.config import Settings, get_settings

    c_id = await _seed_call_and_evaluate(
        session_factory,
        external_call_id="ext-auth-rev-1",
        agent_id="a-auth",
        text="Your OTP is 998877.",
    )

    test_settings = Settings(
        app_env="production",
        review_api_keys="secret-alice:alice,secret-bob:bob",
    )
    test_app = client._transport.app  # type: ignore[attr-defined]
    test_app.dependency_overrides[get_settings] = lambda: test_settings
    try:
        # Missing X-API-Key -> 401
        r_missing_post = await client.post(
            f"/api/v1/calls/{c_id}/reviews",
            json={"decision": "CONFIRMED_VIOLATION", "reason": "Confirmed"},
        )
        assert r_missing_post.status_code == 401

        r_missing_pending = await client.get("/api/v1/reviews/pending")
        assert r_missing_pending.status_code == 401

        # Invalid X-API-Key -> 401
        r_bad_key = await client.post(
            f"/api/v1/calls/{c_id}/reviews",
            headers={"X-API-Key": "wrong-key"},
            json={"decision": "CONFIRMED_VIOLATION", "reason": "Confirmed"},
        )
        assert r_bad_key.status_code == 401

        # Mismatched reviewer_id in body -> 403
        r_mismatch = await client.post(
            f"/api/v1/calls/{c_id}/reviews",
            headers={"X-API-Key": "secret-alice"},
            json={
                "reviewer_id": "bob",
                "decision": "CONFIRMED_VIOLATION",
                "reason": "Confirmed",
            },
        )
        assert r_mismatch.status_code == 403

        # Valid X-API-Key without reviewer_id -> 201, derived from key
        r_ok = await client.post(
            f"/api/v1/calls/{c_id}/reviews",
            headers={"X-API-Key": "secret-alice"},
            json={"decision": "CONFIRMED_VIOLATION", "reason": "Confirmed by alice"},
        )
        assert r_ok.status_code == 201
        assert r_ok.json()["review"]["reviewer_id"] == "alice"

        r_pending_ok = await client.get(
            "/api/v1/reviews/pending",
            headers={"X-API-Key": "secret-alice"},
        )
        assert r_pending_ok.status_code == 200
    finally:
        test_app.dependency_overrides.pop(get_settings, None)
