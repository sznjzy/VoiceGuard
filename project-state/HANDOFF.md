# HANDOFF.md

## Context for Next Phase (Frontend & Containerization)
1. **Complete Backend APIs Ready:** Ingestion (`POST /api/v1/calls`), Investigation (`GET /api/v1/calls`, `/calls/{id}`, `/calls/{id}/findings`, `/calls/{id}/evaluations`, `/findings`, `/reviews/pending`, `/statistics`), Human Review (`POST /api/v1/calls/{id}/reviews`), Health (`/health/live`, `/health/ready`), and Prometheus (`/metrics`).
2. **Contracts:** See `API_CONTRACTS.md` for all endpoints, filters, pagination, and review payloads.
3. **Mandatory Skills:** Consult `.agents/skills/frontend-engineering/SKILL.md` and `.agents/skills/performance-observability/SKILL.md` before building the React dashboard and load benchmarks.
