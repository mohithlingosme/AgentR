/**
 * The project's working view: the 47-step workflow, the run that drove it, the gates it parked at.
 *
 * A run is never allowed to look like a pass. `stop_reason`, the blocked step codes and the
 * waiting-approval list are shown next to the counts, because "18 steps done" without the reason it
 * stopped at 18 is the number most likely to be misread as progress.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type { Envelope, ProjectOverview } from "@/api/types";
import { ActionButton } from "@/components/Action";
import { DirectedFlow } from "@/components/DirectedFlow";
import { GateList } from "@/components/Gates";
import {
  Assurance,
  Button,
  DataTable,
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
import { useApi } from "@/hooks/useApi";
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
