import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.contextual.runner import (
    ContextualEvaluationRunner,
    ContextualRunResult,
    build_contextual_provider,
)
from app.core.config import Settings, get_settings
from app.core.metrics import EVALUATION_FAILURES_TOTAL, SAFETY_FINDINGS_TOTAL
from app.db.models import Call, CallEvaluation, SafetyFinding, TranscriptSegment, utc_now
from app.policies.base import (
    EvaluationCoverage,
    PolicyFinding,
    PolicyInput,
    SafetyOutcome,
    SegmentInput,
    Severity,
)
from app.policies.engine import DeterministicPolicyEngine


class EvaluationService:
    """Runs two-stage evaluation (deterministic + optional contextual) and persists findings idempotently."""

    def __init__(
        self,
        session: AsyncSession,
        engine: DeterministicPolicyEngine | None = None,
        contextual_runner: ContextualEvaluationRunner | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.engine = engine or DeterministicPolicyEngine()
        self.settings = settings or get_settings()
        if contextual_runner is not None:
            self.contextual_runner: ContextualEvaluationRunner | None = contextual_runner
        elif self.settings.contextual_enabled:
            self.contextual_runner = ContextualEvaluationRunner(
                provider=build_contextual_provider(self.settings),
                timeout_seconds=self.settings.contextual_timeout_seconds,
                max_retries=self.settings.contextual_max_retries,
                backoff_base_seconds=self.settings.contextual_backoff_base_seconds,
            )
        else:
            self.contextual_runner = None

    async def evaluate_and_persist(
        self,
        call_id: uuid.UUID,
        dedupe_key: str | None = None,
    ) -> CallEvaluation:
        effective_dedupe = dedupe_key or f"eval:{call_id}:v2"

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

        # Stage 1: Deterministic policy engine (always runs)
        det_result = self.engine.evaluate(policy_input)
        if det_result.processing_status == "FAILED":
            EVALUATION_FAILURES_TOTAL.labels(stage="deterministic").inc()

        # Stage 2: Contextual AI evaluation (complementary, never clears Stage 1)
        if self.contextual_runner is not None and ordered_segments:
            ctx_result = await self.contextual_runner.run(policy_input)
            if ctx_result.status == "FAILED":
                EVALUATION_FAILURES_TOTAL.labels(stage="contextual").inc()
        else:
            ctx_result = ContextualRunResult(
                status="SKIPPED",
                provider_name=None,
                model_name=None,
                evaluator_version=None,
                findings=(),
            )

        all_findings: list[PolicyFinding] = list(det_result.findings) + list(ctx_result.findings)
        for f in all_findings:
            SAFETY_FINDINGS_TOTAL.labels(
                severity=f.severity.value,
                evaluation_method=f.evaluation_method,
            ).inc()

        coverage, processing_status, outcome = self._combine_outcomes(
            det_processing_status=det_result.processing_status,
            det_coverage=det_result.evaluation_coverage,
            ctx_result=ctx_result,
            all_findings=all_findings,
            contextual_mandatory=self.settings.contextual_mandatory,
        )

        eval_id = uuid.uuid4()
        now = utc_now()

        evaluation = CallEvaluation(
            id=eval_id,
            call_id=call.id,
            dedupe_key=effective_dedupe,
            processing_status=processing_status,
            evaluation_coverage=coverage.value,
            safety_outcome=outcome.value,
            evaluated_policies_json=[
                {"policy_id": p.policy_id, "version": p.version, "severity": p.severity}
                for p in det_result.evaluated_policies
            ],
            skipped_policies_json=[
                {"policy_id": p.policy_id, "version": p.version, "reason": p.reason}
                for p in det_result.skipped_policies
            ],
            failure_reason=det_result.failure_reason,
            semantic_status=ctx_result.status,
            semantic_provider=ctx_result.provider_name,
            semantic_model=ctx_result.model_name,
            semantic_evaluator_version=ctx_result.evaluator_version,
            semantic_failure_reason=ctx_result.failure_reason,
            created_at=now,
        )

        db_findings: list[SafetyFinding] = []
        seen_keys: set[tuple[str, uuid.UUID, int, int]] = set()
        for f in all_findings:
            seg = segment_map.get(f.segment_id)
            if seg is None or seg.call_id != call.id:
                raise ValueError("Evidence segment must belong to the evaluated call")
            if f.char_start < 0 or f.char_end <= f.char_start or f.char_end > len(seg.text):
                raise ValueError("Evidence character offsets out of bounds")
            if seg.text[f.char_start : f.char_end] != f.quoted_text:
                raise ValueError("Evidence quoted_text does not match transcript segment slice")

            dedupe_tuple = (f.policy_id, f.segment_id, f.char_start, f.char_end)
            if dedupe_tuple in seen_keys:
                continue
            seen_keys.add(dedupe_tuple)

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

    @staticmethod
    def _combine_outcomes(
        det_processing_status: str,
        det_coverage: EvaluationCoverage,
        ctx_result: ContextualRunResult,
        all_findings: list[PolicyFinding],
        contextual_mandatory: bool,
    ) -> tuple[EvaluationCoverage, str, SafetyOutcome]:
        has_critical = any(f.severity == Severity.CRITICAL for f in all_findings)

        if det_processing_status == "FAILED":
            coverage = EvaluationCoverage.NONE if det_coverage == EvaluationCoverage.NONE else EvaluationCoverage.PARTIAL
            outcome = SafetyOutcome.FLAGGED if has_critical else SafetyOutcome.FAILED
            return coverage, "FAILED", outcome

        if ctx_result.status == "FAILED":
            coverage = EvaluationCoverage.PARTIAL
            if has_critical:
                outcome = SafetyOutcome.FLAGGED
            elif contextual_mandatory or all_findings:
                outcome = SafetyOutcome.REVIEW_REQUIRED
            else:
                outcome = SafetyOutcome.REVIEW_REQUIRED  # Incomplete mandatory coverage never SAFE
            return coverage, "COMPLETED", outcome

        if ctx_result.status == "SKIPPED" and contextual_mandatory:
            coverage = EvaluationCoverage.PARTIAL
            outcome = SafetyOutcome.FLAGGED if has_critical else SafetyOutcome.REVIEW_REQUIRED
            return coverage, "COMPLETED", outcome

        coverage = det_coverage
        if has_critical:
            outcome = SafetyOutcome.FLAGGED
        elif all_findings or coverage != EvaluationCoverage.FULL:
            outcome = SafetyOutcome.REVIEW_REQUIRED
        else:
            outcome = SafetyOutcome.SAFE

        return coverage, "COMPLETED", outcome


def make_evaluation_call_handler(
    engine: DeterministicPolicyEngine | None = None,
    contextual_runner: ContextualEvaluationRunner | None = None,
    settings: Settings | None = None,
):
    """Create a CallStreamWorker handler that runs two-stage deterministic + contextual evaluation."""

    async def _handler(
        call_id: uuid.UUID,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as session:
            service = EvaluationService(
                session=session,
                engine=engine,
                contextual_runner=contextual_runner,
                settings=settings,
            )
            await service.evaluate_and_persist(call_id)

    return _handler
