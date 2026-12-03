import json

import httpx

from app.contextual.schemas import (
    ContextualEvaluationRequest,
    ContextualEvaluationResponse,
    ContextualFindingOut,
)


class ExternalLLMContextualProvider:
    """Optional OpenAI-compatible external LLM contextual evaluator."""

    provider_name = "openai-compatible"
    evaluator_version = "1.0.0"

    def __init__(
        self,
        api_key: str | None,
        base_url: str,
        model_name: str,
        timeout_seconds: float = 5.0,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds

    async def evaluate(
        self, request: ContextualEvaluationRequest
    ) -> ContextualEvaluationResponse:
        if not self.api_key:
            raise RuntimeError("LLM_API_KEY is not configured for external contextual provider")

        user_prompt = (
            f"Allowed policy_ids: {json.dumps(request.allowed_policy_ids)}\n"
            "Return JSON: {\"findings\": [{\"policy_id\": ..., \"severity\": \"CRITICAL|HIGH|MEDIUM|LOW\", "
            "\"segment_sequence_number\": int, \"char_start\": int, \"char_end\": int, "
            "\"quoted_text\": str, \"explanation\": str, \"raw_score\": float|null}], \"notes\": str|null}\n\n"
            f"{request.untrusted_transcript_block}"
        )

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model_name,
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": request.system_instructions},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        findings = [ContextualFindingOut.model_validate(item) for item in parsed.get("findings", [])]
        return ContextualEvaluationResponse(
            provider_name=self.provider_name,
            model_name=self.model_name,
            evaluator_version=self.evaluator_version,
            findings=findings,
            notes=parsed.get("notes"),
        )
