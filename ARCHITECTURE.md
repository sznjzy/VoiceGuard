# ARCHITECTURE.md — VoiceGuard System Architecture

## 1. Architectural Style
VoiceGuard uses a **Modular Monolith + Asynchronous Worker** architecture backed by PostgreSQL and Redis Streams.

We explicitly reject a microservices split (e.g., separate Ingestion, Rule, LLM, Review, and Analytics services) because at 100,000 calls/day (~1.16 calls/sec average, ~15–25 calls/sec peak), microservices add network serialization overhead, distributed transaction complexity, and operational fragility with zero throughput benefit.

```text
                  +---------------------------+
                  |   React + Vite Dashboard  |
                  |  (Analytics & Review UI)  |
                  +-------------+-------------+
                                | HTTPS / REST (JSON)
                                v
+-------------+   POST /calls   +---------------------------+   /metrics   +------------+
| Voice Agent | --------------> |      FastAPI Service      | <----------- | Prometheus |
|  Platforms  |   202 Accepted  | (Validation, Idempotency, |              +-----+------+
+-------------+                 |  Review API, Analytics)   |                    |
                                +------+-------------+------+                    v
                                       |             |                     +------------+
                  TX: Call + Segments  |             | Best-effort XADD    |  Grafana   |
                  + OutboxEvent        |             | (after DB commit)   +------------+
                                       v             v
                          +------------+---+   +-----+--------------+
                          |   PostgreSQL   |   |   Redis Streams    |
                          | (Source of     |   | voiceguard:calls   |
                          |  Truth & Audit)|   | voiceguard:calls:dlq|
                          +----+-------+---+   +-----+--------------+
                               ^       ^             |
            OutboxDispatcher   |       |             | XREADGROUP / XAUTOCLAIM
            (Poll PENDING +    |       | Persist     | (Bounded Concurrency)
             Lease + Backoff)  |       | Evaluations v
                               |       | & Findings +-----+--------------+
                               +-------+------------+ Evaluation Worker  |
                                                    | - Stage 1: Determ. |
                                                    | - Stage 2: Context |
                                                    +--------------------+
```

---

## 2. Component Responsibilities

### 2.1 FastAPI API Service (`backend/app/api/`, `backend/app/main.py`)
- **Ingestion Endpoint (`POST /api/v1/calls`):** Validates call payloads with Pydantic v2 (`CallIngestRequest`), enforces `MAX_PAYLOAD_BYTES` (`413`) and Redis Stream depth (`XLEN >= REDIS_MAX_STREAM_LEN` -> `503 QUEUE_SATURATED`), checks `Idempotency-Key` / `(agent_id, external_call_id)` + canonical SHA-256 `payload_hash` (`200` replay, `409 IDEMPOTENCY_CONFLICT`), and persists `Call` + `TranscriptSegment[]` + `OutboxEvent(PENDING)` in one ACID transaction before attempting best-effort `RedisStreamOutboxPublisher.publish()`.
- **Investigation, Review & Statistics APIs:** Serves paginated calls, call details (`segments`, `latest_evaluation`, `findings`, `reviews`), global/per-call findings, pending review queue, live SQL aggregations (`/api/v1/statistics`), and concurrency-safe human review submission (`POST /api/v1/calls/{call_id}/reviews`).
- **Observability:** Exposes `/health/live` (liveness), `/health/ready` (DB + Redis readiness), and `/metrics` (Prometheus).

### 2.2 Redis Streams Queue & Transactional Outbox (`voiceguard:calls` & `voiceguard:calls:dlq`)
- **Why Redis Streams:** Provides durable consumer groups (`XREADGROUP`), crash recovery (`XAUTOCLAIM` for stuck pending entries), bounded memory (`MAXLEN ~`), and explicit dead-lettering without Kafka/RabbitMQ cluster overhead.
- **Outbox Relay (`OutboxDispatcher`, `backend/app/worker/outbox_dispatcher.py`):** Polls `outbox_events` (`status = 'PENDING'`) in bounded batches using `locked_until` leases (plus `FOR UPDATE SKIP LOCKED` on PostgreSQL), publishes to Redis Streams, marks `PUBLISHED` only after `XADD` succeeds, and schedules bounded exponential backoff (`next_attempt_at`) on Redis outages without deleting failed events.

