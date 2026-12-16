import { formatPercent } from "@/lib/constants";
import type { DecisionEntry, OutcomeEntry, VisitEntry } from "@/types/followup";
import { TARGETS, type TargetName } from "@/types/prediction";

/** One line per model output. Distinct hues, ordered so CAD (the headline) is strongest. */
export const SERIES_COLORS: Record<TargetName, string> = {
  CAD: "var(--accent)",
  LAD: "#cf3f3f",
  LCX: "#d9a514",
  RCA: "#2f9e6e",
};

interface RiskTimelineProps {
  visits: VisitEntry[];
  decisions: DecisionEntry[];
  outcomes: OutcomeEntry[];
}

const W = 640;
const H = 220;
const PAD = { left: 40, right: 16, top: 14, bottom: 34 };

function dayNumber(date: string): number {
  return Date.parse(`${date}T00:00:00Z`) / 86_400_000;
}

/** Model probabilities at each visit, with decisions and angiography results marked on the time axis. */
export function RiskTimeline({ visits, decisions, outcomes }: RiskTimelineProps) {
  if (visits.length === 0) return null;
  const dates = [...visits.map((v) => v.date), ...decisions.map((d) => d.date), ...outcomes.map((o) => o.date)];
  const days = dates.map(dayNumber);
  let min = Math.min(...days);
  let max = Math.max(...days);
  if (max - min < 30) {
    min -= 15;
    max += 15;
  }
  const x = (date: string) => PAD.left + ((dayNumber(date) - min) / (max - min)) * (W - PAD.left - PAD.right);
  const y = (p: number) => PAD.top + (1 - p) * (H - PAD.top - PAD.bottom);
  const fmt = (date: string) =>
    new Date(`${date}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

  return (
    <figure className="timeline-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Model probabilities at each visit">
        {[0, 0.25, 0.5, 0.75, 1].map((p) => (
          <g key={p}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(p)} y2={y(p)} stroke="var(--grid)" />
            <text x={PAD.left - 6} y={y(p) + 4} textAnchor="end" className="timeline-chart__tick">
              {p * 100}%
            </text>
          </g>
        ))}
        {decisions.map((d) => (
          <line key={d.id} x1={x(d.date)} x2={x(d.date)} y1={PAD.top} y2={H - PAD.bottom}
            stroke="var(--muted)" strokeDasharray="2 4" opacity={0.6}>
            <title>{`${d.date} decision: ${d.text}`}</title>
          </line>
        ))}
        {outcomes.map((o) => (
          <g key={o.id} transform={`translate(${x(o.date)}, ${H - PAD.bottom})`}>
            <path d="M0 -9 L7 0 L0 9 L-7 0 Z" fill="var(--ink)" />
            <title>{`${o.date} angiography: ${(["LAD", "LCX", "RCA"] as const)
              .map((v) => `${v} ${o.findings[v] ? "stenosis" : "clear"}`)
              .join(", ")}`}</title>
          </g>
        ))}
        {TARGETS.map((target) => {
          const points = visits.map((v) => `${x(v.date)},${y(v.probabilities[target])}`).join(" ");
          return (
            <g key={target}>
              <polyline points={points} fill="none" stroke={SERIES_COLORS[target]}
                strokeWidth={target === "CAD" ? 3 : 2} strokeLinejoin="round" />
              {visits.map((v) => (
                <circle key={v.id} cx={x(v.date)} cy={y(v.probabilities[target])} r={target === "CAD" ? 4.5 : 3.5}
                  fill="var(--surface)" stroke={SERIES_COLORS[target]} strokeWidth={2}>
                  <title>{`${v.date} · ${target} ${formatPercent(v.probabilities[target])}`}</title>
                </circle>
              ))}
            </g>
          );
        })}
        {visits.map((v) => (
          <text key={v.id} x={x(v.date)} y={H - 8} textAnchor="middle" className="timeline-chart__tick">
            {fmt(v.date)}
          </text>
        ))}
      </svg>
      <figcaption className="timeline-chart__legend">
        {TARGETS.map((t) => (
          <span key={t}>
            <i style={{ background: SERIES_COLORS[t] }} aria-hidden="true" />
            {t}
          </span>
        ))}
        <span>
          <i className="timeline-chart__dash" aria-hidden="true" />
          decision
        </span>
        <span>
          <i className="timeline-chart__diamond" aria-hidden="true" />
          angiography
        </span>
      </figcaption>
    </figure>
  );
}
