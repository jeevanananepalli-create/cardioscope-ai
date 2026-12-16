"use client";

import { type FormEvent, useState } from "react";

import { Notice } from "@/components/common/Notice";
import { Tabs } from "@/components/common/Tabs";
import type { PatientFeatures } from "@/types/patient";
import { VESSELS, type VesselName } from "@/types/prediction";

/** The measurements that usually change between visits; everything else is carried over. */
const VISIT_FIELDS: { name: string; label: string; kind: "number" | "flag" }[] = [
  { name: "BP", label: "Systolic BP (mmHg)", kind: "number" },
  { name: "LDL", label: "LDL (mg/dL)", kind: "number" },
  { name: "HDL", label: "HDL (mg/dL)", kind: "number" },
  { name: "TG", label: "Triglycerides (mg/dL)", kind: "number" },
  { name: "FBS", label: "Fasting glucose (mg/dL)", kind: "number" },
  { name: "Weight", label: "Weight (kg)", kind: "number" },
  { name: "EF-TTE", label: "Ejection fraction (%)", kind: "number" },
  { name: "Typical Chest Pain", label: "Typical chest pain", kind: "flag" },
  { name: "Dyspnea", label: "Dyspnea", kind: "flag" },
  { name: "St Depression", label: "ST depression", kind: "flag" },
  { name: "Tinversion", label: "T inversion", kind: "flag" },
  { name: "Current Smoker", label: "Current smoker", kind: "flag" },
];

type Tab = "visit" | "decision" | "outcome";

interface EventFormsProps {
  latestFeatures: PatientFeatures | null;
  busy: boolean;
  error: string | null;
  onVisit: (date: string, features: PatientFeatures, note: string) => Promise<boolean>;
  onDecision: (date: string, text: string) => Promise<boolean>;
  onOutcome: (date: string, findings: Record<VesselName, boolean>, note: string) => Promise<boolean>;
}

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

/** Record what happened: a new visit, a decision, or an angiography result. Each is retained in memory. */
export function EventForms({ latestFeatures, busy, error, onVisit, onDecision, onOutcome }: EventFormsProps) {
  const [tab, setTab] = useState<Tab>("visit");
  const [date, setDate] = useState(today());
  const [note, setNote] = useState("");
  const [text, setText] = useState("");
  const [findings, setFindings] = useState<Record<VesselName, boolean>>({ LAD: false, LCX: false, RCA: false });
  const [values, setValues] = useState<Record<string, string>>({});

  const current = (name: string) => values[name] ?? String(latestFeatures?.[name] ?? "");

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    let ok = false;
    if (tab === "visit" && latestFeatures) {
      const features: PatientFeatures = { ...latestFeatures };
      for (const field of VISIT_FIELDS) {
        const raw = current(field.name);
        if (raw !== "") features[field.name] = Number(raw);
      }
      ok = await onVisit(date, features, note);
    } else if (tab === "decision") {
      ok = await onDecision(date, text);
    } else if (tab === "outcome") {
      ok = await onOutcome(date, findings, note);
    }
    if (ok) {
      setNote("");
      setText("");
      setValues({});
    }
  };

  return (
    <Tabs
      label="Record an event"
      items={[
        { key: "visit", label: "New visit" },
        { key: "decision", label: "Decision" },
        { key: "outcome", label: "Angiography result" },
      ]}
      active={tab}
      onChange={setTab}
    >
      <form className="event-form" onSubmit={submit}>
        <label className="event-form__date">
          Date
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
        </label>
        {tab === "visit" ? (
          latestFeatures ? (
            <>
              <p className="small muted">Measurements not listed are carried over from the last visit.</p>
              <div className="event-form__grid">
                {VISIT_FIELDS.map((field) =>
                  field.kind === "number" ? (
                    <label key={field.name}>
                      {field.label}
                      <input type="number" step="any" value={current(field.name)}
                        onChange={(e) => setValues((v) => ({ ...v, [field.name]: e.target.value }))} />
                    </label>
                  ) : (
                    <label key={field.name} className="event-form__check">
                      <input type="checkbox" checked={current(field.name) === "1"}
                        onChange={(e) => setValues((v) => ({ ...v, [field.name]: e.target.checked ? "1" : "0" }))} />
                      {field.label}
                    </label>
                  ),
                )}
              </div>
            </>
          ) : (
            <Notice tone="info">This patient has no visit yet. Enter the first visit on the Analyze page.</Notice>
          )
        ) : null}
        {tab === "decision" ? (
          <label>
            What was decided, and why
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} required
              placeholder="e.g. Defer angiography; start statin; review in 3 months because…" />
          </label>
        ) : null}
        {tab === "outcome" ? (
          <fieldset className="event-form__findings">
            <legend>Significant stenosis found in</legend>
            {VESSELS.map((v) => (
              <label key={v} className="event-form__check">
                <input type="checkbox" checked={findings[v]}
                  onChange={(e) => setFindings((f) => ({ ...f, [v]: e.target.checked }))} />
                {v}
              </label>
            ))}
          </fieldset>
        ) : null}
        {tab !== "decision" ? (
          <label>
            {tab === "visit" ? "Clinician note" : "Report note"}
            <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)}
              placeholder={tab === "visit" ? "Symptoms, adherence, anything worth remembering" : "e.g. 80% proximal LAD stenosis, stented"} />
          </label>
        ) : null}
        {error ? <Notice tone="error" title="Not saved.">{error}</Notice> : null}
        <div className="button-row">
          <button type="submit" className="button button--primary" disabled={busy || (tab === "visit" && !latestFeatures)}>
            {busy ? "Saving and retaining…" : "Save and remember"}
          </button>
        </div>
      </form>
    </Tabs>
  );
}
