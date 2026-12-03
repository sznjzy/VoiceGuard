---
name: backend-engineering
description: FastAPI, Pydantic v2, idempotent ingestion, structured error handling, and API contract rules for VoiceGuard.
---

# Backend Engineering Skill (VoiceGuard)

## Stack & Conventions
- Python 3.12, FastAPI, Pydantic v2 (`model_config = ConfigDict(strict=False, extra="forbid")` on request models).
- Configuration via `pydantic-settings` (`BaseSettings`), loaded from environment variables with `.env.example` documenting all keys.

## Mandatory API Rules
1. **Idempotent Ingestion (`POST /api/v1/calls`):**
   - Deduplicate on `(agent_id, external_call_id)` and optional `Idempotency-Key` header.
   - If the call already exists, return `200 OK` (or `202 Accepted` with `deduplicated: true`) and the existing `call_id` + `evaluation_id`. Never create duplicate evaluations.
2. **Backpressure & Bounded Batches:**
   - `POST /api/v1/calls/batch` MUST reject batches > `MAX_BATCH_SIZE` (default `100`) with `422`.
   - Check Redis stream depth before accepting new evaluations; return `429 Too Many Requests` or `503 Service Unavailable` with `Retry-After` when `XLEN >= MAX_STREAM_LEN`.
3. **No Silent Exceptions:**
   - Never use `except Exception: pass` or swallow errors in background tasks.
   - Register explicit FastAPI exception handlers returning structured RFC-7807-style JSON errors (`error_code`, `message`, `correlation_id`) without leaking stack traces.
4. **Shared Domain Logic:**
   - Keep validation, state transitions, and evaluation logic in `backend/app/domain/` and `backend/app/evaluators/`, never duplicated between API routes and workers.
5. **Health & Readiness:**
   - `/health` checks process liveness only.
   - `/ready` actively pings PostgreSQL (`SELECT 1`) and Redis (`PING`), returning `503` if either dependency is unreachable.
