from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Call, CallEvaluation, ReviewDecision, SafetyFinding


class InvestigationRepository:
    """Read/statistics queries with bounded pagination and zero N+1 patterns."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _latest_eval_subquery(self):
        ranked = select(
            CallEvaluation.id.label("eval_id"),
            CallEvaluation.call_id.label("call_id"),
            CallEvaluation.safety_outcome.label("safety_outcome"),
            CallEvaluation.evaluation_coverage.label("evaluation_coverage"),
            CallEvaluation.processing_status.label("eval_processing_status"),
            func.row_number()
            .over(partition_by=CallEvaluation.call_id, order_by=desc(CallEvaluation.created_at))
            .label("rn"),
        ).subquery()
        return select(ranked).where(ranked.c.rn == 1).subquery()

    async def list_calls(
        self,
        *,
        limit: int,
        offset: int,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        agent_id: str | None = None,
        processing_status: str | None = None,
        safety_outcome: str | None = None,
        review_status: str | None = None,
        pending_review_only: bool = False,
        severity: str | None = None,
    ) -> tuple[int, list[tuple[Call, str | None, str | None]]]:
        latest_eval = self._latest_eval_subquery()

        filters: list[Any] = []
        if date_from is not None:
            filters.append(Call.received_at >= date_from)
        if date_to is not None:
            filters.append(Call.received_at <= date_to)
        if agent_id is not None:
            filters.append(Call.agent_id == agent_id)
        if processing_status is not None:
            filters.append(Call.processing_status == processing_status)
        if safety_outcome is not None:
            filters.append(latest_eval.c.safety_outcome == safety_outcome)
        if review_status is not None:
            filters.append(Call.review_status == review_status)
        if pending_review_only:
            filters.append(Call.review_status.in_(["UNREVIEWED", "REVIEW_REQUIRED"]))
            filters.append(
                or_(
                    latest_eval.c.safety_outcome.in_(["FLAGGED", "REVIEW_REQUIRED", "FAILED"]),
                    Call.processing_status == "FAILED",
                )
            )
        if severity is not None:
            sev_sub = select(SafetyFinding.call_id).where(SafetyFinding.severity == severity)
            filters.append(Call.id.in_(sev_sub))

        count_stmt = (
            select(func.count(Call.id))
            .select_from(Call)
            .outerjoin(latest_eval, Call.id == latest_eval.c.call_id)
            .where(*filters)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()

        rows_stmt = (
            select(Call, latest_eval.c.safety_outcome, latest_eval.c.evaluation_coverage)
            .outerjoin(latest_eval, Call.id == latest_eval.c.call_id)
            .where(*filters)
            .order_by(desc(Call.received_at))
            .limit(limit)
            .offset(offset)
        )
        rows = (await self.session.execute(rows_stmt)).all()
        return total, [(r[0], r[1], r[2]) for r in rows]

    async def get_call_detail(
        self, call_id: UUID
    ) -> tuple[Call, CallEvaluation | None, list[SafetyFinding], list[ReviewDecision]] | None:
        call = (
            await self.session.execute(
                select(Call)
                .options(selectinload(Call.segments))
                .where(Call.id == call_id)
            )
        ).scalar_one_or_none()
        if call is None:
            return None

        latest_eval = (
            await self.session.execute(
                select(CallEvaluation)
                .where(CallEvaluation.call_id == call_id)
                .order_by(desc(CallEvaluation.created_at))
                .limit(1)
            )
        ).scalar_one_or_none()

        findings = (
            await self.session.execute(
                select(SafetyFinding)
                .where(SafetyFinding.call_id == call_id)
                .order_by(SafetyFinding.created_at.asc())
            )
        ).scalars().all()

        reviews = (
            await self.session.execute(
                select(ReviewDecision)
                .where(ReviewDecision.call_id == call_id)
                .order_by(ReviewDecision.created_at.asc())
            )
        ).scalars().all()

        return call, latest_eval, list(findings), list(reviews)

    async def call_exists(self, call_id: UUID) -> bool:
        found = (
            await self.session.execute(select(Call.id).where(Call.id == call_id))
        ).scalar_one_or_none()
        return found is not None

    async def list_findings(
        self,
        *,
        limit: int,
        offset: int,
        call_id: UUID | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        agent_id: str | None = None,
        policy_id: str | None = None,
        severity: str | None = None,
        evaluation_method: str | None = None,
        review_status: str | None = None,
    ) -> tuple[int, list[SafetyFinding]]:
        filters: list[Any] = []
        if call_id is not None:
            filters.append(SafetyFinding.call_id == call_id)
        if date_from is not None:
            filters.append(SafetyFinding.created_at >= date_from)
        if date_to is not None:
            filters.append(SafetyFinding.created_at <= date_to)
        if policy_id is not None:
            filters.append(SafetyFinding.policy_id == policy_id)
        if severity is not None:
            filters.append(SafetyFinding.severity == severity)
        if evaluation_method is not None:
            filters.append(SafetyFinding.evaluation_method == evaluation_method)
        if agent_id is not None:
            filters.append(Call.agent_id == agent_id)
        if review_status is not None:
            filters.append(Call.review_status == review_status)

        need_call_join = agent_id is not None or review_status is not None

        count_stmt = select(func.count(SafetyFinding.id)).select_from(SafetyFinding)
        if need_call_join:
            count_stmt = count_stmt.join(Call, Call.id == SafetyFinding.call_id)
        count_stmt = count_stmt.where(*filters)
        total = (await self.session.execute(count_stmt)).scalar_one()

        rows_stmt = select(SafetyFinding)
        if need_call_join:
            rows_stmt = rows_stmt.join(Call, Call.id == SafetyFinding.call_id)
        rows_stmt = (
            rows_stmt.where(*filters)
            .order_by(desc(SafetyFinding.created_at))
            .limit(limit)
            .offset(offset)
        )
        items = (await self.session.execute(rows_stmt)).scalars().all()
        return total, list(items)

    async def list_call_evaluations(
        self,
        *,
        call_id: UUID,
        limit: int,
        offset: int,
        processing_status: str | None = None,
        safety_outcome: str | None = None,
    ) -> tuple[int, list[CallEvaluation]]:
        filters: list[Any] = [CallEvaluation.call_id == call_id]
        if processing_status is not None:
            filters.append(CallEvaluation.processing_status == processing_status)
        if safety_outcome is not None:
            filters.append(CallEvaluation.safety_outcome == safety_outcome)

        total = (
            await self.session.execute(
                select(func.count(CallEvaluation.id)).where(*filters)
            )
        ).scalar_one()

        items = (
            await self.session.execute(
                select(CallEvaluation)
                .where(*filters)
                .order_by(desc(CallEvaluation.created_at))
                .limit(limit)
                .offset(offset)
            )
        ).scalars().all()
        return total, list(items)

    async def get_statistics(self) -> dict[str, Any]:
        latest_eval = self._latest_eval_subquery()

        total_calls = (
            await self.session.execute(select(func.count(Call.id)))
        ).scalar_one()

        processed_calls = (
            await self.session.execute(
                select(func.count(Call.id)).where(Call.processing_status == "COMPLETED")
            )
        ).scalar_one()

        outcome_rows = (
            await self.session.execute(
                select(latest_eval.c.safety_outcome, func.count())
                .group_by(latest_eval.c.safety_outcome)
            )
        ).all()
        outcome_map = {row[0]: row[1] for row in outcome_rows}

        failed_evaluations = (
            await self.session.execute(
                select(func.count(CallEvaluation.id)).where(
                    or_(
                        CallEvaluation.processing_status == "FAILED",
                        CallEvaluation.safety_outcome == "FAILED",
                    )
                )
            )
        ).scalar_one()

        sev_rows = (
            await self.session.execute(
                select(SafetyFinding.severity, func.count()).group_by(SafetyFinding.severity)
            )
        ).all()
        findings_by_severity = {row[0]: row[1] for row in sev_rows}

        pol_rows = (
            await self.session.execute(
                select(SafetyFinding.policy_id, func.count())
                .group_by(SafetyFinding.policy_id)
                .order_by(desc(func.count()))
            )
        ).all()
        findings_by_policy = [{"policy_id": row[0], "count": row[1]} for row in pol_rows]

        rev_rows = (
            await self.session.execute(
                select(Call.review_status, func.count()).group_by(Call.review_status)
            )
        ).all()
        review_outcomes = {row[0]: row[1] for row in rev_rows}

        # Processing trends grouped by UTC date
        day_col = func.date(Call.received_at)
        trend_rows = (
            await self.session.execute(
                select(
                    day_col.label("day"),
                    func.count(Call.id).label("total"),
                    latest_eval.c.safety_outcome,
                )
                .outerjoin(latest_eval, Call.id == latest_eval.c.call_id)
                .group_by(day_col, latest_eval.c.safety_outcome)
                .order_by(day_col.asc())
            )
        ).all()

        trends_by_day: dict[str, dict[str, int]] = {}
        for day_val, cnt, outcome in trend_rows:
            day_str = str(day_val)
            bucket = trends_by_day.setdefault(
                day_str,
                {"total_calls": 0, "flagged_calls": 0, "safe_calls": 0, "failed_calls": 0},
            )
            bucket["total_calls"] += cnt
            if outcome == "FLAGGED":
                bucket["flagged_calls"] += cnt
            elif outcome == "SAFE":
                bucket["safe_calls"] += cnt
            elif outcome == "FAILED":
                bucket["failed_calls"] += cnt

        processing_trends = [
            {"date": d, **vals} for d, vals in sorted(trends_by_day.items())
        ]

        return {
            "total_calls": total_calls,
            "processed_calls": processed_calls,
            "safe_calls": outcome_map.get("SAFE", 0),
            "flagged_calls": outcome_map.get("FLAGGED", 0),
            "review_required_calls": outcome_map.get("REVIEW_REQUIRED", 0),
            "failed_evaluations": failed_evaluations,
            "findings_by_severity": findings_by_severity,
            "findings_by_policy": findings_by_policy,
            "review_outcomes": review_outcomes,
            "processing_trends": processing_trends,
        }
