"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";

import { AnatomyViewer } from "@/components/anatomy/AnatomyViewer";
import { ErrorBoundary } from "@/components/common/ErrorBoundary";
import { EmptyState, Notice } from "@/components/common/Notice";
import { Panel } from "@/components/common/Panel";
import { BriefingCard, type BriefingState } from "@/components/followup/BriefingPanel";
import { EventForms } from "@/components/followup/EventForms";
import { RiskTimeline } from "@/components/followup/RiskTimeline";
import { TrackRecordPanel } from "@/components/followup/TrackRecordPanel";
import { useAnatomy } from "@/hooks/useAnatomy";
import { describeError } from "@/lib/api";
import { formatPercent } from "@/lib/constants";
import { type FollowupApi, followupApi as defaultApi } from "@/lib/followupApi";
import type { AgentStatus, Lesson, PatientSummary, PatientTimeline, TrackRecord } from "@/types/followup";
import type { PatientFeatures } from "@/types/patient";
import type { RiskCategory, VesselName } from "@/types/prediction";

interface FollowupViewProps {
  categories: RiskCategory[];
  /** Typical training values, used as the starting point for a new patient's first visit. */
  typicalFeatures: PatientFeatures | null;
  api?: FollowupApi;
}

type TimelineItem =
  | { kind: "visit"; date: string; key: string; title: string; body: string; detail?: string }
  | { kind: "decision"; date: string; key: string; title: string; body: string }
  | { kind: "outcome"; date: string; key: string; title: string; body: string; detail?: string };

function timelineItems(patient: PatientTimeline): TimelineItem[] {
  const items: TimelineItem[] = [
    ...patient.visits.map((v) => ({
      kind: "visit" as const,
      date: v.date,
      key: `v${v.id}`,
      title: `Visit · CAD ${formatPercent(v.probabilities.CAD)} · LAD ${formatPercent(v.probabilities.LAD)} · LCX ${formatPercent(v.probabilities.LCX)} · RCA ${formatPercent(v.probabilities.RCA)}`,
      body: v.note,
      detail: v.changes.length
        ? "Changed: " + v.changes.slice(0, 6).map((c) => `${c.label} ${c.previous} → ${c.current}`).join("; ")
        : undefined,
    })),
    ...patient.decisions.map((d) => ({ kind: "decision" as const, date: d.date, key: `d${d.id}`, title: "Decision", body: d.text })),
    ...patient.outcomes.map((o) => ({
      kind: "outcome" as const,
      date: o.date,
      key: `o${o.id}`,
      title:
        "Angiography · " +
        (["LAD", "LCX", "RCA"] as VesselName[]).map((v) => `${v} ${o.findings[v] ? "stenosis" : "clear"}`).join(", "),
      body: o.note,
      detail:
        "Against the model on " + o.compared_with_visit + ": " +
        (["LAD", "LCX", "RCA"] as VesselName[]).map((v) => `${v} ${o.comparison[v].verdict}`).join(", "),
    })),
  ];
  const order = { visit: 0, decision: 1, outcome: 2 };
  return items.sort((a, b) => (a.date === b.date ? order[a.kind] - order[b.kind] : b.date.localeCompare(a.date)));
}

