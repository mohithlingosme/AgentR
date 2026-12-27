/**
 * One project, eighteen workspaces.
 *
 * The header is the contract with the researcher: where the project stands, what it has spent, and
 * which gates are waiting on a person. It reads the same overview the chrome strip reads — one fetch,
 * re-run after every mutation a tab performs, because a stale readiness number is worse than no number.
 *
 * The wizard that created this project arrives here with `state.justCreated`, and that is the only
 * reason this page ever says what to do next. A project created some other way has no such hint,
 * because nothing would have established that it is brand new.
 */
import { Suspense } from "react";
import { Link, useLocation, useParams } from "react-router-dom";

import type { ProjectOverview, ProjectSummary } from "@/api/types";
import { Button, ErrorState, LinkButton, Loading, Metric, Pill, formatMoney, formatNumber } from "@/components/ui";
import { refreshProject, useChrome } from "@/hooks/useChrome";
import { TABS } from "@/tabs";

function StageTrack({ stage }: { stage: ProjectOverview["stage"] }) {
  const stages = stage.stages ?? [];
  if (!stages.length) return null;
  return (
    <div className="mt-3">
      <p className="label-caps">
        stage {stage.index >= 0 ? stage.index + 1 : "—"} of {stages.length}
        {stage.current ? ` · ${stage.current.replace(/_/g, " ").toLowerCase()}` : ""}
      </p>
      <ol className="mt-1.5 flex flex-wrap gap-1 text-[11.5px]" aria-label="Research stage">
        {stages.map((name, index) => {
          const done = stage.index >= 0 && index < stage.index;
          const current = name === stage.current;
          return (
            <li
              key={name}
              aria-current={current ? "step" : undefined}
              title={`${index + 1} of ${stages.length}${current ? " — current" : done ? " — passed" : ""}`}
              className={`inline-flex items-center gap-1 rounded-control border px-2 py-0.5 ${
                current
                  ? "border-navy bg-navy text-paper"
                  : done
                    ? "border-verdigris/40 bg-verdigris/8 text-verdigris"
                    : "border-rule text-ink-faint"
              }`}
            >
              {done && <span aria-hidden>✓</span>}
              {name.replace(/_/g, " ").toLowerCase()}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export function ProjectWorkspace() {
  const { ident = "", tab = "overview" } = useParams();
  const location = useLocation();
  const chrome = useChrome();
  const overview = chrome.project;
  const fresh = Boolean((location.state as { justCreated?: boolean } | null)?.justCreated);

  const definition = TABS.find((entry) => entry.slug === tab) ?? TABS[0];
  const Tab = definition.component;
  const project: ProjectSummary | null = overview?.project ?? null;
  const budget = (overview?.budget ?? {}) as Record<string, unknown>;

  const showLoading = chrome.loading && !overview && chrome.ident === ident;
  const showMissing = !chrome.loading && !overview && chrome.ident === ident;

  return (
    <div className="space-y-5">
      <div>
        <Link to="/projects" className="label-caps hover:text-ink">
          ← all projects
        </Link>
        {showLoading && <Loading label="reading project…" />}
        {showMissing && (
          <div className="mt-2">
            <ErrorState
              error={chrome.error ?? new Error(`no project named ${ident} could be read`)}
              retry={refreshProject}
            />
          </div>
        )}
        {project && (
          <div className="mt-2">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1.5">
              <h1 className="text-[27px] leading-tight tracking-[-0.01em]">{project.title}</h1>
              <code className="text-[12.5px] text-ink-faint">{project.code}</code>
              <Pill tone="info">{project.jurisdiction}</Pill>
              {project.comparator_jurisdictions?.map((c) => (
                <Pill key={c} tone="neutral" title="comparator jurisdiction">
                  {c}
                </Pill>
              ))}
            </div>
            {overview && <StageTrack stage={overview.stage} />}
          </div>
        )}
      </div>

      {fresh && project && (
        <div className="surface border-l-2 border-l-verdigris p-3">
          <p className="label-caps text-verdigris">created a moment ago</p>
          <p className="mt-1 text-[13px] text-ink-soft">
            Nothing has run in it yet. No topic, source, claim or cost row exists, because none was
            invented to make the project look started. The first stage is topic discovery; its output is
            a scored shortlist, and the protocol it feeds is only a plan until a person approves it.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <LinkButton to={`/projects/${ident}/topics`} tone="primary">
              topic discovery
            </LinkButton>
            <LinkButton to={`/projects/${ident}/agents`}>agent monitor</LinkButton>
            <LinkButton to={`/projects/${ident}/settings`}>project settings</LinkButton>
          </div>
        </div>
      )}

      {project && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <Metric label="recorded sources" value={formatNumber(overview?.counts?.sources ?? 0)} hint={`${overview?.counts?.sources_verified ?? 0} verified by a person`} />
          <Metric label="claims" value={formatNumber(overview?.counts?.claims ?? 0)} hint="each needs ledger support before it can be stated" />
          <Metric label="gates waiting" value={formatNumber(overview?.pending_approval_count ?? 0)} hint="nothing here can be approved by a machine" />
          <Metric label="spent" value={formatMoney(budget.spent_inr ?? project.budget_spent_inr)} hint={`ceiling ${formatMoney(budget.budget_max_inr ?? project.budget_max_inr)}`} />
          <Metric label="readiness" value={`${Math.round(Number(project.publication_readiness ?? 0) * 100)}%`} hint="a platform signal, not a journal's verdict" />
        </div>
      )}

      {/* One scrollable row below `md`: eighteen wrapped chips would otherwise stack into a sticky
          band tall enough to cover the panel it is supposed to sit above. */}
      <nav
        aria-label="Project sections"
        className="surface flex gap-1 overflow-x-auto p-1.5 md:sticky md:top-[94px] md:z-10 md:flex-wrap md:overflow-visible"
      >
        {TABS.map((entry) => (
          <Link
            key={entry.slug}
            to={`/projects/${ident}/${entry.slug}`}
            title={entry.hint}
            aria-current={entry.slug === definition.slug ? "page" : undefined}
            className={`inline-flex min-h-[30px] shrink-0 items-center whitespace-nowrap rounded-control px-2.5 py-1 text-[12.5px] transition-colors ${
              entry.slug === definition.slug
                ? "bg-navy font-medium text-paper"
                : "text-ink-soft hover:bg-paper-sunken hover:text-ink"
            }`}
          >
            {entry.label}
          </Link>
        ))}
      </nav>

      <div className="mb-1 flex items-end justify-between gap-3">
        <p className="text-[12.5px] text-ink-soft">{definition.hint}</p>
        <Button onClick={refreshProject}>refresh header</Button>
      </div>

      {/* A section mounted for a project that does not exist renders its own empty states as if they
          were findings about that project. Only the error banner is an honest statement here. */}
      {!showMissing && (
        <Suspense fallback={<Loading label="loading this workspace…" />}>
          <Tab ident={ident} project={project} onChanged={refreshProject} />
        </Suspense>
      )}
    </div>
  );
}
