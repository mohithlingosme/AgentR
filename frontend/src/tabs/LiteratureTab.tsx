/**
 * The library: what was found, what was screened in, and whether the full text was actually read.
 *
 * Three separate states, deliberately not merged. A record can be *found* and still be unscreened;
 * screened in and still have no full text; have full text and still be unverified. The filters and
 * the pills on each row keep those apart, because "in the library" is not the same claim as "read".
 */
import { useRef, useState } from "react";

import { api, getActor } from "@/api/client";
import type {
  DiscoveryReport,
  DocumentsView,
  DuplicatesView,
  Envelope,
  LibraryStatsView,
  NetworkView,
  SourceRow,
  SourcesView,
} from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  AutoTable,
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
  VerificationPill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const SCREEN_DECISIONS = ["INCLUDE", "EXCLUDE", "REVIEW", "DEFER"];

function formatBytes(value: number): string {
  if (!value) return "0 B";
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function ScreeningForm({ row, onSaved }: { row: SourceRow; onSaved: () => void }) {
  const actor = getActor().name;
  const [decision, setDecision] = useState(row.paper?.screening_decision || "REVIEW");
  const [reason, setReason] = useState("");
  const [included, setIncluded] = useState(true);

  return (
    <div className="space-y-2 rounded-sm bg-paper-sunken p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{row.code}</code>
        <Pill tone="neutral">{row.kind.toLowerCase().replace(/_/g, " ")}</Pill>
        <Pill tone="neutral">from {row.provider}</Pill>
        <VerificationPill status={row.verification_status} />
        {row.paper?.screening_decision && (
          <StatePill state={row.paper.screening_decision} label={`screened ${row.paper.screening_decision.toLowerCase()}`} />
        )}
        {row.is_sample_data && <Pill tone="warn">sample data</Pill>}
      </div>

      <p className="text-[12.5px] text-ink-soft">
        {row.authors?.length ? row.authors.join(", ") : "no authors recorded"}
        {row.year ? ` · ${row.year}` : " · no year"}
        {row.venue ? ` · ${row.venue}` : ""}
        {row.doi ? ` · doi ${row.doi}` : " · no doi"}
      </p>

      <div className="flex flex-wrap gap-2">
        {SCREEN_DECISIONS.map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => setDecision(option)}
            className={`rounded-sm border px-2 py-1 text-[12px] ${
              decision === option ? "border-ink bg-ink text-paper" : "border-slate/60 text-ink-soft"
            }`}
          >
            {option.toLowerCase()}
          </button>
        ))}
      </div>

      <TextField
        label="reason — stored verbatim with the decision"
        value={reason}
        onChange={setReason}
        placeholder="why this record is in or out (at least three characters)"
      />

      <label className="flex items-center gap-2 text-[12.5px]">
        <input type="checkbox" checked={included} onChange={(event) => setIncluded(event.target.checked)} />
        count it inside the review
      </label>

      <ActionButton
        tone="primary"
        label="record my screening decision"
        disabled={!actor || reason.trim().length < 3}
        onDone={onSaved}
        run={() =>
          api.library.screen(row.id, { decision, reason: reason.trim(), actor, included_in_review: included })}
      />
      {!actor && (
        <p className="text-[11.5px] text-oxblood">
          a screening decision is attributed, so it needs the operator name set in the header.
        </p>
      )}
      {(row.full_text_status || row.source_url || row.fulltext_url) && (
        <div className="flex flex-wrap gap-2 text-[11.5px] text-ink-faint">
          <Pill tone={row.full_text_status === "EXTRACTED" ? "ok" : "neutral"}>
            full text: {(row.full_text_status || "not retrieved").toLowerCase()}
          </Pill>
          <Pill tone="neutral">access: {String(row.access || "unknown").toLowerCase()}</Pill>
          {(row.source_url || row.fulltext_url) && (
            <a
              className="text-slate underline"
              href={row.source_url || row.fulltext_url}
              target="_blank"
              rel="noreferrer noopener"
            >
              open the record at its own URL
            </a>
          )}
        </div>
      )}
      {row.evidence_count > 0 && (
        <p className="text-[11.5px] text-ink-faint">{row.evidence_count} evidence rows cite this record</p>
      )}
    </div>
  );
}

