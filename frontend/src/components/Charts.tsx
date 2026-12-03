import type { DailyTrend } from "../api/types";

interface HorizontalBarChartProps {
  items: { label: string; value: number }[];
  emptyMessage: string;
}

export function HorizontalBarChart({ items, emptyMessage }: HorizontalBarChartProps) {
  if (items.length === 0) {
    return <div className="metric-sub">{emptyMessage}</div>;
  }
  const maxVal = Math.max(...items.map((i) => i.value), 1);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {items.map((item) => (
        <div key={item.label} className="bar-row">
          <span className="mono" title={item.label} style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
            {item.label}
          </span>
          <div className="bar-track">
            <div
              className="bar-fill"
              style={{ width: `${Math.round((item.value / maxVal) * 100)}%` }}
            />
          </div>
          <span className="mono" style={{ textAlign: "right" }}>
            {item.value}
          </span>
        </div>
      ))}
    </div>
  );
}

interface TrendChartProps {
  trends: DailyTrend[];
}

export function ProcessingTrendChart({ trends }: TrendChartProps) {
  if (trends.length === 0) {
    return <div className="metric-sub">No processing trend data recorded yet.</div>;
  }

  const maxTotal = Math.max(...trends.map((t) => t.total_calls), 1);
  const width = Math.max(trends.length * 56, 320);
  const height = 140;

  return (
    <div style={{ overflowX: "auto" }}>
      <svg
        viewBox={`0 0 ${width} ${height + 24}`}
        style={{ width: "100%", maxWidth: width, height: 164 }}
        role="img"
        aria-label="Call processing trends"
      >
        {trends.map((day, idx) => {
          const x = idx * 56 + 14;
          const totalH = Math.round((day.total_calls / maxTotal) * height);
          const flaggedH = Math.round((day.flagged_calls / maxTotal) * height);
          const safeH = Math.round((day.safe_calls / maxTotal) * height);

          return (
            <g key={day.date}>
              <rect
                x={x}
                y={height - totalH}
                width={26}
                height={Math.max(totalH, 2)}
                fill="#2f3f59"
                rx={2}
              />
              {safeH > 0 && (
                <rect
                  x={x}
                  y={height - safeH}
                  width={12}
                  height={safeH}
                  fill="#10b981"
                  rx={1}
                />
              )}
              {flaggedH > 0 && (
                <rect
                  x={x + 14}
                  y={height - flaggedH}
                  width={12}
                  height={flaggedH}
                  fill="#ef4444"
                  rx={1}
                />
              )}
              <text
                x={x + 13}
                y={height + 16}
                textAnchor="middle"
                fill="#68778f"
                fontSize="10"
                fontFamily="monospace"
              >
                {day.date.slice(5)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
