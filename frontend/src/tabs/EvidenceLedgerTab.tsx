/**
 * The claim–evidence ledger: the part of the platform that decides what may be written as settled.
 *
 * A claim carries support (what points to it, and whether anyone read the source), a verification state
 * that only a named human can move, and a set of blockers that say out loud what a reviewer would be
 * signing past if they moved it anyway. Nothing in this tab promotes a claim silently.
 */
import { useState } from "react";

import { api, getActor, saveText } from "@/api/client";
import type {
  ClaimRow,
  ClaimsView,
  Envelope,
  EvidenceGapsView,
  EvidenceRow,
  LedgerView,
} from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  AutoTable,
  Button,
  DataTable,
  ErrorState,
  Loading,
  Metric,
  Panel,
  Pill,
  TextField,
  VerificationPill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const RELATIONS = ["SUPPORTS", "CONTRADICTS", "CONTEXTUALISES", "DISTINGUISHES"];
const VERIFICATION_STATUSES = ["NOT_VERIFIED", "PARTIALLY_VERIFIED", "VERIFIED", "CONTRADICTED", "INACCESSIBLE"];

function AddEvidence({ claimId, onSaved }: { claimId: number; onSaved: () => void }) {
  const actor = getActor().name;
  const [form, setForm] = useState({
    source_code: "", relation: "SUPPORTS", locator: "", section_ref: "", paragraph: "",
    page: "", pinpoint: "", quote_text: "", confidence: "0.6", note: "",
  });
  const set = (key: string) => (value: string) => setForm({ ...form, [key]: value });

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
        <TextField label="source code" value={form.source_code} onChange={set("source_code")} placeholder="SRC-…" />
        <label className="block">
          <span className="label-caps">relation</span>
          <select
            value={form.relation}
            onChange={(event) => setForm({ ...form, relation: event.target.value })}
            className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[12.5px]"
          >
            {RELATIONS.map((r) => <option key={r} value={r}>{r.toLowerCase()}</option>)}
          </select>
        </label>
        <TextField label="pinpoint / page+para" value={form.pinpoint} onChange={set("pinpoint")} placeholder="s 43(1)(a); p 12" />
        <TextField label="confidence 0–1" value={form.confidence} onChange={set("confidence")} />
      </div>
      <TextField
        label="quote, exactly as printed (optional)"
        value={form.quote_text}
        onChange={set("quote_text")}
        placeholder="pasted from the captured text, never paraphrased"
      />
      <TextField label="note — what this link shows" value={form.note} onChange={set("note")} />
      <ActionButton
        tone="primary"
        label="attach this support"
        disabled={!actor || !form.source_code.trim()}
        onDone={onSaved}
        run={() =>
          api.evidence.addEvidence(claimId, {
            source_code: form.source_code.trim(),
            relation: form.relation,
            locator: form.locator,
            section_ref: form.section_ref,
            paragraph: form.paragraph,
            pinpoint: form.pinpoint,
            quote_text: form.quote_text,
            quote_provenance: form.quote_text ? "VERBATIM_QUOTE" : "METADATA",
            confidence: Number(form.confidence) || 0.6,
            note: form.note,
            added_by: actor,
          })}
      />
      {!actor && <p className="text-[11.5px] text-oxblood">an evidence link is attributed — set the operator name first.</p>}
    </div>
  );
}

