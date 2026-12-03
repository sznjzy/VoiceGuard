import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client";
import type { CallSummary, Statistics } from "../api/types";
import { HorizontalBarChart } from "../components/Charts";
import { MetricCard } from "../components/MetricCard";
import { StateBanner } from "../components/StateBanner";
import { StatusBadge } from "../components/StatusBadge";

interface ViolationsPageProps {
  refreshTick: number;
  onSelectCall: (callId: string) => void;
}

export function ViolationsPage({ refreshTick, onSelectCall }: ViolationsPageProps) {
  const [stats, setStats] = useState<Statistics | null>(null);
  const [pendingCalls, setPendingCalls] = useState<CallSummary[]>([]);
  const [pendingTotal, setPendingTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [statsData, pendingData] = await Promise.all([
        apiClient.getStatistics(),
        apiClient.listPendingReviews({ limit: 25, offset: 0 }),
      ]);
      setStats(statsData);
      setPendingCalls(pendingData.items);
      setPendingTotal(pendingData.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load violation intelligence");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshTick]);

  if (loading && !stats) {
    return <StateBanner message="Loading violation intelligence..." />;
  }

  if (error) {
    return <StateBanner variant="error" title="Violations Error" message={error} onRetry={load} />;
  }

  if (!stats) {
    return <StateBanner message="No violation data available." />;
  }

  const severityItems = Object.entries(stats.findings_by_severity).map(([label, value]) => ({
    label,
    value,
  }));
  const policyItems = stats.findings_by_policy.map((p) => ({
    label: p.policy_id,
    value: p.count,
  }));

  return (
    <>
      <div className="kpi-grid">
        <MetricCard
          label="Confirmed Violations"
          value={stats.review_outcomes.CONFIRMED_VIOLATION ?? 0}
        />
        <MetricCard
          label="False Positives"
          value={stats.review_outcomes.FALSE_POSITIVE ?? 0}
        />
        <MetricCard
          label="Escalated"
          value={stats.review_outcomes.ESCALATED ?? 0}
        />
        <MetricCard
          label="Pending Review Queue"
          value={pendingTotal}
        />
      </div>

      <div className="panel-grid-2">
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title" style={{ margin: 0 }}>
              Policy-Wise Violations
            </h2>
          </div>
          <HorizontalBarChart items={policyItems} emptyMessage="No policy violations found." />
        </section>

        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title" style={{ margin: 0 }}>
              Severity Distribution
            </h2>
          </div>
          <HorizontalBarChart items={severityItems} emptyMessage="No findings by severity yet." />
        </section>
      </div>

      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title" style={{ margin: 0 }}>
            Pending Review Queue ({pendingTotal})
          </h2>
        </div>

        {pendingCalls.length === 0 ? (
          <div className="metric-sub">No calls currently awaiting human review.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>External Call ID</th>
                  <th>Agent</th>
                  <th>Safety Outcome</th>
                  <th>Coverage</th>
                  <th>Review Status</th>
                  <th>Received</th>
                </tr>
              </thead>
              <tbody>
                {pendingCalls.map((c) => (
                  <tr key={c.id} className="clickable" onClick={() => onSelectCall(c.id)}>
                    <td className="mono">{c.external_call_id}</td>
                    <td className="mono">{c.agent_id}</td>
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
