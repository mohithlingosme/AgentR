/**
 * Simulated peer review, kept visibly simulated.
 *
 * The recommendation on every card is the platform grading its own drafting, and the row itself is
 * floored by ledger facts: with zero verified claims, no model opinion can lift it past
 * "major revisions". The wording here comes from the backend's own `warning`/`note` strings so the
 * caveat travels with the data instead of living in a tooltip.
 */
import { useState } from "react";

import { api, getActor, saveText } from "@/api/client";
import type { ReviewsView, ReviewRow } from "@/api/types";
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
  StatePill,
  TextField,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

interface PeerRunResult {
  warning?: string;
  agent_output?: {
    status?: string;
    provenance?: string;
    model?: Record<string, unknown>;
    limitations?: unknown[];
  };
}

const RECOMMENDATION_TONE: Record<string, "ok" | "warn" | "bad" | "neutral"> = {
  ACCEPT: "ok",
  MINOR_REVISIONS: "ok",
  MAJOR_REVISIONS: "warn",
  REJECT: "bad",
  NOT_APPLICABLE: "neutral",
};

/** Model-authored fields arrive as strings or as JSON objects; both have to stay readable. */
function asText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map(asText).filter(Boolean).join(" · ");
  const record = value as Record<string, unknown>;
  return Object.entries(record)
    .map(([key, item]) => `${key.replace(/_/g, " ")}: ${asText(item)}`)
    .join(" · ");
}

function BulletList({ items, tone = "warn" }: { items: unknown[]; tone?: "warn" | "bad" | "neutral" }) {
  if (!items.length) return <p className="text-[12px] text-ink-faint">none recorded</p>;
  return (
    <ul className={`space-y-1 text-[12.5px] ${tone === "bad" ? "text-oxblood" : "text-ink-soft"}`}>
      {items.map((item, index) => (
        <li key={`${index}-${asText(item).slice(0, 30)}`}>· {asText(item)}</li>
      ))}
    </ul>
  );
}

function ReviewCard({ row }: { row: ReviewRow }) {
  const [open, setOpen] = useState(false);
  const tone = RECOMMENDATION_TONE[String(row.recommendation).toUpperCase()] ?? "neutral";
  return (
    <div className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <code className="text-[12.5px] text-slate">{row.code}</code>
        <Pill tone="neutral">round {row.round_no}</Pill>
        <Pill tone={tone}>{String(row.recommendation).toLowerCase().replace(/_/g, " ")}</Pill>
        <StatePill state={row.reviewer_role} label="reviewer" />
        <span className="label-caps ml-auto">{row.backend || row.model_used || "no model"}</span>
        <span className="text-[11.5px] text-ink-faint">{formatTime(row.created_at)}</span>
      </div>
      {row.summary && <p className="mt-2 text-[13px] text-ink-soft whitespace-pre-wrap">{row.summary}</p>}
      {(row.is_sample_data || row.backend === "sample") && (
        <p className="mt-1 text-[11.5px] text-oxblood">sample data — not a finding about this draft</p>
      )}
      <div className="mt-2 flex flex-wrap gap-2 text-[11.5px] text-ink-faint">
        <button className="underline decoration-rule hover:text-ink" onClick={() => setOpen((v) => !v)}>
          {open ? "hide the report" : "read the full report"}
        </button>
        <span>· {row.major_revisions.length} major · {row.minor_revisions.length} minor</span>
        <span>· {row.counterarguments.length} counter-arguments · {row.unsupported_propositions.length} unsupported propositions</span>
      </div>

      {open && (
        <div className="mt-3 space-y-3 border-t border-rule pt-3">
          {row.novelty && (
            <div>
              <p className="label-caps">novelty</p>
              <p className="text-[12.5px] text-ink-soft">{asText(row.novelty)}</p>
            </div>
          )}
          {row.legal_significance && (
            <div>
              <p className="label-caps">legal significance</p>
              <p className="text-[12.5px] text-ink-soft">{asText(row.legal_significance)}</p>
            </div>
          )}
          {row.methodology && (
            <div>
              <p className="label-caps">methodology against each question</p>
              <p className="text-[12.5px] text-ink-soft">{asText(row.methodology)}</p>
            </div>
          )}
          {row.literature_coverage && (
            <div>
              <p className="label-caps">literature coverage</p>
              <p className="text-[12.5px] text-ink-soft">{asText(row.literature_coverage)}</p>
            </div>
          )}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <p className="label-caps">major revisions asked for</p>
              <BulletList items={row.major_revisions} tone="bad" />
            </div>
            <div>
              <p className="label-caps">minor revisions</p>
              <BulletList items={row.minor_revisions} />
            </div>
            <div>
              <p className="label-caps">analytical weaknesses</p>
              <BulletList items={row.analytical_weaknesses} />
            </div>
            <div>
              <p className="label-caps">propositions with no support on the ledger</p>
              <BulletList items={row.unsupported_propositions} tone="bad" />
            </div>
            <div className="sm:col-span-2">
              <p className="label-caps">counter-arguments the review weighed</p>
              <BulletList items={row.counterarguments} tone="neutral" />
            </div>
          </div>
          <p className="text-[11.5px] text-ink-faint">
            review of manuscript version id {row.manuscript_version_id ?? "—"} · produced by{" "}
            {row.model_used || row.backend || "the deterministic checks"} · {row.novelty ? "" : "no model narrative"}
          </p>
        </div>
      )}
    </div>
  );
}