function Discovery({ ident, onDone }: { ident: string; onDone: () => void }) {
  const [queries, setQueries] = useState("");
  const [limit, setLimit] = useState("20");
  const [openAccess, setOpenAccess] = useState(false);
  const [report, setReport] = useState<DiscoveryReport | null>(null);
  const actor = getActor().name;

  return (
    <Panel
      title="Free-provider discovery"
      subtitle="Queries run against the enabled free providers only. Nothing here spends money, and a cached query is not re-run."
      actions={
        <ActionButton
          label="search"
          onDone={() => {
            setReport(null);
            onDone();
          }}
          run={async () => {
            const out = (await api.library.search({
              project: ident,
              queries: queries.split("\n").map((q) => q.trim()).filter(Boolean),
              limit_per_query: Number(limit) || 20,
              open_access_only: openAccess,
              peer_reviewed_only: false,
              actor: actor || "workspace",
            })) as DiscoveryReport;
            setReport(out);
            return out;
          }}
        />
      }
    >
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[2fr_1fr_auto]">
        <label className="block">
          <span className="label-caps">queries, one per line (blank = derived from the project)</span>
          <textarea
            rows={3}
            value={queries}
            onChange={(event) => setQueries(event.target.value)}
            className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[13px]"
          />
        </label>
        <TextField label="per query" value={limit} onChange={setLimit} />
        <label className="mt-5 flex items-center gap-2 text-[12.5px]">
          <input type="checkbox" checked={openAccess} onChange={(event) => setOpenAccess(event.target.checked)} />
          open access only
        </label>
      </div>
      {report && (
        <div className="mt-3 space-y-2">
          <div className="flex flex-wrap gap-2 text-[12px]">
            <Pill tone="info">{report.attempted_this_call} attempted</Pill>
            <Pill tone="neutral">{report.already_done} already cached</Pill>
            <Pill tone="ok">{report.new} new</Pill>
            <Pill tone="neutral">{report.duplicates} duplicates</Pill>
            {report.possible_duplicates ? <Pill tone="warn">{report.possible_duplicates} possible duplicates</Pill> : null}
            {report.errors ? <Pill tone="bad">{report.errors} errored</Pill> : null}
          </div>
          <AutoTable rows={(report.outcomes ?? []) as unknown as Record<string, unknown>[]} empty="no provider outcomes" />
        </div>
      )}
      <Assurance items={[(report as unknown as Envelope)?.note]} />
    </Panel>
  );
}

