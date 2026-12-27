/**
 * The project's working view: the 47-step workflow, the run that drove it, the gates it parked at.
 *
 * A run is never allowed to look like a pass. `stop_reason`, the blocked step codes and the
 * waiting-approval list are shown next to the counts, because "18 steps done" without the reason it
 * stopped at 18 is the number most likely to be misread as progress.
 *
 * The second half of the page is the declared task manifest (`config/tasks.json`) running through the
 * same queue: `ManifestExecution` below. It is a section here rather than a tab because there is one
 * workflow board in this product, and a second one would be a second place to lie.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type {
  Envelope,
  ManifestState,
  ProjectOverview,
  TaskArtifactRow,
  TaskArtifactsView,
  TaskBlockedList,
  TaskBoardView,
  TaskBudgetCeilings,
  TaskBudgetView,
  TaskDetailView,
  TaskGraphView,
  TaskRunView,
} from "@/api/types";
import { ActionButton, ResultNote } from "@/components/Action";
import { DirectedFlow } from "@/components/DirectedFlow";
import { GateList } from "@/components/Gates";
import {
  Assurance,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  KeyValue,
  Loading,
  Panel,
  Pill,
  StatePill,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";
import type { Tone } from "@/components/ui";
import { useApi, usePoll } from "@/hooks/useApi";
import { refreshProject, useChrome } from "@/hooks/useChrome";
import type { TabProps } from "@/tabs/types";

interface StepRow extends Record<string, unknown> {
  code: string;
  name: string;
  kind: string;
  stage: string;
  agent?: string;
  approval_gate?: string | null;
  depends_on?: string[];
  status: string;
  headline?: string;
  attempts?: number;
  error?: string;
  actual_cost_inr?: number;
  started_at?: string;
  finished_at?: string;
}

interface PipelineView extends Envelope {
  workflow: string;
  steps_total: number;
  status_tally: Record<string, number>;
  waiting_approval: string[];
  blocked: string[];
  gates: unknown[];
  last_run: ProjectOverview["last_run"];
  steps: StepRow[];
}

const STATUS_ORDER = ["COMPLETED", "RUNNING", "WAITING_APPROVAL", "PENDING", "BLOCKED", "BUDGET_HALTED", "FAILED", "SKIPPED", "UNPLANNED"];

export function OverviewTab({ ident, project, onChanged }: TabProps) {
  const pipeline = useApi<PipelineView>(() => api.pipeline.steps(ident), [ident]);
  const overview = useChrome().project;
  const runs = useApi<{ runs: Record<string, unknown>[] }>(() => api.pipeline.runs(ident), [ident]);
  const [only, setOnly] = useState("");
  const [maxSteps, setMaxSteps] = useState("6");
  const [haltOnBlock, setHaltOnBlock] = useState(true);
  const [queued, setQueued] = useState<{ queue_id: number; run_id: number } | null>(null);

  const reloadAll = () => {
    pipeline.reload();
    refreshProject();
    runs.reload();
    onChanged();
  };

  const tally = pipeline.data?.status_tally ?? {};
  const steps = pipeline.data?.steps ?? [];

  return (
    <div className="space-y-4">
      <DirectedFlow ident={ident} onChanged={reloadAll} />

      <Panel
        title="Run the workflow"
        subtitle="A run plans steps, executes the non-gated ones and parks at each gate. It cannot approve anything, and it stops rather than inventing evidence."
        actions={
          <div className="flex items-center gap-2">
            <ActionButton
              label="resume last run"
              onDone={reloadAll}
              run={async () => (await api.pipeline.resume(ident, { actor: getActor().name })) as never}
            />
            <ActionButton
              tone="primary"
              label="run next steps"
              onDone={reloadAll}
              run={async () => {
                const response = (await api.pipeline.run(ident, {
                  actor: getActor().name,
                  max_steps: Number(maxSteps) || 6,
                  halt_on_block: haltOnBlock,
                  only,
                })) as { status: string; queue_id: number; run_id: number };
                setQueued(response);
                window.setTimeout(reloadAll, 2500);
                return response as never;
              }}
            />
          </div>
        }
      >
        {pipeline.error && <ErrorState error={pipeline.error} retry={pipeline.reload} />}
        {pipeline.loading && !pipeline.data && <Loading />}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="text-[12.5px]">
            <span className="label-caps">max steps this call</span>
            <input
              value={maxSteps}
              onChange={(event) => setMaxSteps(event.target.value.replace(/\D/g, "").slice(0, 3))}
              className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px]"
            />
          </label>
          <label className="text-[12.5px]">
            <span className="label-caps">only this step code</span>
            <input
              value={only}
              placeholder="e.g. S07-discovery"
              onChange={(event) => setOnly(event.target.value)}
              className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px]"
            />
          </label>
          <label className="flex items-end gap-2 pb-1.5 text-[12.5px]">
            <input type="checkbox" checked={haltOnBlock} onChange={(event) => setHaltOnBlock(event.target.checked)} />
            <span>
              halt on block
              <span className="block text-[11px] text-ink-faint">off keeps going past a parked gate</span>
            </span>
          </label>
        </div>

        {queued && (
          <div className="surface mt-3 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone="info">queued as #{queued.queue_id}</Pill>
              <Pill tone="neutral">run {queued.run_id}</Pill>
            </div>
            <p className="mt-1.5 text-[12.5px] text-ink-soft">
              the queue worker executes this request; the panel refreshes on its own. A gate it
              reaches still needs a named human decision.
            </p>
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {STATUS_ORDER.filter((status) => tally[status]).map((status) => (
            <Pill key={status} tone={status === "COMPLETED" ? "ok" : status === "PENDING" ? "neutral" : "warn"}>
              {status.replace(/_/g, " ").toLowerCase()} {tally[status]}
            </Pill>
          ))}
          <span className="label-caps ml-auto">
            {pipeline.data?.workflow} · {formatNumber(pipeline.data?.steps_total ?? 0)} declared steps
          </span>
        </div>
        <Assurance items={[pipeline.data?.note]} />
      </Panel>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.35fr_1fr]">
        <Panel
          title="Workflow steps"
          subtitle="Definition joined with stored task state. UNPLANNED means no run has reached it yet."
          actions={<span className="label-caps">{steps.length} rows</span>}
        >
          <DataTable
            rows={steps}
            dense
            rowKey={(row) => row.code}
            columns={[
              { key: "code", label: "step", width: "128px", render: (row) => <code className="text-[11.5px]">{row.code}</code> },
              {
                key: "name",
                label: "what it does",
                render: (row) => (
                  <div>
                    <div>{row.name}</div>
                    {(row.headline || row.error) && (
                      <div className={`text-[11.5px] ${row.error ? "text-oxblood" : "text-ink-faint"}`}>
                        {String(row.error || row.headline).slice(0, 160)}
                      </div>
                    )}
                    {row.approval_gate ? <div className="label-caps mt-0.5 text-amber">gate {String(row.approval_gate)}</div> : null}
                  </div>
                ),
              },
              { key: "agent", label: "agent", width: "110px", render: (row) => <span className="text-[12px] text-ink-soft">{String(row.agent ?? "—")}</span> },
              { key: "status", label: "status", width: "118px", render: (row) => <StatePill state={row.status} /> },
              {
                key: "cost",
                label: "spent",
                align: "right",
                width: "84px",
                render: (row) => (row.actual_cost_inr ? <span className="text-oxblood">{formatMoney(row.actual_cost_inr)}</span> : <span className="text-ink-faint">₹0</span>),
              },
            ]}
          />
        </Panel>

        <div className="space-y-4">
          {overview?.thesis && (
            <Panel title="Working thesis" subtitle="A hypothesis until a human settles it behind the FINAL_THESIS gate.">
              <KeyValue
                entries={[
                  ["statement", overview.thesis.statement || "not written yet"],
                  ["state", <StatePill key="s" state={overview.thesis.state} />],
                  ["gate", <code key="g" className="text-[12px]">{overview.thesis.gate}</code>],
                  ["decided by", "settled_only_by_human" in (overview.thesis as object) ? "a named person, never the pipeline" : "—"],
                ]}
              />
            </Panel>
          )}

          <Panel title="Runs" subtitle="Each run is a plan plus what actually happened." actions={<Button onClick={runs.reload}>refresh</Button>}>
            {runs.error && <ErrorState error={runs.error} />}
            <DataTable
              rows={(runs.data?.runs ?? []) as Record<string, unknown>[]}
              dense
              rowKey={(row, index) => String(row.id ?? index)}
              empty="no run recorded yet"
              columns={[
                { key: "name", label: "run", render: (row) => String(row.name ?? row.run_name ?? "—") },
                { key: "status", label: "state", render: (row) => <StatePill state={String(row.status ?? "")} /> },
                { key: "done", label: "steps", align: "right", render: (row) => `${String(row.steps_done ?? "—")}/${String(row.steps_total ?? row.steps_planned ?? "—")}` },
                { key: "started", label: "started", align: "right", render: (row) => formatTime(String(row.started_at ?? "")) },
              ]}
            />
          </Panel>
        </div>
      </div>

      <ManifestExecution ident={ident} onChanged={reloadAll} />

      <GateList
        gates={overview?.pending_approvals ?? []}
        onDecided={reloadAll}
        title="Gates opened by this workflow"
        empty="no gate is waiting — run the workflow and it will park at the first one that needs a person"
      />

      {project && (
        <Panel title="Platform guarantees on record" subtitle="Returned by the backend, not written by the front end.">
          <Assurance items={[overview?.network as string, ...(project as unknown as { guarantees?: string[] }).guarantees ?? []]} />
        </Panel>
      )}
    </div>
  );
}

// -------------------------------------------------------- tasks.py (manifest execution)

/**
 * The manifest's twelve states, printed in the order a reader scans them: the states that mean a person
 * is the next mover sit next to the states that mean the machine still has it.
 */
