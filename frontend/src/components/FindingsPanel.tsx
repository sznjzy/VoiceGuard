import type { Finding } from "../api/types";
import { StatusBadge } from "./StatusBadge";

interface FindingsPanelProps {
  findings: Finding[];
  selectedFindingId: string | null;
  onSelectFinding: (findingId: string) => void;
}

export function FindingsPanel({
  findings,
  selectedFindingId,
  onSelectFinding,
}: FindingsPanelProps) {
  if (findings.length === 0) {
    return <div className="metric-sub">No safety findings recorded for this call.</div>;
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {findings.map((f) => {
        const selected = f.id === selectedFindingId;
        return (
          <div
            key={f.id}
            className="segment-card"
            onClick={() => onSelectFinding(f.id)}
            style={{
              cursor: "pointer",
              borderColor: selected ? "var(--accent-primary)" : undefined,
            }}
          >
            <div className="panel-header" style={{ marginBottom: 6 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <span className="mono" style={{ fontWeight: 600 }}>
                  {f.policy_id}
                </span>
                <span className="mono metric-sub">v{f.policy_version}</span>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <StatusBadge value={f.evaluation_method} />
                <StatusBadge value={f.severity} />
              </div>
            </div>
            <div style={{ fontSize: 13, marginBottom: 6 }}>{f.explanation}</div>
            <div className="mono metric-sub">
              Evidence [{f.char_start}:{f.char_end}]: &ldquo;{f.quoted_text}&rdquo;
            </div>
          </div>
        );
      })}
    </div>
  );
}
