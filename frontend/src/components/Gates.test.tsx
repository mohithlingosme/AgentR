import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/client")>();
  return {
    ...actual,
    getActor: () => ({ name: "Asha Rao", kind: "USER" as const }),
    api: {
      ...actual.api,
      approvals: { decide: vi.fn().mockResolvedValue({ status: "recorded" }) },
      intelligence: { approvalPacket: vi.fn() },
    },
  };
});

import { api } from "@/api/client";
import { GateList } from "@/components/Gates";

const gates = [
  {
    id: 1,
    gate: "FINAL_THESIS",
    state: "PENDING",
    title: "Approve the final thesis statement",
    detail: "A named human settles the proposition the ledger carries.",
    requested_by: "workflow",
    effect_of_approving: "the thesis becomes settled for drafting",
    does_not_do: "it does not verify any claim or approve a manuscript",
  },
  {
    id: 2,
    gate: "RESEARCH_PROTOCOL",
    state: "APPROVED",
    title: "Approve the research protocol",
    requested_by: "workflow",
    decision_note: "checked against the scope",
    decided_by_user_id: "Asha Rao",
    decided_at: "2026-12-16T10:00:00Z",
  },
];

describe("GateList approval states", () => {
  it("separates pending gates from decided ones and states what approval does not do", () => {
    render(<GateList gates={gates} onDecided={() => {}} />);
    expect(screen.getByText("1 waiting")).toBeTruthy();
    expect(screen.getByText("Approve the final thesis statement")).toBeTruthy();
    expect(screen.getByText(/it does not verify any claim or approve a manuscript/i)).toBeTruthy();
    expect(screen.getByText("checked against the scope")).toBeTruthy();

    const pendingCard = screen.getByText("Approve the final thesis statement").closest("li") as HTMLElement;
    const approvedCard = screen.getByText("Approve the research protocol").closest("li") as HTMLElement;
    expect(within(pendingCard).getByRole("button", { name: "record a decision" })).toBeTruthy();
    expect(within(approvedCard).queryByRole("button", { name: "record a decision" })).toBeNull();
    expect(within(approvedCard).getByText("approved")).toBeTruthy();
  });

  it("shows an empty state when no gate exists", () => {
    render(<GateList gates={[]} onDecided={() => {}} empty="nothing to approve" />);
    expect(screen.getByText("nothing to approve")).toBeTruthy();
    expect(screen.getByText("0 waiting")).toBeTruthy();
  });

  it("sends the state, subject version and scope it displayed as decision preconditions", async () => {
    const decide = vi.mocked(api.approvals.decide);
    decide.mockClear();
    const pending = {
      id: 5,
      gate: "SHARE_CONFIDENTIAL",
      state: "PENDING",
      title: "Share source text with the external model",
      subject_version: "2",
      scope: { destination: "openai-compatible", categories: ["judgment"] },
    };
    render(<GateList gates={[pending]} onDecided={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "record a decision" }));
    fireEvent.click(screen.getByRole("button", { name: "approve" }));
    await waitFor(() =>
      expect(decide).toHaveBeenCalledWith(5, {
        decision: "APPROVED",
        actor: "Asha Rao",
        note: "",
        expected_state: "PENDING",
        expected_subject_version: "2",
        expected_scope: { destination: "openai-compatible", categories: ["judgment"] },
      }),
    );
  });

  it("shows the human signer from the payload when decided_by_user_id is empty", () => {
    const decided = {
      id: 6,
      gate: "FINAL_THESIS",
      state: "APPROVED",
      title: "Approve the final thesis statement",
      decided_by_user_id: null,
      decided_at: "2026-12-18T10:00:00Z",
      payload: { decided_by_name: "Meera Krishnan", decided_by_kind: "USER" },
    };
    render(<GateList gates={[decided]} onDecided={() => {}} />);
    const card = screen.getByText("Approve the final thesis statement").closest("li") as HTMLElement;
    expect(within(card).getByText("Meera Krishnan")).toBeTruthy();
  });
});
