/**
 * The stage form sends the version it read, not just the version it wants.
 *
 * `POST /projects/{ident}/stage` accepts `expected_stage`, and the backend answers 409
 * `stale_version` when the project is no longer there (`api/routes/projects.py`,
 * `tests/test_stage_transitions.py`). The panel is usually open while the pipeline is running, so a
 * client that sent only the new stage would silently move a project back to wherever the form was
 * first painted — the same lost-write bug the gate signature tests cover, on the workflow position.
 *
 * The assertion is on the request body. That the screen *displays* `current_stage` is not the
 * contract; that it *names* what it displayed when it writes is.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  projects: {
    one: vi.fn(),
    stages: vi.fn(),
    setStage: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
  },
  costs: { budget: vi.fn(), setBudget: vi.fn(), recordManual: vi.fn() },
  system: { settings: vi.fn(), providers: vi.fn() },
}));

vi.mock("@/api/client", () => {
  class ApiError extends Error {
    status = 0;
    code = "unknown_error";
    kind = "";
    requestId = "";
    fields: unknown = null;
    details: Record<string, unknown> = {};
    constructor(status: number, payload: unknown, fallback: string) {
      const error = (payload as { error?: { message?: string } } | null)?.error;
      super(error?.message || fallback);
      this.status = status;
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

import { ProjectSettingsTab } from "@/tabs/ProjectSettingsTab";

const STAGES = ["TOPIC_DISCOVERY", "PROBLEM_FORMULATION", "LITERATURE_SCREENING"];

const project = {
  id: 3,
  code: "PRJ-1",
  title: "Strict liability for AI-assisted publication",
  research_problem: "Who answers for the output?",
  current_stage: "TOPIC_DISCOVERY",
  stage_version: "TOPIC_DISCOVERY",
  etag: '"TOPIC_DISCOVERY"',
  guarantees: [],
  keywords: [],
  settings_overrides: {},
};

beforeEach(() => {
  apiMock.projects.one.mockResolvedValue({ status: "ok", project });
  apiMock.costs.budget.mockResolvedValue({ money_may_leave_this_platform: false });
  apiMock.system.settings.mockResolvedValue(null);
  apiMock.system.providers.mockResolvedValue(null);
  apiMock.projects.stages.mockResolvedValue({
    status: "ok",
    stages: STAGES,
    current: "TOPIC_DISCOVERY",
  });
  apiMock.projects.setStage.mockResolvedValue({
    status: "ok",
    stage: "LITERATURE_SCREENING",
    move: "skip_forward",
    skipped_stages: ["PROBLEM_FORMULATION"],
    etag: '"LITERATURE_SCREENING"',
  });
});

describe("moving a project between pipeline stages", () => {
  it("names the stage the panel actually read as the precondition", async () => {
    render(<ProjectSettingsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);

    const select = await screen.findByLabelText("stage");
    fireEvent.change(select, { target: { value: "LITERATURE_SCREENING" } });
    fireEvent.click(await screen.findByRole("button", { name: /move to stage/i }));

    await waitFor(() => expect(apiMock.projects.setStage).toHaveBeenCalled());
    expect(apiMock.projects.setStage).toHaveBeenCalledWith("PRJ-1", {
      stage: "LITERATURE_SCREENING",
      actor: "Asha Rao",
      expected_stage: "TOPIC_DISCOVERY",
    });
  });

  it("will not send a move to the stage the project is already on", async () => {
    render(<ProjectSettingsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);

    const select = await screen.findByLabelText("stage");
    fireEvent.change(select, { target: { value: "LITERATURE_SCREENING" } });
    const button = await screen.findByRole("button", { name: /move to stage/i });
    expect((button as HTMLButtonElement).disabled).toBe(false);

    fireEvent.change(select, { target: { value: "TOPIC_DISCOVERY" } });
    // a no-op move would still be an audit row saying the researcher changed the stage
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(apiMock.projects.setStage).not.toHaveBeenCalled();
  });
});
