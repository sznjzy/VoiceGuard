# HANDOFF.md

## Context for Next Phase (Containerization & Load Benchmarking)
1. **Frontend Ready:** `frontend/` builds cleanly (`npm run build`) and proxies `/api`, `/health`, `/metrics` to `http://localhost:8000` in Vite dev mode.
2. **Telemetry Gaps Identified in UI:** `SystemHealthPage` explicitly marks `API HTTP Throughput` and `LLM Latency` as `"Not instrumented"` because `/metrics` currently instruments worker/queue metrics only.
3. **Mandatory Skills:** Consult `.agents/skills/performance-observability/SKILL.md` before running load benchmarks and recording results in `BENCHMARK_RESULTS.md`.
