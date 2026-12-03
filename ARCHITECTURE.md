# ARCHITECTURE.md — VoiceGuard System Architecture

## 1. Architectural Style
VoiceGuard uses a **Modular Monolith + Asynchronous Worker** architecture backed by PostgreSQL and Redis Streams.

We explicitly reject a microservices split (e.g., separate Ingestion, Rule, LLM, Review, and Analytics services) because at 100,000 calls/day (~1.16 calls/sec average, ~15 calls/sec peak), microservices add network serialization overhead, distributed transaction complexity, and operational fragility with zero throughput benefit.

```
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
                            TX: Insert |             | XADD (MAXLEN)       |  Grafana   |
                            Call/Turns |             |                     +------------+
                                       v             v
                          +------------+---+   +-----+--------------+
                          |   PostgreSQL   |   |   Redis Streams    |
                          | (Source of     |   | voiceguard:calls   |
                          |  Truth & Audit)|   | voiceguard:dlq     |
                          +--------+-------+   +-----+--------------+
                                   ^                 |
                                   |                 | XREADGROUP / XAUTOCLAIM
                                   | Persist         | (Bounded Concurrency)
                                   | Findings &      v
                                   | Evidence  +-----+--------------+
                                   +-----------+ Evaluation Worker  |
                                               | - Stage 1: Determ. |
                                               | - Stage 2: Context |
                                               +--------------------+
```

---

## 2. Component Responsibilities

### 2.1 FastAPI API Service (`backend/app/api/`)
- **Ingestion Endpoints:** Validates call payloads with Pydantic v2, checks `Idempotency-Key` / `(agent_id, external_call_id)`, persists `Call` + `TranscriptTurn` + `Evaluation(PENDING)` in PostgreSQL, and publishes the `evaluation_id` to Redis Streams.
- **Backpressure Guard:** Checks Redis Stream length (`XLEN`) before accepting writes; returns `429`/`503` with `Retry-After` if stream depth reaches `MAX_STREAM_LEN`.
- **Review & Analytics API:** Serves paginated calls, evaluations, findings with evidence spans, live SQL aggregations for the dashboard, and human adjudication mutations.
- **Observability:** Exposes `/health` (liveness), `/ready` (DB + Redis readiness), and `/metrics` (Prometheus).

### 2.2 Redis Streams Queue (`voiceguard:calls` & `voiceguard:calls:dlq`)
- **Why Redis Streams:** Provides durable consumer groups (`XREADGROUP`), crash recovery (`XAUTOCLAIM` for stuck pending messages), bounded memory (`MAXLEN ~`), and explicit dead-lettering without requiring Kafka/RabbitMQ cluster overhead.
- **Recovery Reconciliation:** A periodic sweeper checks PostgreSQL for `PENDING` evaluations older than a threshold (e.g., if Redis `XADD` failed after DB commit) and re-enqueues them, guaranteeing no call is stranded.

### 2.3 Evaluation Worker (`backend/app/worker/`)
- **Bounded Execution:** Uses `asyncio.Semaphore(MAX_CONCURRENT_EVALUATIONS)` and a bounded SQLAlchemy async connection pool.
- **Stage 1 — Deterministic Engine (`backend/app/evaluators/deterministic/`):**
  - Pure Python, stateless, fast (< 5ms/call).
  - Runs Luhn-checked payment card detection, PII/SSN/PAN/OTP regexes (with normalization for spaced/dashed/obfuscated digits), unauthorized commitment rules, mandatory disclosure checks, and transcript structural invariants.
- **Stage 2 — Contextual Evaluator (`backend/app/evaluators/contextual/`):**
  - Pluggable `ContextualEvaluator` protocol:
    - Default local heuristic/pattern-sequence evaluator (prompt injection, social engineering, contradiction/escalation signals) so the system is 100% functional offline without paid API keys.
    - Optional external LLM-judge adapter behind a strict timeout (`CONTEXTUAL_TIMEOUT_SECONDS`) and circuit breaker.
  - **Failure Semantics:** If Stage 2 times out or trips the circuit breaker, the worker still commits Stage 1 findings and sets `Evaluation.status = INCOMPLETE` with `incomplete_reasons`.

