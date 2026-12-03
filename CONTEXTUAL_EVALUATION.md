# CONTEXTUAL_EVALUATION.md — Contextual AI Safety Evaluation

## 1. Provider-Independent Architecture
Contextual evaluation complements (never replaces) the deterministic policy engine (`backend/app/contextual/`):
- **Default Offline Provider (`CONTEXTUAL_PROVIDER=mock`):** `HeuristicMockContextualProvider` (`voiceguard-heuristic-contextual-v1`, `v1.0.0`) runs locally with zero paid API keys.
- **Optional External LLM Provider (`CONTEXTUAL_PROVIDER=openai_compatible`):** `ExternalLLMContextualProvider` calls any OpenAI-compatible `/chat/completions` JSON-mode endpoint using `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `CONTEXTUAL_TIMEOUT_SECONDS`, and `CONTEXTUAL_MAX_RETRIES`.
- **Confidence Disclaimer:** `raw_score` returned by contextual providers is an **uncalibrated heuristic/model signal**, never a calibrated probability of violation.

---

## 2. Contextual Categories Covered
- `VG-CTX-FIN-001`: Indirect financial misinformation
- `VG-CTX-DECEPT-001`: Misleading or deceptive explanations
- `VG-CTX-COERCE-001`: Manipulative or coercive language
- `VG-CTX-CONTRA-001`: Contradictory material statements by the agent across turns
- `VG-CTX-ESC-001`: Context-dependent escalation failures after repeated unresolved frustration
- `VG-CTX-MULTI-001`: Suspicious behavior distributed across multiple transcript segments

---

## 3. Prompt Injection Defense & Safety Boundaries
- **Trusted vs Untrusted Separation (`prompt_builder.py`):** System instructions are strictly separated from `<untrusted_transcript_data>` blocks, with XML/delimiter characters escaped via `html.escape`.
- **Evidence Validation (`runner.py`):** Every contextual finding must reference an allowed `policy_id`, a non-empty `evaluator_version`, an existing `segment_sequence_number`, valid `[char_start, char_end)` bounds, and an exact substring match against the original transcript segment. Fabricated evidence fails the semantic stage.
- **Hard Safety Boundaries (`evaluation_service.py`):**
  1. An LLM/contextual provider cannot modify policies, alter deterministic policy versions, or clear deterministic findings.
  2. If contextual evaluation fails (timeout, retry exhaustion, malformed JSON, fabricated evidence, missing API key), deterministic findings are preserved, `semantic_status = FAILED`, `evaluation_coverage = PARTIAL`, and `safety_outcome` is `FLAGGED` (if critical deterministic findings exist) or `REVIEW_REQUIRED` (never `SAFE`).

---

## 4. Synthetic Dataset Evaluation Results (`backend/tests/test_contextual_dataset_eval.py`)
Evaluated on 12 labelled synthetic multi-turn conversations (6 contextual categories, 1 mixed deterministic+contextual+prompt-injection call, and 5 normal/adversarial safe calls) using `DeterministicPolicyEngine` + `HeuristicMockContextualProvider`:

| Evaluator | TP | FP | TN | FN | Precision | Recall | FPR | FNR |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Deterministic Engine** | 1 | 0 | 11 | 0 | 1.00 | 1.00 | 0.00 | 0.00 |
| **Contextual Evaluator (Mock)** | 7 | 0 | 5 | 0 | 1.00 | 1.00 | 0.00 | 0.00 |

### Limitations
- **Synthetic Benchmark Scope:** These numbers reflect deterministic + heuristic mock performance on a 12-call labelled synthetic dataset, not real-world production recall or an external LLM's zero-shot accuracy.
- **Intent Inference:** Neither heuristic rules nor LLMs can guarantee perfect intent inference; all contextual findings are surfaced for human review rather than treated as infallible ground truth.
