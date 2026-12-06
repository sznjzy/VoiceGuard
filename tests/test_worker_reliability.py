import asyncio
import json
import uuid

from sqlalchemy import select

from app.core.config import Settings
from app.db.models import Call, ProcessedEvent, ProcessingStatus
from app.schemas.calls import CallIngestRequest
from app.services.call_ingestion import CallIngestionService
from app.services.outbox import RedisStreamOutboxPublisher
from app.worker.consumer import CallStreamWorker
from app.worker.outbox_dispatcher import OutboxDispatcher
from tests.conftest import make_valid_call_payload
from tests.redis_sim import InMemoryRedisStreams


async def _ingest_and_dispatch(
    db_session, session_factory, redis_sim: InMemoryRedisStreams, settings: Settings, ext_id: str
) -> uuid.UUID:
    service = CallIngestionService(session=db_session, publisher=None)
    req = CallIngestRequest.model_validate(make_valid_call_payload(external_call_id=ext_id))
    res = await service.ingest_call(req, idempotency_key=f"idem-{ext_id}")

    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    dispatcher = OutboxDispatcher(
        session_factory=session_factory, publisher=publisher, settings=settings
    )
    await dispatcher.dispatch_once()
    return res.call.id


async def test_worker_crash_before_and_during_processing_recovered_by_xautoclaim(
    db_session, session_factory
):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(
        worker_claim_min_idle_ms=100,
        worker_block_ms=50,
        contextual_timeout_seconds=0.01,
        contextual_max_retries=0,
    )
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-crash-during"
    )

    # Worker 1 crashes mid-processing after claiming
    async def crashing_handler(_cid, _sf):
        raise RuntimeError("Simulated worker crash mid-processing")

    w1 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-1",
        call_handler=crashing_handler,
    )
    await w1.run_once()

    # Message remains unacked in PEL, ProcessedEvent is PROCESSING
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 1
    async with session_factory() as s:
        pe = (
            await s.execute(select(ProcessedEvent).where(ProcessedEvent.call_id == call_id))
        ).scalar_one()
        assert pe.status == ProcessingStatus.PROCESSING.value
        assert pe.attempt_count == 1

    # Advance idle time -> Worker 2 reclaims via XAUTOCLAIM and completes
    redis_sim.advance_time_ms(200)
    processed_calls: list[uuid.UUID] = []

    async def healthy_handler(cid, _sf):
        processed_calls.append(cid)

    w2 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-2",
        call_handler=healthy_handler,
    )
    await w2.run_once()

    assert processed_calls == [call_id]
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0
    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == call_id))).scalar_one()
        assert call.processing_status == ProcessingStatus.COMPLETED.value


async def test_worker_crash_after_db_commit_before_ack_is_idempotent(
    db_session, session_factory
):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(
        worker_claim_min_idle_ms=100,
        worker_block_ms=50,
        contextual_timeout_seconds=0.01,
        contextual_max_retries=0,
    )
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-crash-before-ack"
    )

    handler_invocations = 0

    async def counting_handler(_cid, _sf):
        nonlocal handler_invocations
        handler_invocations += 1

    w1 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-1",
        call_handler=counting_handler,
    )

    # Simulate crash right at XACK after DB commit succeeded (message stays unacked in PEL)
    async def skip_ack_on_crash(_msg_id):
        logger_msg = "Simulated crash before XACK"
        _ = logger_msg

    w1._ack = skip_ack_on_crash  # type: ignore[method-assign]
    await w1.run_once()
    assert handler_invocations == 1
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 1

    # Worker 2 reclaims via XAUTOCLAIM; DB shows COMPLETED so handler is NOT invoked again
    redis_sim.advance_time_ms(200)
    w2 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-2",
        call_handler=counting_handler,
    )
    await w2.run_once()

    assert handler_invocations == 1
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0


async def test_duplicate_stream_messages_processed_only_once(db_session, session_factory):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(worker_block_ms=50)
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-dup-stream"
    )

    # Inject a duplicate message with same dedupe_key into Redis Stream
    await redis_sim.xadd(
        settings.redis_stream_name,
        {
            "dedupe_key": f"call:{call_id}:ingested",
            "payload": json.dumps({"call_id": str(call_id)}),
        },
    )

    invocations = 0

    async def counting_handler(_cid, _sf):
        nonlocal invocations
        invocations += 1

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-dup",
        call_handler=counting_handler,
    )
    await worker.run_once()
    # If both arrived in the same batch, the second saw CONCURRENT_ACTIVE and remained in PEL;
    # advancing idle time lets XAUTOCLAIM confirm ALREADY_COMPLETED and XACK it cleanly.
    redis_sim.advance_time_ms(settings.worker_claim_min_idle_ms + 50)
    await worker.run_once()

    assert invocations == 1
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0


