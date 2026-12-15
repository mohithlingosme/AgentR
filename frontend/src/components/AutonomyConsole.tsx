/**
 * The one button and the live console behind it.
 *
 * Starting a research project is one primary act: the brief is written once, the backend opens a
 * durable run, and from then on this panel only *reads*. It does not drive the workflow step by
 * step, because the run is a row plus a daemon thread on the server — closing the tab, sleeping
 * the laptop or losing the network pauses the page, not the research. The panel says that, and the
 * run rows carry the backend's own status, phase, heartbeat and next human decision.
 *
 * Everything a person must still do is a named decision: approving a topic, the protocol, a venue,
 * a gate, the evidence review or the final manuscript. Those appear here as "decision waiting" and
 * are signed in the approval centre or the project flow; approving wakes the run automatically.
 */
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiError, api, getActor } from "@/api/client";
import type { FlowRunRow, FlowRunsView, FlowRunView, Stats } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  EmptyState,
  ErrorState,
  KeyValue,
  Loading,
  Panel,
  Pill,
  StatePill,
  TextArea,
  TextField,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi, usePoll } from "@/hooks/useApi";
import { refreshChrome, useChrome } from "@/hooks/useChrome";

const LIVE_STATUSES = new Set(["RUNNING", "QUEUED"]);

function nextLabel(row: FlowRunRow): string {
  const next = row.next_action;
  if (!next) return "—";
  if (next.type === "choose_topic") return "approve a research topic";
  if (next.type === "approve_protocol") return "approve the protocol";
  if (next.type === "choose_target") return "choose the publication target";
  if (next.type === "approve_gate") return `decide the ${next.gate ?? "gate"} gate`;
  if (next.type === "review_evidence") return "review the evidence ledger";
  if (next.type === "inspect_failure") return "a step failed and needs attention";
  if (next.type === "blocked") return "blocked — a human step is required";
  if (next.type === "complete") return "complete; submission remains yours";
  return next.label ?? next.type;
}

function recommendation(row: FlowRunRow): string {
  const next = row.next_action;
  if (!next) return "";
  if (next.type === "choose_topic" && next.candidates?.length) {
    const top = [...next.candidates].sort((a, b) => Number(b.composite ?? 0) - Number(a.composite ?? 0))[0];
    return `deterministic shortlist ranks "${top.working_title ?? top.code}" first (score ${top.composite ?? "—"}); the choice is yours`;
  }
  if (next.type === "choose_target" && next.candidates?.length) {
    const top = [...next.candidates].sort((a, b) => Number(b.match_score ?? 0) - Number(a.match_score ?? 0))[0];
    return `highest eight-factor fit: "${top.title ?? top.code}" (${top.match_score ?? "—"}); legitimacy ${top.legitimacy_state || "not yet verified"}`;
  }
  if (next.type === "approve_protocol" && next.protocol) {
    return next.protocol.missing_fields?.length
      ? `the protocol is missing ${next.protocol.missing_fields.length} field(s) — read it before signing`
      : "every declared field is filled; the method is still yours to accept";
  }
  return "";
}

