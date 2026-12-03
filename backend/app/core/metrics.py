from prometheus_client import Counter, Gauge, Histogram

# Low-cardinality Prometheus metrics only (never include call_id or external_call_id as labels)

OUTBOX_BACKLOG = Gauge(
    "voiceguard_outbox_backlog",
    "Number of unpublished PENDING events in the transactional outbox",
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
