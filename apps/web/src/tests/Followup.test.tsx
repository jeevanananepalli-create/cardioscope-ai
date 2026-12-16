import { configure, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { FollowupView } from "@/components/followup/FollowupView";
import { FALLBACK_RISK_CATEGORIES } from "@/lib/constants";
import type { FollowupApi } from "@/lib/followupApi";
import type { Briefing, PatientTimeline, TrackRecord } from "@/types/followup";

import { predictionFixture, validFeatures } from "./fixtures";

// The page makes several requests before it settles; allow for a busy test machine.
configure({ asyncUtilTimeout: 5000 });

vi.mock("@/components/anatomy/AnatomyViewer", () => ({ AnatomyViewer: () => <div data-testid="anatomy" /> }));

const timeline: PatientTimeline = {
  id: "P-1001",
  name: "Ravi Menon",
  summary: "61-year-old man",
  synthetic: true,
  visits: [
    { id: "v1", date: "2026-03-10", note: "First visit", probabilities: { CAD: 0.72, LAD: 0.26, LCX: 0.28, RCA: 0.49 }, changes: [] },
    {
      id: "v2", date: "2026-06-12", note: "Stopped atorvastatin", probabilities: { CAD: 0.71, LAD: 0.27, LCX: 0.27, RCA: 0.49 },
      changes: [{ feature: "LDL", label: "LDL cholesterol", unit: "mg/dL", previous: 142, current: 158, delta: 16 }],
    },
  ],
  latest_prediction: predictionFixture(),
  latest_features: validFeatures,
  decisions: [{ id: "d1", date: "2026-03-10", text: "Start atorvastatin 40 mg" }],
  outcomes: [],
};

const record: TrackRecord = {
  outcomes_recorded: 1,
  per_vessel: {
    LAD: { confirmed: 1, contradicted: 0, missed: 0, agreed: 0 },
    LCX: { confirmed: 0, contradicted: 1, missed: 0, agreed: 0 },
    RCA: { confirmed: 0, contradicted: 0, missed: 0, agreed: 1 },
  },
  history: [],
  notes: ["LCX warnings were confirmed by angiography 0 of 1 times (1 false alarm)."],
  lessons: [],
};

function briefing(mode: Briefing["mode"]): Briefing {
  const memory = mode === "memory";
  return {
    patient_id: "P-1001", mode, visit_date: "2026-06-12", question: null,
    text: memory ? "Since last visit:\nHe stopped atorvastatin [M1].\nOpen threads:\n- Repeat lipids" : "Today's model output:\nCAD 71%.",
    memories: memory
      ? [{ ref: "M1", scope: "patient", id: "x", text: "Stopped atorvastatin after three weeks", type: "world", occurred: "2026-06-12T09:00:00", tags: ["patient:P-1001", "event:visit"] }]
      : [],
    trend: [], changes: [], track_record_notes: [], memory_backend: "hindsight", memory_error: null,
    llm: { used: true, model: "openai/gpt-oss-120b", error: null }, disclaimer: "",
  };
}

function mockApi(overrides: Partial<FollowupApi> = {}): FollowupApi {
  return {
    status: vi.fn(async () => ({
      memory: { backend: "hindsight" as const, connected: true, bank: "cardioscope-clinic", detail: "Hindsight 0.4" },
      llm: { configured: true, model: "openai/gpt-oss-120b", base_url: "" },
    })),
    patients: vi.fn(async () => [{
      id: "P-1001", name: "Ravi Menon", summary: "", synthetic: true, visit_count: 2,
      last_visit: "2026-06-12", last_cad_probability: 0.71, has_outcome: false,
    }]),
    patient: vi.fn(async () => timeline),
    createPatient: vi.fn(async () => timeline),
    addVisit: vi.fn(async () => timeline),
    addDecision: vi.fn(async () => timeline),
    addOutcome: vi.fn(async () => timeline),
    briefing: vi.fn(async (_id: string, useMemory: boolean) => briefing(useMemory ? "memory" : "no_memory")),
    trackRecord: vi.fn(async () => record),
    reflect: vi.fn(async () => ({ date: "2026-12-16", text: "LCX warnings are often false alarms.", memory_backend: "hindsight" })),
    seed: vi.fn(async () => ({ patients: 5, events: 20, lesson: null, memory_backend: "hindsight" })),
    ...overrides,
  };
}

describe("FollowupView", () => {
  it("shows the memory backend and the selected patient's timeline", async () => {
    render(<FollowupView categories={FALLBACK_RISK_CATEGORIES} typicalFeatures={null} api={mockApi()} />);
    expect(await screen.findByText("Hindsight connected")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Ravi Menon" })).toBeInTheDocument();
    expect(screen.getByText(/LDL cholesterol 142 → 158/)).toBeInTheDocument();
    expect(screen.getByText("Start atorvastatin 40 mg")).toBeInTheDocument();
  });

  it("writes both briefings and links citations to recalled memories", async () => {
    const api = mockApi();
    render(<FollowupView categories={FALLBACK_RISK_CATEGORIES} typicalFeatures={null} api={api} />);
    await screen.findByRole("heading", { name: "Ravi Menon" });
    await userEvent.click(screen.getByRole("button", { name: "Brief me" }));
    expect(api.briefing).toHaveBeenCalledWith("P-1001", false, undefined);
    expect(api.briefing).toHaveBeenCalledWith("P-1001", true, undefined);
    const withMemory = (await screen.findByRole("heading", { name: "With Hindsight memory" })).closest("article")!;
    await userEvent.click(await within(withMemory).findByRole("button", { name: "Show memory M1" }));
    expect(within(withMemory).getByText("Stopped atorvastatin after three weeks")).toBeVisible();
    expect(screen.getByText("1 memories recalled (1 about this patient, 0 from other patients’ outcomes)")).toBeInTheDocument();
  });

  it("reflects on outcomes and shows the lesson", async () => {
    const api = mockApi();
    render(<FollowupView categories={FALLBACK_RISK_CATEGORIES} typicalFeatures={null} api={api} />);
    await userEvent.click(await screen.findByRole("button", { name: "Reflect on outcomes" }));
    expect(await screen.findByText("LCX warnings are often false alarms.")).toBeInTheDocument();
  });

  it("records a decision", async () => {
    const api = mockApi();
    render(<FollowupView categories={FALLBACK_RISK_CATEGORIES} typicalFeatures={null} api={api} />);
    await screen.findByRole("heading", { name: "Ravi Menon" });
    await userEvent.click(screen.getByRole("tab", { name: "Decision" }));
    await userEvent.type(screen.getByLabelText("What was decided, and why"), "Refer for angiography");
    await userEvent.click(screen.getByRole("button", { name: "Save and remember" }));
    expect(api.addDecision).toHaveBeenCalledWith("P-1001", expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), "Refer for angiography");
  });

  it("explains when the service is unreachable", async () => {
    const api = mockApi({ status: vi.fn(async () => { throw new Error("down"); }) });
    render(<FollowupView categories={FALLBACK_RISK_CATEGORIES} typicalFeatures={null} api={api} />);
    expect(await screen.findByText("The follow-up service is not reachable.")).toBeInTheDocument();
  });
});