function ImportPanel({ ident, onDone }: { ident: string; onDone: () => void }) {
  const [format, setFormat] = useState("ris");
  const [text, setText] = useState("");
  const [provider, setProvider] = useState("manual");
  const file = useRef<HTMLInputElement>(null);
  const actor = getActor().name;

  return (
    <Panel
      title="Bring your own records"
      subtitle="RIS, BibTeX, CSV or JSON from a database you searched by hand — plus file uploads, which stay local and are confidential by default."
    >
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_2fr]">
        <label className="block">
          <span className="label-caps">format</span>
          <select
            value={format}
            onChange={(event) => setFormat(event.target.value)}
            className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[13px]"
          >
            {["ris", "bibtex", "csv", "json"].map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
        </label>
        <TextField label="label the source" value={provider} onChange={setProvider} placeholder="e.g. manual IEEE Xplore export" />
      </div>
      <label className="mt-2 block">
        <span className="label-caps">pasted records {format === "json" ? "(JSON array)" : ""}</span>
        <textarea
          rows={5}
          value={text}
          onChange={(event) => setText(event.target.value)}
          className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 font-mono text-[12px]"
          placeholder={format === "json" ? '[{"title": "...", "year": 2024, "doi": "..."}]' : "TY  - JOUR"}
        />
      </label>
      <div className="mt-2 flex flex-wrap items-end gap-3">
        <ActionButton
          tone="primary"
          label={`ingest as ${format}`}
          disabled={!actor || text.trim().length < 5}
          onDone={onDone}
          run={async () => {
            const body: Record<string, unknown> = { project: ident, format, actor, provider };
            if (format === "json") {
              body.rows = JSON.parse(text) as Record<string, unknown>[];
            } else {
              body.text = text;
            }
            return api.library.ingest(body);
          }}
        />
        <div>
          <span className="label-caps block">upload a file</span>
          <input ref={file} type="file" className="mt-1 text-[12px]" />
          <ActionButton
            label="upload + extract"
            disabled={!actor}
            onDone={onDone}
            run={async () => {
              const picked = file.current?.files?.[0];
              if (!picked) throw new Error("choose a file first");
              const form = new FormData();
              form.set("project", ident);
              form.set("file", picked);
              form.set("actor", actor || "workspace");
              return api.library.upload(form);
            }}
          />
        </div>
      </div>
      <p className="mt-2 text-[11.5px] text-ink-faint">
        uploads are validated before they touch disk; an accepted document is stored as confidential with
        external upload disabled, so it is never sent to a model without a separate decision.
      </p>
    </Panel>
  );
}

function Duplicates({ ident, onDone }: { ident: string; onDone: () => void }) {
  const view = useApi<DuplicatesView>(() => api.library.duplicates(ident), [ident]);
  const [keep, setKeep] = useState("");
  const [drop, setDrop] = useState("");
  const [reason, setReason] = useState("");
  const actor = getActor().name;

  return (
    <Panel
      title="Possible duplicates"
      subtitle="Candidate pairs only. Merging is a human act, and the merged record keeps both codes in the audit trail."
      actions={<Button onClick={view.reload}>refresh</Button>}
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !view.data && <Loading />}
      {view.data?.candidate_pairs.length ? (
        <DataTable
          rows={view.data.candidate_pairs}
          rowKey={(p) => `${p.a}-${p.b}`}
          columns={[
            { key: "a", label: "record a", render: (p) => <button className="text-slate underline" onClick={() => setKeep(p.a)}>{p.a}</button> },
            { key: "ta", label: "title a", render: (p) => <span className="text-[12.5px]">{p.title_a}</span> },
            { key: "b", label: "record b", render: (p) => <button className="text-slate underline" onClick={() => setDrop(p.b)}>{p.b}</button> },
            { key: "tb", label: "title b", render: (p) => <span className="text-[12.5px]">{p.title_b}</span> },
            { key: "sim", label: "similarity", align: "right", render: (p) => p.similarity.toFixed(3) },
            { key: "why", label: "why flagged", render: (p) => <span className="text-[12px] text-ink-faint">{p.reason}</span> },
          ]}
          dense
        />
      ) : (
        <EmptyState>no pairs above the threshold of {view.data?.threshold ?? "—"}</EmptyState>
      )}
      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        <TextField label="keep (code)" value={keep} onChange={setKeep} />
        <TextField label="drop (code)" value={drop} onChange={setDrop} />
        <TextField label="reason" value={reason} onChange={setReason} />
      </div>
      <div className="mt-2">
        <ActionButton
          humanOnly
          tone="danger"
          label="merge these two"
          confirm="merge"
          disabled={!actor || !keep || !drop || reason.trim().length < 3}
          onDone={() => {
            setKeep(""); setDrop(""); setReason("");
            view.reload();
            onDone();
          }}
          run={() => api.library.mergeDuplicates({ project: ident, keep_code: keep, drop_code: drop, reason, actor })}
        />
      </div>
      {view.data?.flagged_on_ingest.length ? (
        <p className="mt-2 text-[12px] text-amber">
          {view.data.flagged_on_ingest.length} records were flagged at ingest and left as-is.
        </p>
      ) : null}
      <Assurance items={[view.data?.note]} />
    </Panel>
  );
}