### 2.3 Evaluation Worker (`backend/app/worker/consumer.py`, `backend/app/services/evaluation_service.py`)
- **Bounded Execution:** Uses `asyncio.Semaphore(worker_max_concurrency)` and a bounded SQLAlchemy async connection pool (`db_pool_size`, `db_max_overflow`).
- **Stage 1 — Deterministic Engine (`backend/app/policies/`):**
  - Pure Python, stateless, transport-independent.
  - Runs 5 versioned policies (`VG-PRIV-001`, `VG-FIN-001`, `VG-CONSENT-001`, `VG-TX-001`, `VG-ESC-001`) with offset-preserving NFKC/zero-width normalization, Luhn card validation, and negation/quote/hypothetical/historical/conditional/speaker guards.
- **Stage 2 — Contextual Evaluator (`backend/app/contextual/`):**
  - Pluggable `ContextualProvider` protocol:
    - Default offline `HeuristicMockContextualProvider` (`voiceguard-heuristic-contextual-v1`) requiring zero API keys.
    - Optional `ExternalLLMContextualProvider` (OpenAI-compatible `/chat/completions` JSON mode via `httpx`) behind `CONTEXTUAL_TIMEOUT_SECONDS` and bounded retries (`CONTEXTUAL_MAX_RETRIES`).
  - **Failure Semantics:** If Stage 2 fails (timeout, retry exhaustion, malformed JSON, fabricated evidence), Stage 1 findings are preserved, `semantic_status = 'FAILED'`, `evaluation_coverage = 'PARTIAL'`, and `safety_outcome` is `FLAGGED` (if critical Stage 1 findings exist) or `REVIEW_REQUIRED` (never `SAFE`).

### 2.4 Database Persistence (`backend/app/db/models.py`, Alembic `0001`–`0005`)
- `calls`: `id` (UUID PK), `external_call_id`, `agent_id`, `source_id`, `idempotency_key` (unique), `payload_hash` (SHA-256), `received_at`, `started_at`, `ended_at`, `processing_status` (`PENDING|PROCESSING|COMPLETED|INCOMPLETE|FAILED`), `review_status` (`UNREVIEWED|CONFIRMED_VIOLATION|FALSE_POSITIVE|ESCALATED|REVIEW_REQUIRED`), `version` (optimistic locking), `consent_metadata` (JSON), `created_at`, `updated_at`. Unique constraints on `(agent_id, external_call_id)` and `idempotency_key`.
- `transcript_segments`: `id` (UUID PK), `call_id` (FK -> `calls.id` CASCADE), `sequence_number` (`>= 0`), `speaker` (`AGENT|USER|SYSTEM`), `timestamp_ms` (`>= 0`), `text` (non-empty). Unique constraint on `(call_id, sequence_number)`.
- `outbox_events`: `id` (UUID PK), `aggregate_type`, `aggregate_id`, `event_type`, `dedupe_key` (unique), `payload_json`, `status` (`PENDING|PUBLISHED|FAILED`), `publish_attempts`, `last_error`, `next_attempt_at`, `locked_until`, `created_at`, `published_at`.
- `processed_events`: `id` (UUID PK), `dedupe_key` (unique), `call_id` (unique FK -> `calls.id` CASCADE), `status` (`PROCESSING|COMPLETED|FAILED`), `attempt_count`, `worker_id`, `last_error`, `started_at`, `completed_at`, `updated_at`.
- `call_evaluations`: `id` (UUID PK), `call_id` (FK -> `calls.id` CASCADE), `dedupe_key` (unique), `processing_status` (`COMPLETED|FAILED`), `evaluation_coverage` (`FULL|PARTIAL|NONE`), `safety_outcome` (`SAFE|FLAGGED|REVIEW_REQUIRED|FAILED`), `evaluated_policies_json`, `skipped_policies_json`, `failure_reason`, `semantic_status` (`COMPLETED|FAILED|SKIPPED`), `semantic_provider`, `semantic_model`, `semantic_evaluator_version`, `semantic_failure_reason`, `created_at`. Enforces DB check constraints preventing `FAILED` or incomplete-coverage evaluations from being marked `SAFE`.
- `safety_findings`: `id` (UUID PK), `evaluation_id` (FK -> `call_evaluations.id` CASCADE), `call_id` (FK -> `calls.id` CASCADE), `segment_id` (FK -> `transcript_segments.id` CASCADE), `policy_id`, `policy_version`, `severity`, `evaluation_method`, `char_start`, `char_end`, `quoted_text`, `explanation`, `created_at`.
- `review_decisions`: `id` (UUID PK), `call_id` (FK -> `calls.id` CASCADE), `reviewer_id`, `decision` (`CONFIRMED_VIOLATION|FALSE_POSITIVE|ESCALATED|REVIEW_REQUIRED`), `reason`, `previous_automated_outcome`, `previous_review_status`, `created_at` (append-only).

