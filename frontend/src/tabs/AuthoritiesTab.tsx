/**
 * Statutes, rules and instruments — with their legal status, their binding weight, and whether their
 * text was actually captured.
 *
 * A row here is a record of what the platform retrieved. `may_be_cited_as_binding` is the important
 * column: an unverified or voluntary instrument stays unusable for a binding proposition however
 * useful it is for orientation. Changing status or weight is a human annotation with a note; it never
 * flips verification, which lives in the evidence ledger.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type {
  AuthorityDetailView,
  AuthoritiesView,
  ProvisionRow,
  UnconfirmedView,
} from "@/api/types";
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
  VerificationPill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

function ProvisionText({ ident, authority, provisionRef }: { ident: string; authority: string; provisionRef: string }) {
  const view = useApi<{ text?: string; found?: boolean; locator?: string; note?: string; official_url?: string }>(
    () => api.legal.provisionText(ident, { authority_code: authority, ref: provisionRef }),
    [ident, authority, provisionRef],
  );
  return (
    <div className="mt-2 rounded-sm bg-paper-sunken p-2">
      {view.loading && <Loading label="reading the stored text…" />}
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {!view.loading && !view.error && (
        <>
          <p className="label-caps">
            {view.data?.locator || `${authority} s ${provisionRef}`} ·{" "}
            {formatNumber((view.data?.text ?? "").length)} chars stored
          </p>
          <p className="mt-1 font-serif text-[12.5px] whitespace-pre-wrap">
            {view.data?.text || "no text was captured for this provision — the reference alone proves nothing"}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[11.5px] text-ink-faint">
            {view.data?.note && <span>{view.data.note}</span>}
            {view.data?.official_url && (
              <a className="text-slate underline" href={view.data.official_url} target="_blank" rel="noreferrer noopener">
                official source
              </a>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function Detail({
  ident,
  code,
  statuses,
  weights,
  onSaved,
}: {
  ident: string;
  code: string;
  statuses: string[];
  weights: string[];
  onSaved: () => void;
}) {
  const view = useApi<AuthorityDetailView>(() => api.legal.authority(ident, code), [ident, code]);
  const actor = getActor().name;
  const [reading, setReading] = useState("");
  const [form, setForm] = useState({
    legal_status: "",
    binding_weight: "",
    commencement_date: "",
    official_url: "",
    disputed_interpretation: false,
    note: "",
  });
  const row = view.data?.authority;

  return (
    <div className="space-y-3 rounded-sm bg-paper-sunken p-3">
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !row && <Loading />}
      {row && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <code className="text-slate">{row.code}</code>
            <StatePill state={row.legal_status} />
            <Pill tone="neutral">weight: {String(row.binding_weight).toLowerCase().replace(/_/g, " ")}</Pill>
            <VerificationPill status={row.verification_status} />
            {row.is_voluntary_guidance && <Pill tone="warn">voluntary guidance</Pill>}
            {row.disputed_interpretation && <Pill tone="bad">interpretation disputed</Pill>}
            {row.may_be_cited_as_binding ? (
              <Pill tone="ok">may be cited as binding</Pill>
            ) : (
              <Pill tone="bad">may not be cited as binding</Pill>
            )}
            {row.is_sample_data && <Pill tone="warn">sample data</Pill>}
          </div>

          <p className="text-[13.5px] font-serif">{row.full_citation || row.citation}</p>

          <div className="flex flex-wrap gap-2 text-[12px] text-ink-faint">
            <span>{row.jurisdiction}</span>
            {row.issuer && <span>· issued by {row.issuer}</span>}
            {row.instrument_year && <span>· {row.instrument_year}</span>}
            {row.act_no && <span>· act no. {row.act_no}</span>}
            {row.gazette_ref && <span>· gazette {row.gazette_ref}</span>}
            {(row.official_url || row.source_url) && (
              <a
                className="text-slate underline"
                href={row.official_url || row.source_url}
                target="_blank"
                rel="noreferrer noopener"
              >
                open the official source
              </a>
            )}
          </div>

          {row.classification_note && (
            <p className="text-[12px] text-amber">classification: {row.classification_note}</p>
          )}
          {row.source && (
            <p className="text-[12px] text-ink-faint">
              library record <code>{row.source.code}</code> from {row.source.provider} · full text{" "}
              {(row.source.full_text_status || "none").toLowerCase()} ·{" "}
              {String(row.source.verification_status).toLowerCase().replace(/_/g, " ")}
            </p>
          )}

          <div>
            <p className="label-caps">provisions ({row.provisions?.length ?? 0})</p>
            <DataTable
              rows={(row.provisions ?? []) as ProvisionRow[]}
              rowKey={(p) => String(p.id)}
              empty="no provision text was captured for this instrument"
              dense
              columns={[
                { key: "ref", label: "provision", render: (p) => <code>{p.provision_ref || "—"}</code> },
                { key: "heading", label: "heading", render: (p) => <span className="text-[12.5px]">{p.heading || "—"}</span> },
                { key: "state", label: "state", render: (p) => (p.repealed ? <Pill tone="bad">repealed</Pill> : p.is_current ? <Pill tone="ok">current</Pill> : <Pill tone="neutral">as captured</Pill>) },
                { key: "text", label: "text", render: (p) => (p.text_captured ? <span className="text-[12px]">{formatNumber(p.char_count)} chars</span> : <span className="text-[12px] text-amber">not captured</span>) },
                { key: "prov", label: "provenance", render: (p) => <Pill tone={p.machine_derived ? "machine" : "info"}>{String(p.provenance).toLowerCase().replace(/_/g, " ")}</Pill> },
                { key: "verify", label: "verification", render: (p) => <VerificationPill status={p.verification_status} /> },
                {
                  key: "open",
                  label: "",
                  render: (p) =>
                    p.provision_ref ? (
                      <Button onClick={() => setReading(reading === p.provision_ref ? "" : p.provision_ref)}>
                        {reading === p.provision_ref ? "hide text" : "read text"}
                      </Button>
                    ) : null,
                },
              ]}
            />
          </div>

          {row.notes && (
            <p className="text-[12px] text-ink-soft">notes on record: {row.notes}</p>
          )}

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <label className="block">
              <span className="label-caps">legal status</span>
              <select
                value={form.legal_status}
                onChange={(event) => setForm({ ...form, legal_status: event.target.value })}
                className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[12.5px]"
              >
                <option value="">unchanged</option>
                {statuses.map((s) => <option key={s} value={s}>{s.toLowerCase().replace(/_/g, " ")}</option>)}
              </select>
            </label>
            <label className="block">
              <span className="label-caps">binding weight</span>
              <select
                value={form.binding_weight}
                onChange={(event) => setForm({ ...form, binding_weight: event.target.value })}
                className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[12.5px]"
              >
                <option value="">unchanged</option>
                {weights.map((s) => <option key={s} value={s}>{s.toLowerCase().replace(/_/g, " ")}</option>)}
              </select>
            </label>
            <TextField label="commencement date" value={form.commencement_date} onChange={(v) => setForm({ ...form, commencement_date: v })} placeholder="YYYY-MM-DD" />
            <TextField label="official URL" value={form.official_url} onChange={(v) => setForm({ ...form, official_url: v })} placeholder="gazette / legislature page" />
          </div>
          <TextField
            label="note — required, kept with the annotation"
            value={form.note}
            onChange={(v) => setForm({ ...form, note: v })}
            placeholder="what you checked, where, and on what date"
          />
          <label className="flex items-center gap-2 text-[12.5px]">
            <input
              type="checkbox"
              checked={form.disputed_interpretation}
              onChange={(event) => setForm({ ...form, disputed_interpretation: event.target.checked })}
            />
            mark the interpretation as disputed (settling it is a separate human gate)
          </label>
          <div className="flex flex-wrap items-center gap-3">
            <ActionButton
              humanOnly
              tone="primary"
              label="record annotation"
              disabled={!actor || form.note.trim().length < 5}
              onDone={() => {
                view.reload();
                onSaved();
              }}
              run={() =>
                api.legal.annotate(ident, code, {
                  actor,
                  note: form.note.trim(),
                  ...(form.legal_status ? { legal_status: form.legal_status } : {}),
                  ...(form.binding_weight ? { binding_weight: form.binding_weight } : {}),
                  ...(form.commencement_date ? { commencement_date: form.commencement_date } : {}),
                  ...(form.official_url ? { official_url: form.official_url } : {}),
                  disputed_interpretation: form.disputed_interpretation,
                })}
            />
            <span className="text-[11.5px] text-ink-faint">
              this records a person's reading of status and weight; it cannot mark the authority verified.
            </span>
          </div>
          {reading && <ProvisionText ident={ident} authority={code} provisionRef={reading} />}
        </>
      )}
    </div>
  );
}

export function AuthoritiesTab({ ident, onChanged }: TabProps) {
  const [verifiedOnly, setVerifiedOnly] = useState(false);
  const view = useApi<AuthoritiesView>(
    () => api.legal.authorities(ident, { verified_only: verifiedOnly }),
    [ident, verifiedOnly],
  );
  const unconfirmed = useApi<UnconfirmedView>(() => api.legal.unconfirmed(ident), [ident]);
  const [needle, setNeedle] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const rows = view.data?.authorities ?? [];
  const shown = needle
    ? rows.filter((r) => `${r.citation} ${r.jurisdiction} ${r.kind} ${r.issuer}`.toLowerCase().includes(needle.toLowerCase()))
    : rows;
  const binding = rows.filter((r) => r.may_be_cited_as_binding).length;
  const withText = rows.filter((r) => r.text_captured).length;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="authorities" value={formatNumber(rows.length)} hint="instruments and legal texts on the record" />
        <Metric label="citable as binding" value={formatNumber(binding)} hint="verified, primary and in force as far as this project knows" />
        <Metric label="text captured" value={formatNumber(withText)} hint="rows whose actual wording is stored, not just cited" />
        <Metric label="not citable yet" value={formatNumber(unconfirmed.data?.count ?? 0)} hint="listed below with the reason each one is blocked" />
      </div>

      <Panel
        title="Legal status and binding weight"
        subtitle="One row per instrument. Open a row for its provisions and to record a human annotation."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-[12px]">
              <input
                type="checkbox"
                checked={verifiedOnly}
                onChange={(event) => setVerifiedOnly(event.target.checked)}
              />
              only authorities verified by a person
            </label>
            <Button onClick={view.reload}>refresh</Button>
          </div>
        }
      >
        {view.error && <ErrorState error={view.error} retry={view.reload} />}
        {view.loading && !view.data && <Loading />}
        <TextField label="filter by citation, jurisdiction or issuer" value={needle} onChange={setNeedle} />
        <DataTable
          rows={shown}
          rowKey={(r) => r.code}
          empty={rows.length ? "nothing matches this filter" : "no authorities recorded — the pipeline populates these from the library"}
          isSelected={(r) => open === r.code}
          onRowClick={(r) => setOpen(open === r.code ? null : r.code)}
          columns={[
            { key: "code", label: "code", render: (r) => <code>{r.code}</code> },
            { key: "cite", label: "citation", render: (r) => <span className="text-[13px] font-serif">{r.citation}</span> },
            { key: "jur", label: "jurisdiction", render: (r) => <span className="text-[12px]">{r.jurisdiction}</span> },
            { key: "kind", label: "kind", render: (r) => <Pill tone="neutral">{String(r.kind).toLowerCase().replace(/_/g, " ")}</Pill> },
            { key: "status", label: "legal status", render: (r) => <StatePill state={r.legal_status} /> },
            { key: "weight", label: "weight", render: (r) => <Pill tone={String(r.binding_weight).includes("BINDING") ? "ok" : "neutral"}>{String(r.binding_weight).toLowerCase().replace(/_/g, " ")}</Pill> },
            { key: "prov", label: "provisions", align: "right", render: (r) => formatNumber(r.provision_count ?? (r.provisions?.length ?? 0)) },
            { key: "text", label: "text", render: (r) => (r.text_captured ? <Pill tone="ok">captured</Pill> : <Pill tone="warn">not captured</Pill>) },
            { key: "verify", label: "verification", render: (r) => <VerificationPill status={r.verification_status} /> },
            {
              key: "bind",
              label: "binding?",
              render: (r) =>
                r.may_be_cited_as_binding ? <Pill tone="ok">yes</Pill> : <Pill tone="bad">no</Pill>,
            },
          ]}
        />
        {open && <div className="mt-3">
            <Detail
              ident={ident}
              code={open}
              statuses={view.data?.legal_statuses ?? []}
              weights={view.data?.binding_weights ?? []}
              onSaved={() => { view.reload(); onChanged(); }}
            />
          </div>}
        <Assurance items={[view.data?.note]} />
      </Panel>

      <Panel
        title="Not citable as binding yet"
        subtitle="Every authority the platform will refuse to treat as binding, with the reasons stacked up."
        actions={<Button onClick={unconfirmed.reload}>refresh</Button>}
      >
        {unconfirmed.error && <ErrorState error={unconfirmed.error} retry={unconfirmed.reload} />}
        {unconfirmed.data?.unconfirmed.length ? (
          <ul className="space-y-2">
            {unconfirmed.data.unconfirmed.map((row) => (
              <li key={row.code} className="surface p-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <code className="text-slate">{row.code}</code>
                  <span className="text-[13px] font-serif">{row.citation}</span>
                  <Pill tone="bad">may not be cited as binding</Pill>
                  <Button onClick={() => setOpen(row.code)}>open this authority</Button>
                </div>
                <ul className="mt-1 list-disc pl-5 text-[12px] text-ink-soft">
                  {row.why.map((why) => <li key={why}>{why}</li>)}
                </ul>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState>
            {unconfirmed.loading ? "reading…" : "nothing is blocked — or no authorities exist yet."}
          </EmptyState>
        )}
        <Assurance items={[unconfirmed.data?.note, unconfirmed.data?.guarantee]} />
      </Panel>
    </div>
  );
}

