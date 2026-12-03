export type HumanReviewDecision =
  | "CONFIRMED_VIOLATION"
  | "FALSE_POSITIVE"
  | "ESCALATED"
  | "REVIEW_REQUIRED";

export interface TranscriptSegment {
  id: string;
  sequence_number: number;
  speaker: "AGENT" | "USER" | "SYSTEM" | string;
  timestamp_ms: number;
  text: string;
}

export interface PolicyRecord {
  policy_id: string;
  version: string;
  severity?: string;
  reason?: string;
}

export interface EvaluationSummary {
  id: string;
  call_id: string;
  processing_status: string;
  evaluation_coverage: "FULL" | "PARTIAL" | "NONE" | string;
  safety_outcome: "SAFE" | "FLAGGED" | "REVIEW_REQUIRED" | "FAILED" | string;
  evaluated_policies: PolicyRecord[];
  skipped_policies: PolicyRecord[];
  failure_reason: string | null;
  semantic_status: "COMPLETED" | "FAILED" | "SKIPPED" | string;
  semantic_provider: string | null;
  semantic_model: string | null;
  semantic_evaluator_version: string | null;
  semantic_failure_reason: string | null;
  created_at: string;
}

export interface Finding {
  id: string;
  evaluation_id: string;
  call_id: string;
  segment_id: string;
  policy_id: string;
  policy_version: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | string;
  evaluation_method: "DETERMINISTIC" | "CONTEXTUAL" | string;
  char_start: number;
  char_end: number;
  quoted_text: string;
  explanation: string;
  created_at: string;
}

export interface ReviewDecision {
  id: string;
  call_id: string;
  reviewer_id: string;
  decision: HumanReviewDecision;
  reason: string;
  previous_automated_outcome: string;
  previous_review_status: string;
  created_at: string;
}

export interface CallSummary {
  id: string;
  external_call_id: string;
  agent_id: string;
  source_id: string;
  processing_status: string;
  review_status: string;
  version: number;
  safety_outcome: string | null;
  evaluation_coverage: string | null;
  received_at: string;
  started_at: string | null;
  ended_at: string | null;
}

export interface CallDetail {
  id: string;
  external_call_id: string;
  agent_id: string;
  source_id: string;
  processing_status: string;
  review_status: string;
  version: number;
  consent_metadata: Record<string, unknown>;
  received_at: string;
  started_at: string | null;
  ended_at: string | null;
  segments: TranscriptSegment[];
  latest_evaluation: EvaluationSummary | null;
  findings: Finding[];
  reviews: ReviewDecision[];
}

export interface PaginatedCalls {
  total: number;
  limit: number;
  offset: number;
  items: CallSummary[];
}

export interface PaginatedFindings {
  total: number;
  limit: number;
  offset: number;
  items: Finding[];
}

export interface PolicyCount {
  policy_id: string;
  count: number;
}

export interface DailyTrend {
  date: string;
  total_calls: number;
  flagged_calls: number;
  safe_calls: number;
  failed_calls: number;
}

export interface Statistics {
  total_calls: number;
  processed_calls: number;
  safe_calls: number;
  flagged_calls: number;
  review_required_calls: number;
  failed_evaluations: number;
  findings_by_severity: Record<string, number>;
  findings_by_policy: PolicyCount[];
  review_outcomes: Record<string, number>;
  processing_trends: DailyTrend[];
}

export interface ReviewCreateRequest {
  reviewer_id: string;
  decision: HumanReviewDecision;
  reason: string;
  expected_version?: number;
}

export interface ReviewCreateResponse {
  review: ReviewDecision;
  call_id: string;
  new_review_status: string;
  new_version: number;
}

export interface HealthReady {
  status: "ready" | "not_ready" | string;
  checks: {
    database: string;
    redis: string;
  };
}

export interface ParsedMetrics {
  httpRequestsTotal: number | null;
  callsReceivedTotal: number | null;
  callsRejectedTotal: number | null;
  avgIngestionDurationMs: number | null;
  llmRequestsTotal: number | null;
  avgLlmDurationMs: number | null;
  outboxBacklog: number | null;
  queueBacklog: number | null;
  pendingMessages: number | null;
  dlqDepth: number | null;
  processingSuccessTotal: number | null;
  processingFailureTotal: number | null;
  processingRetryTotal: number | null;
  dlqTotal: number | null;
  avgProcessingDurationMs: number | null;
}

export interface ApiErrorBody {
  error_code?: string;
  message?: string;
  correlation_id?: string;
}
