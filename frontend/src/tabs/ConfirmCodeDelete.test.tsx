/**
 * A declared confirmation code must reach the server, not just arm the button.
 *
 * Both deletes below are refused with `confirm_code_mismatch` unless the body carries the row's code
 * (`api/routes/questions.py`, `api/routes/evidence.py`). The UI shows the code on the first click, so
 * a control that only uses it as a gesture looks like it works and never does — which is how this
 * shipped. The assertion is on the request body, because that is the half the screen cannot fake.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  questions: { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
  evidence: {
    claims: vi.fn(),
    claim: vi.fn(),
    ledger: vi.fn(),
    gaps: vi.fn(),
    verifyClaim: vi.fn(),
    updateClaim: vi.fn(),
    deleteClaim: vi.fn(),
    addEvidence: vi.fn(),
    detachEvidence: vi.fn(),
    exportLedger: vi.fn(),
    verifyQuote: vi.fn(),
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
    API_PREFIX: "/api/v1",
    ApiError,
    api: apiMock,
    getActor: () => ({ name: "Asha Rao", kind: "USER" as const }),
    setActor: vi.fn(),
    saveText: vi.fn(),
  };
});

import { EvidenceLedgerTab } from "@/tabs/EvidenceLedgerTab";
import { QuestionsTab } from "@/tabs/QuestionsTab";

const question = {
  id: 7,
  code: "Q-001",
  question: "Does strict liability apply to AI-assisted publication in Indian tort law?",
  answer_summary: "",
  answer_state: "UNANSWERED",
  status: "OPEN",
  question_type: "doctrinal",
  priority: 2,
  jurisdiction: "IN",
  rationale: "",
  linked_authority_ids: [],
  linked_claim_ids: [],
  created_at: "2026-11-02T09:00:00",
  updated_at: "2026-11-02T09:00:00",
};

const claim = {
  id: 11,
  code: "C-004",
  claim_text: "Vicarious liability attaches to the institution that publishes the output.",
  claim_type: "legal_rule",
  expected_source_kind: "CASE",
  jurisdiction: "IN",
  statute_ref: "",
  case_ref: "",
  importance: "CORE",
  question_code: "Q-001",
  thesis_link: "",
  verification_status: "UNVERIFIED",
  reviewer_status: "",
  needs_pinpoint: false,
  disputed: false,
  settled_by_approval: false,
  risk_note: "",
  provenance: "HUMAN",
  machine_derived: false,
  created_by: "Asha Rao",
  is_sample_data: false,
  manuscript_refs: [],
  evidence_count: 0,
  last_evidence_change_at: "",
  updated_at: "2026-11-02T09:00:00",
};

beforeEach(() => {
  apiMock.questions.list.mockResolvedValue({
    status: "ok",
    count: 1,
    questions: [question],
    question_types_allowed: ["doctrinal"],
  });
  apiMock.evidence.claims.mockResolvedValue({
    status: "ok",
    count: 1,
    claims: [claim],
    importance: ["CORE"],
    claim_types: ["legal_rule"],
  });
  apiMock.evidence.ledger.mockResolvedValue({
    status: "ok",
    tally: {
      verified_claims: 0,
      unverified_claims: 1,
      quotable_claims: 0,
      claims_without_support: 1,
    },
  });
  apiMock.evidence.gaps.mockResolvedValue({
    status: "ok",
    core_claims_without_support: [],
    supporting_links_without_locator: [],
    claims_with_contradicting_evidence: [],
    unconfirmed_authorities: [],
  });
  apiMock.evidence.claim.mockResolvedValue({
    status: "ok",
    claim,
    evidence: [],
    can_be_verified: true,
    verification_blockers: [],
  });
  apiMock.questions.remove.mockResolvedValue({ status: "ok" });
  apiMock.evidence.deleteClaim.mockResolvedValue({ status: "ok" });
});

describe("deleting a row that names a confirmation code", () => {
  it("sends the question code in the body, not only on the button", async () => {
    render(<QuestionsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);

    fireEvent.click(await screen.findByText(question.question));
    const armed = await screen.findByRole("button", { name: /click to confirm/i });
    fireEvent.click(armed);

    fireEvent.click(await screen.findByRole("button", { name: "delete" }));
    await waitFor(() => expect(apiMock.questions.remove).toHaveBeenCalled());
    expect(apiMock.questions.remove).toHaveBeenCalledWith("7", {
      actor: "Asha Rao",
      confirm_code: "Q-001",
    });
  });

  it("sends the claim code in the body, not only on the button", async () => {
    render(<EvidenceLedgerTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);

    fireEvent.click(await screen.findByText(claim.claim_text));
    const armed = await screen.findByRole("button", { name: /click to confirm/i });
    fireEvent.click(armed);

    fireEvent.click(await screen.findByRole("button", { name: "delete claim" }));
    await waitFor(() => expect(apiMock.evidence.deleteClaim).toHaveBeenCalled());
    expect(apiMock.evidence.deleteClaim).toHaveBeenCalledWith("11", {
      actor: "Asha Rao",
      confirm_code: "C-004",
    });
  });
});
