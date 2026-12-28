/**
 * The AI agent operations view: twelve agents, and what each one actually did.
 *
 * §8 of the phase-3 brief asks for a monitor, not a mascot. So the organising question of every card on
 * this page is the one a researcher cannot answer from a progress bar: *did a model write this, or did
 * Python?* The backend already records that per call (`model.origin`, and the `llm_calls` table), and this
 * tab renders it instead of paraphrasing it. An agent that has never run is shown as never having run —
 * even though its roster row carries a default origin of `DETERMINISTIC`, which describes what a future
 * fallback would be, not something that happened.
 *
 * The controls are the ones the API really has: run one agent, run the roster, read the call log. Running
 * an agent writes machine-derived rows and an audit entry; it cannot verify, approve, submit or pay, and
 * no button here is wired to a route that could. §12's protections stay in the backend, untouched.
 *
 * The manifest's per-task drill-down lives here too, on the same log: the gateway stamps the task code on
 * every call it makes, so "what did TASK-004 cost" is answered by grouping rows that already exist rather
 * than by adding a second monitor to disagree with this one.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, getActor } from "@/api/client";
import type { AgentRosterRow, AgentsView, Envelope, ModelLogView, ModelOrigin, TaskWorkersView } from "@/api/types";
import { ActionButton } from "@/components/Action";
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
  Prose,
  StatePill,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { honestyNotes, useApi, usePoll } from "@/hooks/useApi";
import { refreshProject, useChrome } from "@/hooks/useChrome";
import type { TabProps } from "@/tabs/types";

/** Grouped by what the agent contributes, because "twelve boxes" is not an overview. */
const FUNCTIONS: { label: string; blurb: string; agents: string[] }[] = [
  { label: "Direction", blurb: "what to research, and whether the question is worth a paper", agents: ["research_director", "topic_discovery"] },
  { label: "Literature and evidence", blurb: "finding records, then checking what they carry", agents: ["academic_literature", "evidence_auditor"] },
  { label: "Law", blurb: "instruments, holdings and other jurisdictions", agents: ["indian_legal_research", "case_law_analyst", "comparative_research"] },
  { label: "Argument", blurb: "position, critique and prose", agents: ["originality_position", "critical_review", "scholarly_writing"] },
  { label: "Review and venue", blurb: "simulated reviewers and where the paper might go", agents: ["peer_review", "journal_discovery"] },
];

const ORIGIN_TONE: Record<string, "ok" | "warn" | "info" | "machine"> = {
  AI_INFERENCE: "info",
  MODEL_CACHE_HIT: "info",
  DETERMINISTIC: "machine",
  DETERMINISTIC_FALLBACK: "warn",
  NOT_CALLED: "machine",
};

const ORIGIN_WORDS: Record<string, string> = {
  AI_INFERENCE: "a model answered",
  MODEL_CACHE_HIT: "served from cache",
  DETERMINISTIC: "code only, no model",
  DETERMINISTIC_FALLBACK: "code answered after the model did not",
  NOT_CALLED: "no model call made",
};

function originOf(row: AgentRosterRow): ModelOrigin {
  const last = row.last_run ?? {};
  return String(last.origin ?? "") || (row.last_run ? "DETERMINISTIC" : "NOT_CALLED");
}

function OriginPill({ origin, title }: { origin: string; title: string }) {
  return (
    <Pill tone={ORIGIN_TONE[origin] ?? "neutral"} title={title}>
      {ORIGIN_WORDS[origin] ?? origin.replace(/_/g, " ").toLowerCase()}
    </Pill>
  );
}

