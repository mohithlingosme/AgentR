/**
 * The landing view: every project on this machine, and the state of the money and the gates.
 *
 * Nothing here is a summary the UI invents. Each number comes from `/stats` or `/approvals`, and the
 * two charts are the two things a researcher actually runs out of — evidence that has been checked,
 * and budget that has been spent.
 *
 * Creation lives in the wizard, not on this page. A second inline form would be a second answer to
 * "how do I start", and the two would drift.
 */
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { api } from "@/api/client";
import type { GateRow, PendingApprovals, ProjectSummary, Stats } from "@/api/types";
import { AutonomyConsole } from "@/components/AutonomyConsole";
import { SampleProject } from "@/components/SampleProject";
import {
  Assurance,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  LinkButton,
  Loading,
  Metric,
  Panel,
  Pill,
  StatePill,
  VerificationPill,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";

const CHART_COLORS = {
  sources: "#2c3e57",
  verified: "#1d6a57",
  fulltext: "#7d500a",
  spent: "#782b25",
  remaining: "#d7cebd",
};

const CHART_FONT = {
  fontSize: 11.5,
  fill: "#4c463c",
  fontFamily: "Segoe UI Variable Text, Segoe UI, system-ui, sans-serif",
};

const CHART_TOOLTIP = {
  background: "#fffdf8",
  border: "1px solid #d7cebd",
  borderRadius: 8,
  fontSize: 12,
  boxShadow: "0 10px 30px -18px rgba(24,22,16,0.4)",
};

function EvidenceChart({ rows }: { rows: Stats["projects"] }) {
  const data = rows.map((row) => {
    const library = (row.library ?? {}) as Record<string, number>;
    return {
      name: row.code,
      recorded: Number(library.sources ?? 0),
      "human-verified": Number(library.verified_sources ?? 0),
      "full text captured": Number(library.full_text_extracted ?? 0),
    };
  });
  if (!data.length) return <EmptyState>no projects yet</EmptyState>;
  const summary = data
    .map((row) => `${row.name}: ${row.recorded} recorded, ${row["human-verified"]} human-verified, ${row["full text captured"]} with full text`)
    .join("; ");
  return (
    <figure role="img" aria-label={`Evidence per project — ${summary}`} className="m-0">
      <ResponsiveContainer width="100%" height={Math.max(200, 48 * data.length + 56)}>
        <BarChart data={data} layout="vertical" margin={{ left: 8, right: 16, top: 4 }}>
          <CartesianGrid horizontal={false} stroke="#d7cebd" strokeDasharray="2 4" />
          <XAxis type="number" tick={CHART_FONT} axisLine={false} tickLine={false} allowDecimals={false} />
          <YAxis type="category" dataKey="name" width={92} tick={CHART_FONT} axisLine={false} tickLine={false} />
          <Tooltip cursor={{ fill: "rgba(44,62,87,0.06)" }} contentStyle={CHART_TOOLTIP} />
          <Legend wrapperStyle={{ fontSize: 11.5, color: "#4c463c", paddingTop: 6 }} iconSize={9} />
          <Bar dataKey="recorded" fill={CHART_COLORS.sources} radius={[0, 2, 2, 0]} maxBarSize={14} />
          <Bar dataKey="human-verified" fill={CHART_COLORS.verified} radius={[0, 2, 2, 0]} maxBarSize={14} />
          <Bar dataKey="full text captured" fill={CHART_COLORS.fulltext} radius={[0, 2, 2, 0]} maxBarSize={14} />
        </BarChart>
      </ResponsiveContainer>
    </figure>
  );
}

function BudgetChart({ rows }: { rows: Stats["projects"] }) {
  const data = rows.map((row) => ({
    name: row.code,
    spent: Number(row.budget?.spent_inr ?? 0),
    remaining: Math.max(0, Number(row.budget?.remaining_inr ?? 0)),
  }));
  if (!data.length) return <EmptyState>no projects yet</EmptyState>;
  const summary = data.map((row) => `${row.name}: ₹${row.spent} spent, ₹${row.remaining} remaining`).join("; ");
  return (
    <figure role="img" aria-label={`Budget per project — ${summary}`} className="m-0">
      <ResponsiveContainer width="100%" height={Math.max(200, 48 * data.length + 56)}>
        <BarChart data={data} layout="vertical" margin={{ left: 8, right: 16, top: 4 }}>
          <CartesianGrid horizontal={false} stroke="#d7cebd" strokeDasharray="2 4" />
          <XAxis type="number" tick={CHART_FONT} axisLine={false} tickLine={false} />
          <YAxis type="category" dataKey="name" width={92} tick={CHART_FONT} axisLine={false} tickLine={false} />
          <Tooltip
            cursor={{ fill: "rgba(120,43,37,0.06)" }}
            formatter={(value) => formatMoney(Number(value ?? 0))}
            contentStyle={CHART_TOOLTIP}
          />
          <Legend wrapperStyle={{ fontSize: 11.5, color: "#4c463c", paddingTop: 6 }} iconSize={9} />
          <Bar dataKey="spent" stackId="inr" fill={CHART_COLORS.spent} maxBarSize={14} />
          <Bar dataKey="remaining" stackId="inr" fill={CHART_COLORS.remaining} radius={[0, 2, 2, 0]} maxBarSize={14} />
        </BarChart>
      </ResponsiveContainer>
    </figure>
  );
}

export function Dashboard() {
  const stats = useApi<Stats>(() => api.system.stats(), []);
  const projects = useApi<{ projects: ProjectSummary[] }>(() => api.projects.list(), []);
  const gates = useApi<PendingApprovals>(() => api.approvals.pending(), []);
  const [showSample, setShowSample] = useState(false);

  const reloadAll = () => {
    stats.reload();
    projects.reload();
    gates.reload();
  };

  const body = stats.data;
  const perProject = body?.projects ?? [];
  const totals = perProject.reduce(
    (acc, row) => {
      const library = (row.library ?? {}) as Record<string, number>;
      acc.sources += Number(library.sources ?? 0);
      acc.verified += Number(library.verified_sources ?? 0);
      acc.spent += Number(row.budget?.spent_inr ?? 0);
      acc.gates += Number(row.pending_approvals ?? 0);
      return acc;
    },
    { sources: 0, verified: 0, spent: 0, gates: 0 },
  );

  const empty = !projects.loading && !projects.error && (projects.data?.projects.length ?? 0) === 0;

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Local workspace</p>
          <h1 className="page-title mt-1.5">Research dashboard</h1>
          <p className="page-lede mt-2 max-w-[68ch]">
            Every figure on this page is read from the SQLite database on this machine — provenance and
            budget are the backend&apos;s numbers, not the page&apos;s.
            {body ? ` ${formatNumber(body.database?.table_count)} tables · ${body.database?.size_mb} MB on disk.` : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={reloadAll}>refresh</Button>
          <Button
            onClick={() => setShowSample((value) => !value)}
            title="the sample project is flagged synthetic and seeded through the existing idempotent command; nothing is created until you type its code"
          >
            {showSample ? "hide the sample project" : "explore a sample research project"}
          </Button>
          <LinkButton
            to="/projects/new"
            tone="primary"
            title="five steps: brief, design, sources, AI configuration, review"
          >
            New research project
          </LinkButton>
        </div>
      </header>

      {showSample && <SampleProject onChanged={reloadAll} />}

      <AutonomyConsole stats={stats.data} onChanged={reloadAll} />

      {stats.error && <ErrorState error={stats.error} retry={stats.reload} />}
      {stats.loading && !stats.data && <Loading />}

      {!empty && (
        <>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Metric label="projects" value={formatNumber(body?.project_count ?? 0)} hint="rows in research_projects" />
          <Metric
            label="recorded sources"
            value={formatNumber(totals.sources)}
            hint={`${totals.verified} of them verified by a named human`}
          />
          <Metric label="spent" value={formatMoney(totals.spent)} hint="declared or observed expenditure, in INR" />
          <Metric label="gates waiting" value={formatNumber(totals.gates)} hint="approvals no machine can decide" />
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Panel
            title="Evidence state"
            subtitle="Recorded sources against what a person has verified and what has full text captured. A bar that stays grey means the claim cannot be carried yet."
          >
            <EvidenceChart rows={perProject} />
          </Panel>
          <Panel
            title="Budget state"
            subtitle="Spent versus remaining, per project. The default ceiling is INR 200 per paper and the paid-API budget starts at zero."
          >
            <BudgetChart rows={perProject} />
          </Panel>
        </div>

        <Panel title="Projects" subtitle="Open a project for the seventeen workspaces."
          actions={<span className="label-caps">{projects.data?.projects?.length ?? 0} shown</span>}>
          {projects.error && <ErrorState error={projects.error} retry={projects.reload} />}
          {projects.loading && !projects.data && <Loading />}
          <DataTable
            rows={projects.data?.projects ?? []}
            rowKey={(row) => String(row.code)}
            empty="no project yet — create one from the button above, or seed the labelled sample project"
            columns={[
              {
                key: "title",
                label: "project",
                render: (row) => (
                  <div>
                    <Link to={`/projects/${row.code}/overview`} className="text-[13.5px] text-ink underline decoration-rule hover:decoration-ink">
                      {row.title}
                    </Link>
                    <div className="label-caps mt-0.5 flex flex-wrap items-center gap-1.5">
                      <span>{row.code} · {row.jurisdiction}</span>
                      {row.comparator_jurisdictions?.length ? <span>{row.comparator_jurisdictions.length} comparator(s)</span> : null}
                      {row.is_sample_data && (
                        <Pill tone="warn" title="seeded illustrative content — every record here is unverified by design">
                          sample data
                        </Pill>
                      )}
                    </div>
                  </div>
                ),
              },
              { key: "stage", label: "stage", render: (row) => <Pill tone="info">{row.current_stage || "not started"}</Pill> },
              {
                key: "thesis",
                label: "thesis",
                render: (row) => <StatePill state={row.thesis_state} />,
              },
              {
                key: "readiness",
                label: "readiness",
                align: "right",
                render: (row) => {
                  const pct = Math.round(Number(row.publication_readiness ?? 0) * 100);
                  return (
                    <span className="inline-flex items-center justify-end gap-2" title="platform-derived readiness signal, not a journal's opinion">
                      <span aria-hidden className="h-1 w-12 overflow-hidden rounded-full bg-paper-sunken">
                        <span className="block h-full rounded-full bg-slate" style={{ width: `${Math.min(100, Math.max(0, pct))}%` }} />
                      </span>
                      <span className="tabular-nums">{pct}%</span>
                    </span>
                  );
                },
              },
              {
                key: "budget",
                label: "budget",
                align: "right",
                render: (row) => (
                  <span className={Number(row.budget_spent_inr) > Number(row.budget_max_inr) * 0.9 ? "text-oxblood" : ""}>
                    {formatMoney(row.budget_spent_inr)} / {formatMoney(row.budget_max_inr)}
                  </span>
                ),
              },
              {
                key: "paid",
                label: "paid APIs",
                render: (row) =>
                  row.paid_api_approved ? (
                    <VerificationPill status="PARTIALLY_VERIFIED" title={`approved ceiling ${formatMoney(row.paid_api_budget_inr)}`} />
                  ) : (
                    <Pill tone="machine" title="the global switch and this project's ceiling are both zero">
                      blocked
                    </Pill>
                  ),
              },
              { key: "updated", label: "updated", align: "right", render: (row) => formatTime(row.updated_at) },
            ]}
          />
        </Panel>

        <Panel
          title="Gates waiting on a person"
          subtitle="Approving a gate records a decision. It never performs the gated act — nothing is submitted, paid or sent by pressing a button here."
          actions={<Button onClick={gates.reload}>refresh</Button>}
        >
          {gates.error && <ErrorState error={gates.error} retry={gates.reload} />}
          {gates.loading && !gates.data && <Loading />}
          <DataTable
            rows={gates.data?.approvals ?? []}
            rowKey={(row: GateRow) => String(row.id)}
            empty="no gate is waiting"
            columns={[
              { key: "gate", label: "gate", render: (row) => <code className="text-slate">{row.gate}</code> },
              { key: "project", label: "project", render: (row) => <Link to={`/projects/${row.project}/overview`} className="underline decoration-rule">{row.project}</Link> },
              { key: "title", label: "what is being asked", render: (row) => row.title },
              { key: "cost", label: "est. cost", align: "right", render: (row) => formatMoney(row.estimated_cost_inr) },
              { key: "by", label: "requested by", render: (row) => <Pill tone="machine">{row.requested_by || "—"}</Pill> },
              { key: "created", label: "opened", align: "right", render: (row) => formatTime(row.created_at) },
            ]}
          />
          <Assurance items={[gates.data?.note, gates.data?.decidable_by]} />
        </Panel>
        </>
      )}
    </div>
  );
}