function ClaimDetail({ claim, onSaved }: { claim: ClaimRow; onSaved: () => void }) {
  const detail = useApi<{
    claim: ClaimRow;
    evidence: EvidenceRow[];
    citation_ready?: unknown[];
    can_be_verified?: boolean;
    verification_blockers?: string[];
    note?: string;
  }>(() => api.evidence.claim(String(claim.id)), [claim.id]);
  const actor = getActor().name;
  const [status, setStatus] = useState(claim.verification_status);
  const [note, setNote] = useState("");
  const [showAdd, setShowAdd] = useState(false);

  const blockers = detail.data?.verification_blockers ?? [];

  return (
    <div className="space-y-3 rounded-sm bg-paper-sunken p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{claim.code}</code>
        <Pill tone="neutral">{String(claim.importance).toLowerCase()}</Pill>
        <Pill tone="neutral">{String(claim.claim_type).replace(/_/g, " ")}</Pill>
        {claim.jurisdiction && <Pill tone="neutral">{claim.jurisdiction}</Pill>}
        <VerificationPill status={claim.verification_status} />
        {claim.disputed && <Pill tone="bad">disputed</Pill>}
        {claim.needs_pinpoint && <Pill tone="warn">pinpoint needed</Pill>}
        {claim.settled_by_approval && <Pill tone="info">settled through a gate</Pill>}
        {claim.machine_derived && <Pill tone="machine">machine-extracted</Pill>}
        {claim.is_sample_data && <Pill tone="warn">sample data</Pill>}
      </div>

      <p className="text-[13.5px] font-serif">{claim.claim_text}</p>
      {(claim.statute_ref || claim.case_ref) && (
        <p className="text-[12px] text-ink-faint">
          {claim.statute_ref && <>statute: <code>{claim.statute_ref}</code> </>}
          {claim.case_ref && <>· case: <code>{claim.case_ref}</code></>}
        </p>
      )}
      {claim.risk_note && <p className="text-[12px] text-oxblood">risk note: {claim.risk_note}</p>}

      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <span className="label-caps">support</span>
        <Pill tone="neutral">{detail.data?.evidence.length ?? claim.evidence_count} links</Pill>
        {claim.support && (
          <>
            <Pill tone="ok">{claim.support.supporting} supporting</Pill>
            {claim.support.contradicting ? <Pill tone="bad">{claim.support.contradicting} contradicting</Pill> : null}
            <Pill tone="neutral">{claim.support.primary_legal} primary legal</Pill>
            <Pill tone={claim.support.quotable ? "ok" : "warn"}>
              {claim.support.quotable ? "quotable" : "not quotable"}
            </Pill>
            {!claim.support.has_pinpoint_support && (
              <Pill tone="warn">no pinpoint on any link</Pill>
            )}
          </>
        )}
        {claim.support?.reasons?.length ? (
          <ul className="list-disc pl-5 text-[11.5px] text-ink-faint">
            {claim.support.reasons.map((r) => <li key={r.slice(0, 50)}>{r}</li>)}
          </ul>
        ) : null}
      </div>

      {detail.error && <ErrorState error={detail.error} retry={detail.reload} />}
      {detail.loading && !detail.data && <Loading />}
      {(detail.data?.evidence.length ?? 0) > 0 && (
        <DataTable
          rows={detail.data!.evidence}
          rowKey={(e) => String(e.id)}
          dense
          empty="no links"
          columns={[
            { key: "src", label: "source", render: (e) => <code>{e.source_code}</code> },
            { key: "rel", label: "relation", render: (e) => <Pill tone={e.relation === "CONTRADICTS" ? "bad" : e.relation === "SUPPORTS" ? "ok" : "neutral"}>{e.relation.toLowerCase()}</Pill> },
            { key: "title", label: "what it is", render: (e) => <span className="text-[12.5px]">{e.title}</span> },
            { key: "pin", label: "pinpoint", render: (e) => <span className="text-[12px]">{e.pinpoint || e.locator || e.paragraph || "—"}</span> },
            { key: "prov", label: "provenance", render: (e) => <Pill tone={e.quote_provenance === "VERBATIM_QUOTE" ? "info" : "machine"}>{String(e.quote_provenance).toLowerCase().replace(/_/g, " ")}</Pill> },
            { key: "verify", label: "verification", render: (e) => <VerificationPill status={e.verification_status} /> },
            {
              key: "url",
              label: "",
              render: (e) => (e.url || e.source_url
                ? <a className="text-[11.5px] text-slate underline" href={e.url || e.source_url} target="_blank" rel="noreferrer noopener">open</a>
                : <span className="text-[11.5px] text-amber">no url</span>),
            },
            {
              key: "detach",
              label: "",
              render: (e) => (
                <ActionButton
                  humanOnly
                  tone="danger"
                  label="detach"
                  disabled={!actor}
                  onDone={() => { detail.reload(); onSaved(); }}
                  run={() => api.evidence.detachEvidence(claim.id, e.id, actor)}
                />
              ),
            },
          ]}
        />
      )}

      <div className="border-t border-rule pt-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={() => setShowAdd((v) => !v)}>{showAdd ? "hide" : "add an evidence link"}</Button>
          <span className="text-[11.5px] text-ink-faint">
            a link with no locator or pinpoint cannot carry a quotable claim
          </span>
        </div>
        {showAdd && <div className="mt-2"><AddEvidence claimId={claim.id} onSaved={() => { detail.reload(); onSaved(); }} /></div>}
      </div>

      <div className="space-y-2 border-t border-rule pt-2">
        <p className="label-caps">verification — a human act only</p>
        {blockers.length ? (
          <ul className="list-disc pl-5 text-[12px] text-oxblood">
            {blockers.map((b) => <li key={b}>{b}</li>)}
          </ul>
        ) : (
          <p className="text-[12px] text-verdigris">nothing blocks a reviewer from signing this claim.</p>
        )}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_2fr]">
          <label className="block">
            <span className="label-caps">status to record</span>
            <select
              value={status}
              onChange={(event) => setStatus(event.target.value)}
              className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[12.5px]"
            >
              {VERIFICATION_STATUSES.map((s) => <option key={s} value={s}>{s.toLowerCase().replace(/_/g, " ")}</option>)}
            </select>
          </label>
          <TextField
            label="note — what you checked and where"
            value={note}
            onChange={setNote}
            placeholder="read the report at [url], [date]; the passage at p 12 says …"
          />
        </div>
        <ActionButton
          humanOnly
          tone={status === "VERIFIED" ? "primary" : "neutral"}
          label={`mark ${status.toLowerCase().replace(/_/g, " ")}`}
          disabled={!actor || !note.trim()}
          onDone={() => {
            detail.reload();
            onSaved();
          }}
          run={() => api.evidence.verifyClaim(String(claim.id), {
            status,
            actor,
            note: note.trim(),
            // Name the status this panel read, so a sign-off written from a stale screen is refused
            // with 409 stale_version rather than replacing the one that landed first.
            expected_status: claim.verification_version ?? claim.verification_status,
          })}
        />
        <p className="text-[11.5px] text-ink-faint">{detail.data?.note}</p>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-rule pt-2">
        <ActionButton
          humanOnly
          tone={claim.disputed ? "primary" : "neutral"}
          label={claim.disputed ? "clear the disputed flag" : "flag as disputed"}
          disabled={!actor}
          onDone={() => { detail.reload(); onSaved(); }}
          run={() => api.evidence.updateClaim(String(claim.id), { disputed: !claim.disputed, actor })}
        />
        <ActionButton
          humanOnly
          tone="danger"
          label="delete claim"
          confirm={claim.code}
          disabled={!actor}
          onDone={onSaved}
          run={() => api.evidence.deleteClaim(String(claim.id), { actor, confirm_code: claim.code })}
        />
      </div>
    </div>
  );
}

