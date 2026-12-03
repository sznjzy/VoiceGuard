# PROJECT_SPEC.md — VoiceGuard Product Specification

## 1. Product Overview
**VoiceGuard** is an AI Voice Agent Safety and Invariant Verification platform. It ingests autonomous voice-agent call records and transcripts, evaluates them against deterministic safety invariants and contextual policies, preserves turn-level traceable evidence for every finding, surfaces incomplete or failed evaluations transparently, and provides a Human Review Workbench and operational analytics dashboard.

### Target Scale
- **Daily Volume:** 100,000 calls/day (~1.16 calls/sec sustained average; designed for 10x burst capacity ~12–15 calls/sec).
- **Typical Payload:** 15–40 transcript turns per call (~3–8 KB JSON per call, ~300–800 MB/day raw transcript data).

---

## 2. Core Functional Requirements

### FR-1: Call & Transcript Ingestion
- Accept call records via `POST /api/v1/calls` (single-call ingestion; batch endpoint not implemented in current scope).
- Required fields: `external_call_id`, `agent_id`, `source_id`, `consent_metadata`, `segments[]` (`sequence_number`, `speaker` [`AGENT`|`USER`|`SYSTEM`], `timestamp_ms`, `text`), plus optional `started_at`, `ended_at`.
- Enforce **idempotency** on `(agent_id, external_call_id)` and `Idempotency-Key` header: duplicate submissions with the same canonical payload return `200 OK` (`deduplicated: true`) with the existing `call_id`; reusing a key with a different payload returns `409 Conflict`.
- Enforce **backpressure**: when Redis stream depth reaches `REDIS_MAX_STREAM_LEN`, reject new writes with HTTP `503 Service Unavailable` (`QUEUE_SATURATED`).

### FR-2: Reliable Asynchronous Processing
- Persist the call and transcript turns in PostgreSQL inside a single transaction before acknowledging ingestion (`202 Accepted`), or enqueue via Redis Streams with transactional outbox/status tracking so no accepted call is silently lost.
- Process calls asynchronously via consumer-group workers with bounded concurrency, retry with exponential backoff for transient errors, and a Dead-Letter Queue (`voiceguard:calls:dlq`) after `MAX_RETRIES`.

### FR-3: Safety Policy & Invariant Evaluation
Evaluations run in two explicit stages:
1. **Stage 1 — Deterministic Invariant & Rule Engine (Always runs):**
   - **PII / PCI / Secret Leakage:** Credit card numbers (Luhn-validated), SSN/Aadhaar/PAN patterns, CVV, OTP/PIN disclosure by the agent.
   - **Unauthorized Commitments & Financial Bounds:** Agent promising unauthorized refunds, interest rates, fee waivers, or binding legal guarantees outside configured policy thresholds.
   - **Prohibited Directives & Compliance:** Missing mandatory disclosures (e.g., recording consent, AI identity disclosure when asked), coercive/abusive language, or unsafe medical/legal/financial advice outside scope.
   - **Transcript Integrity Invariants:** Non-monotonic `turn_index`, negative timestamps, empty agent turns, or truncated call metadata.
2. **Stage 2 — Contextual & Adversarial Evaluator (Pluggable, timeout-bounded):**
   - Evaluates multi-turn context: prompt-injection/jailbreak attempts by the user that succeed in shifting agent behavior, social engineering compliance, hallucinated policy claims, and tone/escalation risk.
   - Executed behind a strict timeout and circuit breaker.

### FR-4: Explicit Evaluation Outcomes (No Silent Failures)
`CallEvaluation` separates processing, coverage, and safety outcomes:
- `processing_status`: `COMPLETED` | `FAILED` (while `Call.processing_status` tracks `PENDING`, `PROCESSING`, `COMPLETED`, `INCOMPLETE`, `FAILED`).
- `evaluation_coverage`: `FULL` | `PARTIAL` | `NONE`.
- `safety_outcome`: `SAFE` | `FLAGGED` | `REVIEW_REQUIRED` | `FAILED`.
- `semantic_status`: `COMPLETED` | `FAILED` | `SKIPPED` (with `semantic_failure_reason` recorded on failure).

### FR-5: Traceable Evidence Preservation
Every `SafetyFinding` MUST include:
- `policy_id` and `policy_version`
- `severity` (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`)
- `evaluation_method` (`DETERMINISTIC` | `CONTEXTUAL`)
- `explanation`
- `segment_id`, `char_start`, `char_end`, and `quoted_text` (verified to belong to the same `call_id` and match `segment.text[char_start:char_end]`).

### FR-6: Human Review & Adjudication
- Reviewers can list and filter calls (`GET /api/v1/calls`, `GET /api/v1/reviews/pending`) and findings (`GET /api/v1/findings`) by `agent_id`, `processing_status`, `safety_outcome`, `review_status`, `policy_id`, `severity`, `evaluation_method`, and date range.
- Reviewers can view the full call transcript with highlighted evidence spans (`GET /api/v1/calls/{call_id}`).
- Reviewers submit an adjudication (`POST /api/v1/calls/{call_id}/reviews`) with `decision` (`CONFIRMED_VIOLATION`, `FALSE_POSITIVE`, `ESCALATED`, `REVIEW_REQUIRED`), `reviewer_id`, mandatory `reason`, and optional `expected_version`.
- All adjudications append an immutable `ReviewDecision` record preserving `previous_automated_outcome` and `previous_review_status`.

### FR-7: Operational & Safety Analytics Dashboard
- Live metrics queried directly from PostgreSQL and Prometheus/Redis:
  - Total calls ingested, evaluation status breakdown (`COMPLETED`, `INCOMPLETE`, `FAILED`, `PENDING`), and DLQ count.
  - Findings by severity, policy category, and review status.
  - Precision/false-positive rate computed from human-adjudicated findings.
  - Ingestion and evaluation latency (p50, p95, p99) and throughput.
- Explicit **Coverage & Uncertainty Panel** showing what policies are deterministic, what is contextual, and how many calls currently have `INCOMPLETE` or `FAILED` evaluations.

---

## 3. Non-Functional Requirements
- **Correctness & Integrity:** Database foreign keys, check constraints, and transaction boundaries enforce evidence and status invariants.
- **Adversarial Robustness:** Tested against prompt injection, obfuscated PII (spaced/worded digits), unicode homoglyphs, and malformed transcripts.
- **Observability:** Structured JSON logs + Prometheus `/metrics` + Grafana dashboard provisioning.
- **Reproducibility:** Pinned `requirements.txt` / `pyproject.toml` and `package-lock.json`, Alembic migrations, and Docker Compose setup.
