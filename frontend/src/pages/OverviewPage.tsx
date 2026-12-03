import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client";
import type { ParsedMetrics, Statistics } from "../api/types";
import { HorizontalBarChart, ProcessingTrendChart } from "../components/Charts";
import { MetricCard } from "../components/MetricCard";
import { StateBanner } from "../components/StateBanner";

interface OverviewPageProps {
  refreshTick: number;
}

export function OverviewPage({ refreshTick }: OverviewPageProps) {
  const [stats, setStats] = useState<Statistics | null>(null);
  const [metrics, setMetrics] = useState<ParsedMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [statsData, metricsData] = await Promise.all([
        apiClient.getStatistics(),
        apiClient.getMetrics().catch(() => null),
      ]);
      setStats(statsData);
      setMetrics(metricsData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load operations overview");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshTick]);

  if (loading && !stats) {
    return <StateBanner message="Loading live operations statistics..." />;
  }

  if (error) {
    return <StateBanner variant="error" title="Overview Error" message={error} onRetry={load} />;
  }

  if (!stats) {
    return <StateBanner message="No statistics available." />;
  }

  const policyItems = stats.findings_by_policy.map((p) => ({
    label: p.policy_id,
    value: p.count,
  }));

  return (
    <>
      {stats.total_calls === 0 && (
        <StateBanner
          title="No Calls Ingested"
          message="0 calls ingested yet. Submit a call via POST /api/v1/calls to populate live safety analytics."
        />
      )}

      {stats.failed_evaluations > 0 && (
        <StateBanner
          variant="warning"
          title="Incomplete or Failed Evaluations Detected"
          message={`${stats.failed_evaluations} evaluation(s) failed or could not complete. Calls without full required evaluation are never marked SAFE.`}
        />
      )}

      <div className="kpi-grid">
        <MetricCard label="Total Calls" value={stats.total_calls} />
        <MetricCard label="Processed Calls" value={stats.processed_calls} />
        <MetricCard label="Safe Calls" value={stats.safe_calls} subtitle="Full coverage, 0 findings" />
        <MetricCard label="Flagged Calls" value={stats.flagged_calls} subtitle="Critical finding detected" />
        <MetricCard label="Review Required" value={stats.review_required_calls} />
        <MetricCard label="Failed Evaluations" value={stats.failed_evaluations} />
      </div>

      <div className="panel-grid-2">
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title" style={{ margin: 0 }}>
              Call Processing Trends
            </h2>
            <span className="metric-sub">Daily volume (Total / Safe / Flagged)</span>
          </div>
          <ProcessingTrendChart trends={stats.processing_trends} />
        </section>

        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title" style={{ margin: 0 }}>
              Violation Distribution by Policy
            </h2>
          </div>
          <HorizontalBarChart
            items={policyItems}
            emptyMessage="No policy violations recorded yet."
          />
        </section>
      </div>

      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title" style={{ margin: 0 }}>
            Queue Health &amp; Processing Latency
          </h2>
          <span className="metric-sub">Live from /metrics</span>
        </div>
        <div className="kpi-grid">
          <MetricCard
            label="Outbox Backlog"
            value={metrics?.outboxBacklog ?? "Unavailable"}
            subtitle="Unpublished PENDING events"
          />
          <MetricCard
            label="Queue Backlog"
            value={metrics?.queueBacklog ?? "Unavailable"}
            subtitle="Redis stream entries"
          />
          <MetricCard
            label="Pending PEL Messages"
            value={metrics?.pendingMessages ?? "Unavailable"}
            subtitle="In-flight or unacked"
          />
          <MetricCard
            label="Avg Worker Latency"
            value={
              metrics?.avgProcessingDurationMs !== null &&
              metrics?.avgProcessingDurationMs !== undefined
                ? `${metrics.avgProcessingDurationMs} ms`
                : "No samples"
            }
          />
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title" style={{ margin: 0 }}>
            Coverage &amp; Uncertainty Posture
          </h2>
        </div>
        <div className="metric-sub" style={{ fontSize: 12 }}>
          Deterministic policies verify explicit rules (PCI/PII, unauthorized guarantees, consent,
          transaction claims, explicit escalation) with reproducible character-offset evidence.
          Contextual AI evaluation complements deterministic rules for multi-turn nuance; neither
          guarantees zero missed violations.
        </div>
      </section>
    </>
  );
}
