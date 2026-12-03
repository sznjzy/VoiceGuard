from functools import lru_cache
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "VoiceGuard"
    app_env: str = Field(default="development")
    log_level: str = Field(default="INFO")

    database_url: str = Field(
        default="postgresql+asyncpg://voiceguard:voiceguard_dev@localhost:5432/voiceguard"
    )
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=100)

    redis_url: str = Field(default="redis://localhost:6379/0")
    redis_stream_name: str = Field(default="voiceguard:calls")
    redis_dlq_stream_name: str = Field(default="voiceguard:calls:dlq")
    redis_consumer_group: str = Field(default="voiceguard-evaluators")
    # Backpressure trips on real consumer-group backlog (lag + pending), not raw XLEN.
    redis_backpressure_max_backlog: int = Field(default=5000, ge=1)
    # Loose XADD MAXLEN safety cap (>= 10x backpressure threshold) to bound memory on runaway streams.
    redis_max_stream_len: int = Field(default=100000, ge=100)

    # Outbox Dispatcher
    outbox_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_poll_interval_seconds: float = Field(default=0.5, gt=0.0)
    outbox_lease_seconds: int = Field(default=30, ge=1)
    outbox_max_publish_attempts: int = Field(default=10, ge=1)
    outbox_backoff_base_seconds: float = Field(default=1.0, gt=0.0)
    outbox_backoff_max_seconds: float = Field(default=60.0, gt=0.0)
    stale_call_threshold_seconds: int = Field(default=600, ge=1)

    # Worker Consumer
    worker_batch_size: int = Field(default=20, ge=1, le=200)
    worker_max_concurrency: int = Field(default=8, ge=1, le=128)
    worker_block_ms: int = Field(default=1000, ge=50)
    worker_claim_min_idle_ms: int = Field(default=60000, ge=100)
    worker_max_processing_attempts: int = Field(default=5, ge=1)
    worker_shutdown_timeout_seconds: float = Field(default=15.0, gt=0.0)

    # Ingestion Limits
    max_payload_bytes: int = Field(default=1_048_576, ge=1024)  # 1 MiB
    max_transcript_segments: int = Field(default=2000, ge=1)

    # Contextual AI Evaluation
    contextual_enabled: bool = Field(default=True)
    contextual_mandatory: bool = Field(default=True)
    contextual_provider: str = Field(default="mock")  # mock | openai_compatible
    contextual_timeout_seconds: float = Field(default=5.0, gt=0.0)
    contextual_max_retries: int = Field(default=2, ge=0, le=5)
    contextual_backoff_base_seconds: float = Field(default=0.2, gt=0.0)
    llm_api_key: str | None = Field(default=None)
    llm_base_url: str = Field(default="https://api.openai.com/v1")
    llm_model: str = Field(default="gpt-4o-mini")

    # Review API Authentication (comma-separated key:reviewer_id pairs)
    review_api_keys: str = Field(default="")

    def parsed_review_api_keys(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for item in self.review_api_keys.split(","):
            entry = item.strip()
            if not entry or ":" not in entry:
                continue
            api_key, reviewer_id = entry.split(":", 1)
            api_key = api_key.strip()
            reviewer_id = reviewer_id.strip()
            if api_key and reviewer_id:
                mapping[api_key] = reviewer_id
        return mapping

    @model_validator(mode="after")
    def validate_claim_idle_vs_contextual_budget(self) -> "Settings":
        backoff_sum = sum(
            self.contextual_backoff_base_seconds * (2**i)
            for i in range(self.contextual_max_retries)
        )
        worst_case_seconds = (
            self.contextual_timeout_seconds * (self.contextual_max_retries + 1)
            + backoff_sum
        )
        min_required_seconds = 2.0 * worst_case_seconds
        if (self.worker_claim_min_idle_ms / 1000.0) < min_required_seconds:
            raise ValueError(
                f"worker_claim_min_idle_ms ({self.worker_claim_min_idle_ms}ms) must be at least "
                f"2x worst-case contextual evaluation time ({min_required_seconds:.2f}s)"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
