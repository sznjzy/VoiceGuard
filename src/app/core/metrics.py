from prometheus_client import Counter, Gauge, Histogram

# Low-cardinality Prometheus metrics only (never include call_id or transcript text as labels)

HTTP_REQUESTS_TOTAL = Counter(
    "voiceguard_http_requests_total",
    "Total HTTP requests served by the API",
    labelnames=["method", "path_template", "status_code"],
)

CALLS_RECEIVED_TOTAL = Counter(
    "voiceguard_calls_received_total",
    "Total call ingestion requests received",
    labelnames=["result"],  # accepted | deduplicated
)

CALLS_REJECTED_TOTAL = Counter(
    "voiceguard_calls_rejected_total",
    "Total call ingestion requests rejected",
    labelnames=["reason"],  # validation_error | payload_too_large | idempotency_conflict
)

INGESTION_DURATION_SECONDS = Histogram(
    "voiceguard_ingestion_duration_seconds",
    "Duration of POST /api/v1/calls ingestion in seconds",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)

SAFETY_FINDINGS_TOTAL = Counter(
    "voiceguard_safety_findings_total",
    "Total safety findings detected across evaluations",
    labelnames=["severity", "evaluation_method"],
)

EVALUATION_FAILURES_TOTAL = Counter(
    "voiceguard_evaluation_failures_total",
    "Total evaluation stage failures",
    labelnames=["stage"],  # deterministic | contextual
)

LLM_REQUESTS_TOTAL = Counter(
    "voiceguard_llm_requests_total",
    "Total contextual/LLM evaluation requests",
    labelnames=["provider", "status"],  # completed | timeout | error
)

LLM_DURATION_SECONDS = Histogram(
    "voiceguard_llm_duration_seconds",
    "Duration of contextual/LLM evaluation requests in seconds",
    labelnames=["provider"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

OUTBOX_BACKLOG = Gauge(
    "voiceguard_outbox_backlog",
    "Number of unpublished PENDING events in the transactional outbox",
)

OUTBOX_FAILED_EVENTS = Gauge(
    "voiceguard_outbox_failed_events",
    "Number of FAILED events in the transactional outbox",
)

CALLS_STALE_PENDING = Gauge(
    "voiceguard_calls_stale_pending",
    "Number of calls stuck in PENDING beyond stale_call_threshold_seconds",
)

QUEUE_BACKLOG = Gauge(
    "voiceguard_queue_backlog",
    "Approximate number of entries in the Redis calls stream",
)

PENDING_MESSAGES = Gauge(
    "voiceguard_pending_messages",
    "Number of unacknowledged pending messages in the Redis consumer group PEL",
)

DLQ_DEPTH = Gauge(
    "voiceguard_dlq_depth",
    "Number of messages currently in the dead-letter stream",
)

PROCESSING_SUCCESS_TOTAL = Counter(
    "voiceguard_processing_success_total",
    "Total number of calls durably processed by workers",
)

PROCESSING_FAILURE_TOTAL = Counter(
    "voiceguard_processing_failure_total",
    "Total number of failed call processing attempts",
    labelnames=["reason"],
)

PROCESSING_RETRY_TOTAL = Counter(
    "voiceguard_processing_retry_total",
    "Total number of retried call processing deliveries",
)

DLQ_TOTAL = Counter(
    "voiceguard_dlq_total",
    "Total number of messages routed to the dead-letter stream",
    labelnames=["reason"],
)

PROCESSING_DURATION_SECONDS = Histogram(
    "voiceguard_processing_duration_seconds",
    "Duration of worker call processing in seconds",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