function AgentCard({
  row,
  ident,
  onRan,
  onShowCalls,
}: {
  row: AgentRosterRow;
  ident: string;
  onRan: () => void;
  onShowCalls: (agent: string) => void;
}) {
  const last = (row.last_run ?? {}) as Record<string, unknown>;
  const ran = Boolean(last.at);
  const invented = Array.isArray(last.invented_references) ? (last.invented_references as string[]) : [];
  const limitations = Array.isArray(last.limitations) ? (last.limitations as string[]) : [];

  return (
    <article className="surface flex flex-col gap-2 p-3">
      <div className="flex flex-wrap items-baseline gap-2">
        <h4 className="text-[14px]">{row.title}</h4>
        <code className="text-[11.5px] text-ink-faint">{row.name}</code>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
        <Pill tone={row.kind === "LLM_ANALYTICAL" ? "info" : row.kind === "EXTERNAL_FETCH" ? "warn" : "machine"}>
          {row.kind.toLowerCase().replace(/_/g, " ")}
        </Pill>
        {row.stage && (
          <Pill tone="neutral" title="the pipeline stage this agent primarily serves">
            {row.stage.replace(/_/g, " ").toLowerCase()}
          </Pill>
        )}
        <span className="text-ink-faint">prompt <code>{row.prompt || "—"}</code></span>
      </div>

      <ul className="space-y-0.5 text-[12px] text-ink-soft">
        {row.duties.map((duty) => (
          <li key={duty.slice(0, 40)}>· {duty}</li>
        ))}
      </ul>

      {ran ? (
        <div className="space-y-1 border-t border-rule pt-2 text-[12px]">
          <div className="flex flex-wrap items-center gap-1.5">
            <OriginPill origin={originOf(row)} title="where the last recorded output came from" />
            <StatePill state={String(last.status ?? "")} />
            <span className="text-ink-faint">{String(last.model ?? last.model_name ?? "no model")}</span>
            <span className="label-caps ml-auto">{formatTime(String(last.at ?? ""))}</span>
          </div>
          <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[11.5px] text-ink-faint tabular-nums">
            <span>{formatNumber(last.latency_ms ?? 0)} ms</span>
            <span>{formatNumber(last.input_tokens ?? 0)} in / {formatNumber(last.output_tokens ?? 0)} out tokens</span>
            {originOf(row) === "DETERMINISTIC_FALLBACK" && (
              <span className="text-amber" title="a model was asked on this run and did not answer, so the deterministic path produced the output">
                the model was asked and did not answer
              </span>
            )}
            {originOf(row) === "AI_INFERENCE" && (
              <span title="the model answered this run">model answered</span>
            )}
            {Boolean(last.attended) && (
              <span title="a person asked for this run, which is what exempts it from LRP_AUTO_RUN_LLM_TASKS">attended</span>
            )}
          </div>
          {invented.length > 0 && (
            <p className="text-[11.5px] text-oxblood">
              {invented.length} reference string(s) this agent produced were not found among the project's
              records and were stripped from its output: {invented.slice(0, 4).join(", ")}
            </p>
          )}
          {limitations.length > 0 && (
            <p className="text-[11.5px] text-ink-faint" title={limitations.join("\n")}>
              {limitations.length} limitation(s) the agent recorded about its own output
            </p>
          )}
        </div>
      ) : (
        <p className="border-t border-rule pt-2 text-[12px] text-ink-faint">
          never run for this project — no output, no model call, nothing recorded
        </p>
      )}

      <div className="mt-auto flex flex-wrap items-center gap-2 pt-1">
        <ActionButton
          label="run this agent"
          title={
            ran
              ? "runs now, against what the project holds today, and persists the trace"
              : "the first run for this agent; anything it cannot support is recorded as a gap, not invented"
          }
          run={async () => (await api.analysis.runAgent(ident, row.name, { actor: getActor().name, payload: {} })) as never}
          onDone={onRan}
        />
        <Button onClick={() => onShowCalls(row.name)} title="every model call this agent made, from the llm_calls table">
          call log
        </Button>
        <Link to={`/projects/${ident}/literature`} className="text-[11.5px] text-verdigris underline decoration-rule">
          source records
        </Link>
      </div>
    </article>
  );
}