const MANIFEST_ORDER: ManifestState[] = [
  "pending",
  "ready",
  "claimed",
  "running",
  "validating",
  "retry_wait",
  "blocked",
  "needs_human_review",
  "completed",
  "failed",
  "cancelled",
  "skipped",
];

/** Which states mean the board is still moving, and so worth re-reading on a timer. */
const MANIFEST_LIVE: ManifestState[] = ["ready", "claimed", "running", "validating", "retry_wait"];

const MANIFEST_TONE: Record<string, Tone> = {
  pending: "neutral",
  ready: "machine",
  claimed: "info",
  running: "info",
  validating: "info",
  retry_wait: "warn",
  blocked: "bad",
  needs_human_review: "warn",
  completed: "ok",
  failed: "bad",
  cancelled: "neutral",
  skipped: "neutral",
};

/** Why each word was chosen, so a state on screen says who decided it rather than only looking busy. */
const MANIFEST_MEANING: Record<string, string> = {
  pending: "declared in the document; no run has reached it",
  ready: "its dependencies are met — waiting for a worker to claim it",
  claimed: "a worker holds a lease on it, so nothing else may take it",
  running: "a worker is inside the handler",
  validating: "the handler returned; the output is being checked against its own contract",
  retry_wait: "failed in a way its policy allows again, waiting out the backoff",
  blocked: "cannot move: an unmet dependency, a spent budget or a policy refusal",
  needs_human_review: "parked at a gate — only a named person can settle it, on the approvals route",
  completed: "done, with its artifact and its events on record",
  failed: "attempts spent; another one needs a human authorisation",
  cancelled: "a person called it off, and its dependents are blocked on it",
  skipped: "the document declared it not applicable",
};

