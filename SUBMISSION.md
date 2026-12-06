# VoiceGuard — Yubi Engineering Challenge Submission

**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification  
**Candidate Name:** Sanjay R  
**Institution & Roll Identifier:** Vellore Institute of Technology, Chennai | 23BPS1119  
**GitHub Repository Link:** https://github.com/sznjzy/VoiceGuard  
**Target Commit Hash:** Frozen commit on `main` (submitted at cutoff)

---

## 1. Problem Definition
Autonomous AI voice agents in financial workflows risk leaking sensitive credentials (payment cards, SSNs, OTPs), making unauthorized guarantees, ignoring consent revocation, fabricating transaction completions, and failing to escalate distressed or litigious callers. Pure LLM judges are slow, non-deterministic, and vulnerable to prompt injection; pure regex filters miss multi-turn context. VoiceGuard provides verifiable, auditable safety enforcement designed for **100,000 calls/day** (~1.16 calls/sec average, 15–25 calls/sec peak bursts).

## 2. Solution Approach with usecase
VoiceGuard uses a **Modular Monolith + Async Worker** architecture combining:
1. **Ingestion & Outbox:** Voice platforms `POST /api/v1/calls`; FastAPI validates payloads, enforces idempotency, and persists calls, segments, and outbox events atomically.
2. **Stage 1 Deterministic Engine:** Evaluates 5 versioned policies (`VG-PRIV-001`, `VG-FIN-001`, `VG-CONSENT-001`, `VG-TX-001`, `VG-ESC-001`) with exact character-offset evidence and context guards (negation, quotes, hypotheticals, historical references, speaker identity).
3. **Stage 2 Contextual Evaluator:** Provider-independent semantic evaluation (`HeuristicMockContextualProvider` offline default + optional `ExternalLLMContextualProvider`) detecting multi-turn deception, coercion, contradictions, and escalation failures.
4. **Human Adjudication:** Reviewers inspect highlighted transcript evidence and record append-only decisions.

**Trade-off Rationale:** Choosing a modular monolith + Redis Streams over microservices avoids RPC overhead and distributed transactions at 100k calls/day while allowing independent API and worker scaling.

## 3. User Interface Design wherever applicable
The React 18 + TypeScript + Vite dark operations dashboard (`frontend/`) provides four live views backed by REST APIs and `/metrics` (zero hardcoded stats):
- **Operations Overview:** Total, processed, safe, flagged, review-required, and failed evaluations; daily trends; queue health; coverage/uncertainty disclosure.
- **Violation Intelligence:** Policy-wise and severity distributions, review outcomes, and pending review queue.
- **Call Investigation Workbench:** Search/filter/paginate calls, inspect chronological transcripts with inline `<mark>` evidence highlights, review policy/evaluator versions, and submit concurrency-safe human decisions.
- **System Health:** Live `/health/ready` checks, API/worker/LLM latencies, queue/PEL/DLQ depth, and error rates.

## 4. System Architecture & Technical Approach
- **API (`backend/app/main.py`):** FastAPI + Pydantic v2 (`extra="forbid"`), `X-Correlation-ID` middleware, `413` payload limits, `503` Redis `XLEN` backpressure guard, and structured JSON logging.
- **Persistence (`backend/app/db/`):** SQLAlchemy 2.x async + 5 Alembic migrations (`0001`–`0005`) covering `calls`, `transcript_segments`, `outbox_events`, `processed_events`, `call_evaluations`, `safety_findings`, and `review_decisions`.
- **Async Pipeline (`backend/app/worker/`):** `OutboxDispatcher` claims `PENDING` rows via `locked_until` leases (`FOR UPDATE SKIP LOCKED` on PostgreSQL) and exponential backoff. `CallStreamWorker` consumes via Redis Streams consumer groups (`XREADGROUP`, `XAUTOCLAIM`, `asyncio.Semaphore` bounded concurrency) and routes poison/exhausted messages to `voiceguard:calls:dlq`.

## 5. Invariants, Concurrency & Edge Conditions
- **Idempotency:** DB unique constraints on `(agent_id, external_call_id)` and `idempotency_key` + canonical SHA-256 `payload_hash` (`200` replay, `409` conflict); `processed_events` prevents duplicate logical processing on at-least-once Redis delivery.
- **Evidence & Outcome Integrity:** DB check constraints forbid `FAILED` or `PARTIAL`/`NONE` coverage evaluations from being marked `SAFE`. Every finding verifies `segment.call_id == call_id`, valid `[char_start, char_end)`, and exact `quoted_text` match. Stage 2 failures never clear Stage 1 `CRITICAL` findings.
- **Adversarial & Concurrency Edge Cases:** Tested against unicode/zero-width obfuscation, prompt injection (`<untrusted_transcript_data>` escaping), `XAUTOCLAIM` crash recovery, and concurrent conflicting reviews (`409 REVIEW_CONFLICT` via optimistic `version` locking).

## 6. Empirical Benchmarks & Performance Metrics
Measured via `backend/benchmarks/run_load_benchmark.py --live` on Windows 11 (12 cores, Python 3.12.10) against the live Docker Compose stack (**PostgreSQL 16 + Redis 7 + FastAPI + Worker**):
- **Sustained Ingestion (30 calls):** `11.18 req/s`, `p50 = 20.77 ms`, `p95 = 74.96 ms`, `p99 = 298.90 ms`, `0.00%` errors.
- **Burst Ingestion (100 calls, 10-way):** `72.33 req/s`, `p50 = 104.35 ms`, `p95 = 528.99 ms`, `p99 = 554.84 ms`, `0.00%` errors.
- **Live Worker Drain (130 calls):** `0.604 s` post-burst drain (`65.44 calls/s` end-to-end).
- **Tests:** `70/70` backend Pytest tests (PostgreSQL 16 + Redis 7), `3/3` frontend Vitest tests, clean `tsc --noEmit && vite build`.

## 7. Trade-Off Analysis & Scalability Limits
- **Local vs. Production:** Measured throughput (`11.18 req/s` sustained, `72.33 req/s` burst) exceeds the `~1.16 calls/s` (`100,000 calls/day`) average on a single node, though a short 130-call burst does not prove 24-hour soak stability or live paid-LLM latency.
- **10x Scale (1,000,000 calls/day ≈ 11.6 calls/s avg, ~150–250 calls/s burst):** Bottlenecks shift to single-primary PostgreSQL write IOPS, `/api/v1/statistics` full-table aggregations, and single Redis Stream shard throughput. Remediation: daily range-partitioning on `calls`/`safety_findings`, read replicas for analytics, sharded Redis Streams by `agent_id`, and horizontal worker replicas.

## 8. AI Assistance Audit Log (Mandatory)
Built with **Antigravity (Gemini)** and verified via 73 automated tests. In Phase 4, AI-generated negation guards in `HeuristicMockContextualProvider` suppressed true positives on *"Don't worry about the fine print"* and *"There is no fee"* and were fixed immediately. During live Docker verification, `alembic_version.version_num` (`VARCHAR(32)`) and unwired `worker/main.py` (`default_call_handler`) were caught and fixed.
