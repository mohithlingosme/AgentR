/**
 * Per-task spend is a grouping of the log the platform already keeps, not a second monitor.
 *
 * The panel "What each manifest task spent" in `AgentsTab.tsx` aggregates the rows of
 * `GET /projects/{code}/analysis/model-log` by the task code the gateway stamped on each one —
 * `llm_calls.task_instance_id`, the same column `services/tasks.py` charges a task budget against. The
 * brief forbids a duplicate agent monitor, so the drill-down has to filter *this* tab's call log rather
 * than open anything new. Two failures look fine on screen and are cheap to catch here:
 *
 *  - a call no task owns disappears. "What did this project spend" is not the same question as "what did
 *    its tasks spend", and the difference is exactly the calls no budget was charged for — a roster run
 *    or a pipeline step. Dropping them makes the totals look like the whole project's.
 *  - the grouping stops being the log. If the panel's counts no longer add up to the rows the endpoint
 *    returned, then a second view of the world exists and will drift from the first.
 *
 * So the assertions are on which rows appear, what they sum to, and how many rows the call log holds
 * before and after a click.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  analysis: {
    agents: vi.fn(),
    modelLog: vi.fn(),
    runAgent: vi.fn(),
    runAllAgents: vi.fn(),
  },
  tasks: { workers: vi.fn() },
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

/** The header's cached reads: a paid-API budget of zero is the platform default, not a test's choice. */
vi.mock("@/hooks/useChrome", () => ({
  useChrome: () => ({
    model: { configured: { model: "qwen2.5:7b" } },
    project: { budget: { paid_api_remaining_inr: 0 } },
  }),
  refreshProject: vi.fn(),
}));

import { AgentsTab } from "@/tabs/AgentsTab";

const call = (over: Record<string, unknown> = {}) => ({
  id: 1,
  agent: "peer_review",
  purpose: "review",
  backend: "ollama",
  model: "qwen2.5:7b",
  status: "OK",
  origin: "AI_INFERENCE",
  fallback_used: false,
  fallback_reason: "",
  cache_hit: false,
  external_upload: false,
  attempts: 1,
  latency_ms: 480,
  prompt_chars: 900,
  output_chars: 620,
  input_tokens: 300,
  output_tokens: 120,
  cost_inr: 0,
  error: "",
  occurred_at: "2026-12-27T10:00:00+00:00",
  fingerprint: "aa1001aa1001",
  ...over,
});

/**
 * Four calls, two groups: a task owns the first two (`evidence_auditor`), and the last two are the
 * unowned spend — one with an empty `task`, one with the key absent, which are the same row in the
 * table but arrive differently from the endpoint.
 */
const CALLS = [
  call({
    id: 1,
    task: "TASK-004",
    agent: "evidence_auditor",
    purpose: "audit",
    origin: "AI_INFERENCE",
    input_tokens: 300,
    output_tokens: 120,
    occurred_at: "2026-12-27T10:04:00+00:00",
  }),
  call({
    id: 2,
    task: "TASK-004",
    agent: "evidence_auditor",
    purpose: "audit",
    origin: "DETERMINISTIC",
    backend: "none",
    model: "",
    input_tokens: 150,
    output_tokens: 60,
    occurred_at: "2026-12-27T10:05:00+00:00",
  }),
  call({ id: 3, task: "", agent: "peer_review", fingerprint: "cc1003cc1003" }),
  call({ id: 4, agent: "research_director", origin: "DETERMINISTIC", fingerprint: "dd1004dd1004" }),
];

const modelLog = (calls: Record<string, unknown>[]) => ({
  status: "ok",
  project: "PRJ-1",
  count: calls.length,
  summary: { total: calls.length },
  legend: { AI_INFERENCE: "a model answered" },
  calls,
  note: "the llm_calls rows for this project",
});

/** The roster is empty on purpose: this test is about the call log, and an agent that never ran says so. */
const roster = {
  status: "ok",
  project: "PRJ-1",
  count: 0,
  agents: [],
  order: [],
  model: { backend: "none", model: "", available: false, reason: "no model is configured on this machine" },
  model_log: "data/logs/model_calls.jsonl",
  backend_state: {},
  note: "the roster is what is defined, not what has run",
};

const workers = {
  status: "ok",
  project: "PRJ-1",
  active: 0,
  running: 0,
  queued: 0,
  by_state: {},
  pools: [
    {
      pool: "analysis",
      capacity: 2,
      declared: 4,
      active: 1,
      queued: 3,
      waiting_approval: 1,
      rows: 5,
      held_by: [
        {
          task_id: "TASK-004",
          owner: "worker-2",
          state: "RUNNING",
          attempt: 1,
          lease_until: "2026-12-27T10:09:00+00:00",
          lease_expired: false,
          heartbeat_at: "2026-12-27T10:06:30+00:00",
        },
      ],
    },
  ],
  tasks: [],
  threads: 4,
  worker_threads_live: 1,
  note: "pool ceilings come from the same function the worker calls",
};

