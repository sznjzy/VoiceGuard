# BENCHMARK_RESULTS.md — Performance & Load Benchmark Results

> **Policy:** No fabricated numbers. Only measured, reproducible results with exact hardware, configuration, dataset, and commands are recorded here.

## Status
**No benchmarks have been executed yet.** Application implementation begins in Phase 1, and load benchmarking against the 100,000 calls/day target (~1.16 calls/sec sustained, ~15 calls/sec burst) is scheduled for Phase 6.

## Planned Benchmark Methodology (Phase 6)
1. **Environment Specification:** Record CPU, RAM, OS, Python/Postgres/Redis versions, and Docker resource limits.
2. **Workload Profile:** Synthetic realistic call transcripts (20–40 turns, ~4 KB payload each) including clean calls, deterministic violations, contextual/adversarial calls, and duplicate idempotency checks.
3. **Target Scenarios:**
   - Sustained ingestion + evaluation at 2x target average (~2.5 calls/sec).
   - Burst ingestion at 10x–15x target average (~15–20 calls/sec) to measure queue depth, p50/p95/p99 ingestion and evaluation latency, and backpressure (`429`/`503`) behavior.
   - Worker crash recovery (`XAUTOCLAIM`) and Stage 2 timeout (`INCOMPLETE` rate) under fault injection.
4. **Reproducibility:** Exact benchmark script path and CLI command will be committed alongside results.