function RunRow({ row, onChanged }: { row: FlowRunRow; onChanged: () => void }) {
  const run: FlowRunView = row.run;
  const live = LIVE_STATUSES.has(run.status);
  const waiting = run.status === "WAITING_HUMAN";
  const advice = recommendation(row);
  return (
    <li className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Link to={`/projects/${row.project.code}/overview`} className="text-[13px] underline decoration-rule">
          {row.project.title}
        </Link>
        <code className="text-[11.5px] text-ink-faint">{run.code}</code>
        <StatePill state={run.status} />
        {live && (
          <span className="flex items-center gap-1.5 text-[11.5px] text-slate">
            <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-verdigris" />
            backend thread live · heartbeat {formatTime(run.heartbeat_at)}
          </span>
        )}
        {waiting && (
          <Link to="/approvals" className="label-caps text-amber underline decoration-amber/40">
            decision waiting →
          </Link>
        )}
        {row.pending_approvals > 0 && (
          <Pill tone="warn">{row.pending_approvals} gate(s) waiting</Pill>
        )}
        {row.project.is_sample_data && <Pill tone="warn">sample data</Pill>}
      </div>

      <div className="mt-2 grid gap-2 text-[12px] sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <div className="label-caps">phase</div>
          <div className="text-ink-soft">{row.current_phase || run.current_phase || "—"}</div>
        </div>
        <div>
          <div className="label-caps">steps done</div>
          <div className="text-ink-soft">
            {formatNumber(run.steps_done)} of {formatNumber(row.progress?.steps_total ?? 0)} ·{" "}
            {formatNumber(run.chunks)} chunk(s)
          </div>
        </div>
        <div>
          <div className="label-caps">
            {row.next_action?.requires === "human" ? "next human act" : "next machine step"}
          </div>
          <div className="text-ink-soft">{nextLabel(row)}</div>
        </div>
        <div>
          <div className="label-caps">budget</div>
          <div className="text-ink-soft">
            {formatMoney(row.project.budget_spent_inr)} / {formatMoney(row.project.budget_max_inr)}
            {row.project.paid_api_approved ? " · paid APIs approved" : " · paid APIs blocked"}
          </div>
        </div>
      </div>

      {advice && <p className="mt-2 text-[11.5px] text-ink-faint">{advice}</p>}
      {run.stop_reason && <p className="mt-1 text-[11.5px] text-oxblood">stopped: {run.stop_reason}</p>}
      {run.last_error && <p className="mt-1 text-[11.5px] text-oxblood">error: {run.last_error}</p>}

      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Link to={`/projects/${row.project.code}/overview`}>
          <Button tone="primary">open the research console</Button>
        </Link>
        {run.can_resume && (
          <ActionButton
            label="resume the run"
            onDone={onChanged}
            run={() => api.flow.resume(row.project.code, { actor: getActor().name || "directed-flow" })}
          />
        )}
        {run.can_cancel && (
          <ActionButton
            tone="danger"
            label="cancel run"
            confirm="CANCEL"
            onDone={onChanged}
            run={() => api.flow.cancel(row.project.code, {
              actor: getActor().name || "directed-flow",
              note: "cancelled from the home console",
            })}
          />
        )}
        <span className="text-[11px] text-ink-faint">
          resuming or cancelling touches the run only; it approves nothing and deletes nothing
        </span>
      </div>
    </li>
  );
}

