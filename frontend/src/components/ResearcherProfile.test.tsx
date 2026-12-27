import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  profile: {
    read: vi.fn(),
    history: vi.fn(),
    reset: vi.fn(),
    revert: vi.fn(),
    save: vi.fn(),
  },
}));

vi.mock("@/api/client", () => {
  class ApiError extends Error {
    status: number;
    code: string;
    kind: string;
    requestId: string;
    fields: unknown;
    details: Record<string, unknown>;
    constructor(status: number, payload: unknown, fallback: string) {
      const error = (payload as { error?: { message?: string } } | null)?.error;
      super(error?.message || fallback);
      this.status = status;
      this.code = "unknown_error";
      this.kind = "";
      this.requestId = "";
      this.fields = null;
      this.details = {};
    }
  }
  return {
    ApiError,
    api: apiMock,
    getActor: () => ({ name: "Asha Rao", kind: "USER" as const }),
    setActor: vi.fn(),
  };
});

import { ResearcherProfilePanel } from "@/components/ResearcherProfile";

const profileView = {
  status: "ok",
  exists: true,
  version: 2,
  history: [],
  note: "profile note",
  completeness: {
    filled: ["subject:What you work on"],
    missing: ["capacity:Time, money and equipment", "objectives:What the work is for"],
    note: "an empty group is a gap, not a defect",
  },
  profile: {
    username: "researcher",
    display_name: "Asha Rao",
    affiliation: "Example Law School",
    orcid: "",
    interests: ["platform accountability"],
    disciplines: [],
    legal_subjects: [],
    jurisdictions: [],
    primary_jurisdictions: ["India"],
    comparator_jurisdictions: ["EU", "Singapore"],
    languages: ["English", "Hindi"],
    skills: ["comparative method"],
    database_access: ["Manupatra"],
    hardware_constraints: [],
    model_constraints: ["local models only"],
    objectives: {
      scholarship: { priority: 9, note: "a monograph chapter" },
      income: { priority: 4, note: "" },
    },
    technology_interests: [],
    financial_interests: [],
    methodologies: [],
    research_areas: [
      { key: "platform", name: "Platform law", weight: 9, sub_interests: [] },
    ],
    avoid_areas: [],
    publication_preferences: {},
    weekly_hours: 18,
    budget_inr: 900,
    version: 2,
    updated_by: "Asha Rao",
    updated_at: "2026-12-16T00:00:00+00:00",
  },
};

const historyView = {
  status: "ok",
  version: 2,
  count: 2,
  note: "each entry is a snapshot",
  history: [
    {
      version: 2,
      at: "2026-12-16T00:00:00+00:00",
      by: "Asha Rao",
      changed_fields: ["budget_inr"],
      note: "",
      after: {},
    },
    {
      version: 1,
      at: "2026-12-15T00:00:00+00:00",
      by: "Asha Rao",
      changed_fields: ["research_areas"],
      note: "",
      after: {},
    },
  ],
};

describe("ResearcherProfilePanel defaults", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.profile.read.mockResolvedValue(profileView);
    apiMock.profile.history.mockResolvedValue(historyView);
    apiMock.profile.reset.mockResolvedValue({ status: "reset", version: 3 });
  });

  it("restores shipped defaults as a new version and keeps existing history visible", async () => {
    render(<ResearcherProfilePanel />);
    expect(await screen.findByText("current version 2")).toBeTruthy();
    expect(screen.getByText("revert to v1")).toBeTruthy();

    fireEvent.click(screen.getByText("restore defaults"));

    await waitFor(() =>
      expect(apiMock.profile.reset).toHaveBeenCalledWith({ actor: "Asha Rao" }),
    );
    await waitFor(() => expect(apiMock.profile.read.mock.calls.length).toBeGreaterThan(1));
    expect(apiMock.profile.history.mock.calls.length).toBeGreaterThan(1);
    expect(
      screen.getByTitle(/write the shipped default priorities as a new version/i),
    ).toBeTruthy();
  });

  it("shows the stated jurisdiction split, languages and purposes", async () => {
    render(<ResearcherProfilePanel />);
    // TextField renders its hint inside the <label>, so the accessible name carries the hint text:
    // every query below anchors on the label it starts with.
    const value = (label: RegExp) =>
      (screen.getByLabelText(label) as HTMLInputElement).value;

    expect(await screen.findByLabelText(/^primary jurisdictions/)).toBeTruthy();
    expect(value(/^primary jurisdictions/)).toBe("India");
    expect(value(/^comparator jurisdictions/)).toBe("EU, Singapore");
    expect(value(/^languages you read sources in/)).toBe("English, Hindi");
    expect(value(/^legal databases you can reach/)).toBe("Manupatra");
    expect(value(/^model constraints you set/)).toBe("local models only");
    // This installation wrote the split, not the flat field, so the flat box is what the stored
    // union says — never what the form guesses.
    expect(value(/^jurisdictions/)).toBe("");

    const priorities = screen.getAllByLabelText(/^priority \(0–10\)$/) as HTMLInputElement[];
    const notes = screen.getAllByLabelText(/^note$/) as HTMLInputElement[];
    expect(priorities.length).toBe(5);
    expect(priorities[0].value).toBe("9");
    expect(notes[0].value).toBe("a monograph chapter");
    // Ranked with nothing written is a stated purpose; a row never touched stays blank rather than
    // becoming the zero that would mean "not important to me".
    expect(priorities[4].value).toBe("4");
    expect(priorities[2].value).toBe("");
    expect(notes[2].value).toBe("");

    expect(screen.getByText(/still unstated/).textContent).toContain(
      "Time, money and equipment");
  });

  it("sends only the purposes the researcher ranked, under the names the API accepts", async () => {
    apiMock.profile.save.mockResolvedValue({ status: "saved" });
    render(<ResearcherProfilePanel />);
    await screen.findByLabelText(/^primary jurisdictions/);

    fireEvent.change(
      (screen.getAllByLabelText(/^note$/) as HTMLInputElement[])[2],
      { target: { value: "a consultation response" } },
    );
    fireEvent.click(screen.getByText("save the profile"));

    await waitFor(() => expect(apiMock.profile.save).toHaveBeenCalled());
    const body = apiMock.profile.save.mock.calls[0][0] as Record<string, unknown>;
    expect(body.primary_jurisdictions).toEqual(["India"]);
    expect(body.comparator_jurisdictions).toEqual(["EU", "Singapore"]);
    expect(body.languages).toEqual(["English", "Hindi"]);
    expect(body.skills).toEqual(["comparative method"]);
    expect(body.database_access).toEqual(["Manupatra"]);
    expect(body.model_constraints).toEqual(["local models only"]);
    expect(body.hardware_constraints).toEqual([]);
    expect(body.objectives).toEqual({
      scholarship: { priority: 9, note: "a monograph chapter" },
      policy_impact: { priority: 0, note: "a consultation response" },
      income: { priority: 4, note: "" },
    });
  });
});
