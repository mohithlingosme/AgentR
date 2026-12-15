/**
 * Case law as recorded, not as remembered.
 *
 * The columns that matter are the ones that say how much was actually read: `ratio_analysed` is false
 * when the judgment text was never captured, `analysis_source` distinguishes "read the text" from "went
 * off the citation", and the treatment lists stay empty with a stated meaning — nothing later was
 * captured here, which is not the same as nothing existing.
 */
import { useState } from "react";

import { api } from "@/api/client";
import type {
  CaseRow,
  CasesView,
  ConflictsView,
  TreatmentView,
  UnconfirmedView,
} from "@/api/types";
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
  VerificationPill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

function CapturedText({ ident, code }: { ident: string; code: string }) {
  const view = useApi<{ text?: string; chars?: number; note?: string; case_name?: string }>(
    () => api.legal.caseText(ident, code),
    [ident, code],
  );
  return (
    <div className="mt-2 rounded-sm bg-paper-sunken p-2">
      <div className="flex items-center gap-2">
        <span className="label-caps">
          captured judgment text · {formatNumber(view.data?.chars ?? 0)} chars
        </span>
        <Button onClick={view.reload}>reload</Button>
      </div>
      {view.loading && <Loading label="reading the stored chunks…" />}
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.data?.text ? (
        <p className="mt-2 max-h-80 overflow-y-auto font-serif text-[12.5px] whitespace-pre-wrap">
          {view.data.text}
        </p>
      ) : (
        !view.loading && (
          <p className="mt-2 text-[12.5px] text-amber">
            no text is stored for this case. Anything the platform says about its holding would have to
            come from a summary, so it says nothing.
          </p>
        )
      )}
      {view.data?.note && <p className="mt-2 text-[11.5px] text-ink-faint">{view.data.note}</p>}
    </div>
  );
}

function CaseDetail({ row, ident }: { row: CaseRow; ident: string }) {
  const [showText, setShowText] = useState(false);
  return (
    <div className="space-y-2 rounded-sm bg-paper-sunken p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{row.code}</code>
        <StatePill state={row.judicial_treatment} />
        <Pill tone="neutral">{String(row.binding_weight).toLowerCase().replace(/_/g, " ")}</Pill>
        <VerificationPill status={row.verification_status} />
        <Pill tone={row.ratio_analysed ? "ok" : "warn"}>
          {row.ratio_analysed ? "ratio read from text" : "ratio NOT analysed"}
        </Pill>
        <Pill tone={row.full_text_available ? "info" : "neutral"}>
          {row.full_text_available ? "text on file" : "no text on file"}
        </Pill>
        {row.analysis_source && (
          <Pill tone={row.analysis_source === "text" ? "ok" : "machine"}>analysed from {row.analysis_source.replace(/_/g, " ")}</Pill>
        )}
        {row.is_sample_data && <Pill tone="warn">sample data</Pill>}
      </div>

      <p className="text-[13.5px] font-serif">
        {row.case_name}
        {row.neutral_citation ? ` · ${row.neutral_citation}` : ""}
        {row.indian_citations?.length ? ` · ${row.indian_citations.join("; ")}` : ""}
      </p>
      <p className="text-[12px] text-ink-faint">
        {row.court} · bench {row.bench_strength || "not recorded"} · decided {row.decided_on || "date not recorded"}
        {row.judges?.length ? ` · ${row.judges.join(", ")}` : ""}
      </p>

      <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
        <div>
          <p className="label-caps">ratio decidendi, as captured</p>
          <p className="text-[13px] whitespace-pre-wrap">{row.ratio_decidendi || "— nothing recorded —"}</p>
        </div>
        <div>
          <p className="label-caps">outcome</p>
          <p className="text-[13px]">{row.outcome || "—"}</p>
          {row.treated_as_good_law != null && (
            <p className="mt-1 text-[12px]">
              treated as good law in this project's records: {String(row.treated_as_good_law)}
            </p>
          )}
        </div>
      </div>

      {row.obiter_dicta?.length ? (
        <div>
          <p className="label-caps">obiter (said in passing, not the ratio)</p>
          <ul className="list-disc pl-5 text-[12.5px]">
            {row.obiter_dicta.map((o) => <li key={o.slice(0, 60)}>{o}</li>)}
          </ul>
        </div>
      ) : null}

      {row.holdings?.length ? (
        <div>
          <p className="label-caps">holdings the captured text supports</p>
          <ul className="list-disc pl-5 text-[12.5px]">
            {row.holdings.map((h) => <li key={h.slice(0, 60)}>{h}</li>)}
          </ul>
        </div>
      ) : (
        <p className="text-[12px] text-ink-faint">no holdings recorded — the platform will not infer them.</p>
      )}

      <div className="flex flex-wrap gap-2 text-[12px]">
        <Pill tone="neutral">followed by {row.followed_by?.length ?? 0}</Pill>
        <Pill tone="warn">distinguished by {row.distinguished_by?.length ?? 0}</Pill>
        <Pill tone="bad">overruled by {row.overruled_by?.length ?? 0}</Pill>
        {row.provisions_discussed?.length ? (
          <span className="text-ink-faint">provisions discussed: {row.provisions_discussed.join(", ")}</span>
        ) : null}
      </div>
      {(row.followed_by?.length || row.distinguished_by?.length || row.overruled_by?.length) ? (
        <p className="text-[11.5px] text-ink-faint">
          {row.followed_by?.length ? `followed by: ${row.followed_by.join(", ")} · ` : ""}
          {row.distinguished_by?.length ? `distinguished by: ${row.distinguished_by.join(", ")} · ` : ""}
          {row.overruled_by?.length ? `overruled by: ${row.overruled_by.join(", ")}` : ""}
        </p>
      ) : null}

      {row.source_url && (
        <a className="text-[12.5px] text-slate underline" href={row.source_url} target="_blank" rel="noreferrer noopener">
          open the report as published
        </a>
      )}
      {row.conflict_note && <p className="text-[12px] text-oxblood">conflict note: {row.conflict_note}</p>}
      {row.notes && <p className="text-[12px] text-ink-soft">notes: {row.notes}</p>}

      <div className="flex flex-wrap gap-2">
        <Button onClick={() => setShowText((v) => !v)}>{showText ? "hide captured text" : "read captured text"}</Button>
      </div>
      {showText && <CapturedText ident={ident} code={row.code} />}
    </div>
  );
}

