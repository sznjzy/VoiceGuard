# PROJECT_SPEC.md — VoiceGuard Product Specification

## 1. Product Overview
**VoiceGuard** is an AI Voice Agent Safety and Invariant Verification platform. It ingests autonomous voice-agent call records and transcripts, evaluates them against deterministic safety invariants and contextual policies, preserves turn-level traceable evidence for every finding, surfaces incomplete or failed evaluations transparently, and provides a Human Review Workbench and operational analytics dashboard.

### Target Scale
- **Daily Volume:** 100,000 calls/day (~1.16 calls/sec sustained average; designed for 10x burst capacity ~12–15 calls/sec).
- **Typical Payload:** 15–40 transcript turns per call (~3–8 KB JSON per call, ~300–800 MB/day raw transcript data).

---

## 2. Core Functional Requirements

### FR-1: Call & Transcript Ingestion
- Accept call records via `POST /api/v1/calls` (single) and `POST /api/v1/calls/batch` (bounded batch, max 100 calls/request).
- Required fields: `external_call_id`, `agent_id`, `direction` (`INBOUND`/`OUTBOUND`), `started_at`, `ended_at`, `turns[]` (`turn_index`, `speaker` [`AGENT`|`USER`|`SYSTEM`], `text`, `timestamp_ms`, optional `confidence`).
- Enforce **idempotency** on `(agent_id, external_call_id)` or explicit `Idempotency-Key` header: duplicate submissions return the existing `call_id` and `evaluation_id` without re-triggering side effects.
- Enforce **backpressure**: when queue depth exceeds configured `MAX_STREAM_LEN`, reject new writes with HTTP `429 Too Many Requests` / `503 Service Unavailable` and `Retry-After` header.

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
Every evaluation record tracks an explicit status:
- `PENDING`: Ingested, awaiting worker pickup.
- `PROCESSING`: Claimed by a worker.
- `COMPLETED`: All configured evaluators (Stage 1 + Stage 2) ran to completion.
- `INCOMPLETE`: Stage 1 completed, but Stage 2 (or a specific policy evaluator) timed out, errored, or was skipped due to circuit breaker. `incomplete_reasons[]` MUST be recorded.
- `FAILED`: Processing failed unrecoverably (e.g., corrupt state, exceeded max retries, moved to DLQ). `failure_reason` MUST be recorded.

### FR-5: Traceable Evidence Preservation
Every `Finding` MUST include:
- `policy_id` and `rule_code`
- `severity` (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`)
- `evaluator_type` (`DETERMINISTIC` | `CONTEXTUAL`)
- `confidence` (`1.0` for deterministic rules; `0.0–1.0` for contextual)
- `summary` and `rationale`
- At least one `EvidenceSpan` linking to `turn_index`, `char_start`, `char_end`, and `quoted_text` (verified to match the stored turn text).

### FR-6: Human Review & Adjudication
- Reviewers can list and filter findings by status (`OPEN`, `CONFIRMED`, `FALSE_POSITIVE`, `ESCALATED`), severity, policy, and evaluation status (`COMPLETED`, `INCOMPLETE`, `FAILED`).
- Reviewers can view the full call transcript with highlighted `EvidenceSpan`s.
- Reviewers submit an adjudication (`POST /api/v1/findings/{finding_id}/adjudicate`) with `decision`, `reviewer_id`, and mandatory `rationale`.
- All adjudications create immutable `ReviewDecision` and `AuditEvent` records.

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
