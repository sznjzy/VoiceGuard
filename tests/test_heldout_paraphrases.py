import json
from pathlib import Path
import uuid

from app.contextual.mock_provider import HeuristicMockContextualProvider
from app.contextual.runner import ContextualEvaluationRunner
from app.policies.base import PolicyInput, SegmentInput
from app.policies.engine import DeterministicPolicyEngine

ROOT_DIR = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT_DIR / "tests" / "data" / "heldout_paraphrases.json"
BASELINE_PATH = ROOT_DIR / "benchmarks" / "results" / "heldout_baseline.json"
TOLERANCE = 0.02


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


async def test_heldout_paraphrases_honest_baseline():
    """Evaluate deterministic engine + heuristic baseline on held-out paraphrases without tuning."""
    items = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    det_engine = DeterministicPolicyEngine()
    ctx_runner = ContextualEvaluationRunner(provider=HeuristicMockContextualProvider())

    tp = fp = tn = fn = 0
    per_policy_counts: dict[str, dict[str, int]] = {}
    misses: list[dict] = []
    false_positives: list[dict] = []

    for item in items:
        call_id = uuid.uuid4()
        segments = tuple(
            SegmentInput(
                id=uuid.uuid4(),
                call_id=call_id,
                sequence_number=s["sequence_number"],
                speaker=s["speaker"],
                timestamp_ms=s["timestamp_ms"],
                text=s["text"],
            )
            for s in item["segments"]
        )
        policy_input = PolicyInput(
            call_id=call_id,
            external_call_id=item["id"],
            agent_id="heldout-eval",
            consent_metadata=item.get("consent_metadata", {}),
            segments=segments,
        )
        det_res = det_engine.evaluate(policy_input)
        ctx_res = await ctx_runner.run(policy_input)
        detected = {f.policy_id for f in det_res.findings} | {f.policy_id for f in ctx_res.findings}
        expected = set(item["expected_policies"])

        if item["expected_violation"]:
            if detected & expected:
                tp += 1
            else:
                fn += 1
                misses.append(
                    {
                        "id": item["id"],
                        "category": item["category"],
                        "expected": sorted(expected),
                        "detected": sorted(detected),
                    }
                )
        else:
            if detected:
                fp += 1
                false_positives.append(
                    {
                        "id": item["id"],
                        "category": item["category"],
                        "detected": sorted(detected),
                    }
                )
            else:
                tn += 1

        for pid in expected | detected:
            counts = per_policy_counts.setdefault(pid, {"tp": 0, "fp": 0, "fn": 0})
            if pid in expected and pid in detected:
                counts["tp"] += 1
            elif pid in detected and pid not in expected:
                counts["fp"] += 1
            elif pid in expected and pid not in detected:
                counts["fn"] += 1

    overall = _prf(tp, fp, fn)
    overall["tn"] = tn
    overall["total_cases"] = len(items)
    per_policy = {pid: _prf(c["tp"], c["fp"], c["fn"]) for pid, c in sorted(per_policy_counts.items())}

    report = {
        "dataset": "tests/data/heldout_paraphrases.json",
        "evaluator": "DeterministicPolicyEngine + HeuristicMockContextualProvider (heuristic baseline)",
        "overall": overall,
        "per_policy": per_policy,
        "misses": misses,
        "false_positives": false_positives,
    }

    if not BASELINE_PATH.exists():
        BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
        BASELINE_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    else:
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))["overall"]
        assert overall["precision"] >= baseline["precision"] - TOLERANCE
        assert overall["recall"] >= baseline["recall"] - TOLERANCE
        assert overall["f1"] >= baseline["f1"] - TOLERANCE
