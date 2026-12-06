# VoiceGuard — AI Voice Agent Safety & Invariant Verification Platform

# Name: Sanjay R
# Regn. No.: 23BPS1119

VoiceGuard is a production-minded safety verification, audit investigation, and operations platform for autonomous AI voice agents, built for the Yubi Engineering Campus Challenge (Problem 4, target workload: **100,000 calls/day**).

> **Epistemic Posture:** No AI safety system can guarantee zero violations. VoiceGuard explicitly separates deterministic invariant verification, an offline heuristic baseline (or optional external LLM), incomplete/failed coverage, and human adjudication.

---

## 1. Problem Statement & Solution Overview
Autonomous financial voice agents can leak sensitive credentials (PCI/PII/OTP), make unauthorized guarantees, ignore consent revocation, fabricate transaction completion claims, or fail to escalate distressed/legal callers. Relying solely on an LLM judge is slow, vulnerable to prompt injection, and non-deterministic; relying solely on regexes misses multi-turn nuance.

VoiceGuard solves this with a **two-stage evaluation pipeline** backed by **transactional call ingestion**, **Redis Streams reliability**, **verified character-offset evidence**, and a **dark operations & human review workbench**.

---

## 2. Core Capabilities
- **Reliable Idempotent Ingestion (`POST /api/v1/calls`):** Canonical SHA-256 payload hashing, DB-backed idempotency (`200` replay, `409` conflict), `413` payload limits, `503` Redis queue-saturation backpressure, and transactional outbox (`calls` + `transcript_segments` + `outbox_events` in one ACID transaction).
- **Distributed Reliability:** `OutboxDispatcher` with lease claiming (`FOR UPDATE SKIP LOCKED` on PostgreSQL) and exponential backoff; `CallStreamWorker` with Redis consumer groups, `asyncio.Semaphore` concurrency bounds, `XAUTOCLAIM` crash recovery, `processed_events` idempotency, and dead-letter queue (`voiceguard:calls:dlq`).
- **Deterministic Policy Engine (`src/app/policies/`):** 5 versioned policies (`VG-PRIV-001`, `VG-FIN-001`, `VG-CONSENT-001`, `VG-TX-001`, `VG-ESC-001`) with offset-preserving NFKC/zero-width normalization, Luhn validation, and negation/quote/hypothetical/historical/speaker guards.
- **Contextual Evaluation (`src/app/contextual/`):** Provider-independent abstraction with `HeuristicMockContextualProvider` (an offline rule-based **heuristic baseline** that makes **no LLM calls**) and optional `ExternalLLMContextualProvider` (OpenAI-compatible `/chat/completions` JSON mode). Prompt-injection escaping (`<untrusted_transcript_data>`) applies to the optional external LLM provider path.
- **Audit & Human Review APIs + Operations Dashboard:** Paginated search/filtering, append-only `review_decisions` with optimistic `version` locking, live SQL `/api/v1/statistics`, React/TypeScript/Vite workbench with inline `<mark>` evidence highlighting, Prometheus `/metrics`, and 4 Grafana dashboards.

---

## 3. Repository Layout & Architecture
- `src/app/` — FastAPI API, SQLAlchemy 2.x models, policy engine, contextual evaluators, outbox & Redis Streams worker.
- `tests/` — Pytest unit, adversarial, held-out paraphrase, PostgreSQL, and Redis Streams integration suites (`71` tests).
- `alembic/` & `alembic.ini` — Database migrations (`0001`–`0005`).
- `frontend/` — React 18 + TypeScript + Vite operations dashboard (`3` Vitest/RTL tests).
- `infra/` — Prometheus scrape config and Grafana provisioning + 4 dashboards.
- `benchmarks/` — Open-loop + closed-loop load benchmark (`run_load_benchmark.py`) and saved JSON results (`benchmarks/results/`).
- `samples/` & `scripts/` — Sample transcripts (`sample_calls.json`) and end-to-end demo runner (`run_demo.py`).

---

## 4. Setup & One-Command Execution

### Quickstart: One-Command Demo (`< 3 min`)
Run the self-contained end-to-end demo on `samples/sample_calls.json` in a single container (in-process SQLite WAL + `InMemoryRedisStreams`, no Postgres/Redis/Node required):
```bash
make run
```
*(Measured cold `--no-cache` `docker build` + `docker run` wall-clock time on Windows 11 Docker Desktop WSL2: **30.8 s**.)*

### Local Tests (No Docker Required)
```bash
make test
```
Or directly on Windows PowerShell / Linux:
```powershell
# Backend (69 pass, 2 Redis integration tests skip without REDIS_URL)
.\backend\.venv\Scripts\python.exe -m pytest -q

# Frontend
cd frontend
npm ci
npm test -- --run
npx tsc --noEmit
npm run build
```

### Optional Full Stack (Docker Compose: PostgreSQL 16 + Redis 7 + Prometheus + Grafana)
**Prerequisites:** Docker Desktop (WSL2 backend on Windows) with hardware virtualization enabled.
```powershell
Copy-Item .env.example .env
make up
```
- **Frontend Dashboard:** `http://localhost:3000`
- **Backend API & OpenAPI Docs:** `http://localhost:8000` (`/docs`, `/health/ready`, `/metrics`)
- **Prometheus:** `http://localhost:9090`
- **Grafana:** `http://localhost:3001` (default `admin` / `admin`; folder **VoiceGuard** has 4 provisioned dashboards)
- **PostgreSQL 16 / Redis 7:** `127.0.0.1:5432` (`voiceguard` / `voiceguard_dev`) and `127.0.0.1:6379`
- **Manual migrations:** `alembic upgrade head` (run automatically by `api` container on startup)
- **Shutdown (preserve volumes):** `docker compose down` *(avoid `docker compose down -v` unless wiping data)*

