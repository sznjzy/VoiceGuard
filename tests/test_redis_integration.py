import asyncio
import os
import uuid

import pytest
from redis.asyncio import Redis

from app.api.routes.calls import _get_real_stream_backlog
from app.core.config import Settings
from app.db.models import Call, ProcessingStatus
from app.schemas.calls import CallIngestRequest
from app.services.call_ingestion import CallIngestionService
from app.services.outbox import RedisStreamOutboxPublisher
from app.worker.consumer import CallStreamWorker
from tests.conftest import make_valid_call_payload

REDIS_URL = os.getenv("REDIS_URL")


@pytest.mark.skipif(not REDIS_URL, reason="REDIS_URL not set; skipping real Redis integration test")
async def test_real_redis_xack_xdel_and_backlog_tracking(session_factory):
    assert REDIS_URL is not None
    redis_client = Redis.from_url(REDIS_URL, decode_responses=True)
    stream = f"voiceguard:test:{uuid.uuid4().hex}"
    group = "voiceguard-test-group"
    settings = Settings(
        redis_url=REDIS_URL,
        redis_stream_name=stream,
        redis_consumer_group=group,
        redis_backpressure_max_backlog=5,
        redis_max_stream_len=100,
    )
    try:
        await redis_client.xgroup_create(stream, group, id="0", mkstream=True)
        for i in range(6):
            await redis_client.xadd(stream, {"seq": str(i)}, maxlen=100, approximate=True)

        assert await _get_real_stream_backlog(redis_client, stream, group) == 6

        worker = CallStreamWorker(
            redis_client=redis_client,
            session_factory=session_factory,
            settings=settings,
            consumer_name="real-redis-test",
        )
        entries = await redis_client.xreadgroup(group, "real-redis-test", {stream: ">"}, count=6)
        for _s, items in entries:
            for msg_id, _fields in items:
                await worker._ack(msg_id)

        assert await redis_client.xlen(stream) == 0
        assert await _get_real_stream_backlog(redis_client, stream, group) == 0
    finally:
        await redis_client.delete(stream)
        await redis_client.aclose()


@pytest.mark.skipif(not REDIS_URL, reason="REDIS_URL not set; skipping real Redis integration test")
async def test_real_redis_xautoclaim_recovery_and_dlq(db_session, session_factory):
    assert REDIS_URL is not None
    redis_client = Redis.from_url(REDIS_URL, decode_responses=True)
    suffix = uuid.uuid4().hex
    stream = f"voiceguard:test:stream:{suffix}"
    dlq_stream = f"voiceguard:test:dlq:{suffix}"
    group = f"voiceguard-test-group-{suffix}"
    settings = Settings(
        redis_url=REDIS_URL,
        redis_stream_name=stream,
        redis_dlq_stream_name=dlq_stream,
        redis_consumer_group=group,
        redis_max_stream_len=100,
        worker_claim_min_idle_ms=100,
        worker_max_processing_attempts=2,
        contextual_timeout_seconds=0.01,
        contextual_max_retries=0,
    )
    try:
        publisher = RedisStreamOutboxPublisher(
            redis_client=redis_client,
            stream_name=stream,
            max_stream_len=100,
        )
        service = CallIngestionService(session=db_session, publisher=publisher)
        req = CallIngestRequest.model_validate(
            make_valid_call_payload(external_call_id=f"ext-real-redis-{suffix}")
        )
        res = await service.ingest_call(req, idempotency_key=f"idem-real-redis-{suffix}")

        # Consumer 1 reads without acking (simulated crash)
        await redis_client.xgroup_create(stream, group, id="0", mkstream=True)
        read = await redis_client.xreadgroup(group, "crashed-worker", {stream: ">"}, count=1)
        assert len(read) == 1
        pending = await redis_client.xpending(stream, group)
        assert pending["pending"] == 1

        # Wait past min_idle_time (100ms) and recover via Consumer 2 XAUTOCLAIM
        await asyncio.sleep(0.15)
        worker = CallStreamWorker(
            redis_client=redis_client,
            session_factory=session_factory,
            settings=settings,
            consumer_name="recovery-worker",
        )
        processed = await worker.run_once()
        assert processed == 1
        assert (await redis_client.xpending(stream, group))["pending"] == 0

        # Verify DB call transitioned to COMPLETED
        call_row = await db_session.get(Call, res.call.id)
        assert call_row is not None
        await db_session.refresh(call_row)
        assert call_row.processing_status == ProcessingStatus.COMPLETED.value

        # Poison message -> DLQ on real Redis 7
        await redis_client.xadd(stream, {"bad": "poison"})
        await worker.run_once()
        assert await redis_client.xlen(dlq_stream) == 1
        assert (await redis_client.xpending(stream, group))["pending"] == 0
    finally:
        await redis_client.delete(stream, dlq_stream)
        await redis_client.aclose()
