import hashlib
import json
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import IdempotencyConflictError
from app.db.models import (
    Call,
    OutboxEvent,
    OutboxStatus,
    ProcessingStatus,
    TranscriptSegment,
    utc_now,
)
from app.repositories.call_repository import CallRepository
from app.schemas.calls import CallIngestRequest
from app.services.outbox import OutboxPublisher

logger = logging.getLogger(__name__)


def compute_canonical_payload_hash(request: CallIngestRequest) -> str:
    canonical = json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class IngestResult:
    call: Call
    outbox_event: OutboxEvent | None
    deduplicated: bool


class CallIngestionService:
    """Handles transactional, idempotent call ingestion and outbox publishing."""

    def __init__(
        self,
        session: AsyncSession,
        publisher: OutboxPublisher | None = None,
    ) -> None:
        self.session = session
        self.repo = CallRepository(session)
        self.publisher = publisher

    async def ingest_call(
        self,
        request: CallIngestRequest,
        idempotency_key: str | None = None,
    ) -> IngestResult:
        effective_key = (idempotency_key or f"{request.agent_id}:{request.external_call_id}").strip()
        payload_hash = compute_canonical_payload_hash(request)

        existing = await self.repo.get_by_idempotency_or_external(
            idempotency_key=effective_key,
            agent_id=request.agent_id,
            external_call_id=request.external_call_id,
        )
        if existing is not None:
            return await self._resolve_existing(existing, effective_key, payload_hash)

        call_id = uuid.uuid4()
        now = utc_now()
        call = Call(
            id=call_id,
            external_call_id=request.external_call_id,
            agent_id=request.agent_id,
            source_id=request.source_id,
            idempotency_key=effective_key,
            payload_hash=payload_hash,
            received_at=now,
            started_at=request.started_at,
            ended_at=request.ended_at,
            processing_status=ProcessingStatus.PENDING.value,
            consent_metadata=request.consent_metadata.model_dump(mode="json"),
            created_at=now,
            updated_at=now,
        )
        segments = [
            TranscriptSegment(
                call_id=call_id,
                sequence_number=seg.sequence_number,
                speaker=seg.speaker.value,
                timestamp_ms=seg.timestamp_ms,
                text=seg.text,
            )
            for seg in request.segments
        ]
        outbox_event = OutboxEvent(
            id=uuid.uuid4(),
            aggregate_type="CALL",
            aggregate_id=call_id,
            event_type="CALL_INGESTED",
            dedupe_key=f"call:{call_id}:ingested",
            payload_json={
                "call_id": str(call_id),
                "external_call_id": request.external_call_id,
                "agent_id": request.agent_id,
                "dedupe_key": f"call:{call_id}:ingested",
            },
            status=OutboxStatus.PENDING.value,
            publish_attempts=0,
            created_at=now,
        )

        self.session.add(call)
        self.session.add_all(segments)
        self.session.add(outbox_event)

        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            concurrent_existing = await self.repo.get_by_idempotency_or_external(
                idempotency_key=effective_key,
                agent_id=request.agent_id,
                external_call_id=request.external_call_id,
            )
            if concurrent_existing is None:
                raise
            return await self._resolve_existing(concurrent_existing, effective_key, payload_hash)

        if self.publisher is not None:
            await self._publish_after_commit(outbox_event)

        return IngestResult(call=call, outbox_event=outbox_event, deduplicated=False)

    async def _resolve_existing(
        self,
        existing: Call,
        effective_key: str,
        payload_hash: str,
    ) -> IngestResult:
        if existing.idempotency_key != effective_key or existing.payload_hash != payload_hash:
            raise IdempotencyConflictError(
                "Idempotency key or (agent_id, external_call_id) already exists with a different payload"
            )
        outbox_event = await self.repo.get_outbox_for_call(existing.id)
        return IngestResult(call=existing, outbox_event=outbox_event, deduplicated=True)

    async def _publish_after_commit(self, outbox_event: OutboxEvent) -> None:
        assert self.publisher is not None
        try:
            await self.publisher.publish(outbox_event)
        except Exception as exc:
            logger.error(
                "outbox_publish_failed",
                extra={
                    "extra_fields": {
                        "outbox_event_id": str(outbox_event.id),
                        "call_id": str(outbox_event.aggregate_id),
                        "error": str(exc),
                    }
                },
            )
            try:
                await self.repo.record_outbox_publish_error(outbox_event.id, str(exc))
            except Exception as db_exc:
                logger.error(
                    "outbox_error_record_failed",
                    extra={
                        "extra_fields": {
                            "outbox_event_id": str(outbox_event.id),
                            "error": str(db_exc),
                        }
                    },
                )
            return

        try:
            await self.repo.mark_outbox_published(outbox_event.id)
        except Exception as exc:
            logger.error(
                "outbox_mark_published_failed",
                extra={
                    "extra_fields": {
                        "outbox_event_id": str(outbox_event.id),
                        "call_id": str(outbox_event.aggregate_id),
                        "dedupe_key": outbox_event.dedupe_key,
                        "error": str(exc),
                    }
                },
            )
