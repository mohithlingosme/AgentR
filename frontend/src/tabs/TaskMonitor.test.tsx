/**
 * The manifest board reports a run; it is never the run's authority.
 *
 * `ManifestExecution` in `OverviewTab.tsx` renders twelve states, five refusal-bearing envelopes and
 * three human-only commands over `GET /projects/{code}/tasks/*` and `POST …/tasks/{code}/{verb}`
 * (`api/routes/tasks.py`, `services/tasks.py`). Two of its claims are worth pinning in the browser
 * rather than in Python, because both fail by *looking fine*:
 *
 *  - a state the run never reached must still be printed. `/tasks/board` counts states from the rows it
 *    found (`services/tasks.py: task_views`), so a sparse tally and an unread board are the same object
 *    unless the panel prints all twelve (`tests/test_task_states.py` pins the set on this side).
 *  - nothing on this surface may decide a gate. `POST …/tasks/{code}/release` moves work whose gate a
 *    person already settled and refuses otherwise (`services/tasks.py: release_task`), and the decision
 *    itself lives on `/approvals/{id}/decision`, which raises `PermissionError` for a non-USER actor
 *    (`services/projects.py: decide_approval`). A board that grew its own "approve" button would be a
 *    second approval system with a weaker door — the thing the plan forbids.
 *
 * So the assertions are on the request bodies and on which controls exist, not on styling.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  tasks: {
    board: vi.fn(),
    graph: vi.fn(),
    blocked: vi.fn(),
    artifacts: vi.fn(),
    detail: vi.fn(),
    run: vi.fn(),
    resume: vi.fn(),
    retry: vi.fn(),
    release: vi.fn(),
    cancel: vi.fn(),
  },
  approvals: { list: vi.fn(), decide: vi.fn() },
}));

/** Mutable so one case can render the page with no operator name in the header. */
const session = vi.hoisted(() => ({ name: "Asha Rao" }));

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
    getActor: () => ({ name: session.name, kind: "USER" as const }),
    setActor: vi.fn(),
    saveText: vi.fn(),
  };
});

import { ManifestExecution } from "@/tabs/OverviewTab";

const STATES = [
  "pending",
  "ready",
  "claimed",
  "running",
  "validating",
  "retry wait",
  "blocked",
  "needs human review",
  "completed",
  "failed",
  "cancelled",
  "skipped",
];

const running = {
  task_id: "TASK-002",
  name: "Collect and screen the literature",
  task_type: "LITERATURE_COLLECTION",
  worker_pool: "discovery",
  max_parallel_instances: 2,
  manifest_state: "running",
  task_status: "RUNNING",
  queue_state: "RUNNING",
  queue_owner: "worker-3",
  attempt: 1,
  attempts: 1,
  max_attempts: 3,
  error: "",
  cost_inr: 0,
  estimated_cost_inr: 0,
  gate: "",
  gate_required: false,
  ready: true,
  blockers: [],
  dependencies: ["TASK-001"],
  required_outputs: [{ task_id: "TASK-001", required_output: "RESEARCH_PLAN", condition: "validated" }],
  artifact_type: "SCREENED_SOURCE_CORPUS",
  gap_count: 0,
  started_at: "2026-12-27T10:04:00+00:00",
  finished_at: "",
};

const parked = {
  ...running,
  task_id: "TASK-006",
  name: "Draft the argument and review it",
  task_type: "MANUSCRIPT_DRAFTING",
  worker_pool: "writing",
  manifest_state: "needs_human_review",
  task_status: "AWAITING_APPROVAL",
  queue_state: "WAITING_APPROVAL",
  queue_owner: "",
  attempt: 1,
  gate: "FINAL_THESIS",
  gate_required: true,
  ready: false,
  blockers: ["waiting on a decision for gate FINAL_THESIS"],
  dependencies: ["TASK-005"],
  required_outputs: [{ task_id: "TASK-005", required_output: "LEGAL_FINDINGS", condition: "human_approved" }],
  artifact_type: "FULL_MANUSCRIPT",
  gap_count: 1,
  error: "",
};