/** The follow-up agent: patient timelines, memory-backed briefings, and what outcomes taught it. */
export function FollowupView({ categories, typicalFeatures, api = defaultApi }: FollowupViewProps) {
  const anatomy = useAnatomy();
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [patients, setPatients] = useState<PatientSummary[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [patient, setPatient] = useState<PatientTimeline | null>(null);
  const [record, setRecord] = useState<TrackRecord | null>(null);
  const [lesson, setLesson] = useState<Lesson | null>(null);
  const [plain, setPlain] = useState<BriefingState>({ status: "idle" });
  const [remembered, setRemembered] = useState<BriefingState>({ status: "idle" });
  const [question, setQuestion] = useState("");
  const [seeding, setSeeding] = useState(false);
  const [seedError, setSeedError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [reflecting, setReflecting] = useState(false);
  const [reflectError, setReflectError] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  const [newSummary, setNewSummary] = useState("");

  const refreshList = useCallback(async () => {
    try {
      const [s, list, r] = await Promise.all([api.status(), api.patients(), api.trackRecord()]);
      setStatus(s);
      setPatients(list);
      setRecord(r);
      setLoadError(null);
      setSelectedId((current) => current ?? list[0]?.id ?? null);
    } catch (error) {
      setLoadError(describeError(error));
    }
  }, [api]);

  useEffect(() => {
    void refreshList();
  }, [refreshList]);

  useEffect(() => {
    setPlain({ status: "idle" });
    setRemembered({ status: "idle" });
    setSaveError(null);
    if (!selectedId) {
      setPatient(null);
      return;
    }
    let cancelled = false;
    api.patient(selectedId).then(
      (p) => !cancelled && setPatient(p),
      (error) => !cancelled && setLoadError(describeError(error)),
    );
    return () => {
      cancelled = true;
    };
  }, [api, selectedId]);

  const brief = async () => {
    if (!patient) return;
    const q = question.trim() || undefined;
    setPlain({ status: "loading" });
    setRemembered({ status: "loading" });
    await Promise.all([
      api.briefing(patient.id, false, q).then(
        (b) => setPlain({ status: "ready", briefing: b }),
        (e) => setPlain({ status: "error", message: describeError(e) }),
      ),
      api.briefing(patient.id, true, q).then(
        (b) => setRemembered({ status: "ready", briefing: b }),
        (e) => setRemembered({ status: "error", message: describeError(e) }),
      ),
    ]);
  };

  const save = async (action: () => Promise<PatientTimeline>) => {
    setSaving(true);
    setSaveError(null);
    try {
      setPatient(await action());
      setPlain({ status: "idle" });
      setRemembered({ status: "idle" });
      await refreshList();
      return true;
    } catch (error) {
      setSaveError(describeError(error));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const seed = async () => {
    setSeeding(true);
    setSeedError(null);
    try {
      const result = await api.seed();
      if (result.lesson) setLesson(result.lesson);
      setSelectedId(null);
      await refreshList();
    } catch (error) {
      setSeedError(describeError(error));
    } finally {
      setSeeding(false);
    }
  };

  const reflect = async () => {
    setReflecting(true);
    setReflectError(null);
    try {
      setLesson(await api.reflect());
      setRecord(await api.trackRecord());
    } catch (error) {
      setReflectError(describeError(error));
    } finally {
      setReflecting(false);
    }
  };

  const createPatient = async (event: FormEvent) => {
    event.preventDefault();
    if (!newName.trim()) return;
    try {
      const created = await api.createPatient(newName, newSummary);
      setNewName("");
      setNewSummary("");
      await refreshList();
      setSelectedId(created.id);
    } catch (error) {
      setLoadError(describeError(error));
    }
  };

  const memory = status?.memory;

  return (
    <main className="workspace followup">
      <div className="workspace__left">
        <Panel title="Agent memory" subtitle="Where the agent remembers patients">
          {memory ? (
            <div className="agent-status">
              <span className={`agent-status__badge agent-status__badge--${memory.backend === "hindsight" && memory.connected ? "ok" : "warn"}`}>
                {memory.backend === "hindsight" ? (memory.connected ? "Hindsight connected" : "Hindsight unreachable") : "Local fallback memory"}
              </span>
              <p className="small">{memory.backend === "hindsight" ? `Bank “${memory.bank}”. ${memory.detail}` : memory.detail}</p>
              <p className="small muted">
                Briefings: {status.llm.configured ? `LLM ${status.llm.model}` : "template (set GROQ_API_KEY for LLM-written briefings)"}
              </p>
            </div>
          ) : loadError ? (
            <Notice tone="error" title="The follow-up service is not reachable." action={
              <button type="button" className="button" onClick={() => void refreshList()}>Try again</button>}>
              {loadError}
            </Notice>
          ) : (
            <div className="skeleton" style={{ height: 90 }} aria-label="Checking memory" />
          )}
        </Panel>

        <Panel title="Patients" subtitle="Synthetic follow-up histories">
          {patients && patients.length > 0 ? (
            <ul className="patient-list">
              {patients.map((p) => (
                <li key={p.id}>
                  <button type="button" className="patient-list__item" aria-current={p.id === selectedId || undefined}
                    onClick={() => setSelectedId(p.id)}>
                    <span className="patient-list__name">
                      {p.name}
                      {p.synthetic ? <span className="tag">synthetic</span> : null}
                    </span>
                    <span className="small muted">
                      {p.visit_count} visit{p.visit_count === 1 ? "" : "s"}
                      {p.last_visit ? ` · last ${p.last_visit}` : ""}
                      {p.last_cad_probability !== null ? ` · CAD ${formatPercent(p.last_cad_probability)}` : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : patients ? (
            <EmptyState title="No patients yet">Load the demo histories, or add a patient below.</EmptyState>
          ) : null}
          <div className="button-row">
            <button type="button" className="button" onClick={seed} disabled={seeding}>
              {seeding ? "Loading and retaining…" : "Load demo histories"}
            </button>
          </div>
          {seeding && memory?.backend === "hindsight" ? (
            <p className="small muted">Every visit, decision and result is being retained in Hindsight. This takes a few minutes.</p>
          ) : null}
          {seedError ? <Notice tone="error">{seedError}</Notice> : null}
          <form className="new-patient" onSubmit={createPatient}>
            <input aria-label="New patient name" placeholder="New patient name" value={newName} onChange={(e) => setNewName(e.target.value)} />
            <input aria-label="New patient summary" placeholder="One-line summary" value={newSummary} onChange={(e) => setNewSummary(e.target.value)} />
            <button type="submit" className="button button--quiet" disabled={!newName.trim()}>Add patient</button>
          </form>
        </Panel>
      </div>

      <div className="workspace__center">
        {patient ? (
          <>
            <Panel title={patient.name} subtitle={patient.summary}>
              {patient.synthetic ? (
                <p className="small muted">Synthetic history for demonstration. Each visit’s predictions come from the trained models.</p>
              ) : null}
              {patient.visits.length ? (
                <RiskTimeline visits={patient.visits} decisions={patient.decisions} outcomes={patient.outcomes} />
              ) : (
                <EmptyState title="No visits yet">Record the first visit below.</EmptyState>
              )}
            </Panel>
            {patient.latest_prediction ? (
              <Panel title="Latest visit on the heart" subtitle={`Model output at the ${patient.visits.at(-1)?.date} visit`} className="panel--hero">
                <AnatomyViewer vessels={patient.latest_prediction.vessels} categories={categories} anatomy={anatomy} />
              </Panel>
            ) : null}
            <Panel title="Timeline" subtitle="Everything the agent has retained about this patient">
              <ol className="events">
                {timelineItems(patient).map((item) => (
                  <li key={item.key} className={`events__item events__item--${item.kind}`}>
                    <span className="events__date">{item.date}</span>
                    <div>
                      <strong>{item.title}</strong>
                      {item.body ? <p>{item.body}</p> : null}
                      {"detail" in item && item.detail ? <p className="small muted">{item.detail}</p> : null}
                    </div>
                  </li>
                ))}
              </ol>
            </Panel>
            <section className="panel" aria-label="Record an event">
              <EventForms
                latestFeatures={patient.latest_features ?? typicalFeatures}
                busy={saving}
                error={saveError}
                onVisit={(date, features, note) => save(() => api.addVisit(patient.id, date, features, note))}
                onDecision={(date, text) => save(() => api.addDecision(patient.id, date, text))}
                onOutcome={(date, findings, note) => save(() => api.addOutcome(patient.id, date, findings, note))}
              />
            </section>
          </>
        ) : (
          <Panel title="Follow-up agent">
            <EmptyState title="Choose a patient">
              The agent remembers every visit, decision and angiography result, and briefs you before the next visit.
            </EmptyState>
          </Panel>
        )}
      </div>

      <div className="workspace__right">
        <Panel title="Pre-visit briefing" subtitle="Same patient, same day: without and with memory">
          <ErrorBoundary label="The briefing">
            <div className="ask">
              <input aria-label="Ask the agent about this patient" placeholder="Optional: ask about this patient…"
                value={question} onChange={(e) => setQuestion(e.target.value)} disabled={!patient} />
              <button type="button" className="button button--primary" onClick={brief}
                disabled={!patient || patient.visits.length === 0 || plain.status === "loading" || remembered.status === "loading"}>
                Brief me
              </button>
            </div>
            <BriefingCard title="Without memory" subtitle="Only today’s numbers" state={plain} tone="plain" />
            <BriefingCard title="With Hindsight memory" subtitle="Recalls this patient and the clinic’s outcomes" state={remembered} tone="memory" />
          </ErrorBoundary>
        </Panel>
        <Panel title="Track record" subtitle="Model warnings against angiography">
          <TrackRecordPanel record={record} lesson={lesson} reflecting={reflecting} reflectError={reflectError} onReflect={reflect} />
        </Panel>
      </div>
    </main>
  );
}
