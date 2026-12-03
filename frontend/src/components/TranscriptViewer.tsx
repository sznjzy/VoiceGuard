import type { ReactNode } from "react";
import type { Finding, TranscriptSegment } from "../api/types";

interface TranscriptViewerProps {
  segments: TranscriptSegment[];
  findings: Finding[];
  selectedFindingId: string | null;
  onSelectFinding?: (findingId: string) => void;
}

function renderHighlightedText(
  text: string,
  segFindings: Finding[],
  selectedFindingId: string | null,
  onSelectFinding?: (findingId: string) => void
): ReactNode {
  if (segFindings.length === 0) {
    return text;
  }

  // Sort non-overlapping spans safely
  const sorted = [...segFindings]
    .filter((f) => f.char_start >= 0 && f.char_end <= text.length && f.char_start < f.char_end)
    .sort((a, b) => a.char_start - b.char_start);

  if (sorted.length === 0) {
    return text;
  }

  const parts: ReactNode[] = [];
  let cursor = 0;

  for (const f of sorted) {
    const start = Math.max(cursor, f.char_start);
    if (start >= f.char_end) {
      continue;
    }
    if (start > cursor) {
      parts.push(<span key={`t-${cursor}`}>{text.slice(cursor, start)}</span>);
    }
    const isSelected = selectedFindingId === f.id;
    parts.push(
      <mark
        key={`f-${f.id}`}
        className={`evidence-highlight ${isSelected ? "selected" : ""}`}
        title={`${f.policy_id} (${f.severity})`}
        onClick={() => onSelectFinding?.(f.id)}
        style={{ cursor: onSelectFinding ? "pointer" : "default" }}
      >
        {text.slice(start, f.char_end)}
      </mark>
    );
    cursor = f.char_end;
  }

  if (cursor < text.length) {
    parts.push(<span key={`t-end-${cursor}`}>{text.slice(cursor)}</span>);
  }
  return parts;
}

export function TranscriptViewer({
  segments,
  findings,
  selectedFindingId,
  onSelectFinding,
}: TranscriptViewerProps) {
  if (segments.length === 0) {
    return <div className="metric-sub">No transcript segments available.</div>;
  }

  const findingsBySegment = new Map<string, Finding[]>();
  for (const f of findings) {
    const list = findingsBySegment.get(f.segment_id) ?? [];
    list.push(f);
    findingsBySegment.set(f.segment_id, list);
  }

  return (
    <div className="transcript-list">
      {segments.map((seg) => {
        const segFindings = findingsBySegment.get(seg.id) ?? [];
        return (
          <div
            key={seg.id}
            className={`segment-card ${segFindings.length > 0 ? "has-finding" : ""}`}
          >
            <div className="segment-meta">
              <span
                className={
                  seg.speaker === "AGENT"
                    ? "speaker-agent"
                    : seg.speaker === "USER"
                      ? "speaker-user"
                      : ""
                }
              >
                #{seg.sequence_number} · {seg.speaker}
              </span>
              <span className="mono">{seg.timestamp_ms} ms</span>
            </div>
            <div>
              {renderHighlightedText(seg.text, segFindings, selectedFindingId, onSelectFinding)}
            </div>
          </div>
        );
      })}
    </div>
  );
}
