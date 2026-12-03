---
name: testing-and-qa
description: Pytest unit/integration/adversarial suites, Vitest/RTL frontend tests, and strict test integrity rules for VoiceGuard.
---

# Testing & QA Skill (VoiceGuard)

## Test Pyramid
- **Backend Unit Tests (`backend/tests/unit/`):** Deterministic rules, Luhn validator, offset mapping, obfuscation normalization, state machine transitions, Pydantic validation.
- **Adversarial & Robustness Tests (`backend/tests/adversarial/`):**
  - Prompt injection / jailbreak attempts across multi-turn transcripts.
  - Obfuscated PII (spaced digits, unicode homoglyphs, zero-width characters).
  - Fault injection: Stage 2 timeout -> `INCOMPLETE`, poison pill -> `FAILED` + DLQ, duplicate ingestion -> idempotent return.
- **Backend Integration Tests (`backend/tests/integration/`):** Real PostgreSQL + Redis (or testcontainers/local services) verifying Alembic migrations, `XAUTOCLAIM` recovery, adjudication audit trail, and live analytics SQL queries.
- **Frontend Tests (`frontend/src/**/*.test.tsx`):** Vitest + React Testing Library for dashboard KPIs, error/empty states, transcript evidence highlighting, and adjudication form validation.

## Non-Negotiable Rules
1. **Never weaken assertions** to make a failing test pass. Fix the bug or document requirement changes.
2. **Never mock the core invariant being tested** (e.g., do not mock SQLAlchemy constraints when testing DB integrity, and do not mock the deterministic evaluator when testing rule accuracy).
3. **Report exact scope:** Always state which tests ran against real DB/Redis vs in-memory/mocked adapters.
