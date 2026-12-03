import os
import uuid

import pytest
from redis.asyncio import Redis

from app.api.routes.calls import _get_real_stream_backlog
from app.core.config import Settings
from app.worker.consumer import CallStreamWorker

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
