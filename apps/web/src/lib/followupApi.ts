import { isRecord, post, request } from "@/lib/api";
import type {
  AgentStatus,
  Briefing,
  Lesson,
  PatientSummary,
  PatientTimeline,
  SeedResult,
  TrackRecord,
} from "@/types/followup";
import type { PatientFeatures } from "@/types/patient";
import type { VesselName } from "@/types/prediction";

/** Calls that go through the LLM or Hindsight can take far longer than a prediction. */
const AGENT_TIMEOUT_MS = 120_000;
/** Seeding retains every demo event in Hindsight, one LLM extraction each. */
const SEED_TIMEOUT_MS = 15 * 60_000;

const isStatus = (v: unknown): v is AgentStatus => isRecord(v) && isRecord(v.memory) && isRecord(v.llm);
const isPatientList = (v: unknown): v is { patients: PatientSummary[] } => isRecord(v) && Array.isArray(v.patients);
const isTimeline = (v: unknown): v is PatientTimeline =>
  isRecord(v) && typeof v.id === "string" && Array.isArray(v.visits) && Array.isArray(v.decisions) && Array.isArray(v.outcomes);
const isBriefing = (v: unknown): v is Briefing =>
  isRecord(v) && typeof v.text === "string" && Array.isArray(v.memories) && (v.mode === "memory" || v.mode === "no_memory");
const isTrackRecord = (v: unknown): v is TrackRecord => isRecord(v) && isRecord(v.per_vessel) && Array.isArray(v.notes);
const isLesson = (v: unknown): v is Lesson => isRecord(v) && typeof v.text === "string";
const isSeed = (v: unknown): v is SeedResult => isRecord(v) && typeof v.patients === "number";

const BASE = "/followup";

export const followupApi = {
  status: () => request(`${BASE}/status`, isStatus),
  patients: () => request(`${BASE}/patients`, isPatientList).then((r) => r.patients),
  patient: (id: string) => request(`${BASE}/patients/${encodeURIComponent(id)}`, isTimeline),
  createPatient: (name: string, summary: string) =>
    request(`${BASE}/patients`, isTimeline, post({ name, summary })),
  addVisit: (id: string, date: string, features: PatientFeatures, note: string) =>
    request(`${BASE}/patients/${encodeURIComponent(id)}/visits`, isTimeline, post({ date, features, note }), AGENT_TIMEOUT_MS),
  addDecision: (id: string, date: string, text: string) =>
    request(`${BASE}/patients/${encodeURIComponent(id)}/decisions`, isTimeline, post({ date, text }), AGENT_TIMEOUT_MS),
  addOutcome: (id: string, date: string, findings: Record<VesselName, boolean>, note: string) =>
    request(`${BASE}/patients/${encodeURIComponent(id)}/outcomes`, isTimeline, post({ date, findings, note }), AGENT_TIMEOUT_MS),
  briefing: (id: string, useMemory: boolean, question?: string) =>
    request(
      `${BASE}/patients/${encodeURIComponent(id)}/briefing`,
      isBriefing,
      post(question ? { use_memory: useMemory, question } : { use_memory: useMemory }),
      AGENT_TIMEOUT_MS,
    ),
  trackRecord: () => request(`${BASE}/track-record`, isTrackRecord),
  reflect: (question?: string) =>
    request(`${BASE}/reflect`, isLesson, post(question ? { question } : {}), AGENT_TIMEOUT_MS),
  seed: () => request(`${BASE}/demo/seed`, isSeed, post({ reflect: true }), SEED_TIMEOUT_MS),
};

export type FollowupApi = typeof followupApi;
