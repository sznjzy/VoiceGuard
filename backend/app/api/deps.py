from fastapi import Request
from redis.asyncio import Redis

from app.core.config import get_settings
from app.services.outbox import OutboxPublisher, RedisStreamOutboxPublisher


def get_redis_client(request: Request) -> Redis | None:
    return getattr(request.app.state, "redis_client", None)


def get_outbox_publisher(request: Request) -> OutboxPublisher | None:
    redis_client = get_redis_client(request)
    if redis_client is None:
        return None
    settings = get_settings()
    return RedisStreamOutboxPublisher(
        redis_client=redis_client,
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
