---
name: ai-safety-verification
description: Two-stage evaluation pipeline, deterministic invariants, contextual/adversarial detection, and evidence span extraction for VoiceGuard.
---

# AI Safety & Verification Skill (VoiceGuard)

## Epistemic Posture
Never claim zero safety violations can be guaranteed. Every evaluation must clearly distinguish:
- **Deterministic Coverage:** Exact, reproducible invariant/rule checks.
- **Contextual Coverage:** Heuristic or LLM-based multi-turn risk detection (probabilistic).
- **Uncertainty / Gaps:** Timed-out or skipped Stage 2 checks (`INCOMPLETE`), and out-of-scope modalities (e.g., raw audio prosody when only text transcripts are provided).

## Two-Stage Pipeline Rules
1. **Stage 1 — Deterministic Engine (Always Runs):**
   - Normalize text *only for matching* (e.g., stripping spaces/dashes in spaced-out card numbers, NFKC unicode normalization for homoglyph resistance), while mapping matched offsets back to the **original** `turn.text` so `EvidenceSpan.quoted_text` is exact.
   - Validate payment card candidates with the **Luhn algorithm** to avoid false positives on random 16-digit IDs.
   - Check unauthorized financial commitments (e.g., fee waivers/refunds exceeding configured thresholds), missing mandatory disclosures, and transcript structural invariants (monotonic `turn_index`, non-negative `timestamp_ms`).
2. **Stage 2 — Contextual Evaluator (Timeout & Circuit-Breaker Bounded):**
   - Implement behind a clean `ContextualEvaluator` protocol so local multi-turn heuristics and optional LLM judges share the exact same contract.
   - Wrap execution in `asyncio.wait_for(..., timeout=CONTEXTUAL_TIMEOUT_SECONDS)` and a circuit breaker.
   - On timeout or error: **preserve Stage 1 findings**, mark `Evaluation.status = INCOMPLETE`, and append the exact reason to `incomplete_reasons`.
3. **Mandatory Evidence Spans:**
   - Every finding MUST attach >= 1 `EvidenceSpan(turn_index, char_start, char_end, quoted_text)`.
   - If a contextual evaluator flags an issue without valid character offsets in a turn, either ground it to the triggering turn's full span `(0, len(turn.text))` or reject it as ungrounded — never emit an evidence-free finding.
