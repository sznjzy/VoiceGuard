import { useState, type FormEvent } from "react";
import type { HumanReviewDecision, ReviewCreateRequest } from "../api/types";
import { StateBanner } from "./StateBanner";

interface ReviewFormProps {
  currentVersion: number;
  onSubmit: (payload: ReviewCreateRequest) => Promise<void>;
}

const DECISIONS: { value: HumanReviewDecision; label: string }[] = [
  { value: "CONFIRMED_VIOLATION", label: "Confirmed Violation" },
  { value: "FALSE_POSITIVE", label: "False Positive" },
  { value: "ESCALATED", label: "Escalated" },
  { value: "REVIEW_REQUIRED", label: "Review Required" },
];

export function ReviewForm({ currentVersion, onSubmit }: ReviewFormProps) {
  const [reviewerId, setReviewerId] = useState("ops-reviewer");
  const [decision, setDecision] = useState<HumanReviewDecision>("CONFIRMED_VIOLATION");
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const canSubmit = reviewerId.trim().length > 0 && reason.trim().length > 0 && !submitting;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    setSubmitting(true);
    setError(null);
    setSuccessMsg(null);
    try {
      await onSubmit({
        reviewer_id: reviewerId.trim(),
        decision,
        reason: reason.trim(),
        expected_version: currentVersion,
      });
      setReason("");
      setSuccessMsg("Review decision recorded.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit review");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {error && <StateBanner variant="error" title="Review Error" message={error} />}
      {successMsg && <StateBanner variant="info" message={successMsg} />}

      <div className="field">
        <label htmlFor="reviewer-id-input">Reviewer Identifier</label>
        <input
          id="reviewer-id-input"
          className="input"
          value={reviewerId}
          onChange={(e) => setReviewerId(e.target.value)}
          placeholder="e.g. alice@voiceguard"
        />
      </div>

      <div className="field">
        <label htmlFor="review-decision-select">Decision</label>
        <select
          id="review-decision-select"
          className="select"
          value={decision}
          onChange={(e) => setDecision(e.target.value as HumanReviewDecision)}
        >
          {DECISIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          ))}
        </select>
      </div>

      <div className="field">
        <label htmlFor="review-reason-input">Reason (Required)</label>
        <textarea
          id="review-reason-input"
          className="textarea"
          rows={3}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Document the evidence-based rationale for this decision..."
        />
      </div>

      <button type="submit" className="btn btn-primary" disabled={!canSubmit}>
        {submitting ? "Submitting..." : "Submit Review Decision"}
      </button>
    </form>
  );
}
