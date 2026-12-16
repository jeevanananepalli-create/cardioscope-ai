/** Mirrors the follow-up agent endpoints (apps/api/app/api/v1/followup.py). */

import type { PatientFeatures } from "@/types/patient";
import type { PredictionResponse, TargetName, VesselName } from "@/types/prediction";

export interface MemoryStatus {
  backend: "hindsight" | "local";
  connected: boolean;
  bank: string;
  detail: string;
}

export interface AgentStatus {
  memory: MemoryStatus;
  llm: { configured: boolean; model: string; base_url: string };
}

export interface PatientSummary {
  id: string;
  name: string;
  summary: string;
  synthetic: boolean;
  visit_count: number;
  last_visit: string | null;
  last_cad_probability: number | null;
  has_outcome: boolean;
}

export interface FeatureChange {
  feature: string;
  label: string;
  unit: string | null;
  previous: number | string;
  current: number | string;
  delta?: number;
}

export interface VisitEntry {
  id: string;
  date: string;
  note: string;
  probabilities: Record<TargetName, number>;
  changes: FeatureChange[];
}

export interface DecisionEntry {
  id: string;
  date: string;
  text: string;
}

export type Verdict = "confirmed" | "contradicted" | "missed" | "agreed";

export interface OutcomeEntry {
  id: string;
  date: string;
  findings: Record<VesselName, boolean>;
  note: string;
  compared_with_visit: string;
  comparison: Record<VesselName, { found: boolean; flagged: boolean; probability: number; verdict: Verdict }>;
}

export interface PatientTimeline {
  id: string;
  name: string;
  summary: string;
  synthetic: boolean;
  visits: VisitEntry[];
  latest_prediction: PredictionResponse | null;
  latest_features: PatientFeatures | null;
  decisions: DecisionEntry[];
  outcomes: OutcomeEntry[];
}

export interface RecalledMemory {
  ref: string;
  scope: "patient" | "clinic";
  id: string;
  text: string;
  type: string | null;
  occurred: string | null;
  tags: string[];
}

export interface Briefing {
  patient_id: string;
  mode: "memory" | "no_memory";
  visit_date: string;
  question: string | null;
  text: string;
  memories: RecalledMemory[];
  trend: { target: TargetName; previous: number; current: number; delta: number; previous_date: string }[];
  changes: FeatureChange[];
  track_record_notes: string[];
  memory_backend: "hindsight" | "local";
  memory_error: string | null;
  llm: { used: boolean; model: string | null; error: string | null };
  disclaimer: string;
}

export interface TrackRecord {
  outcomes_recorded: number;
  per_vessel: Record<VesselName, Record<Verdict, number>>;
  history: { date: string; patient_name: string; outcomes_recorded: number; agreement: number | null }[];
  notes: string[];
  lessons: { date: string; question: string; text: string }[];
}

export interface Lesson {
  date: string;
  text: string;
  memory_backend: string;
}

export interface SeedResult {
  patients: number;
  events: number;
  lesson: Lesson | null;
  memory_backend: string;
}
