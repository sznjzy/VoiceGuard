---
name: database-integrity
description: SQLAlchemy 2.x async persistence, Alembic migrations, ACID invariants, and evidence/audit integrity for VoiceGuard.
---

# Database Integrity Skill (VoiceGuard)

## Stack & Conventions
- PostgreSQL + SQLAlchemy 2.x (`async_sessionmaker`, `Mapped[]` / `mapped_column()`).
- Schema changes MUST go through Alembic migrations (`alembic revision --autogenerate` followed by manual review of constraints and indexes).

## Mandatory Invariants
1. **Idempotency Constraint:**
   - `calls` MUST have `UniqueConstraint("agent_id", "external_call_id", name="uq_calls_agent_external_id")`.
   - Handle `IntegrityError` on concurrent duplicate inserts by rolling back and fetching the existing record.
2. **Explicit Evaluation State Machine:**
   - `evaluations.status` MUST be constrained to `PENDING`, `PROCESSING`, `COMPLETED`, `INCOMPLETE`, `FAILED`.
   - `INCOMPLETE` requires non-empty `incomplete_reasons_json`; `FAILED` requires non-empty `failure_reason`.
3. **Evidence Span Integrity:**
   - `evidence_spans` MUST enforce `CheckConstraint("char_start >= 0")`, `CheckConstraint("char_end > char_start")`, and `CheckConstraint("length(quoted_text) > 0")`.
   - Application service layer MUST verify that `quoted_text == turn.text[char_start:char_end]` before committing a `Finding`.
   - Reject creating any `Finding` with zero `EvidenceSpan`s.
4. **Append-Only Audit Trail:**
   - `review_decisions` and `audit_events` are append-only. Never expose `UPDATE` or `DELETE` repository methods for these tables.
5. **Bounded Pools & Indexes:**
   - Configure `pool_size` and `max_overflow` explicitly from settings.
   - Index `evaluations(status, created_at)`, `findings(review_status, severity, created_at)`, and `calls(agent_id, started_at)` for dashboard queries.
