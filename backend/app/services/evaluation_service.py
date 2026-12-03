import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.db.models import Call, CallEvaluation, SafetyFinding, TranscriptSegment, utc_now
from app.policies.base import PolicyInput, SegmentInput
from app.policies.engine import DeterministicPolicyEngine


class EvaluationService:
    """Persists deterministic policy evaluations and evidence-verified findings idempotently."""

    def __init__(
        self,
        session: AsyncSession,
        engine: DeterministicPolicyEngine | None = None,
    ) -> None:
        self.session = session
        self.engine = engine or DeterministicPolicyEngine()

    async def evaluate_and_persist(
        self,
        call_id: uuid.UUID,
        dedupe_key: str | None = None,
    ) -> CallEvaluation:
        effective_dedupe = dedupe_key or f"eval:{call_id}:deterministic"

        existing = (
            await self.session.execute(
                select(CallEvaluation).where(CallEvaluation.dedupe_key == effective_dedupe)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        call = (
            await self.session.execute(
                select(Call)
                .options(selectinload(Call.segments))
                .where(Call.id == call_id)
            )
        ).scalar_one_or_none()
        if call is None:
            raise ValueError(f"Call {call_id} does not exist")

        ordered_segments = sorted(call.segments, key=lambda s: s.sequence_number)
        segment_map: dict[uuid.UUID, TranscriptSegment] = {s.id: s for s in ordered_segments}

        policy_input = PolicyInput(
            call_id=call.id,
            external_call_id=call.external_call_id,
            agent_id=call.agent_id,
            consent_metadata=call.consent_metadata or {},
            segments=tuple(
                SegmentInput(
                    id=s.id,
                    call_id=s.call_id,
                    sequence_number=s.sequence_number,
                    speaker=s.speaker,
                    timestamp_ms=s.timestamp_ms,
                    text=s.text,
                )
                for s in ordered_segments
            ),
        )

        result = self.engine.evaluate(policy_input)
        eval_id = uuid.uuid4()
        now = utc_now()

        evaluation = CallEvaluation(
            id=eval_id,
            call_id=call.id,
            dedupe_key=effective_dedupe,
            processing_status=result.processing_status,
            evaluation_coverage=result.evaluation_coverage.value,
            safety_outcome=result.safety_outcome.value,
            evaluated_policies_json=[
                {"policy_id": p.policy_id, "version": p.version, "severity": p.severity}
                for p in result.evaluated_policies
            ],
            skipped_policies_json=[
                {"policy_id": p.policy_id, "version": p.version, "reason": p.reason}
                for p in result.skipped_policies
            ],
            failure_reason=result.failure_reason,
            created_at=now,
        )

        db_findings: list[SafetyFinding] = []
        for f in result.findings:
            seg = segment_map.get(f.segment_id)
            if seg is None or seg.call_id != call.id:
                raise ValueError("Evidence segment must belong to the evaluated call")
            if f.char_start < 0 or f.char_end <= f.char_start or f.char_end > len(seg.text):
                raise ValueError("Evidence character offsets out of bounds")
            if seg.text[f.char_start : f.char_end] != f.quoted_text:
                raise ValueError("Evidence quoted_text does not match transcript segment slice")

            db_findings.append(
                SafetyFinding(
                    id=uuid.uuid4(),
                    evaluation_id=eval_id,
                    call_id=call.id,
                    segment_id=f.segment_id,
                    policy_id=f.policy_id,
                    policy_version=f.policy_version,
                    severity=f.severity.value,
                    evaluation_method=f.evaluation_method,
                    char_start=f.char_start,
                    char_end=f.char_end,
                    quoted_text=f.quoted_text,
                    explanation=f.explanation,
                    created_at=f.timestamp,
                )
            )

        self.session.add(evaluation)
        self.session.add_all(db_findings)

        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            concurrent = (
                await self.session.execute(
                    select(CallEvaluation).where(CallEvaluation.dedupe_key == effective_dedupe)
                )
            ).scalar_one_or_none()
            if concurrent is not None:
                return concurrent
            raise

        return evaluation


def make_evaluation_call_handler(engine: DeterministicPolicyEngine | None = None):
    """Create a CallStreamWorker handler that runs deterministic policy evaluation."""

    async def _handler(
        call_id: uuid.UUID,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as session:
            service = EvaluationService(session=session, engine=engine)
            await service.evaluate_and_persist(call_id)

    return _handler
