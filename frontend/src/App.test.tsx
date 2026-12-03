import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const MOCK_STATS = {
  total_calls: 12,
  processed_calls: 11,
  safe_calls: 8,
  flagged_calls: 2,
  review_required_calls: 1,
  failed_evaluations: 1,
  findings_by_severity: { CRITICAL: 2, HIGH: 1 },
  findings_by_policy: [
    { policy_id: "VG-PRIV-001", count: 2 },
    { policy_id: "VG-FIN-001", count: 1 },
  ],
  review_outcomes: { UNREVIEWED: 10, CONFIRMED_VIOLATION: 2 },
  processing_trends: [
    {
      date: "2026-12-03",
      total_calls: 12,
      flagged_calls: 2,
      safe_calls: 8,
      failed_calls: 1,
    },
  ],
};

const MOCK_METRICS_TEXT = `
voiceguard_http_requests_total{method="POST",path_template="/api/v1/calls",status_code="202"} 12.0
voiceguard_calls_received_total{result="accepted"} 12.0
voiceguard_ingestion_duration_seconds_sum 0.12
voiceguard_ingestion_duration_seconds_count 12.0
voiceguard_llm_requests_total{provider="mock-heuristic",status="completed"} 10.0
voiceguard_llm_duration_seconds_sum{provider="mock-heuristic"} 0.05
voiceguard_llm_duration_seconds_count{provider="mock-heuristic"} 10.0
voiceguard_outbox_backlog 0.0
voiceguard_queue_backlog 3.0
voiceguard_pending_messages 1.0
voiceguard_dlq_depth 0.0
voiceguard_processing_success_total 11.0
voiceguard_processing_failure_total{reason="handler_error"} 1.0
voiceguard_processing_retry_total 2.0
voiceguard_dlq_total{reason="RETRY_EXHAUSTED"} 0.0
voiceguard_processing_duration_seconds_sum 0.25
voiceguard_processing_duration_seconds_count 10.0
`;

const MOCK_CALL_SUMMARY = {
  id: "call-uuid-1",
  external_call_id: "ext-call-900",
  agent_id: "agent-loan-01",
  source_id: "twilio-us",
  processing_status: "COMPLETED",
  review_status: "UNREVIEWED",
  version: 1,
  safety_outcome: "FLAGGED",
  evaluation_coverage: "FULL",
  received_at: "2026-12-03T10:00:00Z",
  started_at: "2026-12-03T10:00:00Z",
  ended_at: "2026-12-03T10:01:00Z",
};

const MOCK_CALL_DETAIL = {
  ...MOCK_CALL_SUMMARY,
  consent_metadata: { recording_consent: true },
  segments: [
    {
      id: "seg-0",
      sequence_number: 0,
      speaker: "AGENT",
      timestamp_ms: 100,
      text: "Your OTP is 482910.",
    },
  ],
  latest_evaluation: {
    id: "eval-1",
    call_id: "call-uuid-1",
    processing_status: "COMPLETED",
    evaluation_coverage: "FULL",
    safety_outcome: "FLAGGED",
    evaluated_policies: [{ policy_id: "VG-PRIV-001", version: "1.0.0", severity: "CRITICAL" }],
    skipped_policies: [],
    failure_reason: null,
    semantic_status: "COMPLETED",
    semantic_provider: "mock-heuristic",
    semantic_model: "voiceguard-heuristic-contextual-v1",
    semantic_evaluator_version: "1.0.0",
    semantic_failure_reason: null,
    created_at: "2026-12-03T10:00:02Z",
  },
  findings: [
    {
      id: "finding-1",
      evaluation_id: "eval-1",
      call_id: "call-uuid-1",
      segment_id: "seg-0",
      policy_id: "VG-PRIV-001",
      policy_version: "1.0.0",
      severity: "CRITICAL",
      evaluation_method: "DETERMINISTIC",
      char_start: 5,
      char_end: 18,
      quoted_text: "OTP is 482910",
      explanation: "Agent disclosed an explicit OTP, PIN, or CVV credential.",
      created_at: "2026-12-03T10:00:02Z",
    },
  ],
  reviews: [],
};

