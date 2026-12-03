from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_outbox_publisher
from app.db.models import ProcessingStatus
from app.db.session import get_db_session
from app.schemas.calls import CallIngestRequest, CallIngestResponse
from app.services.call_ingestion import CallIngestionService
from app.services.outbox import OutboxPublisher

router = APIRouter(prefix="/api/v1/calls", tags=["calls"])


@router.post(
    "",
    response_model=CallIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_call(
    payload: CallIngestRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: AsyncSession = Depends(get_db_session),
    publisher: OutboxPublisher | None = Depends(get_outbox_publisher),
) -> CallIngestResponse:
    service = CallIngestionService(session=session, publisher=publisher)
    result = await service.ingest_call(payload, idempotency_key=idempotency_key)

    if result.deduplicated:
        response.status_code = status.HTTP_200_OK

    return CallIngestResponse(
        call_id=result.call.id,
        external_call_id=result.call.external_call_id,
        agent_id=result.call.agent_id,
        processing_status=ProcessingStatus(result.call.processing_status),
        outbox_event_id=result.outbox_event.id if result.outbox_event else None,
        outbox_status=result.outbox_event.status if result.outbox_event else "UNKNOWN",
        deduplicated=result.deduplicated,
        received_at=result.call.received_at,
    )
