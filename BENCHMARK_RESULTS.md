# BENCHMARK_RESULTS.md — Performance & Load Benchmark Results

> **Policy:** Only measured, reproducible results from actual runs are recorded here. No fabricated numbers.

---

## 1. Test Environment
- **OS:** `Windows-11-10.0.26300-SP0`
- **CPU:** 12 logical cores
- **Runtime:** Python `3.12.10`
- **Backend Mode:** In-process ASGI (`httpx.ASGITransport`) + SQLite WAL (`aiosqlite`) + `InMemoryRedisStreams`
- **Infrastructure Note:** Docker, PostgreSQL, and Redis servers are **not** installed on this Windows host; therefore, these measurements reflect single-process Python + SQLite WAL + in-memory stream simulation, not networked PostgreSQL/Redis containers.
- **Command:** `Push-Location backend; .\.venv\Scripts\python.exe benchmarks\run_load_benchmark.py; Pop-Location`

---

## 2. Workload & Assumptions
- **Target Challenge Scale:** 100,000 calls/day = **1.16 calls/sec** sustained average (~15–25 calls/sec peak burst).
- **Transcript Size:** 10 segments per call (~1.5 KB JSON payload), mixing clean calls, `VG-PRIV-001`/`VG-FIN-001` deterministic violations, and contextual violations (`HeuristicMockContextualProvider`).
- **Worker Configuration:** 2 competing `CallStreamWorker` instances, `worker_max_concurrency = 8`, `worker_batch_size = 25`, `outbox_batch_size = 50`.
- **LLM Usage:** Offline `HeuristicMockContextualProvider` (no external paid LLM network latency). If an external LLM with ~500 ms–1500 ms latency is enabled, worker concurrency must scale proportionally (`concurrency >= target_rps * avg_llm_latency_s`).

---

## 3. Actual Measurements

| Scenario | Volume / Concurrency | Throughput | p50 | p95 | p99 | Error Rate |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Sustained Ingestion** | 30 calls (paced) | **7.04 calls/s** | 77.44 ms | 107.86 ms | 264.12 ms | 0.00% |
| **Burst Concurrent Ingestion** | 100 calls (10 concurrent) | **17.58 calls/s** | 295.11 ms | 1636.50 ms | 4127.98 ms | 0.00% |
| **Competing Workers (E2E Eval)** | 130 calls (2 workers, sem=8) | **13.76 calls/s** | — | — | — | 0.00% |
| **Statistics Query (`/api/v1/statistics`)** | 131 calls in DB | — | 81.38 ms | — | — | 0.00% |

### Resource & Recovery Observations
- **CPU Time:** `16.484 s` total process CPU time across all 131 calls ingested + evaluated.
- **Python Heap (`tracemalloc`):** `3.92 MiB` current, `4.59 MiB` peak (no unbounded memory growth).
- **Outbox Exponential Backoff Observed:** Under simulated Redis `XADD` outage, `OutboxDispatcher` preserved the event and scheduled a `2.0 s` exponential backoff on attempt 2 (confirming bounded retry behavior without event loss).

---

## 4. Bottlenecks & Optimizations
1. **Identified Bottleneck — SQLite Single-Writer Lock:** Under 10-way concurrent burst ingestion, SQLite WAL serialized `INSERT` transactions, pushing p99 ingestion latency to `4127.98 ms` while sustained paced ingestion stayed at `107.86 ms` p95.
   - *Next Infrastructure Step:* Deploy against **PostgreSQL 16** (MVCC row-level locking, `pool_size=10, max_overflow=20`) and **Redis 7** before claiming production 25+ calls/s burst SLA compliance.
2. **Database Indexes & N+1 Prevention:** Indexed `calls(agent_id, received_at)`, `calls(processing_status, created_at)`, `calls(review_status, received_at)`, `outbox_events(status, created_at)`, and `safety_findings(call_id, severity)`. `GET /api/v1/calls/{id}` uses constant `<= 6` queries via `selectinload`.
3. **External LLM Latency Scaling:** At `1.16 calls/s` average (~100k/day), a 1.0 s external LLM call requires only `>= 2` concurrent worker slots; at `25 calls/s` burst, `>= 25` concurrent slots (e.g., 2–4 worker replicas with `worker_max_concurrency=12`) are required to avoid queue buildup.
