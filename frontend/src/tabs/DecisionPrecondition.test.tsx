/**
 * The ledger must sign the version it read, not just the status it wants.
 *
 * `POST /claims/{id}/verification` refuses a write whose `expected_status` no longer holds with 409
 * `stale_version` (`src/legalresearch/api/routes/evidence.py`). That protection only exists if the
 * screen sends the field: a panel that shows a status picker and posts `status` alone will happily
 * overwrite a sign-off made in another tab, and the row will end up carrying one name while the
 * audit trail carries two. The assertion is on the request body for the same reason the delete test
 * puts it there — it is the half the screen cannot fake.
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

/** Read as UNVERIFIED on screen; the row's own version is what a write must name. */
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
  verification_status: "PARTIALLY_VERIFIED",
  verification_version: "PARTIALLY_VERIFIED",
  etag: '"PARTIALLY_VERIFIED"',
  reviewer_status: "IN_REVIEW",
  needs_pinpoint: false,
  disputed: false,
  settled_by_approval: false,
  risk_note: "",
  provenance: "HUMAN",
  machine_derived: false,
  created_by: "Asha Rao",
  is_sample_data: false,
  manuscript_refs: [],
  evidence_count: 1,
  last_evidence_change_at: "",
  updated_at: "2026-11-02T09:00:00",
};

beforeEach(() => {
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
      claims_without_support: 0,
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
  apiMock.evidence.verifyClaim.mockResolvedValue({ status: "recorded", claim });
});

describe("signing a claim in the ledger", () => {
  it("names the verification status it read, so a stale panel cannot overwrite a sign-off", async () => {
    render(<EvidenceLedgerTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);

    fireEvent.click(await screen.findByText(claim.claim_text));
    fireEvent.change(screen.getByLabelText(/note — what you checked/i), {
      target: { value: "read the report at [url], 3 Nov; the passage at p 12 says exactly this" },
    });
    const select = screen.getByLabelText(/status to record/i);
    fireEvent.change(select, { target: { value: "VERIFIED" } });

    fireEvent.click(screen.getByRole("button", { name: "mark verified" }));
    await waitFor(() => expect(apiMock.evidence.verifyClaim).toHaveBeenCalled());
    expect(apiMock.evidence.verifyClaim).toHaveBeenCalledWith("11", {
      status: "VERIFIED",
      actor: "Asha Rao",
      note: "read the report at [url], 3 Nov; the passage at p 12 says exactly this",
      expected_status: "PARTIALLY_VERIFIED",
    });
  });
});
