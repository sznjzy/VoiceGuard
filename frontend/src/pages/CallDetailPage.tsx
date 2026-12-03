import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client";
import type { CallDetail, ReviewCreateRequest } from "../api/types";
import { FindingsPanel } from "../components/FindingsPanel";
import { ReviewForm } from "../components/ReviewForm";
import { StateBanner } from "../components/StateBanner";
import { StatusBadge } from "../components/StatusBadge";
import { TranscriptViewer } from "../components/TranscriptViewer";

interface CallDetailPageProps {
  callId: string;
  refreshTick: number;
  onBack: () => void;
}

export function CallDetailPage({ callId, refreshTick, onBack }: CallDetailPageProps) {
  const [detail, setDetail] = useState<CallDetail | null>(null);
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.getCallDetail(callId);
      setDetail(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load call detail");
    } finally {
      setLoading(false);
    }
  }, [callId]);

  useEffect(() => {
    void load();
  }, [load, refreshTick]);

  async function handleReviewSubmit(payload: ReviewCreateRequest) {
    await apiClient.submitReview(callId, payload);
    await load();
  }

  if (loading && !detail) {
    return <StateBanner message="Loading call investigation workbench..." />;
  }

  if (error) {
    return (
      <>
        <button type="button" className="btn" onClick={onBack} style={{ alignSelf: "flex-start" }}>
          Back to Calls
        </button>
        <StateBanner variant="error" title="Call Detail Error" message={error} onRetry={load} />
      </>
    );
  }

  if (!detail) {
    return <StateBanner message="Call not found." />;
  }

  const ev = detail.latest_evaluation;

  return (
    <>
      <div className="panel-header">
        <button type="button" className="btn" onClick={onBack}>
          Back to Calls
        </button>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <StatusBadge value={detail.processing_status} />
          <StatusBadge value={ev?.safety_outcome ?? "PENDING"} />
          <StatusBadge value={detail.review_status} />
        </div>
      </div>

      <section className="panel">
        <div className="panel-header">
          <span className="mono" style={{ fontWeight: 700 }}>
            {detail.external_call_id}
          </span>
          <span className="mono metric-sub">
            Agent: {detail.agent_id} · Source: {detail.source_id} · Version: v{detail.version}
          </span>
        </div>
        {ev && (
          <div className="metric-sub mono">
            Coverage: {ev.evaluation_coverage} · Semantic: {ev.semantic_status}
            {ev.semantic_provider ? ` (${ev.semantic_provider} / ${ev.semantic_model ?? "-"} v${ev.semantic_evaluator_version ?? "-"})` : ""}
            {ev.semantic_failure_reason ? ` · Semantic Error: ${ev.semantic_failure_reason}` : ""}
          </div>
        )}
      </section>

      <div className="workbench-grid">
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title" style={{ margin: 0 }}>
              Transcript ({detail.segments.length} segments)
            </h2>
          </div>
          <TranscriptViewer
            segments={detail.segments}
            findings={detail.findings}
            selectedFindingId={selectedFindingId}
            onSelectFinding={setSelectedFindingId}
          />
        </section>

        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title" style={{ margin: 0 }}>
                Safety Findings ({detail.findings.length})
              </h2>
            </div>
            <FindingsPanel
              findings={detail.findings}
              selectedFindingId={selectedFindingId}
              onSelectFinding={setSelectedFindingId}
            />
          </section>

          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title" style={{ margin: 0 }}>
                Submit Human Review
              </h2>
            </div>
            <ReviewForm currentVersion={detail.version} onSubmit={handleReviewSubmit} />
          </section>

          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title" style={{ margin: 0 }}>
                Human Review History ({detail.reviews.length})
              </h2>
            </div>
            {detail.reviews.length === 0 ? (
              <div className="metric-sub">No human reviews recorded yet.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {detail.reviews.map((r) => (
                  <div key={r.id} className="segment-card">
                    <div className="panel-header" style={{ marginBottom: 4 }}>
                      <span className="mono">{r.reviewer_id}</span>
                      <StatusBadge value={r.decision} />
                    </div>
                    <div style={{ fontSize: 13, marginBottom: 4 }}>{r.reason}</div>
                    <div className="mono metric-sub">
                      Prev Outcome: {r.previous_automated_outcome} · {new Date(r.created_at).toLocaleString()}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </>
  );
}
