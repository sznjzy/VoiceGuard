import { useCallback, useEffect, useState, type FormEvent } from "react";
import { apiClient } from "../api/client";
import type { CallSummary } from "../api/types";
import { StateBanner } from "../components/StateBanner";
import { StatusBadge } from "../components/StatusBadge";

interface CallsPageProps {
  refreshTick: number;
  onSelectCall: (callId: string) => void;
}

const PAGE_SIZE = 20;

export function CallsPage({ refreshTick, onSelectCall }: CallsPageProps) {
  const [calls, setCalls] = useState<CallSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);

  const [agentQuery, setAgentQuery] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [safetyOutcome, setSafetyOutcome] = useState("");
  const [processingStatus, setProcessingStatus] = useState("");
  const [reviewStatus, setReviewStatus] = useState("");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.listCalls({
        limit: PAGE_SIZE,
        offset,
        agent_id: agentQuery.trim() || undefined,
        safety_outcome: safetyOutcome || undefined,
        processing_status: processingStatus || undefined,
        review_status: reviewStatus || undefined,
      });
      setCalls(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load calls");
    } finally {
      setLoading(false);
    }
  }, [offset, agentQuery, safetyOutcome, processingStatus, reviewStatus]);

  useEffect(() => {
    void load();
  }, [load, refreshTick]);

  function handleSearchSubmit(e: FormEvent) {
    e.preventDefault();
    setOffset(0);
    setAgentQuery(searchTerm);
  }

  return (
    <>
      <section className="panel">
        <form className="filters-bar" onSubmit={handleSearchSubmit}>
          <div className="field">
            <label htmlFor="agent-search-input">Agent ID</label>
            <input
              id="agent-search-input"
              className="input"
              placeholder="Filter by agent_id..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="outcome-filter">Safety Outcome</label>
            <select
              id="outcome-filter"
              className="select"
              value={safetyOutcome}
              onChange={(e) => {
                setOffset(0);
                setSafetyOutcome(e.target.value);
              }}
            >
              <option value="">All</option>
              <option value="SAFE">SAFE</option>
              <option value="FLAGGED">FLAGGED</option>
              <option value="REVIEW_REQUIRED">REVIEW_REQUIRED</option>
              <option value="FAILED">FAILED</option>
            </select>
          </div>

          <div className="field">
            <label htmlFor="processing-filter">Processing Status</label>
            <select
              id="processing-filter"
              className="select"
              value={processingStatus}
              onChange={(e) => {
                setOffset(0);
                setProcessingStatus(e.target.value);
              }}
            >
              <option value="">All</option>
              <option value="PENDING">PENDING</option>
              <option value="PROCESSING">PROCESSING</option>
              <option value="COMPLETED">COMPLETED</option>
              <option value="FAILED">FAILED</option>
            </select>
          </div>

          <div className="field">
            <label htmlFor="review-filter">Review Status</label>
            <select
              id="review-filter"
              className="select"
              value={reviewStatus}
              onChange={(e) => {
                setOffset(0);
                setReviewStatus(e.target.value);
              }}
            >
              <option value="">All</option>
              <option value="UNREVIEWED">UNREVIEWED</option>
              <option value="CONFIRMED_VIOLATION">CONFIRMED_VIOLATION</option>
              <option value="FALSE_POSITIVE">FALSE_POSITIVE</option>
              <option value="ESCALATED">ESCALATED</option>
              <option value="REVIEW_REQUIRED">REVIEW_REQUIRED</option>
            </select>
          </div>

          <button type="submit" className="btn btn-primary">
            Search
          </button>
        </form>
      </section>

      {error && <StateBanner variant="error" title="Calls Error" message={error} onRetry={load} />}

      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title" style={{ margin: 0 }}>
            Calls ({total})
          </h2>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button
              type="button"
              className="btn"
              disabled={offset === 0 || loading}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              Previous
            </button>
            <span className="mono metric-sub">
              {total === 0 ? "0" : `${offset + 1}-${Math.min(offset + PAGE_SIZE, total)}`} of {total}
            </span>
            <button
              type="button"
              className="btn"
              disabled={offset + PAGE_SIZE >= total || loading}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        </div>

        {loading && calls.length === 0 ? (
          <StateBanner message="Loading calls..." />
        ) : calls.length === 0 ? (
          <div className="metric-sub">No calls match the selected filters.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>External Call ID</th>
                  <th>Agent</th>
                  <th>Processing</th>
                  <th>Safety Outcome</th>
                  <th>Coverage</th>
                  <th>Review Status</th>
                  <th>Received</th>
                </tr>
              </thead>
              <tbody>
                {calls.map((c) => (
                  <tr key={c.id} className="clickable" onClick={() => onSelectCall(c.id)}>
                    <td className="mono">{c.external_call_id}</td>
                    <td className="mono">{c.agent_id}</td>
                    <td>
                      <StatusBadge value={c.processing_status} />
                    </td>
                    <td>
                      <StatusBadge value={c.safety_outcome} />
                    </td>
                    <td>
                      <StatusBadge value={c.evaluation_coverage} />
                    </td>
                    <td>
                      <StatusBadge value={c.review_status} />
                    </td>
                    <td className="mono">{new Date(c.received_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
