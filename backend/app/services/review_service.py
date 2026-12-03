import uuid

from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ReviewConflictError
from app.db.models import Call, CallEvaluation, ReviewDecision, utc_now
from app.schemas.investigation import ReviewCreateRequest


class ReviewService:
    """Transactional, concurrency-safe, append-only human review service."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def submit_review(
        self,
        call_id: uuid.UUID,
        request: ReviewCreateRequest,
    ) -> tuple[ReviewDecision, str, int]:
        stmt = select(Call).where(Call.id == call_id)
        if self.session.bind and self.session.bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update()

        call = (await self.session.execute(stmt)).scalar_one_or_none()
        if call is None:
            raise NotFoundError(error_code="CALL_NOT_FOUND", message=f"Call {call_id} not found")

        if request.expected_version is not None and call.version != request.expected_version:
            raise ReviewConflictError(
                f"Call review version mismatch: expected {request.expected_version}, current {call.version}"
            )

        latest_eval = (
            await self.session.execute(
                select(CallEvaluation)
                .where(CallEvaluation.call_id == call_id)
                .order_by(desc(CallEvaluation.created_at))
                .limit(1)
            )
        ).scalar_one_or_none()

        previous_automated_outcome = (
            latest_eval.safety_outcome if latest_eval is not None else "UNAVAILABLE"
        )
        previous_review_status = call.review_status
        current_version = call.version
        new_version = current_version + 1
        now = utc_now()

        # Optimistic/atomic version check prevents concurrent conflicting overwrites
        upd = (
            update(Call)
            .where(Call.id == call_id, Call.version == current_version)
            .values(
                review_status=request.decision.value,
                version=new_version,
                updated_at=now,
            )
        )
        res = await self.session.execute(upd)
        if res.rowcount != 1:
            await self.session.rollback()
            raise ReviewConflictError("Concurrent review modification detected; retry with latest version")

        decision_row = ReviewDecision(
            id=uuid.uuid4(),
            call_id=call_id,
            reviewer_id=request.reviewer_id,
            decision=request.decision.value,
            reason=request.reason,
            previous_automated_outcome=previous_automated_outcome,
            previous_review_status=previous_review_status,
            created_at=now,
        )
        self.session.add(decision_row)
        await self.session.commit()
        return decision_row, request.decision.value, new_version
