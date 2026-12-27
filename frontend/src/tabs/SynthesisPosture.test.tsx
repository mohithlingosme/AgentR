/**
 * A tidy theme outline must not read as a verified argument.
 *
 * `synthesize()` groups stored metadata deterministically, and `GET /projects/{ident}/synthesis`
 * returns that skeleton. Nothing on the screen said whether any proposition behind it has a human
 * sign-off, which is the exact confusion `LRAI-PRD-003` names — machine confidence arriving as
 * verified research. The backend now sends `claim_verification` (claims counted by verification
 * state) and the tab prints it beside the metrics. These tests pin that the states and their counts
 * actually render, and that an empty ledger is stated rather than shown as a blank.
 */
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  analysis: { synthesis: vi.fn(), refreshSynthesis: vi.fn(), synthesisMarkdown: vi.fn() },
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
    API_PREFIX: "/api/v1",
    ApiError,
    api: apiMock,
    getActor: () => ({ name: "Asha Rao", kind: "USER" as const }),
    setActor: vi.fn(),
    saveText: vi.fn(),
  };
});

import { SynthesisTab } from "@/tabs/SynthesisTab";

function skeleton(over: Record<string, unknown> = {}) {
  return {
    status: "ok",
    project: "PROJ-1",
    machine_derived: "derived by machine from the records on file",
    synthesis: {
      total_records: 7,
      included: 5,
      year_span: [2019, 2024],
      themes: [{
        code: "THY-02", name: "Algorithmic accountability and liability", papers: 3,
        year_span: [2020, 2024], methodologies: { DOCTRINAL: 3 }, seminal: [], recent: [],
        codes: ["SRC-0005", "SRC-0006", "SRC-0007"], notes: "",
      }],
      unclassified: [],
      methodology_coverage: { DOCTRINAL: 5 },
      jurisdiction_coverage: { India: 4 },
      coverage_gaps: [],
      provenance: "deterministic synthesis skeleton; no model-generated prose",
      ...over,
    },
  };
}

beforeEach(() => vi.clearAllMocks());

describe("SynthesisTab claim posture", () => {
  it("prints the ledger's verification states beside the themes", async () => {
    apiMock.analysis.synthesis.mockResolvedValue(
      skeleton({ claim_verification: { NOT_VERIFIED: 6, VERIFIED: 2, PARTIALLY_VERIFIED: 1 } }),
    );
    render(<SynthesisTab ident="PROJ-1" project={null} onChanged={vi.fn()} />);

    await screen.findByText("Algorithmic accountability and liability");
    expect(await screen.findByText("claims by verification state")).toBeTruthy();
    // the labels come from VerificationPill, so the tone/wording stays the one used everywhere else
    expect(screen.getAllByText("not verified").length).toBeGreaterThan(0);
    expect(screen.getAllByText("verified").length).toBeGreaterThan(0);
    expect(screen.getAllByText("partly verified").length).toBeGreaterThan(0);
    expect(screen.getByText("6")).toBeTruthy();
    expect(screen.getByText(/grouping 9 claim\(s\) into themes verifies none of them/)).toBeTruthy();
  });

  it("says so plainly when the ledger holds no claims at all", async () => {
    apiMock.analysis.synthesis.mockResolvedValue(skeleton({ claim_verification: {} }));
    render(<SynthesisTab ident="PROJ-1" project={null} onChanged={vi.fn()} />);

    await screen.findByText("Algorithmic accountability and liability");
    expect(await screen.findByText(/no claims in the evidence ledger yet/)).toBeTruthy();
    expect(screen.queryByText("claims by verification state")).toBeNull();
  });

  it("tolerates a backend that has not computed the posture yet", async () => {
    apiMock.analysis.synthesis.mockResolvedValue(skeleton());
    render(<SynthesisTab ident="PROJ-1" project={null} onChanged={vi.fn()} />);

    await screen.findByText("Algorithmic accountability and liability");
    expect(await screen.findByText(/no claims in the evidence ledger yet/)).toBeTruthy();
  });
});
