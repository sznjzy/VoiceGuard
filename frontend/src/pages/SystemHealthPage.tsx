import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client";
import type { HealthReady, ParsedMetrics } from "../api/types";
import { MetricCard } from "../components/MetricCard";
import { StateBanner } from "../components/StateBanner";
import { StatusBadge } from "../components/StatusBadge";

interface SystemHealthPageProps {
  refreshTick: number;
}

export function SystemHealthPage({ refreshTick }: SystemHealthPageProps) {
  const [health, setHealth] = useState<HealthReady | null>(null);
  const [metrics, setMetrics] = useState<ParsedMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [h, m] = await Promise.all([
        apiClient.getHealthReady(),
        apiClient.getMetrics(),
      ]);
      setHealth(h);
      setMetrics(m);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load system health");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshTick]);

  if (loading && !health && !metrics) {
    return <StateBanner message="Loading system health and Prometheus metrics..." />;
  }

  if (error) {
    return <StateBanner variant="error" title="Health Error" message={error} onRetry={load} />;
  }

  const totalProcessed =
    (metrics?.processingSuccessTotal ?? 0) + (metrics?.processingFailureTotal ?? 0);
  const errorRate =
    totalProcessed > 0 && metrics?.processingFailureTotal !== null
      ? `${((metrics!.processingFailureTotal / totalProcessed) * 100).toFixed(2)}%`
      : "0.00%";

  return (
    <>
      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title" style={{ margin: 0 }}>
            Dependency Readiness (/health/ready)
          </h2>
          <StatusBadge value={health?.status === "ready" ? "COMPLETED" : "FAILED"} />
        </div>
        <div className="kpi-grid">
          <MetricCard label="PostgreSQL" value={health?.checks.database ?? "unknown"} />
          <MetricCard label="Redis Streams" value={health?.checks.redis ?? "unknown"} />
          <MetricCard
            label="API HTTP Requests"
            value={metrics?.httpRequestsTotal ?? 0}
            subtitle={
              metrics?.avgIngestionDurationMs !== null &&
              metrics?.avgIngestionDurationMs !== undefined
                ? `Avg ingestion: ${metrics.avgIngestionDurationMs} ms`
                : "No ingestion samples yet"
            }
          />
          <MetricCard
            label="LLM / Contextual Latency"
            value={
              metrics?.avgLlmDurationMs !== null && metrics?.avgLlmDurationMs !== undefined
                ? `${metrics.avgLlmDurationMs} ms`
                : "No samples"
            }
            subtitle={`Requests: ${metrics?.llmRequestsTotal ?? 0}`}
          />
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title" style={{ margin: 0 }}>
            Worker &amp; Queue Telemetry (/metrics)
          </h2>
        </div>
        <div className="kpi-grid">
          <MetricCard label="Outbox Backlog" value={metrics?.outboxBacklog ?? 0} />
          <MetricCard label="Queue Backlog" value={metrics?.queueBacklog ?? 0} />
          <MetricCard label="Pending Messages (PEL)" value={metrics?.pendingMessages ?? 0} />
          <MetricCard label="Dead-Letter Queue Depth" value={metrics?.dlqDepth ?? 0} />
          <MetricCard label="Retry Count" value={metrics?.processingRetryTotal ?? 0} />
          <MetricCard label="Worker Error Rate" value={errorRate} />
          <MetricCard
            label="Avg Worker Latency"
            value={
              metrics?.avgProcessingDurationMs !== null &&
              metrics?.avgProcessingDurationMs !== undefined
                ? `${metrics.avgProcessingDurationMs} ms`
                : "No samples"
            }
          />
          <MetricCard label="DLQ Routed Total" value={metrics?.dlqTotal ?? 0} />
        </div>
      </section>
    </>
  );
}
