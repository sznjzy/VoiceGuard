# VoiceGuard — Yubi Engineering Challenge Submission

**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification  
**Candidate Name:** Sanjay R  
**Institution & Roll Identifier:** Vellore Institute of Technology, Chennai | 23BPS1119  
**GitHub Repository Link:** https://github.com/sznjzy/VoiceGuard  
**Target Commit Hash:** Code frozen at `b30c2b280446f4a749c0efd95e133fa88b4fec13`; the submitted commit is the one that immediately follows it and changes only this file.

---

## 1. Problem Definition
Autonomous financial voice agents risk leaking credentials (cards, SSNs, OTPs), making unauthorized guarantees, ignoring consent revocation, fabricating transaction completions, and failing to escalate distressed callers. Pure LLM judges are slow and injection-prone; pure regexes miss context. VoiceGuard provides auditable safety enforcement for **100,000 calls/day** (`~1.16 calls/s` average, `15–25/s` peak).

## 2. Solution Approach with usecase
**Walkthrough:**
1. Voice platform submits transcript via `POST /api/v1/calls` (`Idempotency-Key`).
2. API validates schema, enforces `413` size and `503` Redis limits, and atomically stores call, segments, and outbox event.
3. `OutboxDispatcher` and `CallStreamWorker` run Stage 1 deterministic policies, then Stage 2 heuristic baseline (or optional external LLM).
4. Reviewer inspects flagged calls with `<mark>` highlights in the dashboard and submits append-only decisions.

**Trade-off:** A **Modular Monolith + Redis Streams** avoids microservice RPC/distributed-transaction overhead at `100k calls/day` while scaling API and workers independently.

## 3. User Interface Design
The React 18 + TypeScript + Vite dashboard (`frontend/`) renders live PostgreSQL/Prometheus metrics:
- **Operations Overview:** Call counts, daily trends, queue health, coverage disclosure.
- **Violation Intelligence:** Policy/severity breakdowns and pending review queue.
- **Call Investigation Workbench:** Search/filter calls, `<mark>` evidence spans, concurrency-safe reviews.
- **System Health:** `/health/ready`, latencies, Redis queue/DLQ depth.

## 4. System Architecture & Technical Approach
Each deterministic policy is a pure predicate $P_i(\tilde{T}, M) \to \{(\text{severity}, [a,b), q)\}$ over NFKC/zero-width-normalized segments $\tilde{T}$ with exact index mapping back to original text $T$ and metadata $M$. Two-stage evaluation forms a **verdict lattice**: Stage 1 (`VG-PRIV-001`, `VG-FIN-001`, `VG-CONSENT-001`, `VG-TX-001`, `VG-ESC-001`) produces `FLAGGED` on `CRITICAL` findings, `REVIEW_REQUIRED` on `HIGH`/`MEDIUM`, or `SAFE` only when coverage is `FULL` and Stage 2 completes; any `FAILED` or `PARTIAL`/`NONE` coverage maps to `REVIEW_REQUIRED` or `FLAGGED` (never `SAFE`).

**Stack Fit (`~1.16/s` avg, `15–25/s` peak):** FastAPI + Pydantic v2 (`extra="forbid"`) provides low-overhead async validation; PostgreSQL 16 (MVCC) + SQLAlchemy async handles concurrent writes and `FOR UPDATE SKIP LOCKED` outbox leases without write-lock stalls; Redis 7 Streams (`XREADGROUP`, `XAUTOCLAIM`, `MAXLEN`, DLQ) decouples burst ingestion from worker evaluation (`asyncio.Semaphore`).

## 5. Invariants, Concurrency & Edge Conditions
- **Idempotency:** Unique constraints on `(agent_id, external_call_id)` and `idempotency_key` + SHA-256 `payload_hash` (`200` replay, `409` conflict); `processed_events` prevents duplicate logical processing on redelivery.
- **Evidence & Outcome Integrity:** DB check constraints forbid `FAILED` or `PARTIAL`/`NONE` coverage from being marked `SAFE`. Findings require `segment.call_id == call_id`, valid `[char_start, char_end)`, and exact `quoted_text` match. Stage 2 failures never clear Stage 1 `CRITICAL` findings.
- **Concurrency:** `OutboxDispatcher` uses `FOR UPDATE SKIP LOCKED`; review submissions use optimistic `version` locking (`409` on conflict). Prompt-injection escaping (`<untrusted_transcript_data>`) protects the optional `ExternalLLMContextualProvider` path; `HeuristicMockContextualProvider` is an offline rule-based baseline making no LLM calls.

## 6. Empirical Benchmarks
- **Held-Out Paraphrase Baseline (`tests/data/heldout_paraphrases.json`, `benchmarks/results/heldout_baseline.json`):** 66 natural paraphrases written without consulting regexes (30 deterministic, 24 contextual, 12 hard negatives). `DeterministicPolicyEngine + HeuristicMockContextualProvider` achieved **Precision `0.9286`, Recall `0.2407`, F1 `0.3824`** (`TP=13, FP=1, TN=11, FN=41`), demonstrating why external LLM integration is needed for unseen paraphrases. Self-authored regression sets (`test_policy_adversarial_and_dataset.py`, `test_contextual_dataset_eval.py`) are not accuracy benchmarks.
- **In-Process Load (`benchmarks/results/in_process.json`, Win11, 12 cores, Python 3.12.10, SQLite WAL):** Open-loop `25 req/s` × `60s` (`1,500` calls) saturated SQLite's single-writer lock (`achieved=23.42 req/s`, `p50=5774.87 ms`, `72.8%` lock errors); closed-loop `c=1..10` achieved `13.67–18.41 req/s` (`0%` errors), `c=25..50` hit `6.0–16.5%` lock errors; worker drain `14.37 calls/s`.
- **Live Compose Load (`benchmarks/results/compose_live.json`, Win11, 12 cores, PostgreSQL 16 + Redis 7):** Open-loop `25 req/s` × `60s` (`1,500` calls) achieved **`25.0 req/s`**, `p50=36.04 ms`, `p95=124.00 ms`, `p99=909.49 ms`, **`0.0%` errors**; closed-loop peaked at **`55.30 req/s`** (`c=10`, `0.0%` errors); post-load worker drain `0.339 s` across `2,500` calls.

## 7. Trade-Off Analysis & Scalability Limits
At **10x scale (`1,000,000 calls/day` ≈ `11.6/s` avg, `150–250/s` peak)**, bottlenecks shift to single-primary PostgreSQL write IOPS, `/api/v1/statistics` full-table scans, and single Redis Stream shard throughput. **Remediation:** range-partition `calls`/`safety_findings` by day, route analytics to read replicas, shard Redis Streams by `agent_id`, and scale stateless API/worker replicas horizontally.

## 8. AI Assistance Audit Log
Built with **Antigravity (Gemini)** (codebase and final-fix pass) and **Claude (Anthropic)** (external review against challenge rules and fix prompt). Verified via **74 tests** (`71` Pytest via `pytest --co -q`, `3` Vitest). In Phase 4, an AI-generated negation guard in `mock_provider.py` suppressed true positives on *"Don't worry about the fine print"* / *"There is no fee"* because `is_negated_in_clause` scanned inside matched phrases; fixed by scoping negation outside the span. In the final pass, generating `requirements.lock` on Windows omitted Linux-only `uvloop`, breaking `--require-hashes` in Docker; fixed by regenerating `requirements.lock` inside `python:3.12.10-slim`.
