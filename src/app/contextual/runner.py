import asyncio
from dataclasses import dataclass
import logging
import time

from app.contextual.mock_provider import HeuristicMockContextualProvider
from app.contextual.openai_compatible_provider import ExternalLLMContextualProvider
from app.contextual.prompt_builder import build_contextual_request
from app.contextual.schemas import CONTEXTUAL_POLICY_CATALOG, ContextualProvider
from app.core.config import Settings
from app.core.metrics import LLM_DURATION_SECONDS, LLM_REQUESTS_TOTAL
from app.policies.base import PolicyFinding, PolicyInput

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ContextualRunResult:
    status: str  # COMPLETED | FAILED | SKIPPED
    provider_name: str | None
    model_name: str | None
    evaluator_version: str | None
    findings: tuple[PolicyFinding, ...]
    failure_reason: str | None = None


def build_contextual_provider(settings: Settings) -> ContextualProvider:
    if settings.contextual_provider == "openai_compatible":
        return ExternalLLMContextualProvider(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model_name=settings.llm_model,
            timeout_seconds=settings.contextual_timeout_seconds,
        )
    return HeuristicMockContextualProvider()


class ContextualEvaluationRunner:
    """Executes a ContextualProvider with timeout, bounded retries, and strict evidence validation."""

    def __init__(
        self,
        provider: ContextualProvider,
        timeout_seconds: float = 5.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.2,
    ) -> None:
        self.provider = provider
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds

    async def run(self, call_input: PolicyInput) -> ContextualRunResult:
        request = build_contextual_request(call_input)
        seg_by_seq = {s.sequence_number: s for s in call_input.segments}

        provider_label = getattr(self.provider, "provider_name", "unknown")
        last_error: str | None = None
        for attempt in range(self.max_retries + 1):
            start = time.perf_counter()
            try:
                response = await asyncio.wait_for(
                    self.provider.evaluate(request),
                    timeout=self.timeout_seconds,
                )
                if not response.evaluator_version or not response.evaluator_version.strip():
                    raise ValueError("Contextual evaluator_version must be non-empty")

                validated: list[PolicyFinding] = []
                for item in response.findings:
                    if item.policy_id not in CONTEXTUAL_POLICY_CATALOG:
                        raise ValueError(f"Unknown or unauthorized contextual policy_id: {item.policy_id}")

                    seg = seg_by_seq.get(item.segment_sequence_number)
                    if seg is None or seg.call_id != call_input.call_id:
                        raise ValueError(
                            f"Contextual finding references non-existent segment_sequence_number={item.segment_sequence_number}"
                        )
                    if item.char_start < 0 or item.char_end <= item.char_start or item.char_end > len(seg.text):
                        raise ValueError(
                            f"Contextual finding offsets ({item.char_start}, {item.char_end}) out of bounds for segment length {len(seg.text)}"
                        )
                    actual = seg.text[item.char_start : item.char_end]
                    if actual != item.quoted_text:
                        raise ValueError(
                            f"Contextual finding fabricated quoted_text: expected {actual!r}, got {item.quoted_text!r}"
                        )

                    validated.append(
                        PolicyFinding(
                            call_id=call_input.call_id,
                            segment_id=seg.id,
                            policy_id=item.policy_id,
                            policy_version=response.evaluator_version,
                            severity=item.severity,
                            char_start=item.char_start,
                            char_end=item.char_end,
                            quoted_text=item.quoted_text,
                            explanation=item.explanation,
                            evaluation_method="CONTEXTUAL",
                        )
                    )

                LLM_DURATION_SECONDS.labels(provider=provider_label).observe(
                    time.perf_counter() - start
                )
                LLM_REQUESTS_TOTAL.labels(provider=provider_label, status="completed").inc()
                return ContextualRunResult(
                    status="COMPLETED",
                    provider_name=response.provider_name,
                    model_name=response.model_name,
                    evaluator_version=response.evaluator_version,
                    findings=tuple(validated),
                )

            except asyncio.TimeoutError:
                LLM_DURATION_SECONDS.labels(provider=provider_label).observe(
                    time.perf_counter() - start
                )
                LLM_REQUESTS_TOTAL.labels(provider=provider_label, status="timeout").inc()
                last_error = f"Contextual evaluation timed out after {self.timeout_seconds}s"
            except Exception as exc:
                LLM_DURATION_SECONDS.labels(provider=provider_label).observe(
                    time.perf_counter() - start
                )
                LLM_REQUESTS_TOTAL.labels(provider=provider_label, status="error").inc()
                last_error = str(exc)

            logger.warning(
                "contextual_evaluation_attempt_failed",
                extra={
                    "extra_fields": {
                        "call_id": str(call_input.call_id),
                        "attempt": attempt + 1,
                        "max_attempts": self.max_retries + 1,
                        "error": last_error,
                    }
                },
            )
            if attempt < self.max_retries:
                await asyncio.sleep(self.backoff_base_seconds * (2**attempt))

        return ContextualRunResult(
            status="FAILED",
            provider_name=getattr(self.provider, "provider_name", None),
            model_name=getattr(self.provider, "model_name", None),
            evaluator_version=getattr(self.provider, "evaluator_version", None),
            findings=(),
            failure_reason=last_error or "Contextual evaluation failed",
        )