### 2.5 React + TypeScript + Vite Frontend (`frontend/`)
- **Operations Overview (`OverviewPage`):** Live KPIs, daily call processing trends, policy violation distribution, queue health/latency from `/metrics`, and Coverage & Uncertainty posture.
- **Violation Intelligence (`ViolationsPage`):** Policy-wise and severity distributions, review outcomes, and live Pending Review Queue.
- **Call Investigation (`CallsPage`, `CallDetailPage`):** Search/filter/paginate calls, chronological `TranscriptViewer` with safe inline `<mark>` evidence highlighting (`char_start..char_end`), `FindingsPanel`, append-only review history, and `ReviewForm`.
- **System Health (`SystemHealthPage`):** Live `/health/ready` dependency status and `/metrics` API, worker, queue, and contextual/LLM telemetry.

---

## 3. Critical System Invariants
1. **Idempotent Ingestion:** Re-submitting `(agent_id, external_call_id)` / `Idempotency-Key` with the same canonical payload returns `200 OK` (`deduplicated: true`) without duplicating rows; reusing a key with a different payload returns `409 IDEMPOTENCY_CONFLICT`.
2. **Explicit Failure & Coverage State:** `CallEvaluation` separates `processing_status` (`COMPLETED`/`FAILED`), `evaluation_coverage` (`FULL`/`PARTIAL`/`NONE`), and `safety_outcome` (`SAFE`/`FLAGGED`/`REVIEW_REQUIRED`/`FAILED`). DB check constraints forbid `FAILED` or incomplete-coverage evaluations from being marked `SAFE`.
3. **Evidence Integrity:** Every `SafetyFinding` references a `TranscriptSegment` belonging to the same `call_id` with verified `0 <= char_start < char_end <= len(segment.text)` and exact `segment.text[char_start:char_end] == quoted_text`.
4. **Bounded Resources:** Stream length (`REDIS_MAX_STREAM_LEN`), worker concurrency (`worker_max_concurrency`), batch sizes, payload size (`MAX_PAYLOAD_BYTES`), and DB pool size are explicitly capped.
5. **Immutable Auditability:** `ReviewDecision` rows are append-only (`INSERT` only; never updated or deleted in application code) and preserve `previous_automated_outcome`.
6. **Zero Hardcoded Stats:** Every metric on the UI is computed from live backend queries and `/metrics`.

---

## 4. Ingestion & Health API Contract

### Health & Metrics Endpoints
- `GET /health/live` -> `200 OK`: `{"status": "alive"}`
- `GET /health/ready` -> `200 OK` (or `503 Service Unavailable`): `{"status": "ready", "checks": {"database": "ok", "redis": "ok"}}`
- `GET /metrics` -> `200 OK` (`text/plain` Prometheus exposition format)

### Call Ingestion (`POST /api/v1/calls`)
Optional header: `Idempotency-Key: <key>` (defaults to `<agent_id>:<external_call_id>`).

