import asyncio
from datetime import timedelta
import logging

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.metrics import OUTBOX_BACKLOG
from app.db.models import OutboxEvent, OutboxStatus, utc_now
from app.services.outbox import OutboxPublisher

logger = logging.getLogger(__name__)


class OutboxDispatcher:
    """Polls unpublished outbox events in bounded batches and publishes them to Redis Streams."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        publisher: OutboxPublisher,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.publisher = publisher
        self.settings = settings

    async def dispatch_once(self) -> int:
        """Claim and publish up to `outbox_batch_size` ready events. Returns published count."""
        now = utc_now()
        lease_until = now + timedelta(seconds=self.settings.outbox_lease_seconds)

        async with self.session_factory() as session:
            backlog_stmt = select(func.count()).select_from(OutboxEvent).where(
                OutboxEvent.status == OutboxStatus.PENDING.value
            )
            backlog_count = (await session.execute(backlog_stmt)).scalar_one()
            OUTBOX_BACKLOG.set(backlog_count)

            candidate_stmt = (
                select(OutboxEvent)
                .where(
                    OutboxEvent.status == OutboxStatus.PENDING.value,
                    or_(
                        OutboxEvent.next_attempt_at.is_(None),
                        OutboxEvent.next_attempt_at <= now,
                    ),
                    or_(
                        OutboxEvent.locked_until.is_(None),
                        OutboxEvent.locked_until <= now,
                    ),
                )
                .order_by(OutboxEvent.created_at.asc())
                .limit(self.settings.outbox_batch_size)
            )
            if session.bind and session.bind.dialect.name == "postgresql":
                candidate_stmt = candidate_stmt.with_for_update(skip_locked=True)

            candidates = (await session.execute(candidate_stmt)).scalars().all()
            claimed: list[OutboxEvent] = []
            for ev in candidates:
                claim_stmt = (
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.id == ev.id,
                        OutboxEvent.status == OutboxStatus.PENDING.value,
                        or_(
                            OutboxEvent.locked_until.is_(None),
                            OutboxEvent.locked_until <= now,
                        ),
                    )
                    .values(locked_until=lease_until)
                )
                res = await session.execute(claim_stmt)
                if res.rowcount == 1:
                    claimed.append(ev)
            await session.commit()

        published_count = 0
        for ev in claimed:
            try:
                await self.publisher.publish(ev)
            except Exception as exc:
                await self._handle_publish_failure(ev.id, str(exc))
                continue

            await self._mark_published(ev.id)
            published_count += 1

        return published_count

    async def _mark_published(self, event_id) -> None:
        now = utc_now()
        async with self.session_factory() as session:
            stmt = (
                update(OutboxEvent)
                .where(OutboxEvent.id == event_id)
                .values(
                    status=OutboxStatus.PUBLISHED.value,
                    publish_attempts=OutboxEvent.publish_attempts + 1,
                    published_at=now,
                    locked_until=None,
                    next_attempt_at=None,
                    last_error=None,
                )
            )
            await session.execute(stmt)
            await session.commit()

    async def _handle_publish_failure(self, event_id, error_msg: str) -> None:
        now = utc_now()
        async with self.session_factory() as session:
            ev = (
                await session.execute(select(OutboxEvent).where(OutboxEvent.id == event_id))
            ).scalar_one_or_none()
            if ev is None:
                return

            new_attempts = ev.publish_attempts + 1
            ev.publish_attempts = new_attempts
            ev.last_error = error_msg[:1000]
            ev.locked_until = None

            if new_attempts >= self.settings.outbox_max_publish_attempts:
                ev.status = OutboxStatus.FAILED.value
                ev.next_attempt_at = None
                logger.error(
                    "outbox_event_max_publish_attempts_reached",
                    extra={
                        "extra_fields": {
                            "outbox_event_id": str(ev.id),
                            "call_id": str(ev.aggregate_id),
                            "publish_attempts": new_attempts,
                            "error": error_msg[:300],
                        }
                    },
                )
            else:
                delay = min(
                    self.settings.outbox_backoff_base_seconds * (2 ** (new_attempts - 1)),
                    self.settings.outbox_backoff_max_seconds,
                )
                ev.next_attempt_at = now + timedelta(seconds=delay)
                logger.warning(
                    "outbox_publish_retry_scheduled",
                    extra={
                        "extra_fields": {
                            "outbox_event_id": str(ev.id),
                            "publish_attempts": new_attempts,
                            "next_attempt_in_seconds": delay,
                        }
                    },
                )
            await session.commit()

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        """Continuously dispatch outbox events until stop_event is set."""
        while not stop_event.is_set():
            try:
                await self.dispatch_once()
            except Exception as exc:
                logger.error(
                    "outbox_dispatcher_tick_failed",
                    extra={"extra_fields": {"error": str(exc)}},
                )
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self.settings.outbox_poll_interval_seconds
                )
            except asyncio.TimeoutError:
                pass
