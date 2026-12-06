from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Call, OutboxEvent, OutboxStatus, utc_now


class CallRepository:
    """Data access methods for Call, TranscriptSegment, and OutboxEvent."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_idempotency_or_external(
        self,
        idempotency_key: str,
        agent_id: str,
        external_call_id: str,
    ) -> Call | None:
        stmt = select(Call).where(
            or_(
                Call.idempotency_key == idempotency_key,
                (Call.agent_id == agent_id) & (Call.external_call_id == external_call_id),
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_outbox_for_call(self, call_id: UUID) -> OutboxEvent | None:
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.aggregate_type == "CALL",
                OutboxEvent.aggregate_id == call_id,
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_outbox_published(self, outbox_id: UUID) -> OutboxEvent | None:
        stmt = select(OutboxEvent).where(OutboxEvent.id == outbox_id)
        result = await self.session.execute(stmt)
        event = result.scalar_one_or_none()
        if event is None:
            return None
        event.status = OutboxStatus.PUBLISHED.value
        event.publish_attempts += 1
        event.published_at = utc_now()
        event.last_error = None
        await self.session.commit()
        return event

    async def record_outbox_publish_error(self, outbox_id: UUID, error_message: str) -> None:
        stmt = select(OutboxEvent).where(OutboxEvent.id == outbox_id)
        result = await self.session.execute(stmt)
        event = result.scalar_one_or_none()
        if event is None:
            return
        event.publish_attempts += 1
        event.last_error = error_message[:1000]
        await self.session.commit()