function attributionTable(): HTMLTableElement {
  const panel = screen.getByRole("heading", { name: "What each manifest task spent" }).closest("section");
  const table = panel?.querySelectorAll("table")[0];
  expect(table).toBeDefined();
  return table as unknown as HTMLTableElement;
}

function logPanel(): HTMLElement {
  return screen.getByRole("heading", { name: "Model call log" }).closest("section") as HTMLElement;
}

function usageRows(): HTMLElement[] {
  return Array.from(attributionTable().querySelectorAll("tbody tr"));
}

/** The `calls` column, as the number the panel printed rather than the "· n by a model" beside it. */
function callsIn(row: HTMLElement): number {
  const printed = row.querySelectorAll("td")[1].textContent?.match(/^[\d,]+/)?.[0] ?? "";
  return Number(printed.replace(/,/g, ""));
}

beforeEach(() => {
  // jsdom has no scrollIntoView, and "show calls" scrolls the log into view after filtering.
  Element.prototype.scrollIntoView = () => {};
  apiMock.analysis.agents.mockResolvedValue(roster);
  apiMock.analysis.modelLog.mockResolvedValue(modelLog(CALLS));
  apiMock.tasks.workers.mockResolvedValue(workers);
});

async function renderTab() {
  render(<AgentsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);
  await screen.findByRole("heading", { name: "What each manifest task spent" });
  await waitFor(() => expect(usageRows().length).toBeGreaterThan(0));
}

describe("AgentsTab per-task spend", () => {
  it("keeps an unowned call in the table instead of dropping it", async () => {
    await renderTab();
    const rows = usageRows();
    expect(rows).toHaveLength(2);
    // Attributed tasks first, so the unattributed group cannot hide the work a budget was charged for.
    expect(rows[0].querySelector("code")?.textContent).toBe("TASK-004");
    expect(rows[1].textContent).toContain("unattributed");
    // Nothing was lost by grouping: the two rows hold every call the log returned.
    expect(rows.reduce((total, row) => total + callsIn(row), 0)).toBe(CALLS.length);
  });

  it("counts the calls a model answered apart from the deterministic ones", async () => {
    await renderTab();
    const rows = usageRows();
    expect(rows[0].textContent).toContain("2");
    expect(rows[0].textContent).toContain("· 1 by a model");
    expect(rows[1].textContent).toContain("· 1 by a model");
    // summed, not taken from the first row of the group
    expect(rows[0].textContent).toContain("450 in / 180 out");
  });

  it("filters the existing call log rather than opening a second one", async () => {
    await renderTab();
    const log = logPanel();
    const logRows = () => log.querySelectorAll("tbody tr").length;
    expect(logRows()).toBe(CALLS.length);

    fireEvent.click(within(usageRows()[0]).getByRole("button", { name: "show calls" }));

    await waitFor(() => expect(logRows()).toBe(2));
    expect(within(log).getByText("task TASK-004")).toBeTruthy();
    expect(log.textContent).toContain("evidence_auditor");
    expect(log.textContent).not.toContain("research_director");

    fireEvent.click(within(log).getByRole("button", { name: "show all" }));
    await waitFor(() => expect(logRows()).toBe(CALLS.length));
  });

  it("says nothing was attributed rather than printing a group that did not happen", async () => {
    apiMock.analysis.modelLog.mockResolvedValue(modelLog([]));
    render(<AgentsTab ident="PRJ-1" project={null} onChanged={vi.fn()} />);
    const panel = screen
      .getByRole("heading", { name: "What each manifest task spent" })
      .closest("section") as HTMLElement;
    await within(panel).findByText("no model call has been attributed to a manifest task yet");
    // The table is absent, not merely empty: a group with a zero in it would read as a task that spent.
    const heads = Array.from(panel.querySelectorAll("table")).map(
      (table) => table.querySelectorAll("thead th")[0]?.textContent ?? "",
    );
    expect(heads).not.toContain("task");
  });

  it("reports the pool ceiling and who holds the lease beside the spend", async () => {
    await renderTab();
    const panel = screen
      .getByRole("heading", { name: "What each manifest task spent" })
      .closest("section") as HTMLElement;
    const pools = panel.querySelectorAll("table")[1];
    expect(pools?.textContent).toContain("1 / 2");
    expect(pools?.textContent).toContain("wants 4");
    expect(pools?.textContent).toContain("3 waiting · 1 on a gate");
    expect(pools?.textContent).toContain("TASK-004");
    expect(within(panel).getByText(/worker threads live in this process/)).toBeTruthy();
  });
});
