# API_CONTRACTS.md — VoiceGuard Audit & Human Review API Contracts

All list endpoints enforce bounded pagination (`limit` between `1` and `200`, `offset >= 0`). Errors return structured JSON (`error_code`, `message`, `correlation_id`, `details`).

---

## 1. `GET /api/v1/calls`
Lists ingested calls with latest evaluation outcome and coverage.
- **Query Params:** `limit`, `offset`, `date_from`, `date_to`, `agent_id`, `processing_status`, `safety_outcome`, `review_status`.
- **Example:** `GET /api/v1/calls?agent_id=agent-loan-01&safety_outcome=FLAGGED&limit=20&offset=0`

## 2. `GET /api/v1/calls/{call_id}`
Returns full call metadata, ordered `segments[]`, `latest_evaluation`, `findings[]`, and append-only `reviews[]`.
- **Errors:** `404 CALL_NOT_FOUND`.

## 3. `GET /api/v1/calls/{call_id}/findings`
Lists findings for a specific call.
- **Query Params:** `limit`, `offset`, `policy_id`, `severity`, `evaluation_method`.
- **Errors:** `404 CALL_NOT_FOUND`.

## 4. `GET /api/v1/calls/{call_id}/evaluations`
Lists evaluation history for a specific call.
- **Query Params:** `limit`, `offset`, `processing_status`, `safety_outcome`.
- **Errors:** `404 CALL_NOT_FOUND`.

## 5. `GET /api/v1/findings`
Global findings search across all calls.
- **Query Params:** `limit`, `offset`, `date_from`, `date_to`, `agent_id`, `policy_id`, `severity`, `evaluation_method`, `review_status`.

## 6. `GET /api/v1/reviews/pending`
Lists calls awaiting human review (`review_status IN ('UNREVIEWED', 'REVIEW_REQUIRED')` with `FLAGGED`, `REVIEW_REQUIRED`, or `FAILED` outcome/processing).
- **Query Params:** `limit`, `offset`, `date_from`, `date_to`, `agent_id`, `safety_outcome`, `severity`.

## 7. `POST /api/v1/calls/{call_id}/reviews`
Records an append-only human review decision while preserving original automated evaluations and findings. Uses optimistic `version` locking (and `FOR UPDATE` on PostgreSQL) to prevent concurrent conflicting overwrites (`409 REVIEW_CONFLICT`).

**Request:**
```json
{
  "reviewer_id": "rev-alice",
  "decision": "CONFIRMED_VIOLATION",
  "reason": "Verified agent read OTP aloud in segment 0.",
  "expected_version": 1
}
```

**Response (`201 Created`):**
```json
{
  "review": {
    "id": "b1a2c3d4-...",
    "call_id": "2c8b4f3a-...",
    "reviewer_id": "rev-alice",
    "decision": "CONFIRMED_VIOLATION",
    "reason": "Verified agent read OTP aloud in segment 0.",
    "previous_automated_outcome": "FLAGGED",
    "previous_review_status": "UNREVIEWED",
    "created_at": "2026-12-03T15:25:00Z"
  },
  "call_id": "2c8b4f3a-...",
  "new_review_status": "CONFIRMED_VIOLATION",
  "new_version": 2
}
```

## 8. `GET /api/v1/statistics`
Returns live PostgreSQL aggregations (zero hardcoded values):
`total_calls`, `processed_calls`, `safe_calls`, `flagged_calls`, `review_required_calls`, `failed_evaluations`, `findings_by_severity`, `findings_by_policy`, `review_outcomes`, `processing_trends`.