function Conflicts({ ident }: { ident: string }) {
  const view = useApi<ConflictsView>(() => api.legal.conflicts(ident), [ident]);
  const unconfirmed = useApi<UnconfirmedView>(() => api.legal.unconfirmed(ident), [ident]);
  const statutory = view.data?.statutory_conflicts ?? [];
  const disputed = view.data?.disputed_authorities ?? [];
  const cases = view.data?.case_conflicts;

  return (
    <Panel
      title="Conflicts and disputed readings"
      subtitle="Reported, never resolved. Settling a disputed interpretation is its own human gate."
      actions={<Button onClick={view.reload}>refresh</Button>}
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !view.data && <Loading />}
      <div className="flex flex-wrap gap-2 text-[12px]">
        <Pill tone={statutory.length ? "bad" : "neutral"}>{statutory.length} provision conflicts</Pill>
        <Pill tone={disputed.length ? "warn" : "neutral"}>{disputed.length} disputed authorities</Pill>
        <Pill tone={cases?.recorded_negative_treatment.length ? "bad" : "neutral"}>
          {cases?.recorded_negative_treatment.length ?? 0} overruled / per incuriam
        </Pill>
        <Pill tone="neutral">{unconfirmed.data?.count ?? 0} not citable as binding</Pill>
      </div>

      {statutory.length ? (
        <div className="mt-3 space-y-2">
          {statutory.map((conflict) => (
            <div key={`${conflict.instrument_family}-${conflict.provision}`} className="surface p-2.5">
              <p className="text-[13px]">
                <code>{conflict.provision}</code> · {conflict.instrument_family}
                <Pill tone="warn">{conflict.signal}</Pill>
              </p>
              <ul className="mt-1 space-y-1">
                {conflict.positions.map((pos) => (
                  <li key={`${pos.authority}-${pos.position.slice(0, 30)}`} className="text-[12.5px]">
                    <code>{pos.authority}</code> — “{pos.position}” <VerificationPill status={pos.verification_status} />
                  </li>
                ))}
              </ul>
              <p className="mt-1 text-[11.5px] text-oxblood">
                may be stated as settled: {String(conflict.may_be_stated_as_settled)} · needs human resolution:{" "}
                {String(conflict.needs_human_resolution)}
              </p>
            </div>
          ))}
        </div>
      ) : null}

      {disputed.length ? (
        <div className="mt-3">
          <p className="label-caps">instruments whose interpretation is flagged as contested</p>
          <DataTable
            rows={disputed}
            rowKey={(d) => d.code}
            columns={[
              { key: "code", label: "code", render: (d) => <code>{d.code}</code> },
              { key: "inst", label: "instrument", render: (d) => <span className="text-[12.5px] font-serif">{d.instrument}</span> },
              { key: "jur", label: "jurisdiction", render: (d) => d.jurisdiction },
              { key: "note", label: "the dispute", render: (d) => <span className="text-[12.5px]">{d.disputed_note || "no note recorded"}</span> },
              { key: "gate", label: "gate", render: (d) => <code className="text-[11.5px] text-oxblood">{d.approval_gate}</code> },
              {
                key: "url",
                label: "official",
                render: (d) => (d.official_url ? <a className="text-slate underline" href={d.official_url} target="_blank" rel="noreferrer noopener">open</a> : "—"),
              },
            ]}
            dense
          />
        </div>
      ) : null}

      {cases?.recorded_negative_treatment.length ? (
        <div className="mt-3">
          <p className="label-caps">negative treatment recorded in this project</p>
          <DataTable
            rows={cases.recorded_negative_treatment}
            rowKey={(c) => c.case}
            columns={[
              { key: "case", label: "case", render: (c) => <span className="text-[12.5px] font-serif">{c.case_name}</span> },
              { key: "code", label: "code", render: (c) => <code>{c.case}</code> },
              { key: "t", label: "treatment", render: (c) => <Pill tone="bad">{c.treatment.toLowerCase().replace(/_/g, " ")}</Pill> },
              { key: "by", label: "by", render: (c) => <span className="text-[12px]">{c.overruled_by.join(", ") || "not recorded"}</span> },
              { key: "v", label: "verification", render: (c) => <VerificationPill status={c.verification_status} /> },
            ]}
            dense
          />
          <p className="mt-2 text-[11.5px] text-ink-faint">{cases.reading}</p>
        </div>
      ) : null}

      {!statutory.length && !disputed.length && !cases?.recorded_negative_treatment.length && !view.loading && (
        <EmptyState>
          no opposing pair has been recorded and read. That is not the same as the law being settled.
        </EmptyState>
      )}
      <Assurance items={[view.data?.note, cases?.reading]} />
    </Panel>
  );
}

