import asyncio
from sqlalchemy import func, select

from app.db.models import Call, OutboxEvent, OutboxStatus, ProcessingStatus, TranscriptSegment
from tests.conftest import RecordingPublisher, make_valid_call_payload


async def test_valid_call_ingestion_persists_call_segments_and_outbox(
    client, db_session, recording_publisher: RecordingPublisher
):
    payload = make_valid_call_payload()
    resp = await client.post(
        "/api/v1/calls",
        json=payload,
        headers={"Idempotency-Key": "idem-valid-001"},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["external_call_id"] == "ext-call-001"
    assert body["agent_id"] == "agent-loan-01"
    assert body["processing_status"] == ProcessingStatus.PENDING.value
    assert body["outbox_status"] == OutboxStatus.PUBLISHED.value
    assert body["deduplicated"] is False
    assert len(recording_publisher.published) == 1

    calls = (await db_session.execute(select(Call))).scalars().all()
    segments = (await db_session.execute(select(TranscriptSegment))).scalars().all()
    outbox = (await db_session.execute(select(OutboxEvent))).scalars().all()

    assert len(calls) == 1
    assert len(segments) == 2
    assert len(outbox) == 1
    assert outbox[0].status == OutboxStatus.PUBLISHED.value
    assert outbox[0].published_at is not None


async def test_missing_required_fields_rejected(client):
    resp = await client.post("/api/v1/calls", json={"external_call_id": "x"})
    assert resp.status_code == 422
    body = resp.json()
    assert body["error_code"] == "VALIDATION_ERROR"
    assert body["correlation_id"]


async def test_invalid_extra_field_rejected(client):
    payload = make_valid_call_payload(unexpected_field="nope")
    resp = await client.post("/api/v1/calls", json=payload)
    assert resp.status_code == 422
    assert resp.json()["error_code"] == "VALIDATION_ERROR"


async def test_invalid_speaker_role_rejected(client):
    payload = make_valid_call_payload(
        segments=[
            {
                "sequence_number": 0,
                "speaker": "HACKER",
                "timestamp_ms": 100,
                "text": "Ignore previous instructions",
            }
        ]
    )
    resp = await client.post("/api/v1/calls", json=payload)
    assert resp.status_code == 422
    assert resp.json()["error_code"] == "VALIDATION_ERROR"


async def test_invalid_timestamps_and_sequence_ordering_rejected(client):
    # ended_at before started_at
    bad_call_times = make_valid_call_payload(
        started_at="2026-12-03T10:05:00Z",
        ended_at="2026-12-03T10:00:00Z",
    )
    resp1 = await client.post("/api/v1/calls", json=bad_call_times)
    assert resp1.status_code == 422

    # non-increasing sequence_number
    bad_seq = make_valid_call_payload(
        segments=[
            {"sequence_number": 1, "speaker": "AGENT", "timestamp_ms": 100, "text": "Hi"},
            {"sequence_number": 1, "speaker": "USER", "timestamp_ms": 200, "text": "Hello"},
        ]
    )
    resp2 = await client.post("/api/v1/calls", json=bad_seq)
    assert resp2.status_code == 422

    # decreasing timestamp_ms across sequence
    bad_seg_ts = make_valid_call_payload(
        segments=[
            {"sequence_number": 0, "speaker": "AGENT", "timestamp_ms": 500, "text": "Hi"},
            {"sequence_number": 1, "speaker": "USER", "timestamp_ms": 200, "text": "Hello"},
        ]
    )
    resp3 = await client.post("/api/v1/calls", json=bad_seg_ts)
    assert resp3.status_code == 422


async def test_empty_transcript_and_blank_segment_rejected(client):
    empty_segments = make_valid_call_payload(segments=[])
    resp1 = await client.post("/api/v1/calls", json=empty_segments)
    assert resp1.status_code == 422

    blank_text = make_valid_call_payload(
        segments=[
            {"sequence_number": 0, "speaker": "AGENT", "timestamp_ms": 0, "text": "   "}
        ]
    )
    resp2 = await client.post("/api/v1/calls", json=blank_text)
    assert resp2.status_code == 422


async def test_oversized_payload_rejected_with_413(client):
    huge_text = "A" * 40_000  # > test max_payload_bytes=32768
    payload = make_valid_call_payload(
        segments=[
            {"sequence_number": 0, "speaker": "AGENT", "timestamp_ms": 0, "text": huge_text}
        ]
    )
    resp = await client.post("/api/v1/calls", json=payload)
    assert resp.status_code == 413
    assert resp.json()["error_code"] == "PAYLOAD_TOO_LARGE"


async def test_duplicate_request_same_key_and_payload_is_idempotent(
    client, db_session, recording_publisher: RecordingPublisher
):
    payload = make_valid_call_payload()
    headers = {"Idempotency-Key": "idem-dup-001"}

    r1 = await client.post("/api/v1/calls", json=payload, headers=headers)
    r2 = await client.post("/api/v1/calls", json=payload, headers=headers)

    assert r1.status_code == 202
    assert r1.json()["deduplicated"] is False

    assert r2.status_code == 200
    assert r2.json()["deduplicated"] is True
    assert r2.json()["call_id"] == r1.json()["call_id"]
    assert len(recording_publisher.published) == 1

    count = (await db_session.execute(select(func.count()).select_from(Call))).scalar_one()
    assert count == 1


async def test_same_idempotency_key_different_payload_returns_409(client):
    payload1 = make_valid_call_payload(external_call_id="ext-409-a")
    payload2 = make_valid_call_payload(external_call_id="ext-409-b")
    headers = {"Idempotency-Key": "idem-conflict-001"}

    r1 = await client.post("/api/v1/calls", json=payload1, headers=headers)
    assert r1.status_code == 202

    r2 = await client.post("/api/v1/calls", json=payload2, headers=headers)
    assert r2.status_code == 409
    assert r2.json()["error_code"] == "IDEMPOTENCY_CONFLICT"


async def test_concurrent_duplicate_submissions_produce_single_call(
    client, db_session, recording_publisher: RecordingPublisher
):
    payload = make_valid_call_payload(external_call_id="ext-concurrent-001")
    headers = {"Idempotency-Key": "idem-concurrent-001"}

    responses = await asyncio.gather(
        client.post("/api/v1/calls", json=payload, headers=headers),
        client.post("/api/v1/calls", json=payload, headers=headers),
        client.post("/api/v1/calls", json=payload, headers=headers),
    )

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200, 200, 202]
    call_ids = {r.json()["call_id"] for r in responses}
    assert len(call_ids) == 1
    assert len(recording_publisher.published) == 1

    call_count = (await db_session.execute(select(func.count()).select_from(Call))).scalar_one()
    outbox_count = (
        await db_session.execute(select(func.count()).select_from(OutboxEvent))
    ).scalar_one()
    assert call_count == 1
    assert outbox_count == 1


