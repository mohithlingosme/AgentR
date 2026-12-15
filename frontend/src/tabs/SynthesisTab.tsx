/**
 * Synthesis: what the screened literature adds up to, computed from the rows on record.
 *
 * This is deliberately arithmetic. Themes come from the metadata that exists, coverage gaps name the
 * holes, and every block says it was derived by a machine and still needs a researcher's reading. A
 * narrative written here would otherwise look like a literature review the platform never performed.
 */
import { api, saveText } from "@/api/client";
import type { SynthesisBody, SynthesisTheme, SynthesisView } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  Loading,
  Metric,
  Panel,
  Pill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

function ThemeCard({ theme }: { theme: SynthesisTheme }) {
  return (
    <div className="surface p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{theme.code}</code>
        <Pill tone="info">{theme.papers} papers</Pill>
        {theme.year_span && (
          <Pill tone="neutral">
            {theme.year_span[0] ?? "?"}–{theme.year_span[1] ?? "?"}
          </Pill>
        )}
      </div>
      <h4 className="mt-1 text-[14px]">{theme.name}</h4>
      {Object.keys(theme.methodologies ?? {}).length ? (
        <p className="mt-1 text-[12px] text-ink-soft">
          methods seen:{" "}
          {Object.entries(theme.methodologies)
            .sort((a, b) => b[1] - a[1])
            .map(([method, count]) => `${method.toLowerCase().replace(/_/g, " ")} ${count}`)
            .join(", ")}
        </p>
      ) : (
        <p className="mt-1 text-[12px] text-amber">no methodology recorded on any paper in this theme</p>
      )}
      {theme.seminal.length ? (
        <div className="mt-2">
          <p className="label-caps">most cited inside the library</p>
          <ul className="space-y-0.5">
            {theme.seminal.map((s) => (
              <li key={s.code} className="text-[12.5px]">
                <code>{s.code}</code> {s.title} {s.year ? `(${s.year})` : ""}
                <span className="text-ink-faint"> · cited by {s.citations} in-library works</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {theme.recent.length ? (
        <div className="mt-2">
          <p className="label-caps">most recent</p>
          <ul className="space-y-0.5">
            {theme.recent.map((s) => (
              <li key={s.code} className="text-[12.5px]">
                <code>{s.code}</code> {s.title} {s.year ? `(${s.year})` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {theme.notes ? (
        <p className="mt-1.5 text-[11.5px] text-ink-faint">{theme.notes}</p>
      ) : null}
      <p className="mt-2 text-[11px] text-ink-faint">members: {theme.codes.slice(0, 12).join(", ")}{theme.codes.length > 12 ? " …" : ""}</p>
    </div>
  );
}

function Coverage({ title, counts }: { title: string; counts: Record<string, number> }) {
  const entries = Object.entries(counts ?? {});
  const max = Math.max(1, ...entries.map(([, n]) => n));
  return (
    <div>
      <p className="label-caps">{title}</p>
      {entries.length ? (
        <ul className="mt-1 space-y-1">
          {entries.map(([key, n]) => (
            <li key={key} className="flex items-center gap-2 text-[12.5px]">
              <span className="w-40 truncate">{key.replace(/_/g, " ")}</span>
              <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-paper-sunken">
                <span className="block h-full bg-slate" style={{ width: `${Math.round((n / max) * 100)}%` }} />
              </span>
              <span className="w-8 text-right tabular-nums text-ink-faint">{n}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-[12.5px] text-ink-faint">nothing recorded</p>
      )}
    </div>
  );
}

export function SynthesisTab({ ident, onChanged }: TabProps) {
  const view = useApi<SynthesisView>(() => api.analysis.synthesis(ident), [ident]);
  const body: SynthesisBody | undefined = view.data?.synthesis;

  async function download() {
    const out = (await api.analysis.synthesisMarkdown(ident)) as { markdown?: string; code?: string };
    saveText(`${ident}-synthesis.md`, out.markdown ?? "", "text/markdown");
  }

  return (
    <div className="space-y-4">
      <Panel
        title="Research synthesis"
        subtitle="Themes, coverage and gaps computed from the records this project holds."
        actions={
          <div className="flex flex-wrap gap-2">
            <ActionButton
              label="recompute"
              onDone={() => {
                view.reload();
                onChanged();
              }}
              run={() => api.analysis.refreshSynthesis(ident)}
            />
            <Button onClick={download} disabled={!body}>download markdown</Button>
            <Button onClick={view.reload}>refresh</Button>
          </div>
        }
      >
        {view.error && <ErrorState error={view.error} retry={view.reload} />}
        {view.loading && !view.data && <Loading />}
        {!body && !view.loading && (
          <EmptyState>
            nothing to synthesise yet — themes need screened records with their metadata on file.
          </EmptyState>
        )}
        {body && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Metric label="records read into this" value={formatNumber(body.total_records)} hint="everything in the library for this project" />
            <Metric label="inside the review" value={formatNumber(body.included)} hint="screened in by a stated decision" />
            <Metric label="themes" value={formatNumber(body.themes.length)} hint={`unclassified: ${formatNumber((body.unclassified ?? []).length)}`} />
            <Metric
              label="years covered"
              value={`${body.year_span?.[0] ?? "?"}–${body.year_span?.[1] ?? "?"}`}
              hint="taken from the publication years on the records"
            />
          </div>
        )}
        <Assurance items={[view.data?.machine_derived, view.data?.note, view.data?.guarantee]} tone="warn" />
      </Panel>

      {body?.themes.length ? (
        <Panel title="Themes" subtitle="Grouped from titles, abstracts and subjects on the record — a starting structure, not a conclusion.">
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {body.themes.map((theme) => <ThemeCard key={theme.code} theme={theme} />)}
          </div>
        </Panel>
      ) : null}

      {body && (
        <Panel title="Coverage" subtitle="Where the reading is thick and where it is thin.">
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Coverage title="methodologies" counts={body.methodology_coverage} />
            <Coverage title="jurisdictions" counts={body.jurisdiction_coverage} />
          </div>
          <div className="mt-4">
            <p className="label-caps">coverage gaps</p>
            <DataTable
              rows={body.coverage_gaps ?? []}
              rowKey={(g) => `${g.kind}-${g.theme}`}
              empty="no coverage gap was detected — which is itself worth doubting"
              columns={[
                { key: "kind", label: "kind", render: (g) => <Pill tone="warn">{g.kind.replace(/_/g, " ")}</Pill> },
                { key: "theme", label: "theme", render: (g) => <span className="text-[12.5px]">{g.theme}</span> },
                { key: "papers", label: "papers", align: "right", render: (g) => formatNumber(g.papers) },
                { key: "detail", label: "what is missing", render: (g) => <span className="text-[12.5px] text-ink-soft">{g.detail}</span> },
              ]}
              dense
            />
          </div>
          <p className="mt-3 text-[11.5px] text-ink-faint">provenance: {body.provenance}</p>
        </Panel>
      )}
    </div>
  );
}
