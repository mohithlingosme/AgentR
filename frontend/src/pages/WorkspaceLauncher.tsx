/**
 * Project research workspace launcher: pick a project, then work inside its eighteen sections.
 *
 * The workspace itself lives at `/projects/:ident/:tab`; this page closes the loop from the
 * top-level navigation without duplicating any tab.
 */
import { Link } from "react-router-dom";

import { api } from "@/api/client";
import {
  Button,
  DataTable,
  ErrorState,
  LinkButton,
  Loading,
  Panel,
  Pill,
  StatePill,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { PageHeading, firstRows } from "@/pages/growthShared";
import { TABS } from "@/tabs";

interface ProjectRow {
  code: string;
  title: string;
  stage?: string;
  current_stage?: string;
  status?: string;
}

export function WorkspaceLauncher() {
  const projects = useApi<Record<string, unknown>>(() => api.projects.list(), []);
  const rows = firstRows(projects.data, "projects", "items") as unknown as ProjectRow[];

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Projects"
        title="Project research workspace"
        lede="Open a project to work in its eighteen research sections, or jump straight to one section from the list below."
        actions={<Button onClick={() => projects.reload()}>refresh</Button>}
      />

      <Panel
        title="Open a project"
        subtitle="Each project opens at its research overview; the sidebar lists every section once a project is open."
      >
        {projects.error && <ErrorState error={projects.error} retry={projects.reload} />}
        {projects.loading && !projects.data && <Loading />}
        {projects.data && (
          <DataTable
            rows={rows}
            rowKey={(row) => row.code}
            empty="no projects on this machine yet — qualify a candidate and commit it, or use New research intake"
            columns={[
              {
                key: "title",
                label: "project",
                render: (row) => (
                  <div className="min-w-0">
                    <Link className="font-medium text-navy underline-offset-2 hover:underline" to={`/projects/${row.code}/overview`}>
                      {row.title}
                    </Link>
                    <div className="mt-0.5 text-[11.5px] text-ink-faint"><code>{row.code}</code></div>
                  </div>
                ),
              },
              {
                key: "stage",
                label: "stage",
                render: (row) => <StatePill state={row.current_stage ?? row.stage ?? "—"} />,
              },
              {
                key: "status",
                label: "status",
                render: (row) => (row.status ? <StatePill state={row.status} /> : <span className="text-ink-faint">—</span>),
              },
              {
                key: "open",
                label: "",
                render: (row) => (
                  <LinkButton to={`/projects/${row.code}/overview`} tone="primary" title="open the research workspace">
                    open
                  </LinkButton>
                ),
              },
            ]}
          />
        )}
      </Panel>

      <Panel
        title="Eighteen research sections"
        subtitle="Every workspace tab, in the order the sidebar presents them. A section belongs to a project, so pick one above."
      >
        <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {TABS.map((tab, index) => (
            <li key={tab.slug} className="flex items-start gap-2 rounded-control border border-rule bg-paper-raised px-3 py-2 text-[12.5px]">
              <span className="mt-0.5 w-5 shrink-0 text-right text-[11px] tabular-nums text-ink-faint">{index + 1}</span>
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-ink">{tab.label}</span>
                  <Pill tone="neutral">{tab.slug}</Pill>
                </div>
                <p className="mt-0.5 text-[11.5px] leading-snug text-ink-faint">{tab.hint}</p>
              </div>
            </li>
          ))}
        </ol>
      </Panel>
    </div>
  );
}
