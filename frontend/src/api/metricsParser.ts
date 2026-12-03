import type { ParsedMetrics } from "./types";

function sumMetricSamples(lines: string[], metricName: string): number | null {
  let found = false;
  let total = 0;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    if (line.startsWith(`${metricName} `) || line.startsWith(`${metricName}{`)) {
      const parts = line.split(/\s+/);
      const val = Number(parts[parts.length - 1]);
      if (Number.isFinite(val)) {
        total += val;
        found = true;
      }
    }
  }
  return found ? total : null;
}

function avgHistogramMs(lines: string[], baseMetric: string): number | null {
  const sum = sumMetricSamples(lines, `${baseMetric}_sum`);
  const count = sumMetricSamples(lines, `${baseMetric}_count`);
  if (sum === null || count === null || count <= 0) {
    return null;
  }
  return Math.round((sum / count) * 1000 * 100) / 100;
}

export function parsePrometheusMetrics(text: string): ParsedMetrics {
  const lines = text.split(/\r?\n/);
  return {
    httpRequestsTotal: sumMetricSamples(lines, "voiceguard_http_requests_total"),
    callsReceivedTotal: sumMetricSamples(lines, "voiceguard_calls_received_total"),
    callsRejectedTotal: sumMetricSamples(lines, "voiceguard_calls_rejected_total"),
    avgIngestionDurationMs: avgHistogramMs(lines, "voiceguard_ingestion_duration_seconds"),
    llmRequestsTotal: sumMetricSamples(lines, "voiceguard_llm_requests_total"),
    avgLlmDurationMs: avgHistogramMs(lines, "voiceguard_llm_duration_seconds"),
    outboxBacklog: sumMetricSamples(lines, "voiceguard_outbox_backlog"),
    queueBacklog: sumMetricSamples(lines, "voiceguard_queue_backlog"),
    pendingMessages: sumMetricSamples(lines, "voiceguard_pending_messages"),
    dlqDepth: sumMetricSamples(lines, "voiceguard_dlq_depth"),
    processingSuccessTotal: sumMetricSamples(lines, "voiceguard_processing_success_total"),
    processingFailureTotal: sumMetricSamples(lines, "voiceguard_processing_failure_total"),
    processingRetryTotal: sumMetricSamples(lines, "voiceguard_processing_retry_total"),
    dlqTotal: sumMetricSamples(lines, "voiceguard_dlq_total"),
    avgProcessingDurationMs: avgHistogramMs(lines, "voiceguard_processing_duration_seconds"),
  };
}
