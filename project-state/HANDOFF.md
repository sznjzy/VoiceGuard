# HANDOFF.md

## Context for Phase 2
1. **Backend Ready:** `backend/` has FastAPI, Pydantic v2, SQLAlchemy 2.x async, Alembic (`0001_initial_call_ingestion`), structured JSON logging, and `POST /api/v1/calls` with transactional outbox.
2. **Test Environment:** Run tests via `Push-Location backend; .\.venv\Scripts\pytest.exe -v; Pop-Location`. Currently runs against isolated file-based SQLite (`aiosqlite`) + `FakeRedis`; set `TEST_DATABASE_URL` when a PostgreSQL instance is available.
3. **Mandatory Skills for Phase 2:** Consult `.agents/skills/ai-safety-verification/SKILL.md`, `.agents/skills/database-integrity/SKILL.md`, and `.agents/skills/testing-and-qa/SKILL.md` before writing Phase 2 code.