const done = {
  ...running,
  task_id: "TASK-001",
  name: "Turn the topic into a researchable question",
  task_type: "TOPIC_FRAMING",
  worker_pool: "planning",
  manifest_state: "completed",
  task_status: "COMPLETED",
  queue_state: "SUCCEEDED",
  queue_owner: "",
  ready: false,
  blockers: [],
  dependencies: [],
  required_outputs: [],
  artifact_type: "RESEARCH_PLAN",
  finished_at: "2026-12-27T10:03:00+00:00",
};

const board = {
  status: "ok",
  project: "PRJ-1",
  count: 3,
  ready_count: 0,
  platform_states: ["pending", "ready", "claimed", "running", "validating", "retry_wait", "blocked", "needs_human_review", "completed", "failed", "cancelled", "skipped"],
  states: { running: 1, needs_human_review: 1, completed: 1 },
  tasks: [running, parked, done],
  waiting_human: ["TASK-006"],
  gaps: [
    {
      kind: "TOOL_UNAVAILABLE",
      code: "DOI_RESOLUTION",
      task_id: "TASK-002",
      detail: "no adapter registered for this tool in this build",
    },
    {
      kind: "CHECK_NOT_IMPLEMENTED",
      code: "AI_TEXT_DETECTION",
      task_id: "TASK-006",
      detail: "the document declares the check; nothing runs it",
    },
  ],
  run: {
    code: "RUN-7",
    status: "RUNNING",
    actor: "m. researcher",
    actor_kind: "USER",
    started_at: "2026-12-27T10:00:00+00:00",
    stop_reason: "",
    cancel_requested: false,
  },
  note: "every state here is read back from research_tasks joined to run_queue",
};

const graph = {
  status: "ok",
  project: "PRJ-1",
  count: 3,
  graph: {
    workflow_id: "WF-RESEARCH-TO-PUBLICATION",
    entry: ["TASK-001"],
    terminal: ["TASK-008"],
    order: ["TASK-001", "TASK-002", "TASK-006"],
    edges: [
      { from: "TASK-001", to: "TASK-002" },
      { from: "TASK-002", to: "TASK-006" },
    ],
    nodes: [
      { task_id: "TASK-001", name: "Turn the topic into a researchable question" },
      { task_id: "TASK-002", name: "Collect and screen the literature" },
      { task_id: "TASK-006", name: "Draft the argument and review it" },
    ],
    gaps: board.gaps,
  },
  platform_states: board.platform_states,
  note: "the scheduler claims against this order",
};

const blocked = {
  status: "ok",
  project: "PRJ-1",
  count: 1,
  tasks: [{ ...parked, needs: ["settle gate FINAL_THESIS as a named person"] }],
  human_only: ["TASK-006"],
  note: "nothing here is retried on a timer",
};

const corpusArtifact = {
  id: 41,
  task_id: 12,
  task_code: "TASK-002",
  kind: "json",
  artifact_type: "SCREENED_SOURCE_CORPUS",
  storage: "checkpoint",
  ref: "task:TASK-002",
  path: "",
  sha256: "9f2c1ab4d7e0c331111111111111111111111111111111111111111111111111",
  bytes: 20480,
  generated_by: "academic_literature",
  created_at: "2026-12-27T10:05:00+00:00",
  contract_ok: true,
  pass_to_dependents: true,
  missing_fields: [],
  declared_not_emitted: [],
  failed_checks: [],
};

const thinArtifact = {
  ...corpusArtifact,
  id: 44,
  task_code: "TASK-006",
  artifact_type: "FULL_MANUSCRIPT",
  sha256: "4b77e0c9a2d51322222222222222222222222222222222222222222222222222",
  contract_ok: false,
  pass_to_dependents: false,
  missing_fields: ["position_statement"],
  failed_checks: ["claims_have_evidence"],
};

const artifacts = {
  status: "ok",
  project: "PRJ-1",
  count: 2,
  contract_ok_count: 1,
  artifacts: [corpusArtifact, thinArtifact],
  note: "a contract report is a field check, not a finding of legal truth",
};

