import logging
import time
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_authenticated_reviewer, get_outbox_publisher, get_redis_client
from app.core.config import get_settings
from app.core.errors import (
    BackpressureError,
    IdempotencyConflictError,
    NotFoundError,
    VoiceGuardError,
)
from app.core.metrics import (
    CALLS_RECEIVED_TOTAL,
    CALLS_REJECTED_TOTAL,
    INGESTION_DURATION_SECONDS,
)
from app.db.models import ProcessingStatus
from app.db.session import get_db_session
from app.repositories.investigation_repository import InvestigationRepository
from app.schemas.calls import CallIngestRequest, CallIngestResponse
from app.schemas.investigation import (
    CallDetailOut,
    CallSummaryOut,
    EvaluationSummaryOut,
    FindingOut,
    HumanReviewDecision,
    PaginatedCallsOut,
    PaginatedEvaluationsOut,
    PaginatedFindingsOut,
    ReviewCreateRequest,
    ReviewCreateResponse,
    ReviewDecisionOut,
    TranscriptSegmentOut,
)
from app.services.call_ingestion import CallIngestionService
from app.services.outbox import OutboxPublisher
from app.services.review_service import ReviewService

router = APIRouter(prefix="/api/v1/calls", tags=["calls"])
logger = logging.getLogger(__name__)


def _to_eval_out(ev) -> EvaluationSummaryOut:
    return EvaluationSummaryOut(
        id=ev.id,
        call_id=ev.call_id,
        processing_status=ev.processing_status,
        evaluation_coverage=ev.evaluation_coverage,
        safety_outcome=ev.safety_outcome,
        evaluated_policies=ev.evaluated_policies_json,
        skipped_policies=ev.skipped_policies_json,
        failure_reason=ev.failure_reason,
        semantic_status=ev.semantic_status,
        semantic_provider=ev.semantic_provider,
        semantic_model=ev.semantic_model,
        semantic_evaluator_version=ev.semantic_evaluator_version,
        semantic_failure_reason=ev.semantic_failure_reason,
        created_at=ev.created_at,
    )


def _to_finding_out(f) -> FindingOut:
    return FindingOut(
        id=f.id,
        evaluation_id=f.evaluation_id,
        call_id=f.call_id,
        segment_id=f.segment_id,
        policy_id=f.policy_id,
        policy_version=f.policy_version,
        severity=f.severity,
        evaluation_method=f.evaluation_method,
        char_start=f.char_start,
        char_end=f.char_end,
        quoted_text=f.quoted_text,
        explanation=f.explanation,
        created_at=f.created_at,
    )


async def _get_real_stream_backlog(redis_client, stream_name: str, group_name: str) -> int:
    """Compute real unprocessed backlog (consumer-group lag + pending) with safe fallbacks."""
    try:
        groups = await redis_client.xinfo_groups(stream_name)
    except Exception:
        return int(await redis_client.xlen(stream_name))

    target = next((g for g in groups if g.get("name") == group_name), None)
    if target is None:
        return int(await redis_client.xlen(stream_name))

    pending = int(target.get("pending") or 0)
    lag = target.get("lag")
    if lag is not None:
        return int(lag) + pending

    # Fallback when Redis reports lag=None (e.g., before first delivery or trimmed entries)
    stream_len = int(await redis_client.xlen(stream_name))
    entries_read = target.get("entries-read")
    if entries_read is not None:
        return max(0, stream_len - int(entries_read)) + pending
    return max(stream_len, pending)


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
    redis_client=Depends(get_redis_client),
) -> CallIngestResponse:
    settings = get_settings()
    if redis_client is not None:
        try:
            backlog = await _get_real_stream_backlog(
                redis_client,
                settings.redis_stream_name,
                settings.redis_consumer_group,
            )
            if backlog >= settings.redis_backpressure_max_backlog:
                CALLS_REJECTED_TOTAL.labels(reason="queue_saturated").inc()
                raise BackpressureError(backlog, settings.redis_backpressure_max_backlog)
        except BackpressureError:
            raise
        except Exception as exc:
            logger.warning(
                "backpressure_redis_check_failed",
                extra={"extra_fields": {"error": str(exc)}},
            )

    start = time.perf_counter()
    service = CallIngestionService(session=session, publisher=publisher)
    try:
        result = await service.ingest_call(payload, idempotency_key=idempotency_key)
    except IdempotencyConflictError:
        CALLS_REJECTED_TOTAL.labels(reason="idempotency_conflict").inc()
        raise
    except Exception:
        CALLS_REJECTED_TOTAL.labels(reason="internal_error").inc()
        raise
    finally:
        INGESTION_DURATION_SECONDS.observe(time.perf_counter() - start)

    CALLS_RECEIVED_TOTAL.labels(
        result="deduplicated" if result.deduplicated else "accepted"
    ).inc()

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