async def test_competing_workers_bounded_concurrency(db_session, session_factory):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(
        outbox_batch_size=20,
        worker_batch_size=5,
        worker_max_concurrency=3,
        worker_block_ms=50,
    )
    for i in range(10):
        await _ingest_and_dispatch(
            db_session, session_factory, redis_sim, settings, f"ext-parallel-{i}"
        )

    per_worker_active = {"worker-a": 0, "worker-b": 0}
    per_worker_max = {"worker-a": 0, "worker-b": 0}
    seen: list[uuid.UUID] = []

    def make_tracked_handler(worker_name: str):
        async def tracked_handler(cid, _sf):
            per_worker_active[worker_name] += 1
            per_worker_max[worker_name] = max(
                per_worker_max[worker_name], per_worker_active[worker_name]
            )
            try:
                await asyncio.sleep(0.01)
                seen.append(cid)
            finally:
                per_worker_active[worker_name] -= 1

        return tracked_handler

    w1 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-a",
        call_handler=make_tracked_handler("worker-a"),
    )
    w2 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-b",
        call_handler=make_tracked_handler("worker-b"),
    )

    await asyncio.gather(w1.run_once(), w2.run_once())
    assert len(seen) == 10
    assert len(set(seen)) == 10
    assert per_worker_max["worker-a"] <= settings.worker_max_concurrency
    assert per_worker_max["worker-b"] <= settings.worker_max_concurrency
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0


async def test_poison_message_routed_to_dlq_and_acked(session_factory):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(worker_block_ms=50)

    await redis_sim.xadd(
        settings.redis_stream_name,
        {"dedupe_key": "bad-key", "payload": "{not-valid-json"},
    )

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-poison",
    )
    await worker.run_once()

    assert await redis_sim.xlen(settings.redis_dlq_stream_name) == 1
    dlq_entry = redis_sim.streams[settings.redis_dlq_stream_name].entries[0][1]
    assert dlq_entry["reason"] == "POISON_MESSAGE"
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0


async def test_retry_exhaustion_marks_failed_and_sends_to_dlq(db_session, session_factory):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(
        worker_max_processing_attempts=2,
        worker_claim_min_idle_ms=100,
        worker_block_ms=50,
        contextual_timeout_seconds=0.01,
        contextual_max_retries=0,
    )
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-retry-exhaust"
    )

    async def always_fail(_cid, _sf):
        raise RuntimeError("Persistent downstream error")

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-retry",
        call_handler=always_fail,
    )

    await worker.run_once()  # Attempt 1
    assert await redis_sim.xlen(settings.redis_dlq_stream_name) == 0

    redis_sim.advance_time_ms(200)
    await worker.run_once()  # Attempt 2 -> exhausted -> DLQ

    assert await redis_sim.xlen(settings.redis_dlq_stream_name) == 1
    dlq_entry = redis_sim.streams[settings.redis_dlq_stream_name].entries[0][1]
    assert dlq_entry["reason"] == "RETRY_EXHAUSTED"
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0

    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == call_id))).scalar_one()
        pe = (
            await s.execute(select(ProcessedEvent).where(ProcessedEvent.call_id == call_id))
        ).scalar_one()
        assert call.processing_status == ProcessingStatus.FAILED.value
        assert pe.status == ProcessingStatus.FAILED.value


async def test_db_outage_leaves_message_unacked_until_db_recovers(
    db_session, session_factory
):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(
        worker_claim_min_idle_ms=100,
        worker_block_ms=50,
        contextual_timeout_seconds=0.01,
        contextual_max_retries=0,
    )
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-db-outage"
    )

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-db-outage",
    )

    orig_claim = worker._claim_processing

    async def failing_claim(_dk, _cid):
        raise ConnectionError("PostgreSQL connection refused")

    worker._claim_processing = failing_claim  # type: ignore[method-assign]
    await worker.run_once()

    # Message stays in PEL; not lost!
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 1

    # DB recovers -> XAUTOCLAIM processes it
    worker._claim_processing = orig_claim  # type: ignore[method-assign]
    redis_sim.advance_time_ms(200)
    await worker.run_once()

    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0
    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == call_id))).scalar_one()
        assert call.processing_status == ProcessingStatus.COMPLETED.value