export function AutonomyConsole({ stats, onChanged }: { stats: Stats | null; onChanged: () => void }) {
  const navigate = useNavigate();
  const chrome = useChrome();
  const runs = useApi<FlowRunsView>(() => api.flow.runs(), []);
  const [draft, setDraft] = useState({ title: "", problem: "", jurisdiction: "India", comparators: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const actor = getActor();

  const anyLive = (runs.data?.runs ?? []).some((row) => LIVE_STATUSES.has(row.run.status));
  usePoll(runs.reload, anyLive);

  const reload = () => {
    runs.reload();
    refreshChrome();
    onChanged();
  };

  const totalSpent = (stats?.projects ?? []).reduce(
    (sum, row) => sum + Number(row.budget?.spent_inr ?? 0), 0);
  const totalCeiling = (stats?.projects ?? []).reduce(
    (sum, row) => sum + Number(row.budget?.max_inr ?? 0), 0);
  const gatesWaiting = chrome.approvals?.approvals?.length ?? 0;
  const enabledProviders = chrome.providers?.enabled?.length ?? 0;
  const model = chrome.model;

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const created = (await api.projects.create({
        title: draft.title.trim(),
        research_problem: draft.problem.trim(),
        jurisdiction: draft.jurisdiction.trim() || "India",
        comparators: draft.comparators.split(",").map((s) => s.trim()).filter(Boolean),
      })) as { project: { code: string } };
      const code = created.project.code;
      await api.flow.start(code, { actor: actor.name || "directed-flow", max_steps: 40 });
      reload();
      navigate(`/projects/${code}/overview`);
    } catch (exc) {
      setError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setBusy(false);
    }
  }

  const canStart = draft.title.trim().length >= 3 && !busy;

  return (
    <div className="space-y-4">
      <Panel
        title={
          <span className="block">
            <span className="eyebrow block">One action</span>
            <span className="mt-1 block">Start a research paper</span>
          </span>
        }
        subtitle="Describe the paper once. The backend opens a durable run that discovers topics, investigates gaps and stops at the first decision that is yours — approving the topic. There is no step-by-step continue."
        actions={
          <div className="flex items-center gap-2">
            <Pill tone={anyLive ? "info" : "neutral"}>
              {anyLive ? "a run is executing" : "no run executing"}
            </Pill>
            <Button onClick={reload}>refresh</Button>
          </div>
        }
      >
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.25fr_1fr]">
          <div className="space-y-3">
            <TextField
              label="working title"
              value={draft.title}
              onChange={(title) => setDraft((prev) => ({ ...prev, title }))}
              placeholder="Legal accountability for agentic AI in India's financial sector"
            />
            <TextArea
              label="the research problem"
              value={draft.problem}
              onChange={(problem) => setDraft((prev) => ({ ...prev, problem }))}
              rows={3}
              placeholder="What is unsettled, why it matters, and what the paper should establish."
            />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <TextField
                label="jurisdiction"
                value={draft.jurisdiction}
                onChange={(jurisdiction) => setDraft((prev) => ({ ...prev, jurisdiction }))}
              />
              <TextField
                label="comparators"
                value={draft.comparators}
                onChange={(comparators) => setDraft((prev) => ({ ...prev, comparators }))}
                placeholder="United Kingdom, Singapore"
                hint="comma separated; optional"
              />
            </div>
            {error && <ErrorState error={error} />}
            <div className="flex flex-wrap items-center gap-3">
              <Button tone="primary" disabled={!canStart} onClick={start} title="creates the project, starts the backend run and opens the console">
                {busy ? "starting the run…" : "Start research"}
              </Button>
              <span className="text-[11.5px] text-ink-faint">
                {draft.title.trim().length < 3
                  ? "a title of at least three characters is required"
                  : "creates one project and one run; no topic, source or claim is written until the workflow reaches it"}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <KeyValue
              entries={[
                ["acting as", actor.name || "no operator name — set one in the header"],
                [
                  "researcher profile",
                  <Link key="p" to="/platform#profile" className="underline decoration-rule">
                    edit saved interests
                  </Link>,
                ],
                [
                  "local model",
                  model
                    ? `${model.configured.model || "none configured"} · ${model.status.replace(/_/g, " ")}`
                    : "not read yet",
                ],
                ["providers", `${enabledProviders} switched on · paid APIs ${chrome.settings?.network?.allow_paid_apis ? "ON" : "OFF"}`],
                ["spend", `${formatMoney(totalSpent)} of ${formatMoney(totalCeiling)} across ${formatNumber(stats?.project_count ?? 0)} project(s)`],
                ["gates waiting", formatNumber(gatesWaiting)],
              ]}
            />
            <p className="text-[11.5px] text-ink-faint">
              The run uses the configured local model where inference is needed, falls back to
              deterministic processing where it is not, and refuses paid calls while the paid switch
              is off. Unpublished manuscript text never leaves this machine without explicit permission.
            </p>
          </div>
        </div>
        <Assurance
          items={[
            chrome.settings?.network?.allow_paid_apis
              ? "paid APIs are switched on by the environment; a charge still needs a human approval"
              : "paid APIs are off; no chargeable request can be made by the run",
            "the machine may raise a gate and may never answer one; approval also wakes the run",
            model?.inference_possible === false
              ? "the configured model is not usable right now, so inference steps will record that rather than silently substituting another model"
              : undefined,
          ]}
        />
      </Panel>

      <Panel
        title="Research runs"
        subtitle="One row per project, newest first. The status and heartbeat come from the backend run row; this page only displays them."
        actions={<Button onClick={reload}>refresh</Button>}
      >
        {runs.error && <ErrorState error={runs.error} retry={runs.reload} />}
        {runs.loading && !runs.data && <Loading label="reading runs…" />}
        {runs.data && runs.data.runs.length === 0 && (
          <EmptyState>no run exists yet — write a brief above and press “Start research”</EmptyState>
        )}
        {runs.data && runs.data.runs.length > 0 && (
          <ul className="space-y-2">
            {runs.data.runs.map((row) => (
              <RunRow key={row.run.id} row={row} onChanged={reload} />
            ))}
          </ul>
        )}
        {runs.data && <p className="mt-2 text-[11.5px] text-ink-faint">{String(runs.data.note ?? "")}</p>}
      </Panel>
    </div>
  );
}
