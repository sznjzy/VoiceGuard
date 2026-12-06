from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_authenticated_reviewer
from app.api.routes.calls import _to_finding_out
from app.db.session import get_db_session
from app.repositories.investigation_repository import InvestigationRepository
from app.schemas.investigation import (
    CallSummaryOut,
    PaginatedCallsOut,
    PaginatedFindingsOut,
    StatisticsOut,
)

router = APIRouter(prefix="/api/v1", tags=["investigation"])


@router.get("/findings", response_model=PaginatedFindingsOut)
async def list_findings(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    policy_id: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    evaluation_method: str | None = Query(default=None),
    review_status: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedFindingsOut:
    repo = InvestigationRepository(session)
    total, items = await repo.list_findings(
        limit=limit,
        offset=offset,
        date_from=date_from,
        date_to=date_to,
        agent_id=agent_id,
        policy_id=policy_id,
        severity=severity,
        evaluation_method=evaluation_method,
        review_status=review_status,
    )
    return PaginatedFindingsOut(
        total=total,
        limit=limit,
        offset=offset,
        items=[_to_finding_out(f) for f in items],
    )


@router.get("/reviews/pending", response_model=PaginatedCallsOut)
async def list_pending_reviews(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    safety_outcome: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
    _reviewer_id: str | None = Depends(get_authenticated_reviewer),
) -> PaginatedCallsOut:
    repo = InvestigationRepository(session)
    total, rows = await repo.list_calls(
        limit=limit,
        offset=offset,
        date_from=date_from,
        date_to=date_to,
        agent_id=agent_id,
        safety_outcome=safety_outcome,
        severity=severity,
        pending_review_only=True,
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
            safety_outcome=outcome_val,
            evaluation_coverage=cov_val,
            received_at=call.received_at,
            started_at=call.started_at,
            ended_at=call.ended_at,
        )
        for call, outcome_val, cov_val in rows
    ]
    return PaginatedCallsOut(total=total, limit=limit, offset=offset, items=items)


@router.get("/statistics", response_model=StatisticsOut)
async def get_statistics(
    session: AsyncSession = Depends(get_db_session),
) -> StatisticsOut:
    repo = InvestigationRepository(session)
    data = await repo.get_statistics()
    return StatisticsOut(**data)