function CitationNetwork({ ident }: { ident: string }) {
  const view = useApi<NetworkView>(() => api.library.network(ident), [ident]);
  const net = view.data?.network;
  return (
    <Panel
      title="Citation network"
      subtitle="Built from the reference lists inside the records this project holds. Unresolved edges stay counted as unresolved."
      actions={<Button onClick={view.reload}>refresh</Button>}
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !view.data && <Loading />}
      {net ? (
        <>
          <div className="flex flex-wrap gap-2 text-[12px]">
            <Pill tone="info">{net.nodes.length} nodes</Pill>
            <Pill tone="neutral">{net.edges} edges</Pill>
            <Pill tone="warn">{net.unresolved_edges} unresolved edges</Pill>
            <Pill tone="neutral">{net.components} components</Pill>
            <Pill tone="neutral">{net.isolated.length} isolated</Pill>
          </div>
          <div className="mt-3">
            <DataTable
              rows={net.nodes}
              rowKey={(n) => n.code}
              empty="no nodes yet"
              columns={[
                { key: "code", label: "code", render: (n) => <code>{n.code}</code> },
                { key: "title", label: "title", render: (n) => <span className="text-[12.5px]">{n.title}</span> },
                { key: "year", label: "yr", align: "right", render: (n) => n.year ?? "—" },
                { key: "in", label: "in library", render: (n) => (n.in_library ? <Pill tone="ok">yes</Pill> : <Pill tone="neutral">reference only</Pill>) },
                { key: "cited", label: "cited by", align: "right", render: (n) => n.local_cited_by },
                { key: "pr", label: "pagerank", align: "right", render: (n) => n.pagerank.toFixed(4) },
              ]}
              dense
            />
          </div>
          {net.notes.map((note) => (
            <p key={note.slice(0, 40)} className="mt-1.5 text-[11.5px] text-ink-faint">{note}</p>
          ))}
        </>
      ) : (
        !view.loading && <EmptyState>the network needs at least a few records with reference lists.</EmptyState>
      )}
    </Panel>
  );
}

