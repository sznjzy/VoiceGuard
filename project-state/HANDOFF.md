# HANDOFF.md

## Context for Phase 3
1. **Async Pipeline Ready:** `OutboxDispatcher` and `CallStreamWorker` (`backend/app/worker/`) handle at-least-once Redis Streams delivery, `XAUTOCLAIM` recovery, `processed_events` idempotency, DLQ routing, and graceful shutdown.
2. **Pluggable Call Handler:** `CallStreamWorker` accepts `call_handler(call_id, session_factory)` — Phase 3's safety evaluation engine can plug directly into this hook.
3. **Mandatory Skills for Phase 3:** Consult `.agents/skills/ai-safety-verification/SKILL.md`, `.agents/skills/database-integrity/SKILL.md`, and `.agents/skills/testing-and-qa/SKILL.md` before writing Phase 3 code.