const detail = {
  status: "ok",
  project: "PRJ-1",
  task: parked,
  declared: {
    task_id: "TASK-006",
    name: parked.name,
    task_type: "MANUSCRIPT_DRAFTING",
    priority: "high",
    worker_pool: "writing",
    max_parallel_instances: 1,
    output_contract: {
      artifact_type: "FULL_MANUSCRIPT",
      format: "json",
      required_fields: ["manuscript", "position_statement"],
      declared_not_emitted: { verified_statements: "an agent may not mark a legal proposition verified" },
    },
    budget: {
      max_model_calls: 4,
      max_input_tokens: 0,
      max_output_tokens: 0,
      max_external_requests: 0,
      cost_limit: null,
      currency: "INR",
      declared: ["max_model_calls"],
    },
    gap_count: 1,
  },
  budget: {
    ceilings: {
      max_model_calls: 4,
      max_input_tokens: 0,
      max_output_tokens: 0,
      max_external_requests: 0,
      cost_limit: null,
      currency: "INR",
      declared: ["max_model_calls"],
    },
    used: { model_calls: 4, input_tokens: 1800, output_tokens: 620, external_requests: 0 },
    cost_inr: 0,
    halted_by: {},
    unset_means: "a counter the document left alone is 0, and a null cost_limit is absent rather than unlimited",
  },
  row: { task_status: "AWAITING_APPROVAL", manifest_state: "needs_human_review", attempts: 1, max_attempts: 3 },
  artifacts: [thinArtifact],
  events: [
    {
      event_id: "evt-9",
      cursor: 9,
      task_id: "TASK-006",
      action: "task.parked",
      timestamp: "2026-12-27T10:06:00+00:00",
      actor_type: "SYSTEM",
      agent_role: "critic",
      agent_version: "a1b2c3d4e5f6",
      policy_decision: "gate FINAL_THESIS requires a named person",
      input_artifact_ids: [41],
      output_artifact_ids: [44],
    },
  ],
  note: "TASK-006 is needs_human_review: 1 artifact, 1 recorded event",
};

beforeEach(() => {
  session.name = "Asha Rao";
  apiMock.tasks.board.mockResolvedValue(board);
  apiMock.tasks.graph.mockResolvedValue(graph);
  apiMock.tasks.blocked.mockResolvedValue(blocked);
  apiMock.tasks.artifacts.mockResolvedValue(artifacts);
  apiMock.tasks.detail.mockResolvedValue(detail);
  apiMock.tasks.run.mockResolvedValue({
    status: "ok",
    planned: 8,
    ready: [{ task_id: "TASK-002" }, { task_id: "TASK-003" }],
    gaps: 7,
    waiting_human: ["TASK-006"],
    note: "task rows created, ready ones enqueued",
  });
  apiMock.tasks.resume.mockResolvedValue({ status: "ok", count: 1, released: ["TASK-006"], note: "one gate already settled" });
  apiMock.tasks.retry.mockResolvedValue({ status: "ok", note: "attempt budget reopened" });
  apiMock.tasks.release.mockResolvedValue({ status: "ok", note: "returned to the queue" });
  apiMock.tasks.cancel.mockResolvedValue({ status: "ok", note: "cancelled, lease released" });
  apiMock.approvals.list.mockResolvedValue({ status: "ok", approvals: [] });
  apiMock.approvals.decide.mockResolvedValue({ status: "ok" });
});

function renderBoard() {
  render(<ManifestExecution ident="PRJ-1" onChanged={vi.fn()} />);
}

/**
 * Wait for the board rather than for a task code: TASK-002 is on screen three times once the panels
 * settle (board row, graph node, gap line), and `getByText` is exact-cardinality by design.
 */
async function boardVisible() {
  await screen.findByText("9f2c1ab4d7e0");
}

/** The board's own table, so a row click cannot land on the blocked list or an artifact row. */
function clickBoardRow(code: string) {
  const panel = screen.getByRole("heading", { name: "Manifest execution" }).closest("section")!;
  const cell = within(panel).getByText(code, { selector: "code" });
  const row = cell.closest("tr");
  expect(row).not.toBeNull();
  fireEvent.click(row!);
}