export function CaseLawTab({ ident }: TabProps) {
  const cases = useApi<CasesView>(() => api.legal.cases(ident), [ident]);
  const treatment = useApi<TreatmentView>(() => api.legal.treatment(ident), [ident]);
  const [needle, setNeedle] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const rows = cases.data?.cases ?? [];
  const shown = needle
    ? rows.filter((c) => `${c.case_name} ${c.court} ${c.neutral_citation} ${c.indian_citations?.join(" ")}`.toLowerCase().includes(needle.toLowerCase()))
    : rows;
  const analysed = rows.filter((c) => c.ratio_analysed).length;
  const withText = rows.filter((c) => c.full_text_available).length;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="cases recorded" value={formatNumber(rows.length)} hint="each with its citation, court and bench" />
        <Metric label="judgment text on file" value={formatNumber(withText)} hint="without text, the ratio cannot be read" />
        <Metric label="ratio analysed from text" value={formatNumber(analysed)} hint="rows below say which is which" />
        <Metric
          label="verified by a human"
          value={formatNumber(rows.filter((c) => c.verification_status === "VERIFIED").length)}
          hint="a citation is verified against the report, not against a search snippet"
        />
      </div>

      <Panel
        title="Case law"
        subtitle="Open a row for the ratio, the holdings the text supports, and the captured judgment itself."
        actions={<Button onClick={() => { cases.reload(); treatment.reload(); }}>refresh</Button>}
      >
        {cases.error && <ErrorState error={cases.error} retry={cases.reload} />}
        {cases.loading && !cases.data && <Loading />}
        <TextField label="filter by case name, court or citation" value={needle} onChange={setNeedle} />
        <DataTable
          rows={shown}
          rowKey={(c) => c.code}
          empty={rows.length ? "nothing matches this filter" : "no cases recorded yet"}
          isSelected={(c) => open === c.code}
          onRowClick={(c) => setOpen(open === c.code ? null : c.code)}
          columns={[
            { key: "code", label: "code", render: (c) => <code>{c.code}</code> },
            { key: "name", label: "case", render: (c) => <span className="text-[13px] font-serif">{c.case_name}</span> },
            { key: "cite", label: "citation", render: (c) => <span className="text-[12px] text-ink-faint">{c.neutral_citation || c.indian_citations?.[0] || "—"}</span> },
            { key: "court", label: "court", render: (c) => <span className="text-[12.5px]">{c.court}</span> },
            { key: "bench", label: "bench", render: (c) => <span className="text-[12px]">{c.bench_strength || "—"}</span> },
            { key: "decided", label: "decided", align: "right", render: (c) => <span className="text-[12px]">{c.decided_on || "—"}</span> },
            { key: "treat", label: "treatment", render: (c) => <StatePill state={c.judicial_treatment} /> },
            { key: "ratio", label: "ratio", render: (c) => (c.ratio_analysed ? <Pill tone="ok">read</Pill> : <Pill tone="warn">not read</Pill>) },
            { key: "verify", label: "verification", render: (c) => <VerificationPill status={c.verification_status} /> },
          ]}
        />
        {open && <div className="mt-3"><CaseDetail row={rows.find((c) => c.code === open) as CaseRow} ident={ident} /></div>}
        <Assurance items={[cases.data?.note]} />
      </Panel>

      <Panel
        title="Judicial treatment"
        subtitle="The hierarchy the platform applies when it weighs a decision, and what each case has been treated as in these records."
        actions={<Button onClick={treatment.reload}>refresh</Button>}
      >
        {treatment.error && <ErrorState error={treatment.error} retry={treatment.reload} />}
        {treatment.loading && !treatment.data && <Loading />}
        <div className="flex flex-wrap gap-2 text-[12px]">
          {Object.entries(treatment.data?.treatment_tally ?? {}).map(([key, value]) => (
            <StatePill key={key} state={key} label={`${key.toLowerCase().replace(/_/g, " ")} ${value}`} />
          ))}
        </div>
        <div className="mt-3 grid gap-3 lg:grid-cols-2">
          <div>
            <p className="label-caps">court hierarchy used</p>
            <DataTable
              rows={Object.entries(treatment.data?.court_hierarchy ?? {}).map(([court, meta]) => ({ court, ...meta }))}
              rowKey={(r) => String(r.court)}
              empty="no courts recorded"
              dense
              columns={[
                { key: "court", label: "court", render: (r) => <span className="text-[12.5px]">{String(r.court)}</span> },
                { key: "level", label: "level", render: (r) => String(r.level) },
                { key: "weight", label: "weight", render: (r) => <Pill tone="neutral">{String(r.weight).toLowerCase().replace(/_/g, " ")}</Pill> },
                { key: "rank", label: "rank", align: "right", render: (r) => String(r.rank) },
              ]}
            />
          </div>
          <div>
            <p className="label-caps">treatment recorded per case</p>
            <DataTable
              rows={treatment.data?.cases ?? []}
              rowKey={(c) => c.code}
              empty="nothing on record"
              dense
              columns={[
                { key: "code", label: "code", render: (c) => <code>{c.code}</code> },
                { key: "name", label: "case", render: (c) => <span className="text-[12.5px] font-serif">{c.case_name}</span> },
                { key: "treat", label: "treatment", render: (c) => <StatePill state={c.judicial_treatment} /> },
                { key: "lists", label: "later treatment", render: (c) => (
                  <span className="text-[11.5px] text-ink-faint">
                    {c.followed_by.length + c.distinguished_by.length + c.overruled_by.length === 0
                      ? "none captured here"
                      : `+${c.followed_by.length} / ~${c.distinguished_by.length} / −${c.overruled_by.length}`}
                  </span>
                ) },
                { key: "src", label: "from", render: (c) => <Pill tone={c.analysis_source === "text" ? "ok" : "machine"}>{String(c.analysis_source || "unknown").replace(/_/g, " ")}</Pill> },
              ]}
            />
          </div>
        </div>
        <Assurance items={[treatment.data?.note]} />
      </Panel>

      <Conflicts ident={ident} />
    </div>
  );
}