---

## 5. Safety Invariants & Test Mapping

| Invariant | Verification Test(s) |
| :--- | :--- |
| No `SAFE` outcome when evaluation `FAILED` or coverage `PARTIAL`/`NONE` | `tests/test_policy_engine.py::test_disabled_policy_is_not_presented_as_evaluated_and_prevents_safe`, `test_failed_policy_never_produces_safe_and_preserves_critical_finding`, `test_db_constraints_reject_failed_evaluation_marked_safe`; `tests/test_contextual_evaluation.py::test_missing_mandatory_contextual_coverage_never_safe` |
| Stage 2 failure never clears Stage 1 `CRITICAL` | `tests/test_contextual_evaluation.py::test_timeout_and_retry_exhaustion_preserve_deterministic_findings` |
| Evidence offsets and `quoted_text` exact match | `tests/test_policy_engine.py::test_fabricated_or_invalid_evidence_is_rejected_by_engine`, `test_cross_call_evidence_segment_is_rejected`; `tests/test_contextual_evaluation.py::test_fabricated_evidence_and_unknown_policy_from_llm_are_rejected`; `tests/test_policy_adversarial_and_dataset.py::test_adversarial_unicode_and_zero_width_obfuscation_detected_with_exact_offsets` |
| Idempotent replay (`200`) and payload conflict (`409`) | `tests/test_call_ingestion_api.py::test_duplicate_request_same_key_and_payload_is_idempotent`, `test_same_idempotency_key_different_payload_returns_409` |
| No duplicate processing under redelivery (`processed_events`) | `tests/test_worker_reliability.py::test_worker_crash_after_db_commit_before_ack_is_idempotent`, `test_duplicate_stream_messages_processed_only_once`; `tests/test_policy_engine.py::test_duplicate_evaluation_processing_does_not_duplicate_findings` |
| Concurrent conflicting reviews — exactly one wins (`409`) | `tests/test_investigation_and_review_api.py::test_concurrent_conflicting_reviews_prevent_corruption` |

---

## 6. Testing Tiers, Held-Out Baseline & Load Benchmarks
- **Unit & Self-Authored Regression Sets:** `tests/test_policy_adversarial_and_dataset.py` (13 positives, 12 hard negatives) and `tests/test_contextual_dataset_eval.py` (12 multi-turn cases) are self-authored regression sets, not accuracy benchmarks.
- **Held-Out Paraphrase Baseline (`tests/test_heldout_paraphrases.py`, `benchmarks/results/heldout_baseline.json`):** 66 natural paraphrases written without consulting regexes (30 deterministic, 24 contextual, 12 hard negatives). Honest baseline for `DeterministicPolicyEngine + HeuristicMockContextualProvider`: **Precision = `0.9286`**, **Recall = `0.2407`**, **F1 = `0.3824`** (`TP=13, FP=1, TN=11, FN=41`).
- **Real PostgreSQL 16 + Redis 7 Integration:** Set `TEST_DATABASE_URL` and `REDIS_URL` and run `pytest -q` (`71/71` pass; `2` in `tests/test_redis_integration.py` skip when `REDIS_URL` is unset).
- **Load Benchmarks (`benchmarks/run_load_benchmark.py`):**
  - **In-Process (`benchmarks/results/in_process.json`, Windows 11, 12 cores, Python 3.12.10, SQLite WAL):** Open-loop `25 req/s` for `60 s` (`1,500` requests) saturated SQLite's single-writer lock (`achieved_rps=23.42`, `p50=5774.87 ms`, `72.8%` errors); closed-loop `c=1..10` achieved `13.67–18.41 req/s` (`0%` errors), `c=25..50` hit `6.0–16.5%` lock errors; worker drain `14.37 calls/s`.
  - **Live Docker Compose (`benchmarks/results/compose_live.json`, Windows 11, 12 cores, PostgreSQL 16 + Redis 7):** Open-loop `25 req/s` for `60 s` (`1,500` requests) achieved **`25.0 req/s`**, `p50=36.04 ms`, `p95=124.00 ms`, `p99=909.49 ms`, **`0.0%` errors**; closed-loop peaked at **`55.30 req/s`** (`c=10`, `0.0%` errors); post-load worker drain `0.339 s` across `2,500` ingested calls.

---

## 7. Known Limitations
- **External LLM Untested:** `ExternalLLMContextualProvider` (`CONTEXTUAL_PROVIDER=openai_compatible`) has not been evaluated against a live paid `LLM_API_KEY`; offline runs use `HeuristicMockContextualProvider` (`0.2407` recall on unseen paraphrases).
- **Auth Model:** Review endpoints use static `REVIEW_API_KEYS` (`X-API-Key`), not RBAC, JWT, or SSO; when `APP_ENV=development` and `REVIEW_API_KEYS` is empty, unauthenticated local testing is permitted.
- **SQLite vs. PostgreSQL Concurrency:** SQLite WAL saturates at `~18.4 req/s` due to single-writer locking; PostgreSQL 16 MVCC is required for `25+ req/s` burst ingestion.
- **Short Load Window:** Benchmarks cover 60s open-loop + 1,000 closed-loop requests (`2,500` total), not a 24-hour soak test.
