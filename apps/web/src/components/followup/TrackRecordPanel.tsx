import { Notice } from "@/components/common/Notice";
import type { Lesson, TrackRecord, Verdict } from "@/types/followup";
import { VESSELS } from "@/types/prediction";

const VERDICTS: { key: Verdict; label: string; color: string }[] = [
  { key: "confirmed", label: "Warning confirmed", color: "#2f9e6e" },
  { key: "agreed", label: "Correctly not flagged", color: "#9bd3b9" },
  { key: "contradicted", label: "False alarm", color: "#e0752d" },
  { key: "missed", label: "Missed", color: "#cf3f3f" },
];

interface TrackRecordPanelProps {
  record: TrackRecord | null;
  lesson: Lesson | null;
  reflecting: boolean;
  reflectError: string | null;
  onReflect: () => void;
}

/** What angiography said about the model's vessel warnings: the agent's learning signal. */
export function TrackRecordPanel({ record, lesson, reflecting, reflectError, onReflect }: TrackRecordPanelProps) {
  if (!record) return <div className="skeleton" style={{ height: 140 }} aria-label="Loading the track record" />;
  const latestLesson = lesson ?? (record.lessons.length ? record.lessons[record.lessons.length - 1]! : null);
  return (
    <div className="track">
      <p className="small muted">
        {record.outcomes_recorded === 0
          ? "No angiography results recorded yet. Each result is compared with the model’s last prediction and remembered."
          : `${record.outcomes_recorded} angiography result${record.outcomes_recorded === 1 ? "" : "s"} compared with the model’s prediction at the preceding visit.`}
      </p>
      {record.outcomes_recorded > 0 ? (
        <div className="track__bars">
          {VESSELS.map((vessel) => {
            const counts = record.per_vessel[vessel];
            const total = VERDICTS.reduce((sum, v) => sum + counts[v.key], 0) || 1;
            return (
              <div key={vessel} className="track__row">
                <span className="track__vessel">{vessel}</span>
                <div className="track__bar" role="img"
                  aria-label={`${vessel}: ${VERDICTS.map((v) => `${counts[v.key]} ${v.label.toLowerCase()}`).join(", ")}`}>
                  {VERDICTS.map((v) =>
                    counts[v.key] ? (
                      <span key={v.key} style={{ flexGrow: counts[v.key] / total, background: v.color }}
                        title={`${v.label}: ${counts[v.key]}`}>
                        {counts[v.key]}
                      </span>
                    ) : null,
                  )}
                </div>
              </div>
            );
          })}
          <div className="track__legend">
            {VERDICTS.map((v) => (
              <span key={v.key}>
                <i style={{ background: v.color }} aria-hidden="true" />
                {v.label}
              </span>
            ))}
          </div>
        </div>
      ) : null}
      <div className="track__lesson">
        <div className="track__lesson-head">
          <strong>What the agent has learned</strong>
          <button type="button" className="button" onClick={onReflect} disabled={reflecting || record.outcomes_recorded === 0}>
            {reflecting ? "Reflecting…" : "Reflect on outcomes"}
          </button>
        </div>
        {reflectError ? <Notice tone="error">{reflectError}</Notice> : null}
        {latestLesson ? (
          <p className="track__lesson-text">
            <span className="small muted">{latestLesson.date} · </span>
            {latestLesson.text}
          </p>
        ) : (
          <p className="small muted">Reflection turns recorded outcomes into a lesson, which is retained in memory and recalled in every later briefing.</p>
        )}
      </div>
    </div>
  );
}