const DOT_CLASS: Record<Tone, string> = {
  neutral: "bg-rule",
  ok: "bg-verdigris",
  warn: "bg-amber",
  bad: "bg-oxblood",
  info: "bg-slate",
  machine: "bg-ink-faint",
};

function ManifestPill({ state }: { state: string }) {
  return (
    <Pill
      tone={MANIFEST_TONE[state] ?? "neutral"}
      title={MANIFEST_MEANING[state] ?? "a state this build has never seen — the row is shown anyway, not dropped"}
    >
      {state.replace(/_/g, " ").toLowerCase()}
    </Pill>
  );
}

/**
 * All twelve, including the ones at zero. An empty cell is information: nothing-is-blocked and this-
 * board-cannot-tell-me-whether-anything-is-blocked must not look the same.
 */
function StateStrip({ states }: { states: Record<string, number> }) {
  const unseen = Object.keys(states).filter((key) => !MANIFEST_ORDER.includes(key));
  return (
    <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-4 lg:grid-cols-6">
      {[...MANIFEST_ORDER, ...unseen].map((state) => {
        const key = String(state);
        const count = states[key] ?? 0;
        const loud = count > 0 && (MANIFEST_TONE[key] === "bad" || MANIFEST_TONE[key] === "warn");
        return (
          <div
            key={key}
            title={MANIFEST_MEANING[key] ?? "declared by a newer document than this build understands"}
            className={`min-w-0 rounded-sm border border-rule px-2 py-1.5 ${count ? "bg-paper-raised" : "bg-paper/40"}`}
          >
            <div className="label-caps truncate">{key.replace(/_/g, " ")}</div>
            <div
              className={`font-display text-[20px] leading-none tabular-nums ${
                loud ? "text-oxblood" : count ? "text-ink" : "text-ink-faint/55"
              }`}
            >
              {count}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** A refusal is content, not a blank page: the board renders what the backend said, and with which code. */
function Refusal({ error }: { error?: { code: string; message: string; kind: string; request_id?: string } }) {
  if (!error) return null;
  return (
    <div className="rounded-sm border border-oxblood/40 bg-oxblood/8 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone="bad">{error.kind || "refused"}</Pill>
        <code className="text-[12px] text-oxblood">{error.code}</code>
      </div>
      <p className="mt-1.5 text-[12.5px] text-ink-soft">{error.message}</p>
      {error.request_id && (
        <p className="mt-1 text-[11.5px] text-ink-faint">
          request id <code>{error.request_id}</code> — the same id the audit log carries
        </p>
      )}
    </div>
  );
}

/**
 * The dependency graph, drawn from the compiled plan: `order` and `edges` are what the scheduler claims
 * against, so this is the engine's own ordering rendered. The nodes are real buttons, which makes the
 * picture keyboard-navigable and makes it select the same task the table selects.
 */
function TaskGraph({
  graph,
  stateOf,
  selected,
  onSelect,
}: {
  graph: NonNullable<TaskGraphView["graph"]>;
  stateOf: (code: string) => string;
  selected: string;
  onSelect: (code: string) => void;
}) {
  const NODE_W = 132;
  const NODE_H = 44;
  const GAP_X = 54;
  const GAP_Y = 10;

  const parents = new Map<string, string[]>();
  for (const edge of graph.edges) parents.set(edge.to, [...(parents.get(edge.to) ?? []), edge.from]);

  const depth = new Map<string, number>();
  const columns: string[][] = [];
  for (const code of graph.order) {
    const incoming = parents.get(code) ?? [];
    const level = incoming.length ? Math.max(...incoming.map((p) => (depth.get(p) ?? 0) + 1)) : 0;
    depth.set(code, level);
    columns[level] = [...(columns[level] ?? []), code];
  }

  const place = new Map<string, { x: number; y: number }>();
  columns.forEach((members, level) => {
    members.forEach((code, index) => place.set(code, { x: level * (NODE_W + GAP_X), y: index * (NODE_H + GAP_Y) }));
  });
  const width = Math.max(1, columns.length) * (NODE_W + GAP_X) - GAP_X;
  const height = Math.max(1, ...columns.map((column) => column.length)) * (NODE_H + GAP_Y) - GAP_Y;
  const names = new Map(graph.nodes.map((node) => [node.task_id, node.name]));

  return (
    <div>
      <div className="overflow-x-auto">
        <div className="relative" style={{ width, height }}>
          <svg width={width} height={height} className="pointer-events-none absolute inset-0" aria-hidden="true">
            {graph.edges.map((edge) => {
              const from = place.get(edge.from);
              const to = place.get(edge.to);
              if (!from || !to) return null;
              const x1 = from.x + NODE_W;
              const y1 = from.y + NODE_H / 2;
              const x2 = to.x;
              const y2 = to.y + NODE_H / 2;
              const bend = Math.max(16, (x2 - x1) / 2);
              return (
                <path
                  key={`${edge.from}->${edge.to}`}
                  d={`M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`}
                  className="stroke-rule"
                  fill="none"
                  strokeWidth={1.25}
                />
              );
            })}
          </svg>
          {[...place.entries()].map(([code, point]) => {
            const state = stateOf(code);
            const tone = MANIFEST_TONE[state] ?? "neutral";
            return (
              <button
                key={code}
                type="button"
                onClick={() => onSelect(code)}
                aria-pressed={selected === code}
                title={`${names.get(code) ?? code} — ${MANIFEST_MEANING[state] ?? state}`}
                className={`absolute flex flex-col justify-center gap-0.5 rounded-control border px-2 text-left transition-colors ${
                  selected === code ? "border-slate bg-paper-sunken" : "border-rule bg-paper-raised hover:bg-paper-sunken/70"
                }`}
                style={{ left: point.x, top: point.y, width: NODE_W, height: NODE_H }}
              >
                <span className="flex items-center gap-1.5">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${DOT_CLASS[tone]}`} />
                  <code className="text-[11.5px]">{code}</code>
                </span>
                <span className="truncate text-[11px] text-ink-faint">{state.replace(/_/g, " ")}</span>
              </button>
            );
          })}
        </div>
      </div>
      <p className="mt-2 text-[11.5px] text-ink-faint">
        arrows point from a prerequisite to the task that needs it · entry <code>{graph.entry.join(", ") || "—"}</code> ·
        terminal <code>{graph.terminal.join(", ") || "—"}</code>
      </p>
    </div>
  );
}

/**
 * One ceiling against what a task actually spent. A ceiling the document never set is drawn as a number
 * with no bar: unset is not unlimited, and a full-width bar would read as no-room-left for a limit that
 * was never declared.
 */
function BudgetBar({
  label,
  used,
  ceiling,
  declared,
  money = false,
  unsetMeans,
}: {
  label: string;
  used: number;
  ceiling: number | null | undefined;
  declared: boolean;
  money?: boolean;
  unsetMeans?: string;
}) {
  const shown = money ? formatMoney(used) : formatNumber(used);
  if (!declared || ceiling == null || ceiling <= 0) {
    return (
      <div className="flex flex-wrap items-baseline gap-x-2 py-1 text-[12px]" title={unsetMeans}>
        <span className="label-caps">{label}</span>
        <span className="tabular-nums text-ink-soft">{shown}</span>
        <span className="text-ink-faint">no ceiling declared — not unlimited</span>
      </div>
    );
  }
  const ratio = Math.min(1, used / ceiling);
  const atLimit = ratio >= 1;
  return (
    <div className="py-1">
      <div className="flex flex-wrap items-baseline gap-x-2 text-[12px]">
        <span className="label-caps">{label}</span>
        <span className="tabular-nums text-ink-soft">
          {shown} / {money ? formatMoney(ceiling) : formatNumber(ceiling)}
        </span>
        <span className={`text-[11.5px] ${atLimit ? "text-oxblood" : "text-ink-faint"}`}>
          {atLimit ? "at its ceiling" : `${Math.round(ratio * 100)}%`}
        </span>
      </div>
      <div
        className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-paper-sunken"
        role="progressbar"
        aria-label={`${label} against its ceiling`}
        aria-valuenow={Math.round(ratio * 100)}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={`h-1.5 rounded-full ${atLimit ? "bg-oxblood" : "bg-verdigris"}`}
          style={{ width: `${Math.max(ratio * 100, 2)}%` }}
        />
      </div>
    </div>
  );
}

function BudgetBars({ budget }: { budget: TaskBudgetView }) {
  const ceilings = budget.ceilings ?? ({} as TaskBudgetCeilings);
  const declared = new Set(ceilings.declared ?? []);
  // `declared` marks the four counters, whose default of 0 cannot distinguish "fetches nothing" from
  // "nobody said". Money needs no marker: `orchestration/manifest.py` leaves `cost_limit` absent when
  // the document did not set one, so a number there is the rule and its absence is not.
  const costDeclared = typeof ceilings.cost_limit === "number";
  const used = budget.used ?? { model_calls: 0, input_tokens: 0, output_tokens: 0, external_requests: 0 };
  const halted = Object.keys(budget.halted_by ?? {});
  return (
    <div>
      <div className="label-caps mb-1">budget, as this document set it</div>
      <BudgetBar label="model calls" used={used.model_calls} ceiling={ceilings.max_model_calls} declared={declared.has("max_model_calls")} unsetMeans={budget.unset_means} />
      <BudgetBar label="input tokens" used={used.input_tokens} ceiling={ceilings.max_input_tokens} declared={declared.has("max_input_tokens")} unsetMeans={budget.unset_means} />
      <BudgetBar label="output tokens" used={used.output_tokens} ceiling={ceilings.max_output_tokens} declared={declared.has("max_output_tokens")} unsetMeans={budget.unset_means} />
      <BudgetBar label="external requests" used={used.external_requests} ceiling={ceilings.max_external_requests} declared={declared.has("max_external_requests")} unsetMeans={budget.unset_means} />
      <BudgetBar label="cost" used={budget.cost_inr ?? 0} ceiling={ceilings.cost_limit} declared={costDeclared} money unsetMeans={budget.unset_means} />
      {halted.length > 0 && (
        <p className="mt-1.5 text-[12px] text-oxblood">
          stopped by policy: <code>{JSON.stringify(budget.halted_by).slice(0, 200)}</code>
        </p>
      )}
    </div>
  );
}

function ArtifactTable({ rows, empty }: { rows: TaskArtifactRow[]; empty: string }) {
  return (
    <DataTable
      rows={rows}
      dense
      rowKey={(row) => String(row.id)}
      empty={empty}
      columns={[
        { key: "task", label: "task", width: "96px", render: (row) => <code className="text-[11.5px]">{row.task_code || "—"}</code> },
        {
          key: "type",
          label: "artifact",
          render: (row) => (
            <div className="min-w-0">
              <div className="truncate text-[12.5px]">{row.artifact_type || row.kind}</div>
              <div className="text-[11px] text-ink-faint">
                {row.storage} · {formatNumber(row.bytes)} bytes · <code>{String(row.sha256).slice(0, 12)}</code>
              </div>
            </div>
          ),
        },
        {
          key: "contract",
          label: "contract",
          width: "158px",
          render: (row) => (
            <div className="flex flex-wrap items-center gap-1">
              <Pill
                tone={row.contract_ok ? "ok" : "bad"}
                title={
                  row.contract_ok
                    ? "every field its output contract declared is present — a field check, not a finding of legal truth"
                    : `missing: ${(row.missing_fields ?? []).join(", ") || "the contract did not say"}`
                }
              >
                {row.contract_ok ? "fields present" : "contract miss"}
              </Pill>
              {!row.pass_to_dependents && (
                <Pill tone="warn" title="its dependents stay blocked instead of building on an output that missed its contract">
                  blocked downstream
                </Pill>
              )}
            </div>
          ),
        },
        { key: "by", label: "produced by", width: "120px", render: (row) => <span className="text-[11.5px] text-ink-faint">{row.generated_by || "—"}</span> },
        { key: "at", label: "when", align: "right", width: "110px", render: (row) => formatTime(row.created_at) },
      ]}
    />
  );
}

/**
 * One task as the run stands it: the persisted row, the declaration behind it, what its output passed,
 * and the three commands that belong to a person. Nothing on this card decides a gate — retry, release
 * and cancel are marked `humanOnly` because the backend refuses them from a machine actor.
 */
function TaskDetail({ ident, code, onDone }: { ident: string; code: string; onDone: () => void }) {
  const detail = useApi<TaskDetailView>(() => api.tasks.detail(ident, code), [ident, code]);
  const [note, setNote] = useState("");
  const body = () => ({ actor: getActor().name, note });
  const task = detail.data?.task;
  const declared = detail.data?.declared;
  const artifacts = (detail.data?.artifacts ?? []).filter((row) => row.task_code === code);
  const events = detail.data?.events ?? [];

  return (
    <div className="mt-3 space-y-3 border-t border-rule pt-3">
      {detail.error && <ErrorState error={detail.error} retry={detail.reload} />}
      {detail.loading && !detail.data && <Loading label="reading the task…" />}
      {task && (
        <div className="flex flex-wrap items-center gap-2">
          <code className="text-[13px]">{task.task_id}</code>
          <ManifestPill state={task.manifest_state} />
          <span className="text-[11.5px] text-ink-faint">
            engine row <code>{task.task_status || "—"}</code> · queue <code>{task.queue_state || "none"}</code>
            {task.queue_owner ? ` · held by ${task.queue_owner}` : ""}
          </span>
          <span className="ml-auto">
            <Button onClick={detail.reload} title="re-reads this card; it advances nothing">
              re-read
            </Button>
          </span>
        </div>
      )}
      {task && task.blockers.length > 0 && (
        <ul className="list-disc pl-5 text-[12.5px] text-oxblood">
          {task.blockers.map((line) => (
            <li key={line.slice(0, 60)}>{line}</li>
          ))}
        </ul>
      )}
      {task?.error && <p className="text-[12.5px] text-oxblood">last error: {task.error}</p>}

      {declared && task && (
        <KeyValue
          entries={[
            ["declared as", `${declared.task_type}${declared.priority ? ` · ${String(declared.priority).toLowerCase()}` : ""}`],
            ["worker pool", `${declared.worker_pool || "—"} · max ${formatNumber(declared.max_parallel_instances)} instance(s)`],
            ["output contract", <code key="oc" className="text-[12px]">{declared.output_contract?.artifact_type || "none declared"}</code>],
            ["fields it must carry", (declared.output_contract?.required_fields ?? []).join(", ") || "the document declared none"],
            ["fields it cannot emit", Object.keys(declared.output_contract?.declared_not_emitted ?? {}).join(", ") || "—"],
            ["gate", <code key="g" className="text-[12px]">{task.gate || "none"}</code>],
            ["attempts", `${formatNumber(task.attempts)} of ${formatNumber(task.max_attempts)}`],
            ["spent / estimated", `${formatMoney(task.cost_inr)} / ${formatMoney(task.estimated_cost_inr)}`],
            ["started, finished", `${formatTime(task.started_at)} → ${formatTime(task.finished_at) || "—"}`],
          ]}
        />
      )}

      {detail.data?.budget && <BudgetBars budget={detail.data.budget} />}

      <div>
        <div className="label-caps mb-1">artifacts this task produced</div>
        <ArtifactTable rows={artifacts} empty="this task has produced no artifact yet" />
      </div>

      <div>
        <div className="label-caps mb-1">its event stream</div>
        {events.length === 0 ? (
          <p className="text-[12px] text-ink-faint">no task event recorded under this code yet</p>
        ) : (
          <ol className="space-y-1">
            {events.map((event) => (
              <li key={event.event_id} className="flex flex-wrap items-baseline gap-x-2 text-[12px]">
                <span className="tabular-nums text-ink-faint">{formatTime(event.timestamp)}</span>
                <code className="text-[11.5px] text-slate">{event.action}</code>
                <span className="text-[11.5px] text-ink-faint">
                  {event.actor_type}
                  {event.agent_role ? ` · ${event.agent_role}@${event.agent_version}` : ""}
                </span>
                {event.policy_decision && (
                  <Pill tone="warn" title="what the policy layer recorded about this step">
                    {event.policy_decision}
                  </Pill>
                )}
                <span className="text-[11px] text-ink-faint">cursor {event.cursor}</span>
              </li>
            ))}
          </ol>
        )}
      </div>

      <div className="flex flex-wrap items-end gap-2 border-t border-rule pt-3">
        <label className="min-w-[220px] flex-1 text-[12.5px]">
          <span className="label-caps">note for whichever command you press</span>
          <input
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="why — stored on the event, never used to justify itself"
            className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px]"
          />
        </label>
        <ActionButton
          label="authorise another attempt"
          humanOnly
          title="only a person may reopen a spent budget; the earlier attempts stay on the row"
          onDone={onDone}
          run={() => api.tasks.retry(ident, code, body())}
        />
        <ActionButton
          label="wake it"
          humanOnly
          title="returns work whose gate a person has already settled; it cannot decide a gate"
          onDone={onDone}
          run={() => api.tasks.release(ident, code, body())}
        />
        <ActionButton
          label="cancel this task"
          humanOnly
          tone="danger"
          confirm="cancel"
          title="stops this task and blocks what hangs off it; a lease already in flight is left to finish"
          onDone={onDone}
          run={() => api.tasks.cancel(ident, code, body())}
        />
      </div>
    </div>
  );
}

/**
 * The declared task manifest, executed by the queue this product already has.
 *
 * Every figure here is read back from persisted rows through `/tasks/*`: states come from
 * `research_tasks` joined to `run_queue`, artifacts from the contract report written with each one, the
 * budgets from the counters the gateway increments at call time. The commands stop where a machine's
 * authority stops — `plan + queue` and `wake settled gates` move work, and the three on a task card are
 * signed by a named person or refused.
 */
export function ManifestExecution({ ident, onChanged }: { ident: string; onChanged: () => void }) {
  const board = useApi<TaskBoardView>(() => api.tasks.board(ident), [ident]);
  const graph = useApi<TaskGraphView>(() => api.tasks.graph(ident), [ident]);
  const blocked = useApi<TaskBlockedList>(() => api.tasks.blocked(ident), [ident]);
  const artifacts = useApi<TaskArtifactsView>(() => api.tasks.artifacts(ident, { limit: 120 }), [ident]);
  const [selected, setSelected] = useState("");

  const rows = board.data?.tasks ?? [];
  const live = rows.some((row) => MANIFEST_LIVE.includes(row.manifest_state));
  usePoll(board.reload, live);
  usePoll(blocked.reload, live);
  usePoll(artifacts.reload, live);

  const stateOf = (code: string) => String(rows.find((row) => row.task_id === code)?.manifest_state ?? "pending");
  const refreshed = () => {
    board.reload();
    graph.reload();
    blocked.reload();
    artifacts.reload();
    onChanged();
  };
  const gaps = board.data?.gaps ?? [];
  const waiting = board.data?.waiting_human ?? [];

  return (
    <div className="space-y-4" id="manifest-execution">
      <Panel
        title="Manifest execution"
        subtitle="The declared workflow document (config/tasks.json) compiled into this platform's own run queue — the same queue, leases and gates as the 47-step runner above. A second engine would only be a second place for the two to disagree."
        actions={
          <div className="flex items-center gap-2">
            <ActionButton
              label="wake settled gates"
              title="re-plans and releases only work whose gate a person has already decided; it decides nothing itself"
              onDone={refreshed}
              run={async () => (await api.tasks.resume(ident, { actor: getActor().name })) as never}
            />
            <ActionButton
              tone="primary"
              label="plan + queue the manifest"
              title="creates the task rows and enqueues the ready ones; refuses to re-plan while a worker holds a lease"
              onDone={refreshed}
              run={async () => {
                const value = (await api.tasks.run(ident, { actor: getActor().name })) as TaskRunView;
                window.setTimeout(refreshed, 2500);
                return value as never;
              }}
            >
              {(result) => {
                if (!result) return null;
                const outcome = result as TaskRunView;
                return (
                  <>
                    <ResultNote result={result} />
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                      <Pill tone="info">{formatNumber(outcome.planned ?? 0)} task(s) planned</Pill>
                      <Pill tone="machine">{formatNumber((outcome.ready ?? []).length)} ready now</Pill>
                      {outcome.gaps ? <Pill tone="warn">{formatNumber(outcome.gaps)} declared gap(s)</Pill> : null}
                    </div>
                  </>
                );
              }}
            </ActionButton>
            <Button onClick={refreshed} title="re-reads the board from the database; nothing here advances the run">
              refresh
            </Button>
          </div>
        }
      >
        {board.error && <ErrorState error={board.error} retry={board.reload} />}
        {board.loading && !board.data && <Loading label="reading the task rows…" />}
        {board.data?.status === "rejected" && <Refusal error={board.data.error} />}
        {board.data?.status === "ok" && (
          <>
            <div className="mb-3 flex flex-wrap items-center gap-2 text-[12px]">
              {board.data.run ? (
                <>
                  <code className="text-[12px]">{board.data.run.code}</code>
                  <StatePill state={board.data.run.status} />
                  <span className="text-ink-faint">
                    started by <code>{board.data.run.actor || "—"}</code> ({board.data.run.actor_kind || "?"}) ·{" "}
                    {formatTime(board.data.run.started_at)}
                  </span>
                  {board.data.run.stop_reason && (
                    <Pill tone="bad" title="why the run stopped where it did">
                      stop reason {board.data.run.stop_reason}
                    </Pill>
                  )}
                  {board.data.run.cancel_requested && <Pill tone="warn">cancellation requested</Pill>}
                </>
              ) : (
                <span className="text-ink-faint">
                  no manifest run recorded — what follows is the plan the document declares today
                </span>
              )}
              {waiting.length > 0 && (
                <Pill tone="warn" title="tasks parked at a gate; the decision itself belongs to the approvals list below">
                  {formatNumber(waiting.length)} waiting on a person
                </Pill>
              )}
              <span className="label-caps ml-auto">{formatNumber(board.data.count)} declared task(s)</span>
            </div>

            <StateStrip states={(board.data.states ?? {}) as Record<string, number>} />

            <div className="mt-3">
              <DataTable
                rows={rows}
                dense
                rowKey={(row) => row.task_id}
                empty="no manifest run has created its task rows yet"
                onRowClick={(row) => setSelected((current) => (current === row.task_id ? "" : row.task_id))}
                isSelected={(row) => selected === row.task_id}
                columns={[
                  { key: "id", label: "task", width: "104px", render: (row) => <code className="text-[11.5px]">{row.task_id}</code> },
                  {
                    key: "name",
                    label: "what it does",
                    render: (row) => (
                      <div className="min-w-0">
                        <div className="truncate">{row.name || row.task_type}</div>
                        <div className="text-[11.5px] text-ink-faint">
                          {row.task_type.toLowerCase().replace(/_/g, " ")} · pool <code>{row.worker_pool || "—"}</code>
                          {row.artifact_type ? ` → ${row.artifact_type.toLowerCase()}` : ""}
                        </div>
                        {row.blockers.length > 0 && (
                          <div className="text-[11.5px] text-oxblood">{row.blockers.slice(0, 2).join(" · ")}</div>
                        )}
                        {row.error && <div className="text-[11.5px] text-oxblood">{String(row.error).slice(0, 140)}</div>}
                        {row.gate && (
                          <div className="label-caps mt-0.5 text-amber">
                            gate {row.gate}
                            {row.gate_required ? " · needs a person" : " · settled"}
                          </div>
                        )}
                      </div>
                    ),
                  },
                  { key: "state", label: "manifest state", width: "140px", render: (row) => <ManifestPill state={row.manifest_state} /> },
                  {
                    key: "queue",
                    label: "queue",
                    width: "120px",
                    render: (row) => (
                      <span className="text-[11.5px] text-ink-faint">
                        {row.queue_state ? <code>{row.queue_state}</code> : "not queued"}
                        {row.queue_owner ? <span className="block truncate">{row.queue_owner}</span> : null}
                      </span>
                    ),
                  },
                  {
                    key: "attempts",
                    label: "tries",
                    align: "right",
                    width: "70px",
                    render: (row) => (
                      <span className={row.attempts >= row.max_attempts ? "text-oxblood" : ""}>
                        {formatNumber(row.attempt || row.attempts)}/{formatNumber(row.max_attempts)}
                      </span>
                    ),
                  },
                  {
                    key: "cost",
                    label: "spent",
                    align: "right",
                    width: "92px",
                    render: (row) =>
                      row.cost_inr ? (
                        <span className="text-oxblood" title={`estimated ${formatMoney(row.estimated_cost_inr)}`}>
                          {formatMoney(row.cost_inr)}
                        </span>
                      ) : (
                        <span className="text-ink-faint">₹0</span>
                      ),
                  },
                  {
                    key: "gap",
                    label: "gaps",
                    align: "right",
                    width: "64px",
                    render: (row) =>
                      row.gap_count ? (
                        <Pill tone="warn" title="what this task declares that this build cannot honour">
                          {formatNumber(row.gap_count)}
                        </Pill>
                      ) : (
                        <span className="text-ink-faint">—</span>
                      ),
                  },
                ]}
              />
            </div>

            {selected ? (
              <TaskDetail ident={ident} code={selected} onDone={refreshed} />
            ) : (
              <p className="mt-2 text-[11.5px] text-ink-faint">
                select a task for its declaration, budget, artifacts, events and the human-only commands.
              </p>
            )}
          </>
        )}
        <Assurance items={[board.data?.note]} />
      </Panel>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.2fr_1fr]">
        <Panel
          title="What depends on what"
          subtitle="The compiled graph the scheduler reads against: a task is claimable only once its prerequisites are complete and their artifacts passed their own contracts."
          actions={<span className="label-caps">{formatNumber(graph.data?.graph?.nodes.length ?? 0)} nodes</span>}
        >
          {graph.error && <ErrorState error={graph.error} retry={graph.reload} />}
          {graph.data?.status === "rejected" && <Refusal error={graph.data.error} />}
          {graph.data?.graph ? (
            <TaskGraph graph={graph.data.graph} stateOf={stateOf} selected={selected} onSelect={setSelected} />
          ) : (
            !graph.loading && <EmptyState>the document did not compile, so there is no graph to draw</EmptyState>
          )}
          {graph.data?.platform_states && graph.data.platform_states.length > 0 && (
            <p className="mt-2 text-[11.5px] text-ink-faint">
              states the platform can actually reach: {graph.data.platform_states.join(", ")}
            </p>
          )}
          <Assurance items={[graph.data?.note]} />
        </Panel>

        <Panel
          title="Not moving, and what would move it"
          subtitle="Blocked is the platform speaking: an unmet dependency, a spent budget, a gate waiting for a named person. Nothing here is retried on a timer."
          actions={<Pill tone={blocked.data?.count ? "warn" : "neutral"}>{formatNumber(blocked.data?.count ?? 0)} stalled</Pill>}
        >
          {blocked.error && <ErrorState error={blocked.error} retry={blocked.reload} />}
          <DataTable
            rows={blocked.data?.tasks ?? []}
            dense
            rowKey={(row) => row.task_id}
            empty="nothing is parked right now"
            onRowClick={(row) => setSelected(row.task_id)}
            isSelected={(row) => selected === row.task_id}
            columns={[
              { key: "id", label: "task", width: "100px", render: (row) => <code className="text-[11.5px]">{row.task_id}</code> },
              { key: "state", label: "state", width: "140px", render: (row) => <ManifestPill state={row.manifest_state} /> },
              {
                key: "needs",
                label: "what would move it",
                render: (row) => {
                  const moves = Array.isArray(row.needs) ? row.needs : row.needs ? [row.needs] : row.blockers;
                  return (
                    <ul className="space-y-0.5 text-[12px] text-ink-soft">
                      {moves.slice(0, 3).map((line) => (
                        <li key={String(line).slice(0, 50)}>· {String(line)}</li>
                      ))}
                    </ul>
                  );
                },
              },
            ]}
          />
          {blocked.data?.human_only && blocked.data.human_only.length > 0 && (
            <p className="mt-2 text-[12px] text-amber">
              these need a person, not another attempt: <code>{blocked.data.human_only.join(", ")}</code>
            </p>
          )}
          <Assurance items={[blocked.data?.note]} />
        </Panel>
      </div>

      <Panel
        title="Artifacts and the contracts they were checked against"
        subtitle="A contract miss keeps a task's dependents blocked rather than letting a thin output propagate. It is a field check: an artifact that passes still carries claims with their own verification status."
        actions={
          <span className="flex items-center gap-2">
            <Pill tone="ok">{formatNumber(artifacts.data?.contract_ok_count ?? 0)} pass</Pill>
            <Pill tone="neutral">{formatNumber(artifacts.data?.count ?? 0)} on record</Pill>
          </span>
        }
      >
        {artifacts.error && <ErrorState error={artifacts.error} retry={artifacts.reload} />}
        <ArtifactTable rows={artifacts.data?.artifacts ?? []} empty="no manifest artifact has been written for this project yet" />
        <Assurance items={[artifacts.data?.note]} />
      </Panel>

      <Panel
        title="Declared gaps"
        subtitle="What the document asks for that this build cannot honour: tools with no adapter behind them, roles with no registered agent, quality checks with no implementation. They stay on screen whether or not a run has started, because the honest answer to whether it can do a thing is written here before anything executes."
        actions={<Pill tone={gaps.length ? "warn" : "neutral"}>{formatNumber(gaps.length)} declared</Pill>}
      >
        {gaps.length === 0 ? (
          <EmptyState>
            the document asks for nothing this build cannot do — worth reading as a claim about this file, not a
            fact about the platform
          </EmptyState>
        ) : (
          <ul className="space-y-1.5">
            {gaps.map((gap) => (
              <li key={`${gap.kind}-${gap.code}-${gap.task_id ?? ""}`} className="flex flex-wrap items-baseline gap-x-2 text-[12.5px]">
                <Pill tone="warn" title={gap.kind.replace(/_/g, " ")}>
                  {gap.kind.replace(/_/g, " ").toLowerCase()}
                </Pill>
                <code className="text-[11.5px] text-slate">{gap.code}</code>
                {gap.task_id && <span className="text-[11.5px] text-ink-faint">on {gap.task_id}</span>}
                <span className="min-w-0 flex-1 text-ink-soft">{gap.detail}</span>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

