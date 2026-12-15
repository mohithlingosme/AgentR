/**
 * Every project on this machine, as cards rather than as a table.
 *
 * The dashboard answers "what is the state of the whole installation"; this page answers "which one do
 * I open". Each card is one row from `/projects`, so the stage, the money and the waiting gates are the
 * backend's numbers, and a card whose project is the labelled sample says so on its face.
 *
 * With nothing on file the page becomes the onboarding screen §14 asks for: what the platform does, how
 * verification works here, what it costs, and the two ways in — a real brief or the sample dataset.
 */
import { Link } from "react-router-dom";

import { api } from "@/api/client";
import type { ProjectRow } from "@/api/types";
import { SampleProject } from "@/components/SampleProject";
import { Onboarding } from "@/components/Onboarding";
import {
  Assurance,
  Button,
  DataTable,
  ErrorState,
  LinkButton,
  Loading,
  Metric,
  Panel,
  Pill,
  StatePill,
  formatMoney,
  formatTime,
} from "@/components/ui";
import { honestyNotes, useApi } from "@/hooks/useApi";
import { STAGE_GROUPS } from "@/navigation";

function stageIndexOf(stage: string): number {
  for (let i = 0; i < STAGE_GROUPS.length; i += 1) {
    if (STAGE_GROUPS[i].stages.includes(stage)) return i;
  }
  return -1;
}

function ProjectCard({ row }: { row: ProjectRow }) {
  const nearCeiling = Number(row.budget_spent_inr) >= Number(row.budget_max_inr) * 0.9;
  const group = stageIndexOf(row.current_stage);
  return (
    <article className="surface flex flex-col gap-2 p-3.5">
      <div className="flex items-start justify-between gap-2">
        <Link
          to={`/projects/${row.code}/overview`}
          className="font-display text-[15.5px] leading-tight text-ink underline decoration-rule hover:decoration-ink"
        >
          {row.title}
        </Link>
        {row.is_sample_data && (
          <Pill tone="warn" title="written by the labelled sample seeder; every record is illustrative and unverified">
            sample
          </Pill>
        )}
      </div>
      <div className="label-caps">
        <code>{row.code}</code> · {row.jurisdiction}
        {row.comparator_jurisdictions?.length ? ` · ${row.comparator_jurisdictions.length} comparator(s)` : ""}
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
        <Pill tone="info" title={group >= 0 ? `section ${group + 1} of ${STAGE_GROUPS.length}: ${STAGE_GROUPS[group].label}` : "pipeline stage"}>
          {(row.current_stage || "not started").replace(/_/g, " ").toLowerCase()}
        </Pill>
        <StatePill state={row.thesis_state} label={`thesis ${String(row.thesis_state || "—").toLowerCase()}`} />
        <span className="text-[11.5px] text-ink-faint" title="a platform-derived signal, not a journal's opinion">
          readiness {Math.round(Number(row.publication_readiness ?? 0) * 100)}%
        </span>
      </div>
      <div className="mt-auto grid grid-cols-2 gap-2 border-t border-rule pt-2 text-[12px]">
        <span title="declared or observed expenditure against this project's own ceiling">
          <span className="label-caps block">spent</span>
          <span className={nearCeiling ? "text-oxblood" : ""}>
            {formatMoney(row.budget_spent_inr)} / {formatMoney(row.budget_max_inr)}
          </span>
        </span>
        <span title={row.paid_api_approved ? "an approved paid-API ceiling exists for this project" : "the global switch and this project's paid budget are both zero"}>
          <span className="label-caps block">paid APIs</span>
          {row.paid_api_approved ? (
            <Pill tone="warn">ceiling {formatMoney(row.paid_api_budget_inr)}</Pill>
          ) : (
            <Pill tone="machine">blocked</Pill>
          )}
        </span>
        <span>
          <span className="label-caps block">status</span>
          <StatePill state={row.status} />
        </span>
        <span className="text-right">
          <span className="label-caps block">updated</span>
          {formatTime(row.updated_at)}
        </span>
      </div>
      <div className="flex flex-wrap gap-2">
        <LinkButton to={`/projects/${row.code}/overview`} tone="primary">
          open workspace
        </LinkButton>
        <LinkButton to={`/projects/${row.code}/ledger`}>evidence ledger</LinkButton>
        <LinkButton to={`/projects/${row.code}/agents`}>agent monitor</LinkButton>
      </div>
    </article>
  );
}

export function ProjectsPage() {
  const projects = useApi<{ projects: ProjectRow[] }>(() => api.projects.list(), []);
  const rows = projects.data?.projects ?? [];

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Library</p>
          <h1 className="page-title mt-1.5">Research projects</h1>
          <p className="page-lede mt-2 max-w-[64ch]">
            Every project stored in the SQLite file on this machine, with the stage it reached and the
            money it used.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button onClick={projects.reload} title="re-read the project rows">
            refresh
          </Button>
          <LinkButton to="/projects/new" tone="primary">
            New research project
          </LinkButton>
        </div>
      </header>

      {projects.error && <ErrorState error={projects.error} retry={projects.reload} />}
      {projects.loading && !projects.data && <Loading />}

      {rows.length > 0 && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Metric label="projects" value={String(rows.length)} hint="rows in research_projects" />
          <Metric
            label="past the brief"
            value={String(rows.filter((r) => r.current_stage && stageIndexOf(r.current_stage) >= 0).length)}
            hint="a project whose stored stage maps to one of the twelve workspace sections"
          />
          <Metric
            label="spent, all projects"
            value={formatMoney(rows.reduce((sum, r) => sum + Number(r.budget_spent_inr ?? 0), 0))}
            hint="declared or observed expenditure"
          />
          <Metric
            label="labelled sample"
            value={String(rows.filter((r) => r.is_sample_data).length)}
            hint="synthetic content kept apart from live research"
          />
        </div>
      )}

      {rows.length > 0 ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {rows.map((row) => (
            <ProjectCard key={row.code} row={row} />
          ))}
        </div>
      ) : (
        !projects.loading && <Onboarding />
      )}

      {rows.length > 0 && (
        <Panel title="All fields" subtitle="The same rows, with the columns the list endpoint actually returns.">
          <DataTable
            rows={rows}
            rowKey={(row) => row.code}
            columns={[
              { key: "code", label: "code", render: (row) => <code>{row.code}</code> },
              { key: "stage", label: "stage", render: (row) => row.current_stage || "—" },
              { key: "status", label: "status", render: (row) => <StatePill state={row.status} /> },
              { key: "budget", label: "budget", align: "right", render: (row) => `${formatMoney(row.budget_spent_inr)} / ${formatMoney(row.budget_max_inr)}` },
              { key: "updated", label: "updated", align: "right", render: (row) => formatTime(row.updated_at) },
            ]}
            dense
          />
          <Assurance items={honestyNotes(projects.data)} />
        </Panel>
      )}

      <SampleProject compact={rows.length > 0} />
    </div>
  );
}