@router.get("", response_model=PaginatedCallsOut)
async def list_calls(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    processing_status: str | None = Query(default=None),
    safety_outcome: str | None = Query(default=None),
    review_status: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedCallsOut:
    repo = InvestigationRepository(session)
    total, rows = await repo.list_calls(
        limit=limit,
        offset=offset,
        date_from=date_from,
        date_to=date_to,
        agent_id=agent_id,
        processing_status=processing_status,
        safety_outcome=safety_outcome,
        review_status=review_status,
    )
    items = [
        CallSummaryOut(
            id=call.id,
            external_call_id=call.external_call_id,
            agent_id=call.agent_id,
            source_id=call.source_id,
            processing_status=call.processing_status,
            review_status=call.review_status,
            version=call.version,
            safety_outcome=safety_outcome_val,
            evaluation_coverage=eval_cov_val,
            received_at=call.received_at,
            started_at=call.started_at,
            ended_at=call.ended_at,
        )
        for call, safety_outcome_val, eval_cov_val in rows
    ]
    return PaginatedCallsOut(total=total, limit=limit, offset=offset, items=items)


@router.get("/{call_id}", response_model=CallDetailOut)
async def get_call_detail(
    call_id: UUID,
    session: AsyncSession = Depends(get_db_session),
) -> CallDetailOut:
    repo = InvestigationRepository(session)
    detail = await repo.get_call_detail(call_id)
    if detail is None:
        raise NotFoundError(error_code="CALL_NOT_FOUND", message=f"Call {call_id} not found")

    call, latest_eval, findings, reviews = detail
    return CallDetailOut(
        id=call.id,
        external_call_id=call.external_call_id,
        agent_id=call.agent_id,
        source_id=call.source_id,
        processing_status=call.processing_status,
        review_status=call.review_status,
        version=call.version,
        consent_metadata=call.consent_metadata,
        received_at=call.received_at,
        started_at=call.started_at,
        ended_at=call.ended_at,
        segments=[
            TranscriptSegmentOut(
                id=s.id,
                sequence_number=s.sequence_number,
                speaker=s.speaker,
                timestamp_ms=s.timestamp_ms,
                text=s.text,
            )
            for s in call.segments
        ],
        latest_evaluation=_to_eval_out(latest_eval) if latest_eval else None,
        findings=[_to_finding_out(f) for f in findings],
        reviews=[
            ReviewDecisionOut(
                id=r.id,
                call_id=r.call_id,
                reviewer_id=r.reviewer_id,
                decision=HumanReviewDecision(r.decision),
                reason=r.reason,
                previous_automated_outcome=r.previous_automated_outcome,
                previous_review_status=r.previous_review_status,
                created_at=r.created_at,
            )
            for r in reviews
        ],
    )


@router.get("/{call_id}/findings", response_model=PaginatedFindingsOut)
async def list_call_findings(
    call_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    policy_id: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    evaluation_method: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedFindingsOut:
    repo = InvestigationRepository(session)
    if not await repo.call_exists(call_id):
        raise NotFoundError(error_code="CALL_NOT_FOUND", message=f"Call {call_id} not found")

    total, items = await repo.list_findings(
        call_id=call_id,
        limit=limit,
        offset=offset,
        policy_id=policy_id,
        severity=severity,
        evaluation_method=evaluation_method,
    )
    return PaginatedFindingsOut(
        total=total,
        limit=limit,
        offset=offset,
        items=[_to_finding_out(f) for f in items],
    )


@router.get("/{call_id}/evaluations", response_model=PaginatedEvaluationsOut)
async def list_call_evaluations(
    call_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    processing_status: str | None = Query(default=None),
    safety_outcome: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedEvaluationsOut:
    repo = InvestigationRepository(session)
    if not await repo.call_exists(call_id):
        raise NotFoundError(error_code="CALL_NOT_FOUND", message=f"Call {call_id} not found")

    total, items = await repo.list_call_evaluations(
        call_id=call_id,
        limit=limit,
        offset=offset,
        processing_status=processing_status,
        safety_outcome=safety_outcome,
    )
    return PaginatedEvaluationsOut(
        total=total,
        limit=limit,
        offset=offset,
        items=[_to_eval_out(ev) for ev in items],
    )


@router.post(
    "/{call_id}/reviews",
    response_model=ReviewCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_call_review(
    call_id: UUID,
    payload: ReviewCreateRequest,
    session: AsyncSession = Depends(get_db_session),
    authenticated_reviewer: str | None = Depends(get_authenticated_reviewer),
) -> ReviewCreateResponse:
    if authenticated_reviewer is not None:
        if payload.reviewer_id is not None and payload.reviewer_id != authenticated_reviewer:
            raise VoiceGuardError(
                error_code="REVIEWER_MISMATCH",
                message="reviewer_id does not match authenticated API key",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        effective_payload = payload.model_copy(update={"reviewer_id": authenticated_reviewer})
    else:
        if payload.reviewer_id is None:
            raise VoiceGuardError(
                error_code="VALIDATION_ERROR",
                message="reviewer_id is required when no API key is provided",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        effective_payload = payload

    service = ReviewService(session)
    decision_row, new_status, new_version = await service.submit_review(call_id, effective_payload)
    return ReviewCreateResponse(
        review=ReviewDecisionOut(
            id=decision_row.id,
            call_id=decision_row.call_id,
            reviewer_id=decision_row.reviewer_id,
            decision=HumanReviewDecision(decision_row.decision),
            reason=decision_row.reason,
            previous_automated_outcome=decision_row.previous_automated_outcome,
            previous_review_status=decision_row.previous_review_status,
            created_at=decision_row.created_at,
        ),
        call_id=call_id,
        new_review_status=new_status,
        new_version=new_version,
    )
