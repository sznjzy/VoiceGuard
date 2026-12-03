import json
from typing import Protocol

from redis.asyncio import Redis

from app.db.models import OutboxEvent


class OutboxPublisher(Protocol):
    """Protocol for publishing committed outbox events to a message broker."""

    async def publish(self, event: OutboxEvent) -> str:
        """Publish an outbox event and return broker message ID."""
        ...


class RedisStreamOutboxPublisher:
    """Publishes committed outbox events to a bounded Redis Stream."""

    def __init__(self, redis_client: Redis, stream_name: str, max_stream_len: int) -> None:
        self.redis = redis_client
        self.stream_name = stream_name
        self.max_stream_len = max_stream_len

    async def publish(self, event: OutboxEvent) -> str:
        fields = {
            "outbox_event_id": str(event.id),
            "aggregate_type": event.aggregate_type,
            "aggregate_id": str(event.aggregate_id),
            "event_type": event.event_type,
            "dedupe_key": event.dedupe_key,
            "payload": json.dumps(event.payload_json, separators=(",", ":"), sort_keys=True),
        }
        message_id = await self.redis.xadd(
            name=self.stream_name,
            fields=fields,
            maxlen=self.max_stream_len,
            approximate=True,
        )
        return str(message_id)