async def test_redis_unavailable_during_consumption_and_graceful_shutdown(
    db_session, session_factory
):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(worker_block_ms=50, worker_shutdown_timeout_seconds=2.0)
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-redis-down"
    )

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-shutdown",
    )

    redis_sim.fail_xreadgroup = True
    stop_event = asyncio.Event()
    loop_task = asyncio.create_task(worker.run_forever(stop_event))
    await asyncio.sleep(0.05)

    # Restore Redis and let worker process
    redis_sim.fail_xreadgroup = False
    await asyncio.sleep(0.1)

    # Trigger graceful shutdown
    stop_event.set()
    await asyncio.wait_for(loop_task, timeout=2.0)

    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == call_id))).scalar_one()
        assert call.processing_status == ProcessingStatus.COMPLETED.value


async def test_metrics_endpoint_exposes_low_cardinality_prometheus_metrics(client):
    resp = await client.get("/metrics")
    assert resp.status_code == 200
    text = resp.text
    assert "voiceguard_outbox_backlog" in text
    assert "voiceguard_queue_backlog" in text
    assert "voiceguard_pending_messages" in text
    assert "voiceguard_processing_success_total" in text
    assert "voiceguard_processing_failure_total" in text
    assert "voiceguard_processing_retry_total" in text
    assert "voiceguard_dlq_total" in text
    assert "voiceguard_processing_duration_seconds" in text
    assert "call_id=" not in text


def test_settings_rejects_claim_idle_below_twice_worst_case_contextual_time():
    import pytest
    from pydantic import ValidationError

    # Default worst-case: 5*(2+1) + (0.2 + 0.4) = 15.6s -> 2x = 31.2s (31200ms)
    with pytest.raises(ValidationError):
        Settings(worker_claim_min_idle_ms=15000)

    # Default Settings() must satisfy the invariant (>= 31200ms; default raised to 60000ms)
    default_cfg = Settings()
    assert default_cfg.worker_claim_min_idle_ms >= 60000


async def test_slow_handler_longer_than_old_15s_is_not_reclaimed(
    db_session, session_factory
):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(worker_block_ms=50)
    call_id = await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-slow-20s"
    )

    started = asyncio.Event()
    release = asyncio.Event()
    invocations = 0

    async def slow_handler(_cid, _sf):
        nonlocal invocations
        invocations += 1
        started.set()
        await release.wait()

    w1 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-slow-1",
        call_handler=slow_handler,
    )
    w2 = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-slow-2",
        call_handler=slow_handler,
    )

    t1 = asyncio.create_task(w1.run_once())
    await started.wait()

    # Simulate 20 seconds elapsed (longer than old 15s, shorter than new 60s)
    redis_sim.advance_time_ms(20_000)
    reclaimed_count = await w2.run_once()
    assert reclaimed_count == 0
    assert invocations == 1

    release.set()
    await t1
    assert invocations == 1
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0


async def test_dlq_xadd_failure_does_not_lose_dlq_entry(db_session, session_factory):
    redis_sim = InMemoryRedisStreams()
    settings = Settings(
        worker_max_processing_attempts=1,
        worker_claim_min_idle_ms=100,
        worker_block_ms=50,
        contextual_timeout_seconds=0.01,
        contextual_max_retries=0,
    )
    await _ingest_and_dispatch(
        db_session, session_factory, redis_sim, settings, "ext-dlq-fail-1"
    )

    async def always_fail(_cid, _sf):
        raise RuntimeError("Downstream error")

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="worker-dlq-fail",
        call_handler=always_fail,
    )

    # Inject single failure on DLQ xadd
    orig_xadd = redis_sim.xadd
    dlq_attempts = 0

    async def flaky_xadd(name, fields, maxlen=None, approximate=True):
        nonlocal dlq_attempts
        if name == settings.redis_dlq_stream_name:
            dlq_attempts += 1
            if dlq_attempts == 1:
                raise ConnectionError("Transient DLQ XADD failure")
        return await orig_xadd(name, fields, maxlen=maxlen, approximate=approximate)

    redis_sim.xadd = flaky_xadd  # type: ignore[method-assign]

    # First run: handler fails -> DLQ XADD fails -> message must NOT be acked
    await worker.run_once()
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 1
    assert await redis_sim.xlen(settings.redis_dlq_stream_name) == 0

    # Second run after idle time: XAUTOCLAIM retries -> DLQ XADD succeeds -> acked
    redis_sim.advance_time_ms(200)
    await worker.run_once()
    assert await redis_sim.xlen(settings.redis_dlq_stream_name) == 1
    assert (await redis_sim.xpending(settings.redis_stream_name, settings.redis_consumer_group))["pending"] == 0
