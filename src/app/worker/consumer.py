import asyncio
from collections.abc import Awaitable, Callable
from datetime import timezone
import json
import logging
import time
from typing import Any
import uuid

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.metrics import (
    DLQ_DEPTH,
    DLQ_TOTAL,
    PENDING_MESSAGES,
    PROCESSING_DURATION_SECONDS,
    PROCESSING_FAILURE_TOTAL,
    PROCESSING_RETRY_TOTAL,
    PROCESSING_SUCCESS_TOTAL,
    QUEUE_BACKLOG,
)
from app.db.models import Call, ProcessedEvent, ProcessingStatus, utc_now

logger = logging.getLogger(__name__)

CallHandler = Callable[[uuid.UUID, async_sessionmaker[AsyncSession]], Awaitable[None]]


async def default_call_handler(
    call_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Phase 2 default handler: verifies call exists in DB (evaluation engine added in later phases)."""
    async with session_factory() as session:
        call = (
            await session.execute(select(Call).where(Call.id == call_id))
        ).scalar_one_or_none()
        if call is None:
            raise ValueError(f"Call {call_id} not found in database")


class CallStreamWorker:
    """Bounded-concurrency Redis Streams consumer with XAUTOCLAIM recovery, idempotency, and DLQ."""

    def __init__(
        self,
        redis_client: Redis,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        consumer_name: str,
        call_handler: CallHandler | None = None,
    ) -> None:
        self.redis = redis_client
        self.session_factory = session_factory
        self.settings = settings
        self.consumer_name = consumer_name
        self.call_handler: CallHandler = call_handler or default_call_handler
        self._semaphore = asyncio.Semaphore(settings.worker_max_concurrency)
        self._in_flight: set[asyncio.Task[None]] = set()

    async def ensure_group(self) -> None:
        """Create the consumer group idempotently if it does not exist."""
        try:
            await self.redis.xgroup_create(
                name=self.settings.redis_stream_name,
                groupname=self.settings.redis_consumer_group,
                id="0",
                mkstream=True,
            )
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def _refresh_queue_metrics(self) -> None:
        try:
            stream_len = await self.redis.xlen(self.settings.redis_stream_name)
            dlq_len = await self.redis.xlen(self.settings.redis_dlq_stream_name)
            pending_info = await self.redis.xpending(
                self.settings.redis_stream_name,
                self.settings.redis_consumer_group,
            )
            pending_count = (
                pending_info.get("pending", 0)
                if isinstance(pending_info, dict)
                else (pending_info[0] if pending_info else 0)
            )
            QUEUE_BACKLOG.set(stream_len)
            DLQ_DEPTH.set(dlq_len)
            PENDING_MESSAGES.set(pending_count)
        except Exception as exc:
            logger.warning(
                "queue_metrics_refresh_failed",
                extra={"extra_fields": {"error": str(exc)}},
            )

    async def run_once(self) -> int:
        """Execute one reclaim + read cycle and await all spawned tasks. Returns processed message count."""
        await self.ensure_group()
        await self._refresh_queue_metrics()

        messages: list[tuple[str, dict[str, Any], bool]] = []

        # 1. Recover idle pending messages left by crashed workers
        reclaimed = await self.redis.xautoclaim(
            name=self.settings.redis_stream_name,
            groupname=self.settings.redis_consumer_group,
            consumername=self.consumer_name,
            min_idle_time=self.settings.worker_claim_min_idle_ms,
            start_id="0-0",
            count=self.settings.worker_batch_size,
        )
        if reclaimed and len(reclaimed) >= 2 and reclaimed[1]:
            for msg_id, fields in reclaimed[1]:
                messages.append((msg_id, fields, True))

        # 2. Read new messages
        read_res = await self.redis.xreadgroup(
            groupname=self.settings.redis_consumer_group,
            consumername=self.consumer_name,
            streams={self.settings.redis_stream_name: ">"},
            count=self.settings.worker_batch_size,
            block=self.settings.worker_block_ms,
        )
        if read_res:
            for _stream_name, entries in read_res:
                for msg_id, fields in entries:
                    messages.append((msg_id, fields, False))

        if not messages:
            return 0

        tasks: list[asyncio.Task[None]] = []
        for msg_id, fields, is_reclaimed in messages:
            task = asyncio.create_task(self._bounded_process(msg_id, fields, is_reclaimed))
            self._in_flight.add(task)
            task.add_done_callback(self._in_flight.discard)
            tasks.append(task)

        await asyncio.gather(*tasks)
        return len(messages)

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        """Run consumer loop until stop_event is set, then drain in-flight tasks gracefully."""
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception as exc:
                logger.error(
                    "worker_loop_error",
                    extra={
                        "extra_fields": {
                            "consumer": self.consumer_name,
                            "error": str(exc),
                        }
                    },
                )
                try:
                    error_backoff = max(0.05, min(1.0, self.settings.worker_block_ms / 1000.0))
                    await asyncio.wait_for(stop_event.wait(), timeout=error_backoff)
                except asyncio.TimeoutError:
                    pass

        if self._in_flight:
            logger.info(
                "worker_draining_in_flight_tasks",
                extra={"extra_fields": {"count": len(self._in_flight)}},
            )
            done, pending = await asyncio.wait(
                self._in_flight,
                timeout=self.settings.worker_shutdown_timeout_seconds,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    async def _bounded_process(
        self, message_id: str, fields: dict[str, Any], is_reclaimed: bool = False
    ) -> None:
        async with self._semaphore:
            await self._process_message(message_id, fields, is_reclaimed=is_reclaimed)

    async def _process_message(
        self, message_id: str, fields: dict[str, Any], is_reclaimed: bool = False
    ) -> None:
        # 1. Parse and validate message structure (poison message detection)
        try:
            dedupe_key = str(fields["dedupe_key"]).strip()
            raw_payload = fields.get("payload")
            payload = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
            if not isinstance(payload, dict) or not dedupe_key:
                raise ValueError("Missing dedupe_key or invalid payload object")
            call_id = uuid.UUID(str(payload["call_id"]))
        except Exception as exc:
            logger.error(
                "poison_message_detected",
                extra={
                    "extra_fields": {
                        "message_id": message_id,
                        "error": str(exc),
                    }
                },
            )
            PROCESSING_FAILURE_TOTAL.labels(reason="poison_message").inc()
            await self._send_to_dlq(message_id, fields, reason="POISON_MESSAGE", error=str(exc))
            await self._ack(message_id)
            return

        # 2. Claim idempotent processing state in DB
        try:
            claim_state, attempt_count = await self._claim_processing(
                dedupe_key, call_id, allow_reclaim=is_reclaimed
            )
        except Exception as exc:
            logger.error(
                "worker_db_claim_failed",
                extra={
                    "extra_fields": {
                        "message_id": message_id,
                        "call_id": str(call_id),
                        "error": str(exc),
                    }
                },
            )
            PROCESSING_FAILURE_TOTAL.labels(reason="db_unavailable").inc()
            return  # Do NOT XACK so message stays in PEL for recovery

        if claim_state == "ALREADY_COMPLETED":
            logger.info(
                "duplicate_message_skipped",
                extra={
                    "extra_fields": {
                        "message_id": message_id,
                        "call_id": str(call_id),
                        "dedupe_key": dedupe_key,
                    }
                },
            )
            await self._ack(message_id)
            return

        if claim_state == "ALREADY_FAILED":
            await self._ack(message_id)
            return

        if claim_state == "CONCURRENT_ACTIVE":
            # Another worker is actively processing; leave unacked or let XAUTOCLAIM handle if it crashes
            return

        if attempt_count > self.settings.worker_max_processing_attempts:
            try:
                await self._send_to_dlq(
                    message_id,
                    fields,
                    reason="RETRY_EXHAUSTED",
                    error="Max processing attempts exceeded",
                )
            except Exception as dlq_exc:
                logger.error(
                    "worker_dlq_publish_failed",
                    extra={
                        "extra_fields": {
                            "message_id": message_id,
                            "call_id": str(call_id),
                            "error": str(dlq_exc),
                        }
                    },
                )
                return  # Do NOT mark FAILED or XACK until DLQ XADD succeeds

            await self._mark_permanently_failed(
                dedupe_key, call_id, "Max processing attempts exceeded"
            )
            await self._ack(message_id)
            return

        # 3. Execute call handler and measure duration
        start = time.perf_counter()
        try:
            await self.call_handler(call_id, self.session_factory)
        except Exception as exc:
            elapsed = time.perf_counter() - start
            PROCESSING_DURATION_SECONDS.observe(elapsed)
            PROCESSING_FAILURE_TOTAL.labels(reason="handler_error").inc()
            PROCESSING_RETRY_TOTAL.inc()
            logger.error(
                "worker_call_processing_failed",
                extra={
                    "extra_fields": {
                        "message_id": message_id,
                        "call_id": str(call_id),
                        "attempt_count": attempt_count,
                        "error": str(exc),
                    }
                },
            )
            if attempt_count >= self.settings.worker_max_processing_attempts:
                try:
                    await self._send_to_dlq(
                        message_id, fields, reason="RETRY_EXHAUSTED", error=str(exc)
                    )
                except Exception as dlq_exc:
                    logger.error(
                        "worker_dlq_publish_failed",
                        extra={
                            "extra_fields": {
                                "message_id": message_id,
                                "call_id": str(call_id),
                                "error": str(dlq_exc),
                            }
                        },
                    )
                    await self._record_processing_error(dedupe_key, str(exc))
                    return  # Do NOT mark FAILED or XACK until DLQ XADD succeeds

                await self._mark_permanently_failed(dedupe_key, call_id, str(exc))
                await self._ack(message_id)
            else:
                await self._record_processing_error(dedupe_key, str(exc))
            return

        # 4. Durably commit COMPLETED state BEFORE XACK
        try:
            await self._mark_completed(dedupe_key, call_id)
        except Exception as exc:
            logger.error(
                "worker_commit_completed_failed",
                extra={
                    "extra_fields": {
                        "message_id": message_id,
                        "call_id": str(call_id),
                        "error": str(exc),
                    }
                },
            )
            PROCESSING_FAILURE_TOTAL.labels(reason="db_commit_failed").inc()
            return  # Do NOT XACK

        elapsed = time.perf_counter() - start
        PROCESSING_DURATION_SECONDS.observe(elapsed)
        PROCESSING_SUCCESS_TOTAL.inc()
        await self._ack(message_id)

    async def _claim_processing(
        self, dedupe_key: str, call_id: uuid.UUID, allow_reclaim: bool = False
    ) -> tuple[str, int]:
        now = utc_now()
        async with self.session_factory() as session:
            existing = (
                await session.execute(
                    select(ProcessedEvent).where(ProcessedEvent.dedupe_key == dedupe_key)
                )
            ).scalar_one_or_none()

            if existing is not None:
                if existing.status == ProcessingStatus.COMPLETED.value:
                    return "ALREADY_COMPLETED", existing.attempt_count
                if existing.status == ProcessingStatus.FAILED.value:
                    return "ALREADY_FAILED", existing.attempt_count

                if not allow_reclaim:
                    return "CONCURRENT_ACTIVE", existing.attempt_count

                existing.attempt_count += 1
                existing.worker_id = self.consumer_name
                existing.updated_at = now
                call = (
                    await session.execute(select(Call).where(Call.id == call_id))
                ).scalar_one_or_none()
                if call is not None:
                    call.processing_status = ProcessingStatus.PROCESSING.value
                    call.updated_at = now
                await session.commit()
                return "CLAIMED", existing.attempt_count

            entry = ProcessedEvent(
                dedupe_key=dedupe_key,
                call_id=call_id,
                status=ProcessingStatus.PROCESSING.value,
                attempt_count=1,
                worker_id=self.consumer_name,
                started_at=now,
                updated_at=now,
            )
            session.add(entry)
            call = (
                await session.execute(select(Call).where(Call.id == call_id))
            ).scalar_one_or_none()
            if call is not None:
                call.processing_status = ProcessingStatus.PROCESSING.value
                call.updated_at = now

            try:
                await session.commit()
                return "CLAIMED", 1
            except IntegrityError:
                await session.rollback()
                concurrent = (
                    await session.execute(
                        select(ProcessedEvent).where(ProcessedEvent.dedupe_key == dedupe_key)
                    )
                ).scalar_one_or_none()
                if concurrent and concurrent.status == ProcessingStatus.COMPLETED.value:
                    return "ALREADY_COMPLETED", concurrent.attempt_count
                return "CONCURRENT_ACTIVE", 1

    async def _mark_completed(self, dedupe_key: str, call_id: uuid.UUID) -> None:
        now = utc_now()
        async with self.session_factory() as session:
            ev = (
                await session.execute(
                    select(ProcessedEvent).where(ProcessedEvent.dedupe_key == dedupe_key)
                )
            ).scalar_one()
            ev.status = ProcessingStatus.COMPLETED.value
            ev.completed_at = now
            ev.updated_at = now
            ev.last_error = None

            call = (
                await session.execute(select(Call).where(Call.id == call_id))
            ).scalar_one_or_none()
            if call is not None:
                call.processing_status = ProcessingStatus.COMPLETED.value
                call.updated_at = now
            await session.commit()

    async def _record_processing_error(self, dedupe_key: str, error_msg: str) -> None:
        try:
            async with self.session_factory() as session:
                ev = (
                    await session.execute(
                        select(ProcessedEvent).where(ProcessedEvent.dedupe_key == dedupe_key)
                    )
                ).scalar_one_or_none()
                if ev is not None:
                    ev.last_error = error_msg[:1000]
                    ev.updated_at = utc_now()
                    await session.commit()
        except Exception as exc:
            logger.warning(
                "record_processing_error_failed",
                extra={"extra_fields": {"dedupe_key": dedupe_key, "error": str(exc)}},
            )

    async def _mark_permanently_failed(
        self, dedupe_key: str, call_id: uuid.UUID, error_msg: str
    ) -> None:
        now = utc_now()
        try:
            async with self.session_factory() as session:
                ev = (
                    await session.execute(
                        select(ProcessedEvent).where(ProcessedEvent.dedupe_key == dedupe_key)
                    )
                ).scalar_one_or_none()
                if ev is not None:
                    ev.status = ProcessingStatus.FAILED.value
                    ev.last_error = error_msg[:1000]
                    ev.updated_at = now

                call = (
                    await session.execute(select(Call).where(Call.id == call_id))
                ).scalar_one_or_none()
                if call is not None:
                    call.processing_status = ProcessingStatus.FAILED.value
                    call.updated_at = now
                await session.commit()
        except Exception as exc:
            logger.error(
                "mark_permanently_failed_db_error",
                extra={"extra_fields": {"call_id": str(call_id), "error": str(exc)}},
            )

    async def _send_to_dlq(
        self,
        message_id: str,
        fields: dict[str, Any],
        reason: str,
        error: str,
    ) -> None:
        dlq_fields = {
            "original_message_id": message_id,
            "reason": reason,
            "error": error[:1000],
            "original_fields": json.dumps(fields, default=str),
        }
        await self.redis.xadd(
            name=self.settings.redis_dlq_stream_name,
            fields=dlq_fields,
            maxlen=self.settings.redis_max_stream_len,
            approximate=True,
        )
        DLQ_TOTAL.labels(reason=reason).inc()

    async def _ack(self, message_id: str) -> None:
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.xack(
                    self.settings.redis_stream_name,
                    self.settings.redis_consumer_group,
                    message_id,
                )
                pipe.xdel(self.settings.redis_stream_name, message_id)
                await pipe.execute()
        except Exception as exc:
            logger.error(
                "worker_xack_failed",
                extra={"extra_fields": {"message_id": message_id, "error": str(exc)}},
            )
