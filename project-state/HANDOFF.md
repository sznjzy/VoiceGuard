# HANDOFF.md

## Context for Phase 4
1. **Deterministic Engine Ready:** `DeterministicPolicyEngine` (`backend/app/policies/engine.py`) and `EvaluationService` (`backend/app/services/evaluation_service.py`) evaluate 5 policies (`VG-PRIV-001`, `VG-FIN-001`, `VG-CONSENT-001`, `VG-TX-001`, `VG-ESC-001`) and persist `CallEvaluation` + `SafetyFinding`s idempotently.
2. **Policy Documentation:** See `POLICY_CATALOG.md` for full detection scope, context guards, and limitations.
3. **Mandatory Skills for Phase 4:** Consult `.agents/skills/backend-engineering/SKILL.md`, `.agents/skills/ai-safety-verification/SKILL.md`, and `.agents/skills/database-integrity/SKILL.md` before writing Phase 4 code.
