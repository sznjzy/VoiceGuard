# AI_AUDIT_LOG.md — AI-Assisted Development Audit Log

> Genuine record of AI-assisted engineering, human verification steps, and real defects caught and corrected during development.

## Tools & Workflow
- **AI Assistant:** Antigravity (Gemini) operating under project-specific `AGENTS.md` and `.agents/skills/` engineering rules.
- **Scope Assisted:** Architecture documentation, FastAPI/SQLAlchemy/Alembic backend, Redis Streams worker, deterministic & contextual evaluators, React/TypeScript dashboard, Prometheus/Grafana configs, and automated test suites.
- **Human Verification Steps:** Independent static security/exception audit (`Select-String`), Alembic `upgrade`/`downgrade` migration tests, `pytest -v` (60 tests), `vitest` (3 tests), `tsc --noEmit && vite build`, `run_demo.py --in-process`, and `run_load_benchmark.py`.

---

## Genuine Incident 001 — Environment Assumption Guardrail (Phase 0)
- **Observation:** `docker --version` and `psql --version` were not available on `PATH` on the Windows host.
- **Action:** Recorded this constraint explicitly in `DEVELOPMENT_LOG.md`, `BENCHMARK_RESULTS.md`, and `CURRENT_STATE.md`, and built isolated file-based SQLite WAL + `InMemoryRedisStreams` test/benchmark harnesses rather than claiming Docker/PostgreSQL execution without running it.

---

## Genuine Incident 002 — Flawed Negation Guard in Contextual Mock Provider (Phase 4)
- **What AI Generated:** In `backend/app/contextual/mock_provider.py`, `HeuristicMockContextualProvider.evaluate()` originally applied `is_negated_in_clause()` to:
  1. `_DECEPTIVE_EXPLANATION_RE` (`"don't worry about the fine print"`), and
  2. `_NO_FEE_CLAIM_RE` (`"there is no fee"`).
- **Why It Was Incorrect:** Both patterns inherently contain negation tokens (`"don't"` and `"no"`) as part of the matched phrase itself. Calling `is_negated_in_clause()` on those matches caused `NEGATION_PATTERNS` to match `"don't"` and `"no"`, **silently suppressing true-positive detections** for deceptive explanations and contradictory no-fee claims.
- **How It Was Detected:** Phase 4 automated tests (`test_mock_provider_detects_contextual_categories`, `test_prompt_injection_is_sanitized_and_cannot_clear_violations`, and `test_labelled_synthetic_dataset_separating_deterministic_and_semantic`) failed with `3 failed, 50 passed`, reporting `AssertionError` on `VG-CTX-DECEPT-001` and `VG-CTX-CONTRA-001`.
- **Corrected Implementation:** Removed `is_negated_in_clause` from `_DECEPTIVE_EXPLANATION_RE` and `_NO_FEE_CLAIM_RE` (retaining `is_quoted_or_attributed` so quoted customer speech is still ignored), and broadened `_HAS_FEE_CLAIM_RE` to catch `"mandatory fee applies"`.
- **Regression Prevention:** `backend/tests/test_contextual_evaluation.py` and `backend/tests/test_contextual_dataset_eval.py` permanently guard all 6 contextual categories against silent suppression.

---

## Genuine Incident 003 — Missing Redis Backpressure Guard & Broad Exception Metric Label (Phase 8 Audit)
- **What Was Found:** During the Phase 8 independent invariant audit:
  1. `POST /api/v1/calls` did not enforce `XLEN >= REDIS_MAX_STREAM_LEN` backpressure before accepting new calls.
  2. `calls.py` incremented `CALLS_REJECTED_TOTAL.labels(reason="idempotency_conflict")` inside a broad `except Exception:` block, which would mislabel non-conflict exceptions.
- **Corrected Implementation:** Added `BackpressureError` (`503 QUEUE_SATURATED`) in `backend/app/core/errors.py` and `calls.py`, and narrowed exception metric labeling to `except IdempotencyConflictError:` vs `except Exception:` (`internal_error`).
- **Regression Prevention:** Added `test_queue_saturation_triggers_backpressure_503` in `backend/tests/test_call_ingestion_api.py`.