function OutputBlock({ output }: { output: Record<string, unknown> }) {
  const data = (output.data ?? {}) as Record<string, unknown>;
  const keys = Object.keys(data);
  return (
    <div className="mt-2 border-t border-rule pt-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatePill state={String(output.status ?? "")} />
        <code className="text-[11.5px] text-ink-faint">{String(output.agent ?? "")}</code>
        {Boolean(output.machine_generated) && (
          <Pill tone="machine" title="written by the platform from the rows on file; nothing it produces is verified by being written">
            machine-derived
          </Pill>
        )}
      </div>
      {output.headline ? <Prose text={String(output.headline)} className="mt-1.5" /> : null}
      {keys.length > 0 ? (
        <details className="mt-2">
          <summary className="cursor-pointer text-[12px] text-ink-soft">
            output fields: {keys.slice(0, 8).join(", ")}
            {keys.length > 8 ? ` +${keys.length - 8} more` : ""}
          </summary>
          <pre className="mt-1.5 max-h-80 overflow-auto rounded-sm border border-rule bg-paper-sunken p-2 text-[11.5px]">
            {JSON.stringify(data, null, 2).slice(0, 6000)}
          </pre>
        </details>
      ) : (
        <p className="mt-1 text-[12px] text-ink-faint">the agent returned no data fields</p>
      )}
      {Array.isArray(output.limitations) && output.limitations.length > 0 && (
        <ul className="mt-1.5 list-disc pl-5 text-[11.5px] text-ink-faint">
          {(output.limitations as string[]).map((line) => (
            <li key={line.slice(0, 40)}>{line}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Calls grouped by the manifest task the gateway stamped on them; `""` means no task owned it. */
interface TaskUse {
  task: string;
  calls: number;
  model: number;
  tokens_in: number;
  tokens_out: number;
  cost: number;
}

/**
 * Aggregated from the rows the log already returns, not from a second counter. The gateway writes
 * `llm_calls.task_instance_id` when a manifest task makes a call, so this is the same evidence the
 * budget ceilings are enforced against — only grouped.
 */
function usageByTask(rows: { task?: string; origin?: string; input_tokens?: number; output_tokens?: number; cost_inr?: number }[]): TaskUse[] {
  const grouped = new Map<string, TaskUse>();
  for (const row of rows) {
    const key = String(row.task ?? "");
    const entry = grouped.get(key) ?? { task: key, calls: 0, model: 0, tokens_in: 0, tokens_out: 0, cost: 0 };
    entry.calls += 1;
    if (row.origin === "AI_INFERENCE" || row.origin === "MODEL_CACHE_HIT") entry.model += 1;
    entry.tokens_in += Number(row.input_tokens ?? 0);
    entry.tokens_out += Number(row.output_tokens ?? 0);
    entry.cost += Number(row.cost_inr ?? 0);
    grouped.set(key, entry);
  }
  return [...grouped.values()].sort(
    (a, b) => Number(Boolean(b.task)) - Number(Boolean(a.task)) || a.task.localeCompare(b.task),
  );
}

export function AgentsTab({ ident }: TabProps) {
  const agents = useApi<AgentsView>(() => api.analysis.agents(ident), [ident]);
  const log = useApi<ModelLogView>(() => api.analysis.modelLog(ident, { limit: 120 }), [ident]);
  const workers = useApi<TaskWorkersView>(() => api.tasks.workers(ident), [ident]);
  const chrome = useChrome();
  const [callsFor, setCallsFor] = useState("");
  const [taskFor, setTaskFor] = useState("");
  const [outputs, setOutputs] = useState<Record<string, Record<string, unknown>>>({});

  const view = agents.data;
  const rows = view?.agents ?? [];
  const grouped = new Map<string, AgentRosterRow[]>();
  for (const row of rows) {
    const group = FUNCTIONS.find((entry) => entry.agents.includes(row.name));
    const key = group ? group.label : "Other";
    grouped.set(key, [...(grouped.get(key) ?? []), row]);
  }
  const allCalls = log.data?.calls ?? [];
  const calls = allCalls.filter(
    (row) => (!callsFor || row.agent === callsFor) && (!taskFor || String(row.task ?? "") === taskFor),
  );
  const usage = usageByTask(allCalls);
  const pools = workers.data?.pools ?? [];
  usePoll(workers.reload, (workers.data?.active ?? 0) > 0);
  const ranCount = rows.filter((row) => Boolean((row.last_run ?? {}).at)).length;

  function reloadAll() {
    agents.reload();
    log.reload();
    workers.reload();
    refreshProject();
  }

  return (
    <div className="space-y-4">
      <Panel
        title="What the roster can honestly claim"
        subtitle="Twelve agents are defined. That is not the same as twelve runs. A card says what actually happened, and says nothing when nothing happened."
        actions={
          <div className="flex items-center gap-2">
            <Pill tone={ranCount ? "info" : "machine"}>{ranCount} of {rows.length || 12} have run here</Pill>
            <Button onClick={() => { agents.reload(); log.reload(); }}>refresh</Button>
          </div>
        }
      >
        {agents.error && <ErrorState error={agents.error} retry={agents.reload} />}
        {agents.loading && !view && <Loading label="reading the roster…" />}
        {view && (
          <KeyValue
            entries={[
              ["backend a run would use", `${String(view.model.backend ?? "none")} · ${String(view.model.model ?? chrome.model?.configured.model ?? "no model")}`],
              ["would it consult a model", view.model.available ? "yes" : "no"],
              ["why not", String(view.model.reason || "—")],
              ["paid-API budget on this project", formatMoney(chrome.project?.budget?.paid_api_remaining_inr ?? 0)],
              ["model call log", view.model_log],
            ]}
          />
        )}
        {!view?.model.available && (
          <p className="mt-2 text-[12px] text-amber">
            With no model reachable, every run below still produces output — from the deterministic path —
            and each card will say so. Nothing on this page shows a fallback as AI analysis.
          </p>
        )}
        <Assurance items={honestyNotes(view)} />
      </Panel>

      <Panel
        title="Run the roster"
        subtitle="The order the pipeline uses. Each agent is asked once against what the project holds; a step that lacks its inputs records that rather than filling the gap."
      >
        <div className="flex flex-wrap items-center gap-2">
          <ActionButton
            tone="primary"
            label="run all twelve in order"
            title="attended=True: this exempts the run from LRP_AUTO_RUN_LLM_TASKS=false, because a person pressed the button"
            run={async () => {
              const value = (await api.analysis.runAllAgents(ident, { actor: getActor().name, payload: {} })) as AgentsView & Envelope;
              const results = (value.results ?? {}) as Record<string, Record<string, unknown>>;
              setOutputs(results);
              return value as never;
            }}
            onDone={reloadAll}
          >
            {(result) =>
              result ? (
                <div className="mt-2 space-y-1.5">
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries((result as AgentsView).origins ?? {}).map(([origin, members]) => (
                      <span key={origin} className="flex items-center gap-1">
                        <OriginPill origin={origin} title={`${members.length} agent(s) reported this`} />
                        <span className="text-[11px] text-ink-faint">{members.join(", ")}</span>
                      </span>
                    ))}
                  </div>
                  {(result as AgentsView).errored?.length ? (
                    <p className="text-[12px] text-oxblood">
                      raised an exception: {(result as AgentsView).errored?.join(", ")} — the card shows
                      what was recorded, and the call log below shows the error text
                    </p>
                  ) : null}
                  <p className="text-[12px] text-ink-soft">
                    {(result as AgentsView).note ?? "each agent reported its own status; the outputs are below"}
                  </p>
                </div>
              ) : null
            }
          </ActionButton>
          <span className="text-[11.5px] text-ink-faint">
            a roster run takes minutes on CPU when a model is installed, and nothing here submits or pays
          </span>
        </div>
        {Object.entries(outputs).map(([agent, output]) => (
          <OutputBlock key={agent} output={output} />
        ))}
      </Panel>

      {[...grouped.entries()].map(([label, members]) => {
        const blurb = FUNCTIONS.find((entry) => entry.label === label)?.blurb ?? "";
        return (
          <section key={label}>
            <h3 className="text-[15px]">{label}</h3>
            <p className="mb-2 text-[12px] text-ink-soft">{blurb}</p>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {members.map((row) => (
                <AgentCard
                  key={row.name}
                  row={row}
                  ident={ident}
                  onRan={reloadAll}
                  onShowCalls={(agent) => {
                    setCallsFor(agent);
                    log.reload();
                    document.getElementById("agent-calls")?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                />
              ))}
            </div>
          </section>
        );
      })}

      <Panel
        title="What each manifest task spent"
        subtitle="The same call log grouped by the task code the gateway stamped on each row. A call no task owns stays listed as unattributed rather than being dropped: a roster run or a pipeline step spends too."
        actions={
          <div className="flex items-center gap-2">
            <Pill tone={(workers.data?.active ?? 0) > 0 ? "info" : "machine"}>
              {formatNumber(workers.data?.active ?? 0)} in flight
            </Pill>
            <Button
              onClick={() => {
                workers.reload();
                log.reload();
              }}
            >
              refresh
            </Button>
          </div>
        }
      >
        {workers.error && <ErrorState error={workers.error} retry={workers.reload} />}
        {log.error && <ErrorState error={log.error} retry={log.reload} />}
        <DataTable
          rows={usage}
          dense
          rowKey={(row) => row.task || "unattributed"}
          empty="no model call has been attributed to a manifest task yet"
          columns={[
            {
              key: "task",
              label: "task",
              width: "150px",
              render: (row) =>
                row.task ? (
                  <code className="text-[11.5px]">{row.task}</code>
                ) : (
                  <Pill tone="machine" title="made outside a manifest task, so no task budget was charged for it">
                    unattributed
                  </Pill>
                ),
            },
            {
              key: "calls",
              label: "calls",
              align: "right",
              width: "132px",
              render: (row) => (
                <span title="how many of these calls a model actually answered">
                  {formatNumber(row.calls)}
                  <span className="text-[11.5px] text-ink-faint"> · {formatNumber(row.model)} by a model</span>
                </span>
              ),
            },
            {
              key: "tokens",
              label: "tokens",
              align: "right",
              render: (row) => (
                <span className="text-[12px] text-ink-soft">
                  {formatNumber(row.tokens_in)} in / {formatNumber(row.tokens_out)} out
                </span>
              ),
            },
            {
              key: "cost",
              label: "cost",
              align: "right",
              width: "92px",
              render: (row) => (
                <span className={row.cost ? "text-oxblood" : "text-ink-faint"}>{formatMoney(row.cost)}</span>
              ),
            },
            {
              key: "show",
              label: "",
              width: "112px",
              render: (row) => (
                <Button
                  onClick={() => {
                    setTaskFor(row.task);
                    setCallsFor("");
                    document.getElementById("agent-calls")?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                  title="filter the call log below to this task"
                >
                  show calls
                </Button>
              ),
            },
          ]}
        />

        <div className="mt-4">
          <div className="label-caps mb-1">worker pools, at the ceilings the claim path enforces</div>
          <DataTable
            rows={pools}
            dense
            rowKey={(row) => row.pool}
            empty="no manifest queue row exists for this project yet"
            columns={[
              { key: "pool", label: "pool", width: "130px", render: (row) => <code className="text-[11.5px]">{row.pool}</code> },
              {
                key: "active",
                label: "in flight",
                align: "right",
                width: "120px",
                render: (row) => (
                  <span
                    className={row.active >= row.capacity ? "text-oxblood" : ""}
                    title={`the worker's claim() refuses to exceed ${row.capacity} active row(s) in this pool, counted inside the same transaction that takes the lease`}
                  >
                    {formatNumber(row.active)} / {formatNumber(row.capacity)}
                  </span>
                ),
              },
              {
                key: "declared",
                label: "declared",
                align: "right",
                width: "120px",
                render: (row) => (
                  <span className="text-[12px] text-ink-faint" title="the parallelism the document asked for; the enforced figure is the smaller one">
                    wants {formatNumber(row.declared)}
                  </span>
                ),
              },
              {
                key: "queued",
                label: "queued",
                align: "right",
                width: "128px",
                render: (row) => (
                  <span className="text-[12px] text-ink-soft">
                    {formatNumber(row.queued)} waiting · {formatNumber(row.waiting_approval)} on a gate
                  </span>
                ),
              },
              {
                key: "leases",
                label: "who holds it",
                render: (row) =>
                  row.held_by.length === 0 ? (
                    <span className="text-[11.5px] text-ink-faint">no lease</span>
                  ) : (
                    <ul className="space-y-1">
                      {row.held_by.map((lease) => (
                        <li key={`${lease.task_id}-${lease.owner}`} className="flex flex-wrap items-baseline gap-x-2 text-[11.5px]">
                          <code>{lease.task_id}</code>
                          <span className="text-ink-faint">{lease.owner}</span>
                          <Pill
                            tone={lease.lease_expired ? "bad" : "neutral"}
                            title="an expired lease is what the reclaim sweep takes back and re-queues; it does not mean the work was lost"
                          >
                            {lease.lease_expired ? "lease expired" : `lease to ${formatTime(lease.lease_until)}`}
                          </Pill>
                          <span className="text-ink-faint">heartbeat {formatTime(lease.heartbeat_at)}</span>
                        </li>
                      ))}
                    </ul>
                  ),
              },
            ]}
          />
          {workers.data && (
            <p className="mt-2 text-[11.5px] text-ink-faint">
              {formatNumber(workers.data.worker_threads_live ?? 0)} of {formatNumber(workers.data.threads ?? 0)} worker
              threads live in this process · {formatNumber(workers.data.rows ?? 0)} queue row(s) on this run's tasks
            </p>
          )}
        </div>
        <Assurance items={[workers.data?.note]} />
      </Panel>

      <Panel
        title="Model call log"
        subtitle="Rows of the llm_calls table for this project. Prompt text is never stored — only a fingerprint — so this table cannot leak manuscript content."
        actions={
          <div className="flex items-center gap-2">
            {callsFor && (
              <Pill tone="info" title="filtering the table below; the endpoint returns the whole recent window">
                {callsFor}
              </Pill>
            )}
            {taskFor && (
              <Pill tone="warn" title="calls the gateway attributed to this manifest task">
                task {taskFor || "unattributed"}
              </Pill>
            )}
            {(callsFor || taskFor) && (
              <Button
                onClick={() => {
                  setCallsFor("");
                  setTaskFor("");
                }}
              >
                show all
              </Button>
            )}
            <Button onClick={log.reload}>refresh</Button>
          </div>
        }
      >
        <div id="agent-calls" />
        {log.error && <ErrorState error={log.error} retry={log.reload} />}
        {log.loading && !log.data && <Loading label="reading the call log…" />}
        <DataTable
          rows={calls}
          dense
          rowKey={(row, index) => `${row.agent}-${row.occurred_at}-${index}`}
          empty={log.data?.count ? "nothing in the recent window matches the filter" : "no model call has been recorded for this project"}
          columns={[
            { key: "at", label: "when", width: "150px", render: (row) => formatTime(row.occurred_at) },
            { key: "agent", label: "agent", render: (row) => <code className="text-[11.5px]">{row.agent}</code> },
            {
              key: "task",
              label: "task",
              width: "96px",
              render: (row) =>
                row.task ? (
                  <code className="text-[11.5px] text-slate" title="the manifest task this call was made for">{row.task}</code>
                ) : (
                  <span className="text-[11.5px] text-ink-faint">—</span>
                ),
            },
            { key: "purpose", label: "purpose", render: (row) => <span className="text-[12px] text-ink-soft">{row.purpose || "—"}</span> },
            {
              key: "origin",
              label: "who produced it",
              render: (row) => (
                <OriginPill
                  origin={row.origin || (row.status === "OK" || row.status === "CACHE_HIT" ? "AI_INFERENCE" : "DETERMINISTIC_FALLBACK")}
                  title={[row.backend, row.model, row.error].filter(Boolean).join(" · ") || "no detail recorded"}
                />
              ),
            },
            { key: "status", label: "status", render: (row) => <StatePill state={row.status} /> },
            { key: "model", label: "model", render: (row) => <span className="text-[11.5px] text-ink-faint">{row.model || "—"}</span> },
            {
              key: "cost",
              label: "cost",
              align: "right",
              render: (row) => (
                <span className={row.cost_inr ? "text-oxblood" : "text-ink-faint"}>{formatMoney(row.cost_inr)}</span>
              ),
            },
            {
              key: "flags",
              label: "flags",
              render: (row) => (
                <span className="flex flex-wrap gap-1">
                  {row.cache_hit && <Pill tone="machine" title="the same prompt was answered earlier and reused">cache</Pill>}
                  {row.fallback_used && <Pill tone="warn" title={row.fallback_reason}>fallback</Pill>}
                  {row.external_upload && <Pill tone="bad" title="text left this machine for a hosted model">external</Pill>}
                  {row.attempts > 1 && <Pill tone="neutral">{row.attempts} attempts</Pill>}
                </span>
              ),
            },
          ]}
        />
        {log.data && Object.keys(log.data.legend ?? {}).length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {Object.entries(log.data.legend ?? {}).map(([key, meaning]) => (
              <span key={key} className="text-[11.5px] text-ink-faint">
                <code>{key}</code> — {String(meaning)}
              </span>
            ))}
          </div>
        )}
        {log.data && (
          <p className="mt-2 text-[11.5px] text-ink-faint">
            {formatNumber(log.data.count)} call(s) shown · {JSON.stringify(log.data.summary).slice(0, 240)}
          </p>
        )}
        {log.data?.count === 0 && (
          <EmptyState>
            the deterministic path ran without ever asking a model, which is what a project with no local
            runtime looks like from the log
          </EmptyState>
        )}
        <Assurance items={[log.data?.note]} />
      </Panel>
    </div>
  );
}
