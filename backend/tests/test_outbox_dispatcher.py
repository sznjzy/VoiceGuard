import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.core.config import Settings
from app.core.metrics import CALLS_STALE_PENDING, OUTBOX_FAILED_EVENTS
from app.db.models import Call, OutboxEvent, OutboxStatus, ProcessingStatus, utc_now
from app.schemas.calls import CallIngestRequest
from app.services.call_ingestion import CallIngestionService
from app.services.outbox import RedisStreamOutboxPublisher
from app.worker.consumer import CallStreamWorker
from app.worker.outbox_dispatcher import OutboxDispatcher
from tests.conftest import make_valid_call_payload
from tests.redis_sim import InMemoryRedisStreams


async def test_outbox_dispatcher_recovers_from_redis_outage(db_session, session_factory):
    # Persist call with no immediate publisher (simulating API commit while Redis is down)
    service = CallIngestionService(session=db_session, publisher=None)
    req = CallIngestRequest.model_validate(
        make_valid_call_payload(external_call_id="ext-outbox-outage-1")
    )
    ingest_res = await service.ingest_call(req, idempotency_key="idem-outbox-outage-1")
    assert ingest_res.outbox_event is not None

    redis_sim = InMemoryRedisStreams()
    redis_sim.fail_xadd = True
    settings = Settings(
        outbox_batch_size=10,
        outbox_backoff_base_seconds=0.01,
        outbox_backoff_max_seconds=0.05,
        outbox_max_publish_attempts=5,
    )
    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    dispatcher = OutboxDispatcher(
        session_factory=session_factory,
        publisher=publisher,
        settings=settings,
    )

    # First attempt fails due to Redis outage; event is preserved with backoff
    published = await dispatcher.dispatch_once()
    assert published == 0

    async with session_factory() as s:
        ev = (
            await s.execute(select(OutboxEvent).where(OutboxEvent.id == ingest_res.outbox_event.id))
        ).scalar_one()
        assert ev.status == OutboxStatus.PENDING.value
        assert ev.publish_attempts == 1
        assert ev.next_attempt_at is not None
        assert ev.locked_until is None

    # Wait past short backoff and restore Redis
    await asyncio.sleep(0.03)
    redis_sim.fail_xadd = False

    published_after_recovery = await dispatcher.dispatch_once()
    assert published_after_recovery == 1
    assert await redis_sim.xlen(settings.redis_stream_name) == 1

    async with session_factory() as s:
        ev = (
            await s.execute(select(OutboxEvent).where(OutboxEvent.id == ingest_res.outbox_event.id))
        ).scalar_one()
        assert ev.status == OutboxStatus.PUBLISHED.value
        assert ev.published_at is not None


async def test_outbox_dispatcher_competing_workers_do_not_double_publish(
    db_session, session_factory
):
    service = CallIngestionService(session=db_session, publisher=None)
    for i in range(6):
        req = CallIngestRequest.model_validate(
            make_valid_call_payload(external_call_id=f"ext-compete-{i}")
        )
        await service.ingest_call(req, idempotency_key=f"idem-compete-{i}")

    redis_sim = InMemoryRedisStreams()
    settings = Settings(outbox_batch_size=10, outbox_lease_seconds=30)
    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    d1 = OutboxDispatcher(session_factory=session_factory, publisher=publisher, settings=settings)
    d2 = OutboxDispatcher(session_factory=session_factory, publisher=publisher, settings=settings)

    c1, c2 = await asyncio.gather(d1.dispatch_once(), d2.dispatch_once())
    assert c1 + c2 == 6
    assert await redis_sim.xlen(settings.redis_stream_name) == 6


async def test_outbox_dispatcher_preserves_event_on_retry_exhaustion(
    db_session, session_factory
):
    service = CallIngestionService(session=db_session, publisher=None)
    req = CallIngestRequest.model_validate(
        make_valid_call_payload(external_call_id="ext-exhaust-1")
    )
    res = await service.ingest_call(req, idempotency_key="idem-exhaust-1")

    redis_sim = InMemoryRedisStreams()
    redis_sim.fail_xadd = True
    settings = Settings(
        outbox_max_publish_attempts=2,
        outbox_backoff_base_seconds=0.001,
    )
    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    dispatcher = OutboxDispatcher(
        session_factory=session_factory, publisher=publisher, settings=settings
    )

    await dispatcher.dispatch_once()
    await asyncio.sleep(0.01)
    await dispatcher.dispatch_once()

    async with session_factory() as s:
        ev = (
            await s.execute(select(OutboxEvent).where(OutboxEvent.id == res.outbox_event.id))
        ).scalar_one()
        assert ev.status == OutboxStatus.FAILED.value
        assert ev.publish_attempts == 2
        assert ev.last_error is not None


async def test_outbox_dispatcher_updates_failed_and_stale_call_gauges(
    db_session, session_factory
):
    service = CallIngestionService(session=db_session, publisher=None)
    req = CallIngestRequest.model_validate(
        make_valid_call_payload(external_call_id="ext-stale-gauge-1")
    )
    res = await service.ingest_call(req, idempotency_key="idem-stale-gauge-1")

    redis_sim = InMemoryRedisStreams()
    redis_sim.fail_xadd = True
    settings = Settings(
        outbox_max_publish_attempts=1,
        outbox_backoff_base_seconds=0.001,
        stale_call_threshold_seconds=60,
    )
    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    dispatcher = OutboxDispatcher(
        session_factory=session_factory, publisher=publisher, settings=settings
    )

    await dispatcher.dispatch_once()

    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == res.call.id))).scalar_one()
        call.created_at = utc_now() - timedelta(seconds=120)
        await s.commit()

    await dispatcher.refresh_health_gauges()
    assert OUTBOX_FAILED_EVENTS._value.get() >= 1
    assert CALLS_STALE_PENDING._value.get() >= 1


async def test_outbox_dispatcher_requeues_stale_pending_call_and_worker_evaluates(
    db_session, session_factory
):
    service = CallIngestionService(session=db_session, publisher=None)
    req = CallIngestRequest.model_validate(
        make_valid_call_payload(external_call_id="ext-stale-requeue-1")
    )
    res = await service.ingest_call(req, idempotency_key="idem-stale-requeue-1")

    redis_sim = InMemoryRedisStreams()
    redis_sim.fail_xadd = True
    settings = Settings(
        outbox_max_publish_attempts=1,
        outbox_backoff_base_seconds=0.001,
        stale_call_threshold_seconds=60,
        contextual_enabled=False,
    )
    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_sim,  # type: ignore[arg-type]
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    dispatcher = OutboxDispatcher(
        session_factory=session_factory, publisher=publisher, settings=settings
    )

    await dispatcher.dispatch_once()

    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == res.call.id))).scalar_one()
        call.created_at = utc_now() - timedelta(seconds=120)
        await s.commit()

    redis_sim.fail_xadd = False
    requeued = await dispatcher.requeue_stale_calls()
    assert requeued == 1

    published = await dispatcher.dispatch_once()
    assert published == 1

    worker = CallStreamWorker(
        redis_client=redis_sim,  # type: ignore[arg-type]
        session_factory=session_factory,
        settings=settings,
        consumer_name="stale-sweeper-worker",
    )
    await worker.ensure_group()
    processed = await worker.run_once()
    assert processed == 1

    async with session_factory() as s:
        call = (await s.execute(select(Call).where(Call.id == res.call.id))).scalar_one()
        assert call.processing_status == ProcessingStatus.COMPLETED.value