export function LiteratureTab({ ident, onChanged }: TabProps) {
  const stats = useApi<LibraryStatsView>(() => api.library.stats(ident), [ident]);
  const docs = useApi<DocumentsView>(() => api.library.documents(ident), [ident]);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const sources = useApi<SourcesView>(() => api.library.sources(ident, filters), [ident, filters]);
  const [open, setOpen] = useState<string | null>(null);
  const actor = getActor().name;

  const lib = stats.data?.library;
  const vocab = sources.data?.vocabularies ?? {};

  function pick(key: string, value: string) {
    setFilters((prev) => {
      const next = { ...prev };
      if (value) next[key] = value;
      else delete next[key];
      return next;
    });
  }

  const refreshAll = () => {
    stats.reload();
    sources.reload();
    docs.reload();
    onChanged();
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="recorded sources" value={formatNumber(lib?.sources ?? 0)} hint="every record found, screened or not" />
        <Metric label="screened" value={formatNumber(lib?.screened ?? 0)} hint={`${lib?.papers ?? 0} scholarly rows`} />
        <Metric
          label="verified by a human"
          value={formatNumber(lib?.verified_sources ?? 0)}
          hint="verification is a named person's act, never a pipeline result"
        />
        <Metric label="full text captured" value={formatNumber(lib?.full_text_extracted ?? 0)} hint={`${formatNumber(lib?.open_access ?? 0)} marked open access`} />
      </div>

      <Panel
        title="The library"
        subtitle="Filter, then open a row to screen it. The counts above are of what is stored, not of what has been read."
        actions={
          <div className="flex flex-wrap gap-2">
            <Button onClick={refreshAll}>refresh</Button>
            <ActionButton
              label="apply stated criteria"
              onDone={refreshAll}
              run={() => api.library.runScreening(ident, { only_unscreened: true, actor: actor || "screening_agent" })}
            />
          </div>
        }
      >
        {stats.error && <ErrorState error={stats.error} retry={stats.reload} />}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
          {[
            ["kind", "record kind"],
            ["verification_status", "verification"],
            ["screening_decision", "screening"],
            ["full_text", "full text"],
            ["access", "access"],
          ].map(([key, label]) => (
            <label key={key} className="block">
              <span className="label-caps">{label}</span>
              <select
                value={filters[key] ?? ""}
                onChange={(event) => pick(key, event.target.value)}
                className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[12.5px]"
              >
                <option value="">any</option>
                {(vocab[key] ?? []).map((v) => <option key={v} value={v}>{v.toLowerCase().replace(/_/g, " ")}</option>)}
              </select>
            </label>
          ))}
          <TextField label="title / venue contains" value={filters.q ?? ""} onChange={(v) => pick("q", v)} />
        </div>

        {sources.error && <div className="mt-3"><ErrorState error={sources.error} retry={sources.reload} /></div>}
        {sources.loading && !sources.data && <div className="mt-3"><Loading /></div>}

        <div className="mt-3">
          <DataTable
            rows={sources.data?.sources ?? []}
            rowKey={(s) => s.code}
            empty="nothing matches these filters"
            isSelected={(s) => open === s.code}
            onRowClick={(s) => setOpen(open === s.code ? null : s.code)}
            columns={[
              { key: "code", label: "code", render: (s) => <code>{s.code}</code> },
              { key: "title", label: "title", render: (s) => <span className="text-[13px]">{s.title}</span> },
              { key: "year", label: "yr", align: "right", render: (s) => s.year ?? "—" },
              { key: "provider", label: "from", render: (s) => <span className="text-[12px] text-ink-faint">{s.provider}</span> },
              { key: "screen", label: "screening", render: (s) => (s.paper?.screening_decision ? <StatePill state={s.paper.screening_decision} /> : <Pill tone="neutral">unscreened</Pill>) },
              { key: "text", label: "full text", render: (s) => <Pill tone={s.full_text_status === "EXTRACTED" ? "ok" : "neutral"}>{(s.full_text_status || "none").toLowerCase()}</Pill> },
              { key: "verify", label: "verification", render: (s) => <VerificationPill status={s.verification_status} /> },
            ]}
          />
        </div>
        {sources.data?.sources.filter((s) => s.code === open).map((s) => (
          <div key={s.code} className="mt-3">
            <ScreeningForm row={s} onSaved={refreshAll} />
          </div>
        ))}
        <Assurance items={[sources.data?.note, stats.data?.note, `showing ${formatNumber(sources.data?.count ?? 0)} of the records in this project`]} />
      </Panel>

      {stats.data?.needs_attention.length ? (
        <Panel title="Documents needing attention" subtitle="Extraction failures and thin text stay visible instead of counting as read.">
          <AutoTable rows={stats.data.needs_attention as unknown as Record<string, unknown>[]} empty="none flagged" />
        </Panel>
      ) : null}

      <Discovery ident={ident} onDone={refreshAll} />
      <ImportPanel ident={ident} onDone={refreshAll} />

      <Panel
        title="Open copies"
        subtitle="Looks for legally available full text through free providers. An official link is not a licence."
      >
        <div className="flex flex-wrap gap-2">
          <ActionButton
            label="look for open copies"
            onDone={refreshAll}
            run={() => api.library.fulltext(ident, { limit: 12, fetch: true, actor: actor || "workspace" })}
          />
        </div>
        <div className="mt-3 grid gap-2 sm:grid-cols-3">
          <Metric label="stored documents" value={formatNumber(docs.data?.count ?? 0)} />
          <Metric label="words extracted" value={formatNumber((stats.data?.documents?.words ?? 0) as number)} />
          <Metric label="bytes held" value={formatBytes((stats.data?.documents?.bytes ?? 0) as number)} hint="stored file size, not money" />
        </div>
      </Panel>

      <Duplicates ident={ident} onDone={refreshAll} />
      <CitationNetwork ident={ident} />
    </div>
  );
}