async function commandsVisible() {
  clickBoardRow("TASK-006");
  await screen.findByText("authorise another attempt");
}

describe("the manifest board", () => {
  it("prints all twelve states, including the ones holding nothing", async () => {
    renderBoard();
    await boardVisible();

    for (const state of STATES) {
      expect(screen.getAllByText(state).length).toBeGreaterThan(0);
    }
    // a state no row occupies is drawn as a zero on the strip rather than left off it -- the pill column
    // has no such row, so exactly one match means the count cell is what is on screen
    const cancelled = screen.getByText("cancelled");
    expect(cancelled.parentElement?.textContent).toContain("0");
    expect(screen.getAllByText("cancelled")).toHaveLength(1);
  });

  it("renders the refusal the backend gave instead of a board that merely looks empty", async () => {
    apiMock.tasks.board.mockResolvedValueOnce({
      status: "rejected",
      project: "PRJ-1",
      count: 0,
      error: {
        code: "manifest_dependency_cycle",
        message: "TASK-003 depends on TASK-006, which depends on TASK-003",
        kind: "validation",
        request_id: "req-4471",
      },
      note: "the document did not compile",
    });
    renderBoard();

    expect(await screen.findByText("manifest_dependency_cycle")).toBeTruthy();
    expect(screen.getByText(/which depends on TASK-003/)).toBeTruthy();
    expect(screen.getByText("req-4471")).toBeTruthy();
    // the ok-only table is absent: no row of zeros pretending the plan was read
    expect(screen.queryByText("no manifest run has created its task rows yet")).toBeNull();
    expect(screen.queryByText("Turn the topic into a researchable question")).toBeNull();
  });

  it("keeps the declared gaps on screen, and says what an empty list means", async () => {
    renderBoard();
    await boardVisible();

    const panel = screen.getByText("Declared gaps").closest("section")!;
    expect(within(panel).getByText("DOI_RESOLUTION")).toBeTruthy();
    expect(within(panel).getByText(/no adapter registered for this tool/)).toBeTruthy();
    expect(within(panel).getByText("tool unavailable")).toBeTruthy();
    expect(within(panel).getByText("AI_TEXT_DETECTION")).toBeTruthy();
    expect(within(panel).getByText("on TASK-006")).toBeTruthy();
  });

  it("does not hide the gaps panel when the document asks for nothing unusual", async () => {
    apiMock.tasks.board.mockResolvedValueOnce({ ...board, gaps: [] });
    renderBoard();
    await screen.findByText("Draft the argument and review it");

    const panel = screen.getByText("Declared gaps").closest("section")!;
    expect(within(panel).getByText(/worth reading as a claim about this file/)).toBeTruthy();
  });
});

