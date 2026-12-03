# AGENTS.md — VoiceGuard Engineering Instructions

## 1. Mission & Engineering Posture
VoiceGuard is an AI Voice Agent Safety and Invariant Verification platform built for the Yubi Engineering Campus Challenge, designed for a target workload of **100,000 calls/day**.

Every contributor (human or AI) must build a genuinely functional, technically defensible system. Superficial demos, mocked metrics, silent failures, and unverified claims are strictly prohibited.

> **Epistemic Honesty Rule:** Never claim an AI system can guarantee zero safety violations. Always surface what is deterministically verified, what is contextually evaluated, what is not covered, and what failed or remained incomplete.

---

## 2. Automatic Skill Consultation (Mandatory)
Before designing, editing, or testing code in any domain below, Antigravity **MUST** read the corresponding skill in `.agents/skills/<skill-name>/SKILL.md`:

| Domain | Skill Path | When to Consult |
| :--- | :--- | :--- |
| Backend & API | `.agents/skills/backend-engineering/SKILL.md` | FastAPI routes, Pydantic v2 schemas, error handling, dependency injection, API contracts |
| Database & Persistence | `.agents/skills/database-integrity/SKILL.md` | SQLAlchemy 2.x models, Alembic migrations, constraints, transactions, idempotency |
| Queue & Workers | `.agents/skills/distributed-systems/SKILL.md` | Redis Streams, consumer groups, backpressure, retries, DLQ, bounded concurrency |
| Safety & Evaluation | `.agents/skills/ai-safety-verification/SKILL.md` | Deterministic rules, contextual evaluators, evidence spans, adversarial robustness |
| Testing & Verification | `.agents/skills/testing-and-qa/SKILL.md` | Pytest unit/integration/adversarial tests, Vitest/RTL frontend tests, test integrity |
| Performance & Observability | `.agents/skills/performance-observability/SKILL.md` | Prometheus metrics, Grafana, structured logging, load testing for 100k calls/day |
| Frontend & Dashboard | `.agents/skills/frontend-engineering/SKILL.md` | React, TypeScript, Vite, live analytics dashboard, Human Review Workbench |

---

## 3. Non-Negotiable Engineering Rules
1. **No hardcoded sample statistics** in the dashboard or API responses. All metrics must come from live PostgreSQL queries or Prometheus/Redis telemetry.
2. **No fabricated benchmark results.** Record only measured numbers in `BENCHMARK_RESULTS.md` with exact hardware, parameters, and commands.
3. **No fake claims of scalability.** State exact bottlenecks, assumptions, and measured throughput.
4. **No silent exception handling.** Never use bare `except:` or `except Exception: pass`. Log with context and transition evaluation state explicitly.
5. **No broad catch-all logic** that masks partial failures. Distinguish `COMPLETED`, `INCOMPLETE`, and `FAILED`.
6. **No weakening tests** to make them pass. Fix the underlying bug or update tests only when requirements genuinely change (and document why).
7. **No unnecessary dependencies.** Justify every new package in `ENGINEERING_DECISIONS.md` and pin versions.
8. **No duplicated business logic.** Share domain logic across API and worker via clean internal modules.
9. **No unbounded concurrency or queues.** Bound Redis Streams (`MAXLEN`), worker tasks (`asyncio.Semaphore`), and DB connection pools.
10. **No secrets committed to Git.** Use `.env.example` with placeholder names only; keep `.env` gitignored.
11. **Every safety finding must have traceable evidence** (`turn_index`, `char_start`, `char_end`, `quoted_text`, `policy_id`, `evaluator_id`).
12. **All important operations must be observable** via structured JSON logs and Prometheus metrics.

---

## 4. State & Documentation Discipline
- Update `project-state/CURRENT_STATE.md`, `project-state/PHASE_STATUS.md`, `project-state/ACTIVE_TASK.md`, and `project-state/HANDOFF.md` at the end of every phase or significant milestone.
- Record every real architectural decision in `ENGINEERING_DECISIONS.md`.
- Record real development progress in `DEVELOPMENT_LOG.md`.
- Record genuine AI mistakes, hallucinations, or corrections in `AI_AUDIT_LOG.md`.
- Never mark a feature or phase as implemented unless code, migrations, and passing tests exist in the repository.
