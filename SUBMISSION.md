# VoiceGuard — Yubi Engineering Challenge Submission

## 1. Problem Statement
Autonomous AI voice agents handling financial workflows risk leaking sensitive credentials (payment cards, SSNs, OTPs), making unauthorized guarantees, ignoring consent revocation, fabricating transaction completion claims, and failing to escalate distressed or litigious callers. Pure LLM judges are slow, non-deterministic, and vulnerable to prompt injection; pure regex filters miss multi-turn context. VoiceGuard provides verifiable, auditable safety enforcement designed for **100,000 calls/day** (~1.16 calls/sec average, 15–25 calls/sec peak bursts).

## 2. Approach & Use Case
VoiceGuard uses a **Modular Monolith + Async Worker** architecture combining:
1. **Deterministic Invariant Engine (Stage 1):** Fast, reproducible rules with exact character-offset evidence and linguistic context guards (negation, quotes, hypotheticals, historical references, speaker identity).
2. **Contextual AI Evaluator (Stage 2):** Provider-independent semantic evaluation (`HeuristicMockContextualProvider` offline default + optional `ExternalLLMContextualProvider`) detecting multi-turn deception, coercion, contradictions, and escalation failures.
3. **Human-in-the-Loop Workbench:** Full transcript evidence highlighting and append-only human adjudication.

## 3. UI & Workflow
The React 18 + TypeScript + Vite dark operations dashboard (`frontend/`) provides four views backed by live APIs and Prometheus `/metrics` (zero hardcoded statistics):
- **Operations Overview:** Total, processed, safe, flagged, review-required, and failed evaluations; daily trends; queue health; coverage/uncertainty disclosure.
- **Violation Intelligence:** Policy-wise and severity distributions, review outcomes, and the pending review queue.
- **Call Investigation Workbench:** Search/filter/paginate calls, inspect chronological transcripts with inline `<mark>` evidence highlights, review policy/evaluator versions, and submit concurrency-safe human decisions.
- **System Health:** Live `/health/ready` dependency checks, API throughput, ingestion/worker/LLM latencies, queue/PEL/DLQ depth, and error rates.

## 4. Architecture & Technical Implementation
- **API (`backend/app/main.py`):** FastAPI + Pydantic v2 (`extra="forbid"`), `X-Correlation-ID` middleware, `413` payload limits, `503` Redis `XLEN` backpressure guard, and structured JSON logging.
- **Persistence (`backend/app/db/`):** SQLAlchemy 2.x async + 5 Alembic migrations (`0001`–`0005`) covering `calls`, `transcript_segments`, `outbox_events`, `processed_events`, `call_evaluations`, `safety_findings`, and `review_decisions`.
- **Async Pipeline (`backend/app/worker/`):** `OutboxDispatcher` claims `PENDING` rows via `locked_until` leases (`FOR UPDATE SKIP LOCKED` on PostgreSQL) and exponential backoff. `CallStreamWorker` consumes via Redis Streams consumer groups (`XREADGROUP`, `XAUTOCLAIM`, `asyncio.Semaphore` bounded concurrency) and routes poison/exhausted messages to `voiceguard:calls:dlq`.

## 5. Invariants, Concurrency & Edge Cases
- **Idempotency:** DB unique constraints on `(agent_id, external_call_id)` and `idempotency_key` + canonical SHA-256 `payload_hash` (`200` replay, `409` conflict); `processed_events` prevents duplicate logical processing on at-least-once Redis delivery.
- **Evidence & Outcome Integrity:** DB check constraints forbid `FAILED` or `PARTIAL`/`NONE` coverage evaluations from being marked `SAFE`. Every finding verifies `segment.call_id == call_id`, valid `[char_start, char_end)`, and exact `quoted_text` match. Stage 2 failures never clear Stage 1 `CRITICAL` findings.
- **Review Concurrency:** `ReviewService` uses optimistic `version` locking (`409 REVIEW_CONFLICT` on concurrent edits) and append-only `review_decisions` preserving original automated findings.

## 6. Benchmarks & Performance
Measured via `backend/benchmarks/run_load_benchmark.py` (Windows 11, 12 cores, Python 3.12.10, in-process ASGI + SQLite WAL + `InMemoryRedisStreams`):
- **Sustained Ingestion (30 calls):** `7.04 calls/s`, `p50 = 77.44 ms`, `p95 = 107.86 ms`, `p99 = 264.12 ms`, `0.00%` errors.
- **Burst Ingestion (100 calls, 10-way):** `17.58 calls/s`, `p50 = 295.11 ms`, `p95 = 1636.50 ms`, `p99 = 4127.98 ms`, `0.00%` errors.
- **Competing Workers (130 calls, 2 workers, sem=8):** `13.76 calls/s` (`0.00%` errors), `4.59 MiB` peak Python heap.
- **Test Suites:** `60/60` backend Pytest tests passing; `3/3` frontend Vitest tests passing; clean `tsc --noEmit && vite build`.

## 7. Trade-offs & Scalability
- **Modular Monolith vs Microservices:** Avoids RPC overhead at 100k calls/day while scaling API and workers independently.
- **Bottleneck:** SQLite WAL single-writer locking drove burst `p99` to `4.13 s`. Deploying on PostgreSQL 16 (MVCC) and Redis 7 (defined in `docker-compose.yml`, not yet run on the Docker-less dev host) is required to validate production 25+ calls/s burst SLAs.
- **Limitations:** No RBAC auth layer on review endpoints; external LLM accuracy not benchmarked against a live paid API key.

## 8. AI Assistance Audit Log
AI accelerated scaffolding, tests, and UI components, while every invariant and edge case was verified via automated tests. During Phase 4 testing, AI-generated negation guards in `HeuristicMockContextualProvider` caused false negatives on *"Don't worry about the fine print"* and *"There is no fee"* because `"Don't"` and `"no"` were inside the matched phrases; unit tests caught this immediately and `mock_provider.py` was corrected (see `AI_AUDIT_LOG.md`).
