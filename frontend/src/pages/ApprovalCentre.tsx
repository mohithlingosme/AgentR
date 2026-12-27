/**
 * The approval centre: every gate on this machine that is waiting on a person.
 *
 * §12 of the phase-3 brief names the decisions that require a real human — protocol approval, topic
 * promotion, claim and evidence verification, the final manuscript, journal selection, any external
 * contact, any payment. Each of those is an `ApprovalRecord` row, and this page is the one place they are
 * gathered. The dashboard shows how many; here you read what is being asked and sign it.
 *
 * Two things the page must not do. It cannot sign for you: the decide endpoint refuses an actor that is
 * not a named person, and the refusal is shown rather than swallowed. And it must not let a decision look
 * like an act — `performs_gated_action: false` and the backend's own `effect_of_approving` / `does_not_do`
 * strings are printed on each card, because approving PAYMENT_APPROVAL is a note in a database, not a payment.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, getActor } from "@/api/client";
import type { GatesCatalog, PendingApprovals } from "@/api/types";
import { GateList } from "@/components/Gates";
import {
  Assurance,
  Button,
  DataTable,
  ErrorState,
  Loading,
  Panel,
  Pill,
  StatePill,
  formatMoney,
  formatTime,
} from "@/components/ui";
import { honestyNotes, useApi } from "@/hooks/useApi";
import { refreshChrome } from "@/hooks/useChrome";

export function ApprovalCentre() {
  const [showDecided, setShowDecided] = useState(false);
  const pending = useApi<PendingApprovals>(() => api.approvals.pending(), []);
  const all = useApi<PendingApprovals>(
    () => (showDecided ? api.approvals.pending({ include_resolved: true, limit: 200 }) : Promise.resolve(null as never)),
    [showDecided],
  );
  const catalog = useApi<GatesCatalog>(() => api.approvals.gates(), []);

  const reload = () => {
    pending.reload();
    if (showDecided) all.reload();
    refreshChrome();
  };

  const rows = pending.data?.approvals ?? [];
  const byProject = new Map<string, typeof rows>();
  for (const row of rows) {
    const key = row.project || "no project";
    byProject.set(key, [...(byProject.get(key) ?? []), row]);
  }
  const decided = (all.data?.approvals ?? []).filter((row) => String(row.state).toUpperCase() !== "PENDING");

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Human decisions</p>
          <h1 className="page-title mt-1.5">Approval centre</h1>
          <p className="page-lede mt-2 max-w-[68ch]">
            {rows.length} gate{rows.length === 1 ? "" : "s"} waiting. A gate is a request for a person's
            judgement, and the machine may neither raise its own nor answer one.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button onClick={reload}>refresh</Button>
          <Button onClick={() => setShowDecided((v) => !v)} title="the decided rows are kept; nothing is deleted when a gate closes">
            {showDecided ? "hide decided" : "show decided"}
          </Button>
        </div>
      </header>

      {!getActor().name && (
        <div className="surface border-amber/50 bg-amber/8 p-3 text-[12.5px]">
          <Pill tone="warn">no operator name set</Pill>
          <span className="ml-2">
            Open the actor control in the header and give yourself a name. A decision signed by nobody is
            refused with <code>403 human_actor_required</code> — that refusal is the guarantee working, not a
            bug to route around.
          </span>
        </div>
      )}

      {pending.error && <ErrorState error={pending.error} retry={pending.reload} />}
      {pending.loading && !pending.data && <Loading />}

      {catalog.data?.gates && (
        <Panel
          title="What each gate means"
          subtitle="The backend's own catalogue. The right-hand column is the part that is easy to over-read."
        >
          <DataTable
            rows={catalog.data.gates}
            dense
            rowKey={(row) => String(row.gate)}
            columns={[
              { key: "gate", label: "gate", width: "210px", render: (row) => <code className="text-slate">{row.gate}</code> },
              { key: "unlocks", label: "approving it does", render: (row) => <span className="text-[12px] text-verdigris">{row.unlocks}</span> },
              { key: "does_not", label: "approving it does not", render: (row) => <span className="text-[12px] text-oxblood">{row.does_not}</span> },
            ]}
          />
        </Panel>
      )}

      {rows.length === 0 && !pending.loading && (
        <Panel title="Nothing is waiting" subtitle="Which is the normal state. A gate opens when the workflow reaches a decision it is not allowed to make.">
          <p className="text-[12.5px] text-ink-soft">
            Run a workflow, or open a project's overview: gates appear for the protocol, the topic
            promotion, the thesis, an originality conclusion, a paid call, a submission, and so on — seven
            of the forty-seven steps are gated.
          </p>
        </Panel>
      )}

      {[...byProject.entries()].map(([project, gates]) => (
        <GateList
          key={project}
          gates={gates}
          onDecided={reload}
          title={
            <span className="flex items-center gap-2">
              <Link to={`/projects/${project}/overview`} className="underline decoration-rule">
                {project}
              </Link>
              <span className="label-caps">{gates.length} waiting</span>
            </span>
          }
        />
      ))}

      {showDecided && (
        <Panel
          title="Decided"
          subtitle="Closed gates, newest first. The name recorded here is the person who signed, taken from the request header."
          actions={all.loading && !all.data ? <Loading label="reading…" /> : undefined}
        >
          {all.error && <ErrorState error={all.error} retry={all.reload} />}
          <DataTable
            rows={decided}
            dense
            rowKey={(row) => String(row.id)}
            empty="no gate has been decided yet"
            columns={[
              { key: "gate", label: "gate", render: (row) => <code className="text-slate">{row.gate}</code> },
              { key: "project", label: "project", render: (row) => <Link to={`/projects/${row.project}/overview`} className="underline decoration-rule">{row.project}</Link> },
              { key: "title", label: "what was asked", render: (row) => row.title },
              { key: "state", label: "decision", render: (row) => <StatePill state={row.state} /> },
              { key: "by", label: "signed by", render: (row) => <code className="text-[11.5px]">{row.decided_by_user_id || String(row.payload?.decided_by_name ?? "") || "—"}</code> },
              { key: "cost", label: "est. cost", align: "right", render: (row) => formatMoney(row.estimated_cost_inr) },
              { key: "at", label: "decided", align: "right", render: (row) => formatTime(row.decided_at) },
              { key: "note", label: "note", render: (row) => <span className="text-[12px] text-ink-soft">{row.decision_note || "—"}</span> },
            ]}
          />
        </Panel>
      )}

      <Assurance items={[...honestyNotes(pending.data), catalog.data?.note]} tone="warn" />
    </div>
  );
}
