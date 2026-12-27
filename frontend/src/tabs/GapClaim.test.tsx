/**
 * The closest-work leg has to survive the round trip (LRAI-PRD-007 TASK-03/04).
 *
 * `POST /projects/{code}/gaps/{id}/competing-work` stores a structured entry — citation, relation, what
 * it still leaves missing, and who recorded it — while the gap register has always accepted a bare
 * string. Both shapes live in the same JSON column, so a screen that assumes one of them either prints
 * `[object Object]` where a citation should be, or throws on `entry.slice`. The engine reads that column
 * to decide whether the closest-work leg is met, which makes it the difference between a gap the
 * platform is allowed to call *probable* and one it must call *uncertain*. So the assertions are on the
 * rendered citation and on the request body the screen actually sends.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  questions: {
    gaps: vi.fn(),
    reviewGap: vi.fn(),
    recordCompetingWork: vi.fn(),
  },
  originality: {
    list: vi.fn(),
    overlap: vi.fn(),
    assess: vi.fn(),
    review: vi.fn(),
  },
}));

vi.mock("@/api/client", () => {
  class ApiError extends Error {}
  return {
    API_PREFIX: "/api/v1",
    ApiError,
    api: apiMock,
    getActor: () => ({ name: "Asha Rao", kind: "USER" as const }),
    setActor: vi.fn(),
    saveText: vi.fn(),
    downloadFile: vi.fn(),
  };
});

import { GapsTab } from "@/tabs/GapsTab";
import { Originality } from "@/tabs/ManuscriptTab";

const structuredEntry = {
  citation: "Rao 2024 — statutory duty analysis",
  relation: "answers-part",
  why: "reaches the deploying entity through contract terms only",
  locator: "s 4(2)",
  source_code: "SRC-0007",
  recorded_by: "agent-7",
  actor_kind: "AGENT",
};

const gap = {
  id: 7,
  code: "GAP-1",
  title: "No Indian study tests the deploying-entity rule against the 2023 amendment",
  description: "Two providers searched; nothing addresses the amendment.",
  gap_type: "doctrinal",
  evidence_basis: ["SRC-0001"],
  supporting_claim_ids: [],
  competing_work: ["Healey 2023 — vendor liability only", structuredEntry],
  confidence: 0.4,
  confidence_rationale: "one answered search",
  addressed_by_question: "Q1",
  unresolved: true,
  status: "OPEN",
  created_by: "m. researcher",
  requires_human_review: true,
  notes: "",
  is_sample_data: false,
  created_at: "2026-12-01T10:00:00",
};

const report = {
  id: 3,
  code: "ORG-01",
  version: 2,
  finding: "STRONGLY_DIFFERENTIATED",
  findings_possible: ["STRONGLY_DIFFERENTIATED"],
  novelty_class: "PROBABLE",
  novelty_classes: ["SUPPORTED", "PROBABLE", "UNCERTAIN", "PRE_EMPTED", "NO_GAP"],
  novelty_basis: {
    charter: "LRAI-PRD-007 TASK-04",
    reason: "citation expansion never happened, so the gap is probable rather than supported",
    legs: {
      documented_search_coverage: true,
      closest_work_comparison: true,
      citation_expansion: false,
      contrary_literature: true,
      explicit_limitations: true,
    },
    missing_legs: ["citation_expansion"],
    measured: { answering_providers: 2 },
    provisional_until: "a named human settles the ORIGINALITY_CONCLUSION gate",
  },
  dimensions: {},
  existing_landscape: "the literature on file",
  closest_studies: [],
  similar_arguments: [],
  underexamined_authorities: [],
  disputed_questions: [],
  potential_contribution: [],
  alternative_formulations: [],
  search_limitations: ["only two providers are on record"],
  method_notes: "lexical overlap",
  disclaimer: "no originality certificate is issued",
  approval_state: "PENDING",
  approved_by: null,
  approved_at: "",
  model_used: "none",
  is_sample_data: false,
  generated_at: "2026-12-02T09:00:00",
  certificate: null,
};

beforeEach(() => {
  apiMock.questions.gaps.mockResolvedValue({ status: "ok", count: 1, gaps: [gap] });
  apiMock.questions.reviewGap.mockResolvedValue({ status: "recorded", gap });
  apiMock.questions.recordCompetingWork.mockResolvedValue({
    status: "recorded",
    gap: { ...gap, competing_work: [...gap.competing_work, structuredEntry] },
    entry: structuredEntry,
    note: "the gap now carries a named closest study — it does not close the gap",
  });
  apiMock.originality.list.mockResolvedValue({
    status: "ok",
    count: 1,
    certificate: "no originality certificate is issued",
    latest: report,
    reports: [report],
    note: "",
  });
  apiMock.originality.overlap.mockResolvedValue({ status: "ok", count: 0, overlaps: [] });
});

describe("the closest work on a gap record", () => {
  it("prints a structured entry as its citation, not as an object", async () => {
    const { container } = render(<GapsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);
    await screen.findByText(gap.title);

    expect(screen.getByText(structuredEntry.citation)).toBeTruthy();
    expect(screen.getByText(/Healey 2023 — vendor liability only/)).toBeTruthy();
    expect(container.textContent).not.toContain("[object Object]");
    expect(container.textContent).toContain("recorded by agent-7");
  });

  it("sends the citation it was shown, and says plainly that recording is not settling", async () => {
    render(<GapsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);
    await screen.findByText(gap.title);

    fireEvent.change(screen.getByLabelText(/^citation$/i), {
      target: { value: " Okafor 2022 — comparative negligence " },
    });
    fireEvent.change(screen.getByLabelText(/what it still leaves missing/i), {
      target: { value: "never reaches an autonomous agent" },
    });
    fireEvent.click(screen.getByRole("button", { name: "record closest work" }));

    await waitFor(() => expect(apiMock.questions.recordCompetingWork).toHaveBeenCalled());
    expect(apiMock.questions.recordCompetingWork).toHaveBeenCalledWith("PRJ-1", 7, {
      actor: "Asha Rao",
      citation: "Okafor 2022 — comparative negligence",
      why: "never reaches an autonomous agent",
    });
    expect(await screen.findByText(/does not close the gap/i)).toBeTruthy();
  });
});

describe("the originality panel", () => {
  it("grades the corpus and the claim as two separate words", async () => {
    render(<Originality ident="PRJ-1" onChanged={vi.fn()} />);
    await screen.findByText(report.code);

    expect(screen.getByText(/corpus: strongly differentiated/i)).toBeTruthy();
    expect(screen.getByText(/gap claim: probable/i)).toBeTruthy();
    expect(screen.getByText(report.novelty_basis.reason)).toBeTruthy();
    expect(screen.getByText("citation expansion")).toBeTruthy();
    expect(screen.getByText(/provisional until a named human settles the ORIGINALITY_CONCLUSION gate/i)).toBeTruthy();
  });
});