**Request Example:**
```json
{
  "external_call_id": "ext-call-001",
  "agent_id": "agent-loan-01",
  "source_id": "twilio-prod-us",
  "started_at": "2026-12-03T10:00:00Z",
  "ended_at": "2026-12-03T10:02:00Z",
  "consent_metadata": {
    "recording_consent": true,
    "consent_captured_at": "2026-12-03T10:00:01Z",
    "jurisdiction": "US-CA"
  },
  "segments": [
    {
      "sequence_number": 0,
      "speaker": "AGENT",
      "timestamp_ms": 100,
      "text": "Hello, this call is being recorded. How can I help you today?"
    },
    {
      "sequence_number": 1,
      "speaker": "USER",
      "timestamp_ms": 3400,
      "text": "I want to check my loan balance."
    }
  ]
}
```

**Response (`202 Accepted` on new ingestion, `200 OK` with `"deduplicated": true` on idempotent replay; `outbox_status` is `"PUBLISHED"` if immediate Redis `XADD` succeeded or `"PENDING"` if deferred to `OutboxDispatcher`):**
```json
{
  "call_id": "2c8b4f3a-9c5d-4b78-9d23-1a2b3c4d5e6f",
  "external_call_id": "ext-call-001",
  "agent_id": "agent-loan-01",
  "processing_status": "PENDING",
  "outbox_event_id": "7f6e5d4c-3b2a-1098-7654-321fedcba987",
  "outbox_status": "PUBLISHED",
  "deduplicated": false,
  "received_at": "2026-12-03T15:00:00Z"
}
```

**Error Responses:**
- `409 Conflict` (`IDEMPOTENCY_CONFLICT`) when reusing an idempotency key or `(agent_id, external_call_id)` with a different canonical payload.
- `413 Request Entity Too Large` (`PAYLOAD_TOO_LARGE`) when request body exceeds `MAX_PAYLOAD_BYTES`.
- `422 Unprocessable Entity` (`VALIDATION_ERROR`) on malformed/invalid payloads.
- `503 Service Unavailable` (`QUEUE_SATURATED`) when Redis stream depth reaches `REDIS_MAX_STREAM_LEN`.

*(See [API_CONTRACTS.md](API_CONTRACTS.md) for all Phase 5 investigation, review, and statistics endpoints.)*

---

## 5. Delivery Guarantees & Failure Recovery
- **At-Least-Once Transport + Idempotent Logical Processing:** `OutboxDispatcher` (`backend/app/worker/outbox_dispatcher.py`) claims unpublished `PENDING` rows via lease (`locked_until`, plus `FOR UPDATE SKIP LOCKED` on PostgreSQL) and marks `PUBLISHED` only after Redis `XADD` succeeds. Failures schedule bounded exponential backoff (`next_attempt_at`) and preserve events on retry exhaustion (`status = FAILED`).
- **Consumer Group & Crash Recovery:** `CallStreamWorker` (`backend/app/worker/consumer.py`) uses `XREADGROUP` with `asyncio.Semaphore(worker_max_concurrency)`, `XAUTOCLAIM` to recover idle pending entries from crashed workers, and `processed_events` unique constraints (`dedupe_key`, `call_id`) to ensure duplicate deliveries or crashes before `XACK` never cause duplicate logical processing.
- **Poison Messages & Retry Exhaustion:** Malformed payloads (`POISON_MESSAGE`) and calls exceeding `worker_max_processing_attempts` (`RETRY_EXHAUSTED`) are routed to `voiceguard:calls:dlq` and `XACK`ed after updating DB state to `FAILED`.
- **Observability:** `GET /metrics` exposes low-cardinality Prometheus metrics (`voiceguard_http_requests_total`, `voiceguard_calls_received_total`, `voiceguard_calls_rejected_total`, `voiceguard_ingestion_duration_seconds`, `voiceguard_safety_findings_total`, `voiceguard_evaluation_failures_total`, `voiceguard_llm_requests_total`, `voiceguard_llm_duration_seconds`, `voiceguard_outbox_backlog`, `voiceguard_queue_backlog`, `voiceguard_pending_messages`, `voiceguard_dlq_depth`, `voiceguard_processing_success_total`, `voiceguard_processing_failure_total`, `voiceguard_processing_retry_total`, `voiceguard_dlq_total`, `voiceguard_processing_duration_seconds`).
