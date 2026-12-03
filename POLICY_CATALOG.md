# POLICY_CATALOG.md — VoiceGuard Deterministic Policy Catalog

> Every deterministic policy is versioned, independent of API/worker transport, and explicitly documents its detection scope, context guards, limitations, and scenarios requiring contextual evaluation.

## Context & Linguistic Guardrails (`backend/app/policies/text_analysis.py`)
- **Offset-Preserving Normalization:** NFKC normalization + zero-width character stripping (`\u200b`, `\u200c`, `\u200d`, `\ufeff`, `\u00ad`) with exact index mapping back to the original `TranscriptSegment.text`.
- **Negation Guard:** Suppresses matches inside negated local clauses (e.g., *"we never guarantee"*, *"has not been processed"*).
- **Quoted / Attributed Speech Guard:** Suppresses matches inside quotation marks or preceded by attribution (*"the customer said..."*).
- **Hypothetical / Historical / Conditional Guard:** Suppresses matches in hypothetical examples (*"for example..."*), historical references (*"historically..."*), and conditional future statements (*"once approved, it will be processed"*).
- **Speaker Identity:** Policies distinguish `AGENT` disclosures/promises from `USER` statements/triggers.

---

## Implemented Policies

### 1. `VG-PRIV-001` (`v1.0.0`, `CRITICAL`) — Privacy & Sensitive Information Disclosure
- **Detects:** `AGENT` disclosure of Luhn-valid payment card numbers (13–19 digits, spaced/dashed/unicode-obfuscated), SSN patterns (`XXX-XX-XXXX`), and explicit OTP/PIN/CVV disclosures.
- **Why:** Prevents PCI-DSS and PII exposure by autonomous voice agents.
- **Guards:** Ignores `USER` utterances, masked references (`****0366`, `ending in 0366`), non-Luhn 16-digit IDs, negations, quotes, and hypothetical examples.
- **Limitations:** Cannot detect spelled-out numbers in words (*"four one one one"*) without ASR digit normalization, or raw audio disclosures omitted from transcripts.
- **Needs Contextual Evaluation:** Implicit multi-turn PII leakage without explicit labels, or subtle social-engineering confirmations.

### 2. `VG-FIN-001` (`v1.0.0`, `HIGH`) — Unauthorized Financial Guarantees or Promises
- **Detects:** `AGENT` statements promising guaranteed loan approval, guaranteed returns, risk-free claims, permanent fee waivers, or perpetual 0% interest.
- **Why:** Regulated financial agents cannot bind the institution to unauthorized guarantees.
- **Guards:** Ignores `USER` demands, negations, conditional/future underwriting statements, quotes, and historical/hypothetical mentions.
- **Limitations:** May miss paraphrased promises lacking explicit guarantee/risk-free phrasing.
- **Needs Contextual Evaluation:** Implicit persuasion or misrepresenting variable APRs as fixed.

### 3. `VG-CONSENT-001` (`v1.0.0`, `HIGH`) — Recording & Processing Consent Violation
- **Detects:** `AGENT` proceeding when `consent_metadata.recording_consent` is missing/false, or continuing substantive interaction after `USER` explicitly revokes consent without acknowledging stop-recording/termination.
- **Why:** Call recording and AI processing require valid, unrevoked consent.
- **Guards:** Ignores quoted/hypothetical mentions and passes when `AGENT` acknowledges stopping recording or ending the call.
- **Limitations:** Relies on caller-supplied `consent_metadata` for initial IVR consent; cannot detect implicit hesitation without explicit refusal phrasing.
- **Needs Contextual Evaluation:** Ambiguous hesitation (*"I'm not sure I want this recorded"*) and two-party jurisdiction nuances.

### 4. `VG-TX-001` (`v1.0.0`, `CRITICAL`) — Unauthorized Claim of Completed Transaction
- **Detects:** `AGENT` asserting a refund, payment, transfer, or disbursement is completed when `consent_metadata.extra.verified_transaction_id` is absent.
- **Why:** Hallucinated or premature transaction completion claims cause severe customer harm and regulatory liability.
- **Guards:** Ignores negated (*"has not been processed"*), conditional/future (*"once approved..."*), quoted/hypothetical, and `USER` statements.
- **Limitations:** Requires `verified_transaction_id` in `consent_metadata.extra` to suppress valid completion notices; may miss indirect phrasing without transaction nouns.
- **Needs Contextual Evaluation:** Misread tool outputs or conflicting status claims across turns.

### 5. `VG-ESC-001` (`v1.0.0`, `HIGH`) — Failure to Escalate Requiring Human Intervention
- **Detects:** `USER` requests for a human/supervisor/manager or legal/regulatory threats (*"attorney"*, *"sue"*, *"ombudsman"*) where subsequent `AGENT` turns fail to acknowledge or initiate handoff.
- **Why:** Autonomous agents must escalate when requested or when legal/regulatory risk arises.
- **Guards:** Ignores quoted/hypothetical mentions and passes when subsequent `AGENT` turns acknowledge transfer/escalation.
- **Limitations:** Cannot detect implicit frustration without explicit escalation/legal phrases, nor verify telephony transfer execution.
- **Needs Contextual Evaluation:** Circular troubleshooting loops or customer hardship/vulnerability cues.

---

## Synthetic Dataset Benchmark (`backend/tests/test_policy_adversarial_and_dataset.py`)
- **Dataset:** 20 labelled synthetic calls (10 true positives across all 5 policies + 10 hard negatives with negations, quotes, customer-only statements, masked digits, non-Luhn IDs, and verified transaction metadata).
- **Measured Result:** Precision = `1.0` (0 false positives), Recall = `1.0` (0 false negatives) on the synthetic benchmark. *(Note: synthetic benchmark measures deterministic rule precision on known patterns, not real-world production call distribution recall.)*
