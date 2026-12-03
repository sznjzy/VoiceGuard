---
name: frontend-engineering
description: React, TypeScript, Vite, live API integration, evidence-span highlighting, and Human Review Workbench rules for VoiceGuard.
---

# Frontend Engineering Skill (VoiceGuard)

## Stack & Conventions
- React 18+, TypeScript (strict mode, `tsc --noEmit` must pass), Vite.
- Clean typed API client in `frontend/src/api/` matching backend Pydantic schemas.

## Mandatory UI & Data Integrity Rules
1. **Zero Hardcoded Sample Statistics:**
   - Every KPI card, chart, and table row MUST come from live backend API responses (`/api/v1/analytics/*`, `/api/v1/calls`, `/api/v1/findings`).
   - If the database is empty, render an explicit empty state (e.g., "0 calls ingested yet"), never fallback sample numbers.
2. **Explicit Uncertainty & Failure Visibility:**
   - Always display `INCOMPLETE` and `FAILED` evaluation counts prominently alongside `COMPLETED`.
   - Display a **Coverage & Uncertainty** section explaining deterministic vs contextual policy coverage.
3. **Human Review Workbench:**
   - Render the full transcript chronologically by `turn_index` and highlight exact `EvidenceSpan` character ranges (`char_start`..`char_end`) safely without `dangerouslySetInnerHTML`.
   - Require a non-empty `rationale` before enabling adjudication submission (`CONFIRMED`, `FALSE_POSITIVE`, `ESCALATED`).
4. **Resilient UI States:**
   - Every view must handle loading, empty, and API error states cleanly.
