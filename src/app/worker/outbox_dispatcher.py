import asyncio
from datetime import timedelta
import logging
import uuid

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.metrics import CALLS_STALE_PENDING, OUTBOX_BACKLOG, OUTBOX_FAILED_EVENTS
from app.db.models import Call, OutboxEvent, OutboxStatus, ProcessingStatus, utc_now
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

    async def refresh_health_gauges(self) -> None:
        """Update Prometheus gauges for outbox backlog, failed outbox events, and stale pending calls."""
        now = utc_now()
        stale_cutoff = now - timedelta(seconds=self.settings.stale_call_threshold_seconds)
        async with self.session_factory() as session:
            backlog_count = (
                await session.execute(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(OutboxEvent.status == OutboxStatus.PENDING.value)
                )
            ).scalar_one()
            failed_count = (
                await session.execute(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(OutboxEvent.status == OutboxStatus.FAILED.value)
                )
            ).scalar_one()
            stale_count = (
                await session.execute(
                    select(func.count())
                    .select_from(Call)
                    .where(
                        Call.processing_status == ProcessingStatus.PENDING.value,
                        Call.created_at <= stale_cutoff,
                    )
                )
            ).scalar_one()
        OUTBOX_BACKLOG.set(backlog_count)
        OUTBOX_FAILED_EVENTS.set(failed_count)
        CALLS_STALE_PENDING.set(stale_count)

    async def requeue_stale_calls(self) -> int:
        """Requeue PENDING calls older than stale_call_threshold_seconds that lack a PENDING outbox event."""
        now = utc_now()
        stale_cutoff = now - timedelta(seconds=self.settings.stale_call_threshold_seconds)
        pending_outbox_exists = exists(
            select(OutboxEvent.id).where(
                OutboxEvent.aggregate_type == "CALL",
                OutboxEvent.aggregate_id == Call.id,
                OutboxEvent.status == OutboxStatus.PENDING.value,
            )
        )
        async with self.session_factory() as session:
            stale_calls = (
                await session.execute(
                    select(Call)
                    .where(
                        Call.processing_status == ProcessingStatus.PENDING.value,
                        Call.created_at <= stale_cutoff,
                        ~pending_outbox_exists,
                    )
                    .order_by(Call.created_at.asc())
                    .limit(self.settings.outbox_batch_size)
                )
            ).scalars().all()

            requeued = 0
            for call in stale_calls:
                session.add(
                    OutboxEvent(
                        aggregate_type="CALL",
                        aggregate_id=call.id,
                        event_type="CALL_INGESTED",
                        dedupe_key=f"call:{call.id}:requeue:{uuid.uuid4().hex[:8]}",
                        payload_json={
                            "call_id": str(call.id),
                            "external_call_id": call.external_call_id,
                            "requeued": True,
                        },
                        status=OutboxStatus.PENDING.value,
                    )
                )
                requeued += 1

            if requeued > 0:
                await session.commit()
                logger.warning(
                    "outbox_stale_calls_requeued",
                    extra={"extra_fields": {"requeued_count": requeued}},
                )
            return requeued

    async def dispatch_once(self) -> int:
        """Sweep stale calls, refresh gauges, and publish up to `outbox_batch_size` ready events."""
        await self.requeue_stale_calls()
        await self.refresh_health_gauges()

        now = utc_now()
        lease_until = now + timedelta(seconds=self.settings.outbox_lease_seconds)

        async with self.session_factory() as session:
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
