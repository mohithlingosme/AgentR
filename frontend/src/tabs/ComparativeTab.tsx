/**
 * Foreign law, kept clearly foreign.
 *
 * Every row states why that jurisdiction was chosen, what it converges with and diverges from, and how
 * far the reading actually went. `binding_in_india` is false by construction on every row, and the
 * depth audit flags a superficial comparison instead of rounding it up.
 */
import { useState } from "react";

import { api } from "@/api/client";
import type { DepthReport, ComparativeRow, ComparativeView, Envelope } from "@/api/types";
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
  VerificationPill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

function DepthBar({ score }: { score: number }) {
  const pct = Math.max(0, Math.min(100, Math.round(score * (score <= 1 ? 100 : 1))));
  const tone = pct >= 66 ? "bg-verdigris" : pct >= 33 ? "bg-amber" : "bg-oxblood";
  return (
    <span className="flex items-center gap-2">
      <span className="h-1.5 w-20 overflow-hidden rounded-full bg-paper-sunken">
        <span className={`block h-full ${tone}`} style={{ width: `${pct}%` }} />
      </span>
      <span className="text-[11.5px] tabular-nums text-ink-faint">{pct}%</span>
    </span>
  );
}

function ComparatorDetail({ row, depth }: { row: ComparativeRow; depth?: DepthReport }) {
  return (
    <div className="space-y-2 rounded-sm bg-paper-sunken p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{row.code}</code>
        <Pill tone="info">{row.jurisdiction}</Pill>
        <VerificationPill status={row.verification_status} />
        <Pill tone="bad">not binding in India</Pill>
        {row.is_sample_data && <Pill tone="warn">sample data</Pill>}
      </div>
      <p className="text-[13.5px] font-serif">{row.instrument}</p>
      <p className="text-[12.5px] text-ink-soft">topic: {row.topic || "—"}</p>

      <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
        <div>
          <p className="label-caps">functional equivalent in India</p>
          <p className="text-[13px]">{row.functional_equivalent || "— none claimed —"}</p>
        </div>
        <div>
          <p className="label-caps">why this comparator was chosen</p>
          <p className="text-[13px]">{row.selection_rationale || "— no rationale recorded —"}</p>
        </div>
      </div>

      {row.legal_principles.length ? (
        <div>
          <p className="label-caps">principles compared</p>
          <ul className="list-disc pl-5 text-[12.5px]">
            {row.legal_principles.map((p) => <li key={p.slice(0, 60)}>{p}</li>)}
          </ul>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
        <div>
          <p className="label-caps">convergences</p>
          {row.convergences.length ? (
            <ul className="list-disc pl-5 text-[12.5px]">{row.convergences.map((c) => <li key={c.slice(0, 60)}>{c}</li>)}</ul>
          ) : <p className="text-[12.5px] text-ink-faint">none recorded</p>}
        </div>
        <div>
          <p className="label-caps">divergences</p>
          {row.divergences.length ? (
            <ul className="list-disc pl-5 text-[12.5px]">{row.divergences.map((c) => <li key={c.slice(0, 60)}>{c}</li>)}</ul>
          ) : <p className="text-[12.5px] text-amber">no divergence recorded — worth doubting</p>}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-2 lg:grid-cols-3">
        <div>
          <p className="label-caps">remedies</p>
          <p className="text-[12.5px]">{row.remedies || "—"}</p>
        </div>
        <div>
          <p className="label-caps">enforceability</p>
          <p className="text-[12.5px]">{row.enforceability || "—"}</p>
        </div>
        <div>
          <p className="label-caps">institutional structure</p>
          <p className="text-[12.5px]">{row.institutional_structure || "—"}</p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-[12px]">
        <span className="label-caps">transferability</span>
        <DepthBar score={row.transferability_score} />
        <span className="text-ink-soft">{row.transferability_rationale || "no rationale recorded"}</span>
      </div>

      {row.caveat && <p className="text-[12px] text-oxblood">caveat: {row.caveat}</p>}
      {row.official_url && (
        <a className="text-[12.5px] text-slate underline" href={row.official_url} target="_blank" rel="noreferrer noopener">
          the official text of the comparator
        </a>
      )}

      {depth && (
        <div className="surface mt-1 p-2.5">
          <p className="label-caps">
            depth audit · {depth.verdict} · {depth.depth_score}
          </p>
          <div className="flex flex-wrap gap-2 text-[11.5px]">
            {Object.entries(depth.components ?? {}).map(([key, value]) => (
              <Pill key={key} tone="neutral">{key.replace(/_/g, " ")}: {value}</Pill>
            ))}
          </div>
          <p className="mt-1 text-[12.5px] text-ink-soft">{depth.assessment}</p>
          {depth.gaps.length ? (
            <ul className="mt-1 list-disc pl-5 text-[12px] text-amber">
              {depth.gaps.map((g) => <li key={g.slice(0, 60)}>{g}</li>)}
            </ul>
          ) : null}
        </div>
      )}
    </div>
  );
}

export function ComparativeTab({ ident, project }: TabProps) {
  const view = useApi<ComparativeView>(() => api.legal.comparative(ident), [ident]);
  const depth = useApi<Envelope & { depth?: DepthReport[] }>(
    () => api.legal.comparativeDepth(ident),
    [ident],
  );
  const [open, setOpen] = useState<string | null>(null);
  const rows = view.data?.analyses ?? [];
  const reports = depth.data?.depth ?? [];
  const byCode = new Map(reports.map((r) => [r.code, r]));
  const superficial = reports.filter((r) => /superficial|thin|shallow/i.test(r.verdict)).length;
  const jurisdictions = Array.from(new Set(rows.map((r) => r.jurisdiction)));

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="comparative rows" value={formatNumber(rows.length)} hint="one per instrument compared" />
        <Metric label="jurisdictions" value={formatNumber(jurisdictions.length)} hint={project?.comparator_jurisdictions?.length ? `project lists: ${project.comparator_jurisdictions.join(", ")}` : "no comparators set on the project"} />
        <Metric label="flagged superficial" value={formatNumber(superficial)} hint="a thin reading is reported as thin" />
        <Metric
          label="binding in India"
          value="0"
          hint="by construction — foreign material is persuasive only"
        />
      </div>

      <Panel
        title="Comparative analysis"
        subtitle="Open a row for the selection rationale, the divergences, and how deep the reading went."
        actions={<Button onClick={() => { view.reload(); depth.reload(); }}>refresh</Button>}
      >
        {view.error && <ErrorState error={view.error} retry={view.reload} />}
        {depth.error && <ErrorState error={depth.error} retry={depth.reload} />}
        {(view.loading || depth.loading) && !view.data && <Loading />}
        <DataTable
          rows={rows}
          rowKey={(r) => r.code}
          empty="no comparative rows yet — the pipeline writes these once a comparator jurisdiction has authorities"
          isSelected={(r) => open === r.code}
          onRowClick={(r) => setOpen(open === r.code ? null : r.code)}
          columns={[
            { key: "code", label: "code", render: (r) => <code>{r.code}</code> },
            { key: "jur", label: "jurisdiction", render: (r) => <Pill tone="info">{r.jurisdiction}</Pill> },
            { key: "inst", label: "instrument", render: (r) => <span className="text-[13px] font-serif">{r.instrument}</span> },
            { key: "topic", label: "topic", render: (r) => <span className="text-[12.5px]">{r.topic || "—"}</span> },
            { key: "depth", label: "depth", render: (r) => <DepthBar score={byCode.get(r.code)?.depth_score ?? r.transferability_score} /> },
            { key: "verdict", label: "audit", render: (r) => (byCode.get(r.code) ? <Pill tone={/superficial|thin/i.test(byCode.get(r.code)!.verdict) ? "warn" : "ok"}>{byCode.get(r.code)!.verdict}</Pill> : <span className="text-[11.5px] text-ink-faint">not audited</span>) },
            { key: "verify", label: "verification", render: (r) => <VerificationPill status={r.verification_status} /> },
          ]}
        />
        {open && (
          <div className="mt-3">
            <ComparatorDetail row={rows.find((r) => r.code === open) as ComparativeRow} depth={byCode.get(open)} />
          </div>
        )}
        <Assurance items={[view.data?.note, depth.data?.note]} />
      </Panel>

      <Panel title="Reading rule" subtitle="Why this tab exists and what it will not let a manuscript do.">
        <p className="text-[13px] text-ink-soft">
          A comparator supports an argument by analogy. It never supplies binding authority for an Indian
          proposition, so any claim that leans on a foreign instrument is written and checked as persuasive
          reasoning, with the jurisdiction named. Where a foreign rule has no Indian counterpart the row says
          so rather than inventing an equivalent.
        </p>
        {!rows.length && !view.loading && (
          <EmptyState>nothing to compare yet — set comparator jurisdictions on the project first.</EmptyState>
        )}
      </Panel>
    </div>
  );
}
