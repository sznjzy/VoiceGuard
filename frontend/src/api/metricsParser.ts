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

export function parsePrometheusMetrics(text: string): ParsedMetrics {
  const lines = text.split(/\r?\n/);
  const durSum = sumMetricSamples(lines, "voiceguard_processing_duration_seconds_sum");
  const durCount = sumMetricSamples(lines, "voiceguard_processing_duration_seconds_count");
  const avgProcessingDurationMs =
    durSum !== null && durCount !== null && durCount > 0
      ? Math.round((durSum / durCount) * 1000 * 100) / 100
      : null;

  return {
    outboxBacklog: sumMetricSamples(lines, "voiceguard_outbox_backlog"),
    queueBacklog: sumMetricSamples(lines, "voiceguard_queue_backlog"),
    pendingMessages: sumMetricSamples(lines, "voiceguard_pending_messages"),
    dlqDepth: sumMetricSamples(lines, "voiceguard_dlq_depth"),
    processingSuccessTotal: sumMetricSamples(lines, "voiceguard_processing_success_total"),
    processingFailureTotal: sumMetricSamples(lines, "voiceguard_processing_failure_total"),
    processingRetryTotal: sumMetricSamples(lines, "voiceguard_processing_retry_total"),
    dlqTotal: sumMetricSamples(lines, "voiceguard_dlq_total"),
    avgProcessingDurationMs,
  };
}