function QuoteCheck() {
  const [sourceId, setSourceId] = useState("");
  const [quote, setQuote] = useState("");
  const [result, setResult] = useState<Envelope & Record<string, unknown> | null>(null);

  return (
    <Panel
      title="Check a quote against what we captured"
      subtitle="Three answers, all useful: matched, not matched, or not checkable because no text was stored."
    >
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_2fr]">
        <TextField label="library source id" value={sourceId} onChange={setSourceId} placeholder="e.g. 41" />
        <TextField label="the quote" value={quote} onChange={setQuote} placeholder="paste the sentence you want to check" />
      </div>
      <div className="mt-2">
        <ActionButton
          label="check the quote"
          disabled={!sourceId || quote.trim().length < 10}
          run={async () => {
            const out = (await api.evidence.verifyQuote({ source_id: Number(sourceId), quote })) as Envelope & Record<string, unknown>;
            setResult(out);
            return out;
          }}
        />
      </div>
      {result && (
        <div className="mt-3">
          <AutoTable rows={[(result.result ?? result) as Record<string, unknown>]} />
          <p className="mt-2 text-[11.5px] text-ink-faint">{String(result.note ?? "")}</p>
        </div>
      )}
    </Panel>
  );
}

export function EvidenceLedgerTab({ ident, onChanged }: TabProps) {
  const claims = useApi<ClaimsView>(() => api.evidence.claims(ident), [ident]);
  const ledger = useApi<LedgerView>(() => api.evidence.ledger(ident), [ident]);
  const gaps = useApi<EvidenceGapsView>(() => api.evidence.gaps(ident), [ident]);
  const [open, setOpen] = useState<number | null>(null);
  const [importance, setImportance] = useState("");

  const rows = claims.data?.claims ?? [];
  const shown = importance ? rows.filter((r) => r.importance === importance) : rows;
  const tally = ledger.data?.tally ?? { verified_claims: 0, unverified_claims: 0, quotable_claims: 0, claims_without_support: 0 };

  async function downloadLedger() {
    const out = (await api.evidence.exportLedger(ident)) as { csv?: string; project?: string };
    saveText(`${ident}-evidence-ledger.csv`, out.csv ?? "", "text/csv");
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="claims on record" value={formatNumber(rows.length)} hint="every proposition this project intends to state" />
        <Metric label="verified by a human" value={formatNumber(tally.verified_claims)} hint="the only ones that may be stated as settled" />
        <Metric label="citation-quotable" value={formatNumber(tally.quotable_claims)} hint="support with a locator a reader could follow" />
        <Metric label="with no support" value={formatNumber(tally.claims_without_support)} hint="listed below as evidence gaps" />
      </div>

      <Panel
        title="Claims"
        subtitle="Open a row to see its support, its blockers and the verification record."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={importance}
              onChange={(event) => setImportance(event.target.value)}
              aria-label="filter claims by importance"
              className="rounded-control border border-slate/50 bg-paper-raised px-2 py-1 text-[12.5px]"
            >
              <option value="">all importance</option>
              {(claims.data?.importance ?? []).map((i) => <option key={i} value={i}>{i.toLowerCase()}</option>)}
            </select>
            <Button onClick={() => { claims.reload(); ledger.reload(); gaps.reload(); }}>refresh</Button>
          </div>
        }
      >
        {claims.error && <ErrorState error={claims.error} retry={claims.reload} />}
        {ledger.error && <ErrorState error={ledger.error} retry={ledger.reload} />}
        {claims.loading && !claims.data && <Loading />}
        <DataTable
          rows={shown}
          rowKey={(c) => String(c.id)}
          empty={rows.length ? "nothing at this importance" : "no claims yet — the pipeline extracts them from the literature you approve, or write one below"}
          isSelected={(c) => open === c.id}
          onRowClick={(c) => setOpen(open === c.id ? null : c.id)}
          columns={[
            { key: "code", label: "code", render: (c) => <code>{c.code}</code> },
            { key: "claim", label: "claim", render: (c) => <span className="text-[13px] font-serif">{c.claim_text}</span> },
            { key: "imp", label: "weight", render: (c) => <Pill tone={c.importance === "CORE" ? "bad" : "neutral"}>{String(c.importance).toLowerCase()}</Pill> },
            { key: "type", label: "type", render: (c) => <span className="text-[12px] text-ink-faint">{String(c.claim_type).replace(/_/g, " ")}</span> },
            { key: "sup", label: "support", align: "right", render: (c) => formatNumber(c.evidence_count) },
            { key: "verify", label: "verification", render: (c) => <VerificationPill status={c.verification_status} /> },
            { key: "src", label: "origin", render: (c) => <span className="text-[11.5px] text-ink-faint">{String(c.provenance).toLowerCase().replace(/_/g, " ")} · {c.created_by}</span> },
          ]}
        />
        {open != null && shown.find((c) => c.id === open) && (
          <div className="mt-3">
            <ClaimDetail
              claim={shown.find((c) => c.id === open) as ClaimRow}
              onSaved={() => { claims.reload(); ledger.reload(); gaps.reload(); onChanged(); }}
            />
          </div>
        )}
        <Assurance items={[claims.data?.note, `vocabulary: ${(claims.data?.claim_types ?? []).join(", ")}`]} />
      </Panel>

      <Panel
        title="Evidence gaps"
        subtitle="What a manuscript would be asserting without support — the list to work through before drafting."
        actions={<Button onClick={gaps.reload}>refresh</Button>}
      >
        {gaps.error && <ErrorState error={gaps.error} retry={gaps.reload} />}
        {gaps.loading && !gaps.data && <Loading />}
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div>
            <p className="label-caps">core claims with no support</p>
            <DataTable
              rows={gaps.data?.core_claims_without_support ?? []}
              rowKey={(c) => c.code}
              empty="none — every core claim has at least one link"
              columns={[
                { key: "code", label: "code", render: (c) => <code>{c.code}</code> },
                { key: "claim", label: "claim", render: (c) => <span className="text-[12.5px]">{c.claim_text}</span> },
                { key: "needs", label: "needs", render: (c) => <Pill tone="warn">{String(c.expected_source_kind).toLowerCase().replace(/_/g, " ")}</Pill> },
              ]}
              dense
            />
          </div>
          <div>
            <p className="label-caps">links without a locator</p>
            <DataTable
              rows={gaps.data?.supporting_links_without_locator ?? []}
              rowKey={(c) => `${c.claim}-${c.source}`}
              empty="every link has something a reader can follow"
              columns={[
                { key: "claim", label: "claim", render: (c) => <code>{c.claim}</code> },
                { key: "src", label: "source", render: (c) => <code>{c.source}</code> },
                { key: "title", label: "title", render: (c) => <span className="text-[12.5px]">{c.title}</span> },
              ]}
              dense
            />
          </div>
        </div>
        {(gaps.data?.claims_with_contradicting_evidence.length ?? 0) > 0 && (
          <p className="mt-3 text-[12.5px] text-oxblood">
            contradicting evidence recorded against: {gaps.data?.claims_with_contradicting_evidence.join(", ")}
          </p>
        )}
        {(gaps.data?.unconfirmed_authorities.length ?? 0) > 0 && (
          <p className="mt-1 text-[12.5px] text-amber">
            {gaps.data?.unconfirmed_authorities.length} authorities cited in support may not be cited as binding yet.
          </p>
        )}
        <Assurance items={[gaps.data?.note]} />
      </Panel>

      <Panel
        title="The ledger as a table"
        subtitle="One row per claim-and-link, the shape you can put in an appendix. Exportable, editable nowhere."
        actions={
          <div className="flex flex-wrap gap-2">
            <Button onClick={downloadLedger}>download csv</Button>
            <Button onClick={ledger.reload}>refresh</Button>
          </div>
        }
      >
        <AutoTable
          rows={(ledger.data?.rows ?? []) as unknown as Record<string, unknown>[]}
          maxColumns={9}
          empty="the ledger is empty until a claim has support"
        />
        <p className="mt-2 text-[12px] text-ink-faint">
          columns: {(ledger.data?.columns ?? []).join(", ") || "—"}
        </p>
        <Assurance items={[ledger.data?.note]} />
      </Panel>

      <QuoteCheck />
    </div>
  );
}
