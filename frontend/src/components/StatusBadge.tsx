interface StatusBadgeProps {
  value: string | null | undefined;
}

const VARIANT_MAP: Record<string, string> = {
  SAFE: "badge-safe",
  COMPLETED: "badge-safe",
  FULL: "badge-safe",
  CONFIRMED_VIOLATION: "badge-flagged",
  FLAGGED: "badge-flagged",
  CRITICAL: "badge-critical",
  REVIEW_REQUIRED: "badge-review",
  PARTIAL: "badge-review",
  HIGH: "badge-high",
  ESCALATED: "badge-review",
  FAILED: "badge-failed",
  NONE: "badge-failed",
  FALSE_POSITIVE: "badge-neutral",
  UNREVIEWED: "badge-neutral",
  PENDING: "badge-neutral",
  PROCESSING: "badge-neutral",
  MEDIUM: "badge-medium",
  LOW: "badge-low",
};

export function StatusBadge({ value }: StatusBadgeProps) {
  const label = value ?? "UNKNOWN";
  const cls = VARIANT_MAP[label] ?? "badge-neutral";
  return <span className={`badge ${cls}`}>{label}</span>;
}