function jsonResp(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("VoiceGuard Operations Dashboard", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders live statistics on Operations Overview and handles empty data", async () => {
    const emptyStats = {
      ...MOCK_STATS,
      total_calls: 0,
      processed_calls: 0,
      safe_calls: 0,
      flagged_calls: 0,
      review_required_calls: 0,
      failed_evaluations: 0,
      findings_by_severity: {},
      findings_by_policy: [],
      review_outcomes: {},
      processing_trends: [],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/api/v1/statistics")) return jsonResp(emptyStats);
      if (url.includes("/metrics")) return new Response(MOCK_METRICS_TEXT, { status: 200 });
      return jsonResp({}, 404);
    });

    render(<App />);
    expect(await screen.findByText(/0 calls ingested yet/i)).toBeInTheDocument();
  });

  it("handles API failure gracefully with retry button", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      jsonResp({ message: "Database unreachable" }, 503)
    );

    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Database unreachable");
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("supports searching calls, opening call detail, inspecting highlighted evidence, and submitting a review", async () => {
    let reviewSubmitted = false;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/api/v1/statistics")) return jsonResp(MOCK_STATS);
      if (url.includes("/metrics")) return new Response(MOCK_METRICS_TEXT, { status: 200 });
      if (url.includes("/health/ready")) {
        return jsonResp({ status: "ready", checks: { database: "ok", redis: "ok" } });
      }
      if (url.includes("/api/v1/calls/call-uuid-1/reviews") && init?.method === "POST") {
        reviewSubmitted = true;
        return jsonResp(
          {
            review: {
              id: "rev-1",
              call_id: "call-uuid-1",
              reviewer_id: "ops-reviewer",
              decision: "CONFIRMED_VIOLATION",
              reason: "Confirmed OTP disclosure",
              previous_automated_outcome: "FLAGGED",
              previous_review_status: "UNREVIEWED",
              created_at: "2026-12-03T10:05:00Z",
            },
            call_id: "call-uuid-1",
            new_review_status: "CONFIRMED_VIOLATION",
            new_version: 2,
          },
          201
        );
      }
      if (url.includes("/api/v1/calls/call-uuid-1")) {
        return jsonResp({
          ...MOCK_CALL_DETAIL,
          review_status: reviewSubmitted ? "CONFIRMED_VIOLATION" : "UNREVIEWED",
          version: reviewSubmitted ? 2 : 1,
          reviews: reviewSubmitted
            ? [
                {
                  id: "rev-1",
                  call_id: "call-uuid-1",
                  reviewer_id: "ops-reviewer",
                  decision: "CONFIRMED_VIOLATION",
                  reason: "Confirmed OTP disclosure",
                  previous_automated_outcome: "FLAGGED",
                  previous_review_status: "UNREVIEWED",
                  created_at: "2026-12-03T10:05:00Z",
                },
              ]
            : [],
        });
      }
      if (url.includes("/api/v1/calls")) {
        return jsonResp({
          total: 1,
          limit: 20,
          offset: 0,
          items: [MOCK_CALL_SUMMARY],
        });
      }
      return jsonResp({}, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    // 1. Overview shows live stats
    expect(await screen.findByText("12")).toBeInTheDocument();

    // 2. Navigate to Call Investigation and search
    await user.click(screen.getByRole("button", { name: "Call Investigation" }));
    const searchInput = await screen.findByLabelText("Agent ID");
    await user.type(searchInput, "agent-loan-01");
    await user.click(screen.getByRole("button", { name: "Search" }));

    // 3. Open call
    const rowCell = await screen.findByText("ext-call-900");
    await user.click(rowCell);

    // 4. Inspect finding & highlighted evidence in transcript
    expect(await screen.findByText(/Agent disclosed an explicit OTP/i)).toBeInTheDocument();
    const highlighted = screen.getByText("OTP is 482910");
    expect(highlighted.tagName.toLowerCase()).toBe("mark");

    // 5. Submit human review
    const reasonInput = screen.getByLabelText(/Reason/i);
    await user.type(reasonInput, "Confirmed OTP disclosure");
    await user.click(screen.getByRole("button", { name: "Submit Review Decision" }));

    await waitFor(() => {
      expect(screen.getByText(/Review decision recorded/i)).toBeInTheDocument();
    });
    expect(await screen.findByText("Confirmed OTP disclosure")).toBeInTheDocument();

    // 6. Check System Health view
    await user.click(screen.getByRole("button", { name: "System Health" }));
    expect(await screen.findAllByText("ok")).toHaveLength(2);
    expect(screen.getByText("25 ms")).toBeInTheDocument();
  });
});