export function PeerReviewTab({ ident, onChanged }: TabProps) {
  const view = useApi<ReviewsView>(() => api.analysis.reviews(ident), [ident]);
  const actor = getActor().name;
  const [focus, setFocus] = useState("");
  const [version, setVersion] = useState("");
  const [lastRun, setLastRun] = useState<PeerRunResult | null>(null);

  function downloadReport(row: ReviewRow) {
    const lines = [
      `# Simulated peer review ${row.code} (round ${row.round_no})`,
      "",
      "> Produced by this platform reviewing its own drafting. It is not peer review and must not be",
      "> described as peer review to an editor.",
      "",
      `- recommendation: ${row.recommendation}`,
      `- backend: ${row.backend || "—"} · model: ${row.model_used || "—"}`,
      `- reviewer role: ${row.reviewer_role}`,
      `- created: ${row.created_at || "—"}`,
      "",
      "## Summary",
      row.summary || "(none)",
      "",
      "## Novelty",
      asText(row.novelty) || "(none)",
      "",
      "## Legal significance",
      asText(row.legal_significance) || "(none)",
      "",
      "## Methodology",
      asText(row.methodology) || "(none)",
      "",
      "## Literature coverage",
      asText(row.literature_coverage) || "(none)",
      "",
      "## Major revisions",
      ...row.major_revisions.map((m) => `- ${asText(m)}`),
      "",
      "## Minor revisions",
      ...row.minor_revisions.map((m) => `- ${asText(m)}`),
      "",
      "## Analytical weaknesses",
      ...row.analytical_weaknesses.map((m) => `- ${asText(m)}`),
      "",
      "## Propositions without support",
      ...row.unsupported_propositions.map((m) => `- ${asText(m)}`),
      "",
      "## Counter-arguments weighed",
      ...row.counterarguments.map((m) => `- ${asText(m)}`),
      "",
    ];
    saveText(`${row.code}.md`, lines.join("\n"), "text/markdown");
  }

  const rounds = view.data?.reviews ?? [];
  const latest = rounds[0] ?? null;
  const tally = rounds.reduce<Record<string, number>>((acc, row) => {
    const key = String(row.recommendation || "UNKNOWN");
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="rounds on file" value={formatNumber(rounds.length)} hint="each run supersedes nothing; all rounds stay readable" />
        <Metric
          label="latest recommendation"
          value={latest ? String(latest.recommendation).toLowerCase().replace(/_/g, " ") : "—"}
          hint="floored by the ledger, not by a model's opinion"
        />
        <Metric label="major revisions open" value={formatNumber(latest?.major_revisions.length ?? 0)} hint="from the most recent round" />
        <Metric label="unsupported propositions" value={formatNumber(latest?.unsupported_propositions.length ?? 0)} hint="statements the review could not tie to evidence" />
      </div>

      <Panel
        title="Run another review round"
        subtitle="The review reads the assembled draft and the ledger, then writes a report row. It changes no claim, no manuscript and no submission."
        actions={
          <ActionButton
            tone="primary"
            label="run review"
            title="a model may be asked; with no model configured the deterministic checks still run"
            onDone={() => {
              view.reload();
              onChanged();
            }}
            run={async () => {
              const out = (await api.analysis.runPeerReview(ident, {
                focus,
                manuscript_version: version ? Number(version) : null,
                actor: actor || "workspace",
              })) as PeerRunResult;
              setLastRun(out);
              return out;
            }}
          />
        }
      >
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <TextField
            label="what to press on"
            value={focus}
            onChange={setFocus}
            placeholder="e.g. the attribution argument in section 4"
          />
          <TextField
            label="manuscript version number (blank = current)"
            value={version}
            onChange={setVersion}
            placeholder="current"
            type="number"
          />
        </div>
        <p className="mt-2 text-[12px] text-ink-faint">
          Nothing here is sent to anyone. The report is a machine reading of a machine-assisted draft; an
          independent human reviewer is still required, and a journal submission stays a manual act.
        </p>
      </Panel>

      <Panel
        title="Review rounds"
        subtitle="A recommendation here comes from a model or from the deterministic checks, never from a human peer reviewer."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {Object.entries(tally).map(([key, count]) => (
              <Pill key={key} tone={RECOMMENDATION_TONE[key.toUpperCase()] ?? "neutral"}>
                {key.toLowerCase().replace(/_/g, " ")}: {count}
              </Pill>
            ))}
            <Button onClick={view.reload}>refresh</Button>
          </div>
        }
      >
        {view.error && <ErrorState error={view.error} retry={view.reload} />}
        {view.loading && !view.data && <Loading />}
        {rounds.length === 0 ? (
          <EmptyState>
            no review round has been run. Run one once the manuscript has sections — reviewing an empty
            draft only produces "no draft has been assembled".
          </EmptyState>
        ) : (
          <ul className="space-y-2.5">
            {rounds.map((row) => (
              <li key={row.id}>
                <ReviewCard row={row} />
                <button
                  className="mt-1 text-[11.5px] text-slate underline decoration-rule"
                  onClick={() => downloadReport(row)}
                >
                  save this report as markdown
                </button>
              </li>
            ))}
          </ul>
        )}
        <Assurance items={[view.data?.note, view.data?.guarantee]} tone="warn" />
      </Panel>

      {lastRun && (
        <Panel title="What the last run said" subtitle="The run's own caveat, kept on screen instead of buried in the response.">
          <p className="text-[12.5px] text-oxblood">{lastRun.warning}</p>
          <div className="mt-2 flex flex-wrap gap-2 text-[12px]">
            <Pill tone="machine">status {String(lastRun.agent_output?.status ?? "—")}</Pill>
            <Pill tone="neutral">{String(lastRun.agent_output?.provenance ?? "no provenance stated")}</Pill>
            {Boolean(lastRun.agent_output?.model?.backend) && (
              <Pill tone="info">model {String(lastRun.agent_output?.model?.backend)}</Pill>
            )}
          </div>
          {(() => {
            const limits = (lastRun.agent_output?.limitations ?? []) as string[];
            if (!limits.length) return null;
            return (
              <ul className="mt-2 list-disc pl-5 text-[12px] text-amber">
                {limits.map((line) => (
                  <li key={line.slice(0, 40)}>{line}</li>
                ))}
              </ul>
            );
          })()}
        </Panel>
      )}

      {latest && (
        <Panel title="What the review asks of the author" subtitle="Revisions are requests against the draft; each one is satisfied by editing the ledger or the manuscript, not by pressing a button here.">
          <DataTable
            rows={[
              ...latest.major_revisions.map((item, index) => ({
                kind: "major",
                ask: asText(item),
                resolved: "the author edits, then a new round is run",
                n: index + 1,
              })),
              ...latest.minor_revisions.map((item, index) => ({
                kind: "minor",
                ask: asText(item),
                resolved: "the author edits, then a new round is run",
                n: index + 1,
              })),
              ...latest.unsupported_propositions.map((item, index) => ({
                kind: "unsupported",
                ask: asText(item),
                resolved: "needs evidence in the ledger or removal from the draft",
                n: index + 1,
              })),
            ]}
            rowKey={(row) => `${row.kind}-${row.n}`}
            dense
            columns={[
              { key: "kind", label: "kind", render: (row) => <Pill tone={row.kind === "unsupported" ? "bad" : row.kind === "major" ? "warn" : "neutral"}>{row.kind}</Pill> },
              { key: "ask", label: "the ask", render: (row) => <span className="text-[12.5px] text-ink-soft">{row.ask}</span> },
              { key: "resolved", label: "how it closes", render: (row) => <span className="text-[11.5px] text-ink-faint">{row.resolved}</span> },
            ]}
            empty="the latest round raised no revision requests — check its limitations before believing that"
          />
        </Panel>
      )}
    </div>
  );
}