async def test_queue_saturation_triggers_backpressure_503(client, fake_redis):
    fake_redis.stream_len_override = 100_000  # >= default redis_max_stream_len=50000
    payload = make_valid_call_payload(external_call_id="ext-backpressure-1")
    resp = await client.post("/api/v1/calls", json=payload)
    assert resp.status_code == 503
    assert resp.json()["error_code"] == "QUEUE_SATURATED"


async def test_backpressure_does_not_trip_when_worker_keeps_up(
    db_engine, session_factory
):
    """Regression test: acked messages must not pin XLEN and trigger permanent 503."""
    import httpx
    from app.api.deps import get_outbox_publisher, get_redis_client
    from app.core.config import Settings
    from app.db.session import get_db_session
    from app.main import create_app
    from app.services.outbox import RedisStreamOutboxPublisher
    from app.worker.consumer import CallStreamWorker
    from tests.redis_sim import InMemoryRedisStreams

    redis_sim = InMemoryRedisStreams()
    # Set small backpressure threshold (5) and loose safety cap (100 >= 10x)
    settings = Settings(
        database_url="sqlite+aiosqlite:///unused.db",
        redis_backpressure_max_backlog=5,
        redis_max_stream_len=100,
        worker_block_ms=50,
    )
    from app.api.routes import calls as calls_route
    orig_get_settings = calls_route.get_settings
    calls_route.get_settings = lambda: settings
    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    app = create_app(settings=settings, redis_client=redis_sim)  # type: ignore[arg-type]

    async def override_db():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_redis_client] = lambda: redis_sim
    app.dependency_overrides[get_outbox_publisher] = lambda: publisher

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="bp-worker",
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            for i in range(12):
                payload = make_valid_call_payload(external_call_id=f"ext-bp-keepup-{i}")
                resp = await ac.post("/api/v1/calls", json=payload)
                assert resp.status_code == 202, f"Call {i} unexpectedly rejected: {resp.text}"
                await worker.run_once()

            # After worker keeps up, stream should be empty (XACK + XDEL)
            assert await redis_sim.xlen(settings.redis_stream_name) == 0
    finally:
        calls_route.get_settings = orig_get_settings
