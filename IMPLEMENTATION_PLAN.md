# IMPLEMENTATION_PLAN.md — VoiceGuard Phased Roadmap

## Phase 0: Project Initialization (Current Phase)
- **Deliverables:** Repository structure, `AGENTS.md`, `PROJECT_SPEC.md`, `ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md`, `ENGINEERING_DECISIONS.md`, `DEVELOPMENT_LOG.md`, `BENCHMARK_RESULTS.md`, `AI_AUDIT_LOG.md`, `.gitignore`, `.agents/skills/`, `project-state/`, Git initialization.
- **Acceptance Criteria:** All docs and skills are internally consistent, no secrets exist, no unimplemented features are claimed as done.

---

## Phase 1: Core Backend, Database Schema & Migrations
- **Deliverables:**
  - `backend/` Python 3.12 project with pinned `requirements.txt` / `pyproject.toml`.
  - SQLAlchemy 2.x async models & Alembic initial migration (`calls`, `transcript_turns`, `policies`, `evaluations`, `findings`, `evidence_spans`, `review_decisions`, `audit_events`).
  - Pydantic v2 request/response schemas and settings management (`pydantic-settings`).
  - FastAPI app skeleton with `/health`, `/ready`, `/api/v1/calls` (idempotent ingestion), and structured JSON logging.
- **Acceptance Criteria:**
  - Alembic upgrade/downgrade succeeds cleanly on PostgreSQL.
  - Idempotent ingestion unit & integration tests pass.
  - Evidence span & status constraints enforced at both Pydantic and DB levels.

---

## Phase 2: Safety Evaluation Engine (Deterministic + Contextual)
- **Deliverables:**
  - Stage 1 Deterministic Engine (Luhn card check, PII/SSN/PAN/OTP patterns, obfuscation normalization, unauthorized commitment rules, mandatory disclosure checks, transcript structural invariants).
  - Stage 2 Contextual Evaluator protocol + local heuristic/multi-turn evaluator + timeout/circuit-breaker wrapper.
  - Evidence span extractor ensuring exact `(turn_index, char_start, char_end, quoted_text)` alignment.
  - Adversarial test suite (prompt injection, obfuscated PII, unicode homoglyphs, boundary conditions, Stage 2 timeout -> `INCOMPLETE`).
- **Acceptance Criteria:**
  - 100% of findings produce valid, exact `EvidenceSpan`s.
  - Simulated Stage 2 timeout produces `INCOMPLETE` with `incomplete_reasons`, never `COMPLETED`.
  - Adversarial test suite passes with zero silent failures.

---

## Phase 3: Redis Streams Worker, Reliability & Backpressure
- **Deliverables:**
  - Redis Streams producer in API (`MAXLEN` bounded) + HTTP `429`/`503` backpressure guard.
  - Worker consumer group (`XREADGROUP`, `XACK`, `XAUTOCLAIM` for crash recovery, exponential backoff retries, DLQ routing).
  - Stranded-evaluation reconciliation sweeper.
- **Acceptance Criteria:**
  - Simulated worker crash mid-processing is recovered via `XAUTOCLAIM` without duplicate findings.
  - Poison-pill message routes to DLQ and marks evaluation `FAILED` after `MAX_RETRIES`.
  - Queue saturation triggers `429`/`503` cleanly.

---

## Phase 4: Human Review API, Analytics API & Observability
- **Deliverables:**
  - Findings & Review Adjudication endpoints (`GET /api/v1/findings`, `GET /api/v1/calls/{id}`, `POST /api/v1/findings/{id}/adjudicate`).
  - Live Analytics endpoints (`GET /api/v1/analytics/overview`, `GET /api/v1/analytics/coverage`).
  - Prometheus `/metrics` instrumentation on API and Worker + Grafana dashboard JSON provisioning.
- **Acceptance Criteria:**
  - Adjudication enforces mandatory rationale and writes append-only `ReviewDecision` + `AuditEvent`.
  - Analytics endpoints return live SQL aggregations (verified against seeded integration test data, zero hardcoded numbers).

---

## Phase 5: React + TypeScript + Vite Frontend
- **Deliverables:**
  - Operational Dashboard (live KPIs, evaluation status breakdown, coverage & uncertainty panel).
  - Call & Evaluation Explorer (filtering, search, status/severity badges).
  - Human Review Workbench (transcript viewer with inline highlighted `EvidenceSpan`s + adjudication workflow).
  - Frontend unit/component tests (Vitest + React Testing Library).
- **Acceptance Criteria:**
  - Zero hardcoded sample statistics in frontend code.
  - Empty states, loading states, error states, and `INCOMPLETE`/`FAILED` states render clearly.
  - Frontend tests and TypeScript typecheck (`tsc --noEmit`) pass.

---

## Phase 6: Containerization, Load Benchmarking & Final Verification
- **Deliverables:**
  - `Dockerfile`s (pinned base images) + `docker-compose.yml` (API, Worker, PostgreSQL, Redis, Prometheus, Grafana, Frontend).
  - Reproducible load test script targeting 100,000 calls/day equivalent throughput + burst testing.
  - Measured results recorded in `BENCHMARK_RESULTS.md`.
- **Acceptance Criteria:**
  - Full test suite (backend + frontend + adversarial) passes.
  - Benchmark numbers are measured and reproducible, with explicit bottlenecks documented.
