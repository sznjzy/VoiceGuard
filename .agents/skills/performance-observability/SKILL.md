---
name: performance-observability
description: Prometheus metrics, Grafana dashboards, structured JSON logging, and 100k calls/day load benchmarking for VoiceGuard.
---

# Performance & Observability Skill (VoiceGuard)

## Target Workload Context
- 100,000 calls/day = ~1.16 calls/sec sustained average; design for ~15 calls/sec peak burst.
- Never claim scalability beyond what is measured and documented in `BENCHMARK_RESULTS.md`.

## Mandatory Observability
1. **Prometheus Metrics (`prometheus_client`):**
   - `voiceguard_calls_ingested_total{status="accepted|deduplicated|rejected"}`
   - `voiceguard_evaluations_completed_total{status="completed|incomplete|failed"}`
   - `voiceguard_findings_detected_total{severity, evaluator_type}`
   - `voiceguard_ingestion_duration_seconds` (Histogram)
   - `voiceguard_evaluation_duration_seconds{stage="stage1|stage2|total"}` (Histogram)
   - `voiceguard_stream_depth` / `voiceguard_dlq_depth` (Gauges)
2. **Structured JSON Logging:**
   - Every log line includes `timestamp`, `level`, `service` (`api` | `worker`), `event`, `correlation_id`, and `call_id` / `evaluation_id` when available.
   - Never log raw PII/PCI secrets from transcripts in plain application logs.
3. **Benchmarking Discipline:**
   - Record only actual measured runs in `BENCHMARK_RESULTS.md` with hardware specs, concurrency settings, dataset size, and exact command lines.
   - Include p50, p95, p99 latencies and failure/incomplete rates.