describe("the gate is left to a person", () => {
  it("shows the parked task and offers no control that decides anything", async () => {
    renderBoard();
    await boardVisible();

    expect(screen.getByText(/waiting on a person/)).toBeTruthy();
    expect(screen.getByText("gate FINAL_THESIS · needs a person")).toBeTruthy();
    await commandsVisible();

    // the affordance test: this board moves work and stops, it cannot settle a gate
    expect(screen.queryAllByRole("button", { name: /approve|reject|decide|sign off/i })).toHaveLength(0);
    expect(apiMock.approvals.decide).not.toHaveBeenCalled();
    expect(screen.getByTitle(/only a person may reopen a spent budget/)).toBeTruthy();
    expect(screen.getByTitle(/cannot decide a gate/)).toBeTruthy();
  });

  it("names the person in every command body, and a machine actor gets nothing to press", async () => {
    renderBoard();
    await boardVisible();
    await commandsVisible();

    fireEvent.change(screen.getByPlaceholderText(/stored on the event/), {
      target: { value: "second attempt authorised after the provider outage" },
    });
    fireEvent.click(screen.getByText("authorise another attempt"));
    await waitFor(() => expect(apiMock.tasks.retry).toHaveBeenCalled());
    expect(apiMock.tasks.retry).toHaveBeenCalledWith("PRJ-1", "TASK-006", {
      actor: "Asha Rao",
      note: "second attempt authorised after the provider outage",
    });

    // cancel is destructive, so it follows the repo's two-click convention: the first click only arms the
    // button (see `ConfirmCodeDelete.test.tsx` for the same shape on the deletes)
    const armed = screen.getByRole("button", { name: /click to confirm/i });
    fireEvent.click(armed);
    expect(apiMock.tasks.cancel).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "cancel this task" }));
    await waitFor(() => expect(apiMock.tasks.cancel).toHaveBeenCalled());
    expect(apiMock.tasks.cancel).toHaveBeenCalledWith("PRJ-1", "TASK-006", {
      actor: "Asha Rao",
      note: "second attempt authorised after the provider outage",
    });

    fireEvent.click(screen.getByText("wake it"));
    await waitFor(() => expect(apiMock.tasks.release).toHaveBeenCalled());
    expect(apiMock.tasks.release).toHaveBeenCalledWith("PRJ-1", "TASK-006", {
      actor: "Asha Rao",
      note: "second attempt authorised after the provider outage",
    });
    expect(apiMock.approvals.decide).not.toHaveBeenCalled();
  });

  it("leaves the human-only commands inert when no operator name is set", async () => {
    session.name = "";
    renderBoard();
    await boardVisible();
    await commandsVisible();

    expect(screen.getAllByText("needs a named human actor")).toHaveLength(3);
    expect((screen.getByText("wake it").closest("button") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("wake it"));
    expect(apiMock.tasks.release).not.toHaveBeenCalled();
  });
});

describe("the money a task spent", () => {
  it("draws a ceiling the document set, and says unset is not unlimited where it did not", async () => {
    renderBoard();
    await boardVisible();
    await commandsVisible();

    // max_model_calls was declared, and the task has spent all four calls
    expect(screen.getByText("at its ceiling")).toBeTruthy();
    const bar = screen.getByRole("progressbar", { name: /model calls against its ceiling/ });
    expect(bar.getAttribute("aria-valuenow")).toBe("100");

    // the three counters the document left alone plus the null cost_limit are numbers with no bar, so a
    // reader cannot see a full-width bar and conclude the task ran out of an allowance it never had
    expect(screen.getAllByText("no ceiling declared — not unlimited")).toHaveLength(4);
    expect(screen.getAllByRole("progressbar")).toHaveLength(1);
  });

  it("shows a halt by policy as a stop, not as a finished run", async () => {
    apiMock.tasks.detail.mockResolvedValueOnce({
      ...detail,
      budget: { ...detail.budget, halted_by: { max_model_calls: "ceiling reached at attempt 1" } },
    });
    renderBoard();
    await boardVisible();
    await commandsVisible();

    expect(screen.getByText(/stopped by policy/)).toBeTruthy();
    expect(screen.getByText(/ceiling reached at attempt 1/)).toBeTruthy();
  });
});

describe("the run commands", () => {
  it("queue the plan and wake settled gates, each with an actor and no decision", async () => {
    renderBoard();
    await boardVisible();

    fireEvent.click(screen.getByText("wake settled gates"));
    await waitFor(() => expect(apiMock.tasks.resume).toHaveBeenCalled());
    expect(apiMock.tasks.resume).toHaveBeenCalledWith("PRJ-1", { actor: "Asha Rao" });

    fireEvent.click(screen.getByText("plan + queue the manifest"));
    await waitFor(() => expect(apiMock.tasks.run).toHaveBeenCalled());
    expect(apiMock.tasks.run).toHaveBeenCalledWith("PRJ-1", { actor: "Asha Rao" });
    expect(apiMock.tasks.run).toHaveBeenCalledTimes(1);
    expect(apiMock.approvals.decide).not.toHaveBeenCalled();

    // the run's own answer stays visible next to the button that produced it
    expect(await screen.findByText("8 task(s) planned")).toBeTruthy();
    expect(screen.getByText("2 ready now")).toBeTruthy();
    expect(screen.getByText("7 declared gap(s)")).toBeTruthy();
  });
});