### 2.4 PostgreSQL Persistence (`backend/app/db/`)
Implemented in Phase 1:
- `calls`: `id` (UUID PK), `external_call_id`, `agent_id`, `source_id`, `idempotency_key` (unique), `payload_hash` (SHA-256), `received_at`, `started_at`, `ended_at`, `processing_status` (`PENDING|PROCESSING|COMPLETED|INCOMPLETE|FAILED`), `consent_metadata` (JSON), `created_at`, `updated_at`. Unique constraints on `(agent_id, external_call_id)` and `idempotency_key`.
- `transcript_segments`: `id` (UUID PK), `call_id` (FK -> `calls.id` CASCADE), `sequence_number` (`>= 0`), `speaker` (`AGENT|USER|SYSTEM`), `timestamp_ms` (`>= 0`), `text` (non-empty). Unique constraint on `(call_id, sequence_number)`.
- `outbox_events`: `id` (UUID PK), `aggregate_type`, `aggregate_id`, `event_type`, `dedupe_key` (unique), `payload_json`, `status` (`PENDING|PUBLISHED|FAILED`), `publish_attempts`, `last_error`, `next_attempt_at`, `locked_until`, `created_at`, `published_at`.
- `processed_events`: `id` (UUID PK), `dedupe_key` (unique), `call_id` (unique FK -> `calls.id` CASCADE), `status` (`PROCESSING|COMPLETED|FAILED`), `attempt_count`, `worker_id`, `last_error`, `started_at`, `completed_at`, `updated_at`.
- `call_evaluations`: `id` (UUID PK), `call_id` (FK -> `calls.id` CASCADE), `dedupe_key` (unique), `processing_status` (`COMPLETED|FAILED`), `evaluation_coverage` (`FULL|PARTIAL|NONE`), `safety_outcome` (`SAFE|FLAGGED|REVIEW_REQUIRED|FAILED`), `evaluated_policies_json`, `skipped_policies_json`, `failure_reason`, `created_at`. Enforces DB check constraints preventing `FAILED` or incomplete-coverage evaluations from being marked `SAFE`.
- `safety_findings`: `id` (UUID PK), `evaluation_id` (FK -> `call_evaluations.id` CASCADE), `call_id` (FK -> `calls.id` CASCADE), `segment_id` (FK -> `transcript_segments.id` CASCADE), `policy_id`, `policy_version`, `severity`, `evaluation_method`, `char_start`, `char_end`, `quoted_text`, `explanation`, `created_at`.

Planned for Phase 4–5:
- `review_decisions`, `audit_events`.

### 2.5 React + TypeScript + Vite Frontend (`frontend/`)
- **Operational Overview:** Live call volume, evaluation status breakdown (`COMPLETED` / `INCOMPLETE` / `FAILED`), severity distribution, reviewer precision/FP rate, and coverage/uncertainty disclosures.
- **Call & Evaluation Explorer:** Filterable table of calls/evaluations with latency and status badges.
- **Human Review Workbench:** Split-pane view showing the full transcript with inline highlighted `EvidenceSpan`s on the left and finding details + adjudication form on the right.

---

## 3. Critical System Invariants
1. **Idempotent Ingestion:** Re-submitting `(agent_id, external_call_id)` never duplicates calls, evaluations, or findings.
2. **Explicit Failure State:** Every evaluation ends in `COMPLETED`, `INCOMPLETE`, or `FAILED`. Partial evaluator failure never reports `COMPLETED`.
3. **Evidence Integrity:** No `Finding` may exist without at least one `EvidenceSpan` whose `char_start..char_end` and `quoted_text` match the referenced `TranscriptTurn`.
4. **Bounded Resources:** Stream length, worker concurrency, batch size, and DB pool size are all explicitly capped.
5. **Immutable Auditability:** `ReviewDecision` and `AuditEvent` rows are never updated or deleted in application code.
6. **Zero Hardcoded Stats:** Every metric on the UI is computed from live backend queries.

---

## 4. Phase 1 API Contract & Transactional Outbox

### Health Endpoints
- `GET /health/live` -> `200 OK`: `{"status": "alive"}`
- `GET /health/ready` -> `200 OK` (or `503 Service Unavailable`): `{"status": "ready", "checks": {"database": "ok", "redis": "ok"}}`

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

**Response (`202 Accepted` on new ingestion, `200 OK` with `"deduplicated": true` on idempotent replay):**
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

**Conflict (`409 Conflict` when reusing an idempotency key with a different canonical payload):**
```json
{
  "error_code": "IDEMPOTENCY_CONFLICT",
  "message": "Idempotency key or (agent_id, external_call_id) already exists with a different payload",
  "correlation_id": "a1b2c3d4-...",
  "details": null
}
```

---

## 5. Phase 2 Delivery Guarantees & Failure Recovery
- **At-Least-Once Transport + Idempotent Logical Processing:** `OutboxDispatcher` (`backend/app/worker/outbox_dispatcher.py`) claims unpublished `PENDING` rows via lease (`locked_until`, plus `FOR UPDATE SKIP LOCKED` on PostgreSQL) and marks `PUBLISHED` only after Redis `XADD` succeeds. Failures schedule bounded exponential backoff (`next_attempt_at`) and preserve events on retry exhaustion (`status = FAILED`).
- **Consumer Group & Crash Recovery:** `CallStreamWorker` (`backend/app/worker/consumer.py`) uses `XREADGROUP` with `asyncio.Semaphore(worker_max_concurrency)`, `XAUTOCLAIM` to recover idle pending entries from crashed workers, and `processed_events` unique constraints (`dedupe_key`, `call_id`) to ensure duplicate deliveries or crashes before `XACK` never cause duplicate logical processing.
- **Poison Messages & Retry Exhaustion:** Malformed payloads (`POISON_MESSAGE`) and calls exceeding `worker_max_processing_attempts` (`RETRY_EXHAUSTED`) are routed to `voiceguard:calls:dlq` and `XACK`ed after updating DB state to `FAILED`.
- **Observability:** `GET /metrics` exposes low-cardinality Prometheus metrics (`voiceguard_outbox_backlog`, `voiceguard_queue_backlog`, `voiceguard_pending_messages`, `voiceguard_dlq_depth`, `voiceguard_processing_success_total`, `voiceguard_processing_failure_total`, `voiceguard_processing_retry_total`, `voiceguard_dlq_total`, `voiceguard_processing_duration_seconds`).
