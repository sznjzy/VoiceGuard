# VoiceGuard — AI Voice Agent Safety & Invariant Verification Platform

VoiceGuard is a production-minded safety verification, audit investigation, and operations platform for autonomous AI voice agents, built for the Yubi Engineering Campus Challenge (target workload: **100,000 calls/day**).

> **Epistemic Posture:** No AI safety system can guarantee zero violations. VoiceGuard explicitly separates deterministic invariant verification, probabilistic contextual evaluation, incomplete/failed coverage, and human adjudication.

---

## 1. Problem Statement & Solution Overview
Autonomous financial voice agents can leak sensitive credentials (PCI/PII/OTP), make unauthorized guarantees, ignore consent revocation, fabricate transaction completion claims, or fail to escalate distressed/legal callers. Relying solely on an LLM judge is slow, vulnerable to prompt injection, and non-deterministic; relying solely on regexes misses multi-turn nuance.

VoiceGuard solves this with a **two-stage evaluation pipeline** backed by **transactional call ingestion**, **Redis Streams reliability**, **verified character-offset evidence**, and a **dark operations & human review workbench**.

---

## 2. Core Capabilities
- **Reliable Idempotent Ingestion (`POST /api/v1/calls`):** Canonical SHA-256 payload hashing, DB-backed idempotency (`200` replay, `409` conflict), `413` payload limits, `503` Redis queue-saturation backpressure, and transactional outbox (`calls` + `transcript_segments` + `outbox_events` in one ACID transaction).
- **Distributed Reliability:** `OutboxDispatcher` with lease claiming (`FOR UPDATE SKIP LOCKED` on PostgreSQL) and exponential backoff; `CallStreamWorker` with Redis consumer groups, `asyncio.Semaphore` concurrency bounds, `XAUTOCLAIM` crash recovery, `processed_events` idempotency, and dead-letter queue (`voiceguard:calls:dlq`).
- **Deterministic Policy Engine:** 5 versioned policies (`VG-PRIV-001`, `VG-FIN-001`, `VG-CONSENT-001`, `VG-TX-001`, `VG-ESC-001`) with offset-preserving NFKC/zero-width normalization, Luhn validation, and negation/quote/hypothetical/historical/speaker guards.
- **Contextual AI Evaluation:** Provider-independent abstraction (`HeuristicMockContextualProvider` offline default + optional `ExternalLLMContextualProvider`), XML/delimiter prompt-injection defense, timeout/retry bounds, and strict evidence validation.
- **Audit & Human Review APIs + Operations Dashboard:** Paginated search/filtering, append-only `review_decisions` with optimistic `version` locking, live SQL `/api/v1/statistics`, React/TypeScript/Vite workbench with inline `<mark>` evidence highlighting, Prometheus `/metrics`, and 4 Grafana dashboards.

---

## 3. Architecture

```mermaid
flowchart LR
    V["Voice Agent Platforms"] -->|POST /api/v1/calls| API["FastAPI API"]
    API -->|ACID TX: Call + Segments + Outbox| PG[("PostgreSQL")]
    API -.->|Best-effort XADD after commit| RS["Redis Streams"]
    OD["OutboxDispatcher"] -->|Poll PENDING + Lease| PG
    OD -->|XADD Retry| RS
    RS -->|XREADGROUP / XAUTOCLAIM| WK["Evaluation Worker"]
    WK -->|Stage 1: Deterministic + Stage 2: Contextual| PG
    RS -->|Poison / Retry Exhausted| DLQ["Dead-Letter Stream"]
    UI["React + Vite Dashboard"] -->|REST / JSON| API
    PROM["Prometheus"] -->|Scrape /metrics| API
    GRAF["Grafana (4 Dashboards)"] --> PROM
```

---

## 4. Technology Stack
- **Backend:** Python `3.12.10`, FastAPI `0.115.6`, Pydantic `2.10.4`, SQLAlchemy `2.0.36` (async), Alembic `1.14.0`, `redis` `5.2.1`, `httpx` `0.28.1`, `prometheus-client` `0.21.1`.
- **Database & Queue:** PostgreSQL 16, Redis 7 Streams.
- **Frontend:** React `18.3.1`, TypeScript `5.7.2`, Vite `6.0.6`.
- **Observability & Testing:** Prometheus, Grafana, Pytest `8.3.4`, Vitest `2.1.8`, React Testing Library.

---

## 5. Setup & One-Command Execution

### Option A: Docker Compose (Full Stack — Not Verified on Windows Dev Host)
*(Note: Docker is not installed on the development Windows host, so container startup has not been executed locally.)*
```bash
cp .env.example .env
docker compose up --build -d
# API: http://localhost:8000 | Dashboard: http://localhost:3000
# Prometheus: http://localhost:9090 | Grafana: http://localhost:3001 (admin/admin)
python scripts/run_demo.py --base-url http://localhost:8000
```

### Option B: Local Python + Node (No Docker Required)

**Windows (PowerShell):**
```powershell
# 1. Backend tests
cd backend
.\.venv\Scripts\pytest.exe -v

# 2. End-to-end sample workflow (in-process SQLite WAL + InMemoryRedisStreams)
cd ..
.\backend\.venv\Scripts\python.exe scripts\run_demo.py --in-process

# 3. Frontend tests & production build
cd frontend
npm test -- --run
npm run build
```

**Linux / macOS (bash):**
```bash
# 1. Backend tests
cd backend
.venv/bin/pytest -v

# 2. End-to-end sample workflow (in-process SQLite WAL + InMemoryRedisStreams)
cd ..
./backend/.venv/bin/python scripts/run_demo.py --in-process

# 3. Frontend tests & production build
cd frontend
npm test -- --run
npm run build
```

---

## 6. Benchmark Summary
- In-process benchmark (`backend/benchmarks/run_load_benchmark.py`) measured `7.04 calls/s` sustained (`107.86 ms` p95), `17.58 calls/s` burst (`10-way`), `13.76 calls/s` competing worker evaluation, and `4.59 MiB` peak Python heap.
- Interactive OpenAPI documentation is available at `/docs` when the API is running, and full technical details are in [SUBMISSION.md](SUBMISSION.md).

## 7. Known Limitations
- Local tests and benchmarks executed against isolated SQLite WAL (`aiosqlite`) and `InMemoryRedisStreams` because Docker/PostgreSQL/Redis are not installed on the development Windows host; networked PostgreSQL 16 + Redis 7 verification is required before production SLA sign-off.
- No RBAC/authentication layer on review endpoints (`reviewer_id` is passed in the payload).
- External OpenAI-compatible LLM accuracy was not benchmarked against a live paid API key.
