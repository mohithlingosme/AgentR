import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const growthMock = vi.hoisted(() => ({
  opportunities: vi.fn(),
  candidates: vi.fn(),
  discoveryRuns: vi.fn(),
  discover: vi.fn(),
  externalOpportunity: vi.fn(),
  intakeOpportunity: vi.fn(),
  decideCandidate: vi.fn(),
  commitCandidate: vi.fn(),
  rubric: vi.fn(),
  rank: vi.fn(),
  assessCandidate: vi.fn(),
  reviewAssessment: vi.fn(),
  publicationSpec: vi.fn(),
  packages: vi.fn(),
  assemblePackage: vi.fn(),
  approvePackage: vi.fn(),
  cfp: vi.fn(),
  portfolio: vi.fn(),
  portfolioItems: vi.fn(),
  valueSummary: vi.fn(),
  valueEstimates: vi.fn(),
  addPortfolioItem: vi.fn(),
  verifyPortfolioItem: vi.fn(),
  addValueEstimate: vi.fn(),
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
    api: { growth: growthMock },
    getActor: () => ({ name: "Meera Krishnan", kind: "USER" as const }),
    setActor: vi.fn(),
  };
});

import { OpportunityCentre } from "@/pages/OpportunityCentre";
import { PortfolioPage } from "@/pages/PortfolioPage";
import { PublicationCentre } from "@/pages/PublicationCentre";
import { QualificationCentre } from "@/pages/QualificationCentre";

const rubric = {
  rubric_version: "roqe-rubric-1.0",
  thresholds_version: "roqe-thresholds-1.0-pilot",
  engine_version: "roqe-engine-1.0",
  criteria: [
    { key: "originality", label: "Originality", weight: 12, critical: true },
    { key: "research_gap", label: "Clarity and weight of the research gap", weight: 18, critical: true },
  ],
  gates: [
    { code: "G1", name: "Profile fit" },
    { code: "G8", name: "No disqualifying integrity, ethics or funding issue" },
  ],
  eci_components: [{ key: "authority_quality", label: "Quality and hierarchy of legal authority", weight: 25 }],
  threshold_profiles: { PILOT: { merit_min: 85, eci_min: 80, min_sensitivity_stability: 0.8, note: "Pilot thresholds" } },
  sensitivity_scenarios: ["baseline"],
  note: "scores are computed by the engine",
};

const spec = {
  artifact_count: 16,
  artifacts: [
    { key: "neutral_master_docx", label: "Neutral master", required: true, conditional: false },
    { key: "venue_derivative_docx", label: "Venue derivative", required: false, conditional: true },
  ],
  review_passes: [{ key: "legal_correctness", label: "Legal correctness" }],
  note: "the platform never submits, emails or pays",
};

beforeEach(() => {
  vi.clearAllMocks();
  growthMock.opportunities.mockResolvedValue({
    opportunities: [{ id: 1, title: "Deepfake liability", intake_engine: "PROFILE_DISCOVERY", status: "OPEN" }],
    count: 1,
  });
  growthMock.candidates.mockResolvedValue({
    candidates: [{ id: 4, title: "Deepfake liability", status: "CANDIDATE" }],
    count: 1,
  });
  growthMock.discoveryRuns.mockResolvedValue({ runs: [], count: 0 });
  growthMock.discover.mockResolvedValue({ results: { opportunities_created: 1 } });
  growthMock.rubric.mockResolvedValue(rubric);
  growthMock.rank.mockResolvedValue({ leading_candidate_id: null, outcome: "NO_QUALIFIED_CANDIDATE", stability: 0 });
  growthMock.assessCandidate.mockResolvedValue({
    assessment_id: 9, merit_score: 98.4, eci_score: 86, gate_outcome: "PASS", outcome: "PASS",
    computed_by: "DETERMINISTIC", engine_version: "roqe-engine-1.0", thresholds_version: "roqe-thresholds-1.0-pilot",
  });
  growthMock.publicationSpec.mockResolvedValue(spec);
  growthMock.packages.mockResolvedValue({ packages: [], count: 0 });
  growthMock.cfp.mockResolvedValue({ cfps: [], count: 0 });
  growthMock.portfolio.mockResolvedValue({ portfolios: [{ id: 1, name: "Verified research" }], count: 1 });
  growthMock.portfolioItems.mockResolvedValue({ items: [{ id: 1, title: "Paper on deepfake liability", status: "PENDING_VERIFICATION" }], count: 1 });
  growthMock.valueSummary.mockResolvedValue({ realised_inr: 0, pipeline_inr: 750000 });
  growthMock.valueEstimates.mockResolvedValue({ value_estimates: [], count: 0 });
});

describe("growth centre pages", () => {
  it("renders the opportunity register and posts discovery as the named actor", async () => {
    render(<MemoryRouter><OpportunityCentre /></MemoryRouter>);
    expect((await screen.findAllByText("Deepfake liability")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /run discovery/i }));
    await waitFor(() => expect(growthMock.discover).toHaveBeenCalledWith({ actor: "Meera Krishnan" }));
  });

  it("shows the ROQE rubric, judges a candidate server-side and reports the engine's numbers", async () => {
    render(<MemoryRouter><QualificationCentre /></MemoryRouter>);
    expect(await screen.findByText("roqe-rubric-1.0")).toBeTruthy();
    expect(screen.getByText("Clarity and weight of the research gap")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/candidate id/i), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: /insert template payload/i }));
    fireEvent.click(screen.getByRole("button", { name: /assess candidate/i }));
    await waitFor(() => expect(growthMock.assessCandidate).toHaveBeenCalled());
    const [id, body] = growthMock.assessCandidate.mock.calls[0];
    expect(id).toBe("4");
    expect(body).not.toHaveProperty("merit_score");
    expect(body).not.toHaveProperty("outcome");
    expect(await screen.findByText("98.4")).toBeTruthy();
    expect(screen.getByText(/computed by DETERMINISTIC/i)).toBeTruthy();
  });

  it("shows the publication manifest spec and never exports restricted content silently", async () => {
    growthMock.assemblePackage.mockResolvedValue({
      package: {
        id: 3, package_code: "PKG-3", status: "ASSEMBLY_INCOMPLETE",
        manifest: [{ key: "supplementary_material", status: "REFUSED_RIGHTS" }],
      },
    });
    render(<MemoryRouter><PublicationCentre /></MemoryRouter>);
    expect(await screen.findByText(/Artifact manifest \(2 artifacts\)/i)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/project code/i), { target: { value: "PRJ-1" } });
    await waitFor(() => expect(growthMock.packages).toHaveBeenCalledWith("PRJ-1"));
    fireEvent.click(screen.getByRole("button", { name: /insert required-artifact template/i }));
    fireEvent.click(screen.getByRole("button", { name: /assemble package/i }));
    expect(await screen.findByText("REFUSED_RIGHTS")).toBeTruthy();
    const [ident, body] = growthMock.assemblePackage.mock.calls[0];
    expect(ident).toBe("PRJ-1");
    expect(body.contents).toHaveProperty("neutral_master_docx");
    expect(body).not.toHaveProperty("rights");
  });

  it("keeps portfolio realised value at zero for estimated and hypothetical amounts", async () => {
    render(<MemoryRouter><PortfolioPage /></MemoryRouter>);
    expect((await screen.findAllByText("Paper on deepfake liability")).length).toBeGreaterThan(0);
    expect(screen.getByText("realised (INR)")).toBeTruthy();
    expect(screen.getAllByText("0").length).toBeGreaterThan(0);
    expect(growthMock.portfolioItems).toHaveBeenCalled();
  });
});
