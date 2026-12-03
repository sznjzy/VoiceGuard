# ENGINEERING_DECISIONS.md — Architecture Decision Records (ADRs)

## ADR-001: Modular Monolith + Async Worker over Microservices
- **Status:** Accepted (Phase 0)
- **Context:** Target workload is 100,000 calls/day (~1.16 calls/sec average, ~15 calls/sec peak).
- **Decision:** Build a single Python 3.12 codebase with two deployable processes (FastAPI API + Evaluation Worker) sharing domain models and evaluation logic.
- **Trade-offs:**
  - *Pros:* Zero inter-service RPC latency, simple transactions, shared Pydantic/SQLAlchemy models, easy local debugging, low operational overhead.
  - *Cons:* API and Worker scale on the same codebase; mitigated by running independent container replicas for API vs Worker.

## ADR-002: Redis Streams over Kafka / RabbitMQ / DB-Polling
- **Status:** Accepted (Phase 0)
- **Context:** Call ingestion must return fast (`202 Accepted`) while Stage 2 contextual evaluation may take hundreds of milliseconds or fail transiently.
- **Decision:** Use Redis Streams (`XADD`, `XREADGROUP`, `XAUTOCLAIM`) with `MAXLEN` bounding and a DLQ stream (`voiceguard:calls:dlq`).
- **Trade-offs:**
  - *Pros:* Sub-millisecond enqueue, built-in consumer groups and pending-entry recovery (`XAUTOCLAIM`), bounded memory, lightweight single-container deployment.
  - *Cons:* Redis is in-memory/AOF rather than a distributed log like Kafka; mitigated by persisting `Call` + `TranscriptSegment[]` + `OutboxEvent(PENDING)` in PostgreSQL *before* `XADD` and running `OutboxDispatcher` to relay stranded `PENDING` rows.

## ADR-003: PostgreSQL as Single Source of Truth (with Strict Invariants)
- **Status:** Accepted (Phase 0)
- **Context:** Safety findings, evidence spans, and human review decisions require ACID integrity and relational queries for analytics.
- **Decision:** Use PostgreSQL with SQLAlchemy 2.x (async) and Alembic migrations, enforcing uniqueness on `(agent_id, external_call_id)` and `idempotency_key`, and check constraints on `call_evaluations` and `safety_findings`.
- **Trade-offs:**
  - *Pros:* Strong consistency, rich SQL aggregations for live dashboard analytics without a separate OLAP store at 100k calls/day (~15 GB/month).
  - *Cons:* Analytical queries share resources with writes; mitigated by proper indexing (`status`, `created_at`, `severity`, `policy_id`) and bounded connection pools.

## ADR-004: Two-Stage Evaluation Pipeline (Deterministic + Contextual)
- **Status:** Accepted (Phase 0)
- **Context:** Relying solely on an LLM judge is slow, expensive, non-deterministic, and vulnerable to prompt injection. Relying solely on regexes misses multi-turn contextual manipulation.
- **Decision:** Stage 1 runs fast deterministic invariants and rules; Stage 2 runs a pluggable contextual evaluator (default local heuristic + optional LLM adapter) behind a strict timeout and bounded retries (`ContextualEvaluationRunner`). Stage 2 failure sets `semantic_status = FAILED`, `evaluation_coverage = PARTIAL`, and `safety_outcome = REVIEW_REQUIRED` (or `FLAGGED` if critical deterministic findings exist).
- **Trade-offs:**
  - *Pros:* Deterministic rules always execute and are 100% reproducible; system works offline without external LLM keys; failures are explicit.
  - *Cons:* Local contextual heuristics have bounded semantic recall compared to large LLMs; explicitly documented in Coverage & Uncertainty reporting.
## ADR-005: `prometheus-client` for Operational Metrics
- **Status:** Accepted (Phase 2)
- **Context:** Phase 2 requires exposing outbox backlog, queue backlog, pending messages, processing successes/failures/retries, DLQ counts, and processing duration.
- **Decision:** Add pinned `prometheus-client==0.21.1` to `backend/requirements.txt` and expose `/metrics` in FastAPI.
- **Trade-offs:** Standard, lightweight Prometheus exposition format with zero external runtime sidecars required; strictly enforces low-cardinality labels (no `call_id` labels).

## ADR-006: `httpx` for Optional OpenAI-Compatible Contextual Provider
- **Status:** Accepted (Phase 4)
- **Context:** Phase 4 requires an optional external LLM provider behind a provider-independent abstraction.
- **Decision:** Promote `httpx==0.28.1` (already used in dev/test) to `backend/requirements.txt` and call OpenAI-compatible `/chat/completions` JSON mode directly rather than adding heavy vendor SDKs (`openai`, `langchain`).
- **Trade-offs:** Minimal dependency footprint, full control over timeouts/retries/error handling, and compatibility with any OpenAI-compatible endpoint.
