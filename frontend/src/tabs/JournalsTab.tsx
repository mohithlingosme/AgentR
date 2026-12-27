/**
 * Journal discovery, with every indexing claim left as a claim until a person opens the list.
 *
 * The machine may only reach DISCOVERED / UNVERIFIED / PARTIALLY_VERIFIED / QUESTIONABLE. The two
 * states a researcher would actually cite to a tenure committee — VERIFIED_LEGITIMATE and REJECTED —
 * are refused for a machine signer, and VERIFIED_LEGITIMATE additionally refuses while any candidate
 * index is still unrecorded. That asymmetry is the point of this tab, so it is rendered, not footnoted.
 */
import { useState } from "react";

import { actorKindLabel, api, getActor } from "@/api/client";
import type {
  JournalRow,
  JournalsView,
  ShortlistView,
  VenueDiscoveryView,
  VenueLegitimacyView,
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
  TextArea,
  TextField,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const AUTOMATED_STATES = ["DISCOVERED", "UNVERIFIED", "PARTIALLY_VERIFIED", "QUESTIONABLE"];
const HUMAN_STATES = ["VERIFIED_LEGITIMATE", "REJECTED"];
const VERDICT_STATES = [...AUTOMATED_STATES, ...HUMAN_STATES];
const CHECK_STATUSES = ["INDEXED", "NOT_INDEXED", "NOT_CHECKED", "HUMAN_RECORDED"];

function stateTone(state: string): "ok" | "warn" | "bad" | "neutral" | "info" {
  const key = String(state || "").toUpperCase();
  if (key === "VERIFIED_LEGITIMATE") return "ok";
  if (key === "REJECTED") return "bad";
  if (key === "QUESTIONABLE") return "bad";
  if (key === "PARTIALLY_VERIFIED") return "warn";
  if (key === "UNVERIFIED") return "neutral";
  return "info";
}

/** A list the researcher says they opened, staged locally before it is posted as one verdict. */
interface HumanCheck {
  verified: boolean;
  status: string;
  evidence_url: string;
  checked_on: string;
  note: string;
}

const TODAY = new Date().toISOString().slice(0, 10);

function blankCheck(): HumanCheck {
  return { verified: false, status: "HUMAN_RECORDED", evidence_url: "", checked_on: TODAY, note: "" };
}

function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (next: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-[12.5px]">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      {label}
    </label>
  );
}

function VenueDetail({
  ident,
  journalId,
  onChanged,
  onClose,
}: {
  ident: string;
  journalId: number;
  onChanged: () => void;
  onClose: () => void;
}) {
  const view = useApi<VenueLegitimacyView>(() => api.journals.legitimacy(ident, journalId), [ident, journalId]);
  const actor = getActor();
  const [verdict, setVerdict] = useState("");
  const [note, setNote] = useState("");
  const [checks, setChecks] = useState<Record<string, HumanCheck>>({});
  const data = view.data;

  function patch(index: string, next: Partial<HumanCheck>) {
    setChecks((prev) => ({ ...prev, [index]: { ...(prev[index] ?? blankCheck()), ...next } }));
  }

  const staged = Object.entries(checks).filter(
    ([, value]) => value.verified || value.evidence_url.trim() || value.note.trim(),
  );

  function body() {
    return {
      verdict: verdict || (data?.journal.legitimacy_state ?? "UNVERIFIED"),
      // The state this panel actually read, so a verdict written from a stale screen is refused with
      // 409 stale_version instead of replacing whatever someone else recorded in the meantime.
      expected_verdict: data?.journal.state_version ?? "",
      actor: actor.name,
      note,
      checked_indexes: staged.map(([index]) => index),
      recorded_checks: staged.map(([index, value]) => ({
        index,
        verified: value.verified,
        status: value.status,
        evidence_url: value.evidence_url.trim(),
        checked_on: value.checked_on.trim(),
        note: value.note.trim(),
      })),
    };
  }

  return (
    <Panel
      title={data?.journal.title ?? `venue ${journalId}`}
      subtitle="Machine findings are re-computed from stored rows; this read runs no check and writes nothing. A verdict is recorded separately, under a person's name."
      actions={
        <div className="flex flex-wrap gap-2">
          <ActionButton
            label="run the free checks"
            title="OpenAlex, DOAJ and Crossref only, through the budget-gated gateway; gated indexes stay NOT_CHECKED"
            onDone={() => {
              view.reload();
              onChanged();
            }}
            run={() => api.journals.assess(ident, journalId, { actor: actor.name || "legitimacy-agent", run_checks: true })}
          />
          <Button onClick={onClose}>close</Button>
        </div>
      }
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !data && <Loading />}
      {data && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <code className="text-slate">{data.journal.code}</code>
            <Pill tone={stateTone(data.journal.legitimacy_state)}>{String(data.journal.legitimacy_state).toLowerCase().replace(/_/g, " ")}</Pill>
            <VerificationPillRow status={data.journal.verification_status} />
            <Pill tone="machine">from {data.journal.source_provider || "unknown"}</Pill>
            <span className="label-caps ml-auto">last checked {formatTime(data.journal.last_checked_at)}</span>
          </div>

          <dl className="mt-3 grid gap-x-4 gap-y-1 text-[12.5px] sm:grid-cols-2">
            <div><dt className="label-caps inline">publisher</dt> <dd className="inline text-ink-soft">{data.journal.publisher || "—"}</dd></div>
            <div><dt className="label-caps inline">frequency</dt> <dd className="inline text-ink-soft">{data.journal.frequency || "—"}</dd></div>
            <div><dt className="label-caps inline">open access</dt> <dd className="inline text-ink-soft">{data.journal.is_open_access === null ? "not stated" : data.journal.is_open_access ? "stated" : "stated closed"}</dd></div>
            <div><dt className="label-caps inline">peer review</dt> <dd className="inline text-ink-soft">{data.journal.peer_review_policy || "—"} {data.journal.peer_review_basis ? `(${data.journal.peer_review_basis})` : ""}</dd></div>
          </dl>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <LinkChip label="homepage" url={data.journal.homepage} />
            <LinkChip label="guidelines" url={data.journal.author_guidelines_url} />
            <LinkChip label="editorial board" url={data.journal.editorial_board_url} />
            <LinkChip label="submission portal" url={data.journal.submission_url} />
          </div>
          <p className="mt-1 text-[11.5px] text-ink-faint">
            an official link on this machine is not a licence to cite the venue — open it and read it.
          </p>

          <div className="mt-3 border-t border-rule pt-3">
            <p className="label-caps">indexing look-ups on the row</p>
            <DataTable
              rows={data.checks}
              rowKey={(row) => row.index}
              dense
              empty="no look-up has been attempted for this venue"
              columns={[
                { key: "index", label: "index", render: (row) => <code className="text-[12px]">{row.index}</code> },
                {
                  key: "status",
                  label: "status",
                  render: (row) => (
                    <Pill tone={row.status === "NOT_CHECKED" ? "neutral" : row.status === "INDEXED" ? "ok" : "warn"}>
                      {String(row.status).toLowerCase().replace(/_/g, " ")}
                    </Pill>
                  ),
                },
                { key: "verified", label: "verified", render: (row) => (row.verified ? <Pill tone="ok">yes</Pill> : <Pill tone="machine">no</Pill>) },
                {
                  key: "by",
                  label: "recorded by",
                  render: (row) => (
                    <span className="text-[11.5px] text-ink-faint">
                      {row.machine_checked ? "machine, from a register it reached" : `a person${row.note ? "" : ""}`}
                    </span>
                  ),
                },
                { key: "when", label: "on", align: "right", render: (row) => <span className="text-[11.5px] text-ink-faint">{row.checked_on || "—"}</span> },
                {
                  key: "evidence",
                  label: "evidence",
                  render: (row) => <LinkChip label="list" url={String(row.evidence_url ?? "")} />,
                },
              ]}
            />
            <p className="mt-1 text-[11.5px] text-oxblood">{data.no_indexing_claim}</p>
            {data.not_checked.length ? (
              <p className="mt-1 text-[12px] text-amber">
                not checked, and therefore unusable as a claim: {data.not_checked.join(", ")}
              </p>
            ) : null}
          </div>

          <div className="mt-3 border-t border-rule pt-3">
            <p className="label-caps">the look-ups only a person can do</p>
            <ul className="mt-1 space-y-2.5">
              {data.human_lookups_required.map((target) => {
                const stagedValue = checks[target.index] ?? blankCheck();
                const open = Boolean(checks[target.index]);
                return (
                  <li key={target.index} className="surface p-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <code className="text-[12.5px] text-slate">{target.index}</code>
                      <span className="text-[12.5px]">{target.official_list}</span>
                      {data.not_checked.includes(target.index) && <Pill tone="neutral">NOT_CHECKED</Pill>}
                      <span className="ml-auto">
                        <Button
                          onClick={() =>
                            setChecks((prev) => {
                              const next = { ...prev };
                              if (next[target.index]) delete next[target.index];
                              else next[target.index] = blankCheck();
                              return next;
                            })
                          }
                        >
                          {open ? "discard entry" : "I opened this list"}
                        </Button>
                      </span>
                    </div>
                    <p className="mt-1 text-[11.5px] text-ink-faint">{target.how_to_check}</p>
                    {target.url ? <LinkChip label={target.index} url={target.url} /> : null}
                    {open && (
                      <div className="mt-2 grid gap-2 sm:grid-cols-2">
                        <Toggle
                          label="found it on the current list"
                          checked={stagedValue.verified}
                          onChange={(v) => patch(target.index, { verified: v })}
                        />
                        <label className="block text-[12.5px]">
                          <span className="label-caps">what the list showed</span>
                          <select
                            value={stagedValue.status}
                            onChange={(event) => patch(target.index, { status: event.target.value })}
                            className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
                          >
                            {CHECK_STATUSES.map((option) => <option key={option} value={option}>{option}</option>)}
                          </select>
                        </label>
                        <TextField label="date you looked" value={stagedValue.checked_on} onChange={(v) => patch(target.index, { checked_on: v })} placeholder={TODAY} />
                        <TextField label="permalink or screenshot reference" value={stagedValue.evidence_url} onChange={(v) => patch(target.index, { evidence_url: v })} placeholder="what you saw, where" />
                        <TextField label="note" value={stagedValue.note} onChange={(v) => patch(target.index, { note: v })} placeholder="volume, page, coverage dates" />
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="mt-3 grid gap-3 border-t border-rule pt-3 lg:grid-cols-2">
            <div>
              <p className="label-caps">ISSN as recorded here</p>
              <AutoTable rows={[data.issn_authority]} maxColumns={4} />
            </div>
            <div>
              <p className="label-caps">APC as the venue states it</p>
              <AutoTable rows={[data.apc]} maxColumns={4} />
              <p className="mt-1 text-[11.5px] text-oxblood">this platform has paid nothing and cannot pay anything.</p>
            </div>
          </div>

          <div className="mt-3">
            <p className="label-caps">UGC-CARE</p>
            <p className="text-[12.5px] text-ink-soft">{data.ugc_care.wording}</p>
            <LinkChip label="current list" url={data.ugc_care.list_url} />
            {data.ugc_care.stored_note && <p className="mt-1 text-[11.5px] text-ink-faint">on the row: {data.ugc_care.stored_note}</p>}
          </div>

          {(data.red_flags.length || data.weaknesses.length) ? (
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <div>
                <p className="label-caps">red flags</p>
                <ul className="list-disc pl-5 text-[12px] text-oxblood">
                  {data.red_flags.map((flag) => (
                    <li key={flag.slice(0, 40)}>
                      {flag}
                      {data.journal.flag_meanings[flag] ? (
                        <span className="text-ink-faint"> — {data.journal.flag_meanings[flag]}</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <p className="label-caps">weaknesses</p>
                <ul className="list-disc pl-5 text-[12px] text-amber">
                  {data.weaknesses.map((item) => <li key={item.slice(0, 40)}>{item}</li>)}
                </ul>
              </div>
            </div>
          ) : null}

          <div className="mt-3 border-t border-rule pt-3">
            <p className="label-caps">record a verdict — {data.who_can_decide}</p>
            <div className="mt-1 grid gap-2 sm:grid-cols-2">
              <label className="block text-[12.5px]">
                <span className="label-caps">verdict</span>
                <select
                  value={verdict}
                  onChange={(event) => setVerdict(event.target.value)}
                  className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
                >
                  <option value="">keep the current state</option>
                  {VERDICT_STATES.map((option) => (
                    <option key={option} value={option}>
                      {option.toLowerCase().replace(/_/g, " ")}{HUMAN_STATES.includes(option) ? " (human only)" : ""}
                    </option>
                  ))}
                </select>
              </label>
              <div className="self-end text-[11.5px] text-ink-faint">
                signed as <code>{actor.name || "unnamed"}</code> ({actorKindLabel(actor.kind)}) ·{" "}
                {staged.length} human look-up{staged.length === 1 ? "" : "s"} staged
              </div>
            </div>
            <div className="mt-2">
              <TextArea
                label="why — stored on the row and in the audit trail; required for VERIFIED_LEGITIMATE and REJECTED"
                value={note}
                onChange={setNote}
                rows={2}
                placeholder="which lists you opened, on what date, and what they showed"
              />
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              <ActionButton
                humanOnly
                tone="primary"
                label="record the verdict"
                disabled={!actor.name || (!verdict && !staged.length)}
                onDone={() => {
                  view.reload();
                  onChanged();
                }}
                run={async () => {
                  const out = (await api.journals.verdict(ident, journalId, body())) as { note?: string };
                  return out;
                }}
              />
              <Button onClick={view.reload}>refresh</Button>
            </div>
          </div>
          <Assurance items={[data.note, data.derived_by && `derived by ${data.derived_by}`, data.guarantee]} tone="warn" />
        </>
      )}
    </Panel>
  );
}

function VerificationPillRow({ status }: { status: string }) {
  return (
    <Pill tone={stateTone(status)} title="verification status written by the backend for this state">
      {String(status || "unset").toLowerCase().replace(/_/g, " ")}
    </Pill>
  );
}

function LinkChip({ label, url }: { label: string; url: string }) {
  if (!url) return <span className="text-[11.5px] text-ink-faint">{label}: none on the row</span>;
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer noopener"
      className="text-[11.5px] text-slate underline decoration-rule"
      title={url}
    >
      {label}
    </a>
  );
}

function DiscoverPanel({ ident, onChanged }: { ident: string; onChanged: () => void }) {
  const [topics, setTopics] = useState("");
  const [focus, setFocus] = useState("India");
  const [result, setResult] = useState<VenueDiscoveryView | null>(null);

  const rows = Array.isArray(result?.journals) ? (result?.journals as JournalRow[]) : [];

  return (
    <Panel
      title="Venue discovery from free registers"
      subtitle="OpenAlex sources and DOAJ v3 only. The network switch is read before anything is built, so offline mode answers with the reason instead of an empty list."
    >
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[2fr_1fr]">
        <TextField
          label="topics (comma separated, up to 8; blank uses the project title and keywords)"
          value={topics}
          onChange={setTopics}
          placeholder="blank = derived from this project"
        />
        <TextField label="jurisdiction focus" value={focus} onChange={setFocus} />
      </div>
      <div className="mt-2">
        <ActionButton
          tone="primary"
          label="search free sources"
          onDone={() => {
            onChanged();
          }}
          run={async () => {
            const out = (await api.journals.discover(ident, {
              ...(topics.trim() ? { topics: topics.split(",").map((t) => t.trim()).filter(Boolean) } : {}),
              jurisdiction_focus: focus,
              limit: 40,
            })) as VenueDiscoveryView;
            setResult(out);
            return out;
          }}
        />
      </div>

      {result && (
        <div className="mt-3">
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <Pill tone={result.searched ? "ok" : "warn"}>{result.searched ? "searched" : "did not search"}</Pill>
            <Pill tone="neutral">{formatNumber(result.count ?? rows.length)} candidates touched</Pill>
            <Pill tone="machine">free sources only</Pill>
            {result.legitimacy_state_of_rows && <Pill tone="neutral">stored as {result.legitimacy_state_of_rows}</Pill>}
          </div>
          {!result.searched && <p className="mt-1 text-[12.5px] text-oxblood">{result.reason}</p>}
          {result.searched && !rows.length ? (
            <p className="mt-1 text-[12.5px] text-amber">
              the registers returned nothing new for these words. That is not evidence that no venue
              exists — try other topic phrasings.
            </p>
          ) : null}
          {(result.topics_used ?? result.topics_considered ?? []).length ? (
            <p className="mt-1 text-[11.5px] text-ink-faint">
              searched: {(result.topics_used ?? result.topics_considered ?? []).join(" · ")}
              {result.topics_derived_from_project ? " (derived from the project, not typed)" : ""}
            </p>
          ) : null}
          {result.provider_reports?.length ? (
            <div className="mt-2">
              <p className="label-caps">per-provider report</p>
              <AutoTable rows={result.provider_reports} maxColumns={6} />
            </div>
          ) : null}
          {rows.length ? (
            <div className="mt-2">
              <DataTable
                rows={rows}
                rowKey={(row) => String(row.id)}
                dense
                columns={[
                  { key: "title", label: "venue", render: (row) => <span className="text-[12.5px] font-serif">{row.title}</span> },
                  { key: "publisher", label: "publisher", render: (row) => <span className="text-[12px] text-ink-faint">{row.publisher || "—"}</span> },
                  { key: "provider", label: "from", render: (row) => <Pill tone="machine">{row.source_provider || "—"}</Pill> },
                  { key: "apc", label: "APC as stated", render: (row) => <span className="text-[12px]">{row.apc.amount_as_stated || "—"}</span> },
                  { key: "claims", label: "indexing claims by the venue", render: (row) => <span className="text-[11.5px] text-ink-faint">{row.indexing_claims_as_stated_by_the_venue.join(", ") || "none stated"}</span> },
                ]}
              />
            </div>
          ) : null}
          <Assurance items={[result.note, result.no_indexing_claim]} tone="warn" />
        </div>
      )}
    </Panel>
  );
}

function AddVenue({ ident, onDone }: { ident: string; onDone: () => void }) {
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [issn, setIssn] = useState("");
  const [publisher, setPublisher] = useState("");
  const [apc, setApc] = useState("");
  const [claims, setClaims] = useState("");
  const [actor] = useState(() => getActor().name);

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <TextField label="venue title (min 3 characters)" value={title} onChange={setTitle} />
        <TextField label="homepage" value={url} onChange={setUrl} placeholder="the venue's own page" />
        <TextField label="ISSN" value={issn} onChange={setIssn} placeholder="0000-0000" />
        <TextField label="publisher" value={publisher} onChange={setPublisher} />
        <TextField label="APC as the venue states it" value={apc} onChange={setApc} placeholder="INR 15000" />
        <TextField label="indexing claims the venue makes" value={claims} onChange={setClaims} placeholder="comma separated" />
      </div>
      <ActionButton
        tone="primary"
        label="record this venue"
        disabled={title.trim().length < 3}
        onDone={onDone}
        run={() =>
          api.journals.record(ident, {
            title: title.trim(),
            url: url.trim(),
            issn: issn.trim(),
            publisher: publisher.trim(),
            apc_amount: apc.trim(),
            indexing_claims: claims.split(",").map((item) => item.trim()).filter(Boolean),
            actor: actor || "workspace",
          })}
      />
      <p className="text-[11.5px] text-ink-faint">
        The row starts unverified whatever you believe. A body that sends <code>legitimacy_state</code> or{" "}
        <code>selected_for_submission</code> is refused with 409 rather than ignored.
      </p>
    </div>
  );
}

export function JournalsTab({ ident, onChanged }: TabProps) {
  const [selected, setSelected] = useState<number | null>(null);
  const [ranked, setRanked] = useState<ShortlistView | null>(null);
  const [assignRanks, setAssignRanks] = useState(true);

  const venues = useApi<JournalsView>(() => api.journals.venues({ project: ident, limit: 200 }), [ident]);

  const rows = venues.data?.journals ?? [];
  const tally = venues.data?.by_legitimacy_state ?? {};
  const humanStates = venues.data?.verdicts_only_a_human_may_record ?? HUMAN_STATES;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="candidate venues" value={formatNumber(venues.data?.count ?? 0)} hint="rows stored for this project, none of them endorsements" />
        <Metric
          label="verdicts a person recorded"
          value={formatNumber(humanStates.reduce((sum, state) => sum + (tally[state] ?? 0), 0))}
          hint={`${humanStates.join(" / ")} — a machine cannot record these`}
        />
        <Metric label="flagged questionable" value={formatNumber(tally.QUESTIONABLE ?? 0)} hint="machine findings worth doubting before you read further" />
        <Metric label="shortlisted" value={formatNumber(rows.filter((row) => row.shortlisted_rank != null).length)} hint="a reading order, not a choice of venue" />
      </div>

      <Panel title="Record a venue you found yourself" subtitle="Typed in from the venue's own page. Its state stays unverified until checks run and a person decides.">
        <AddVenue ident={ident} onDone={() => { venues.reload(); onChanged(); }} />
      </Panel>

      <DiscoverPanel ident={ident} onChanged={() => venues.reload()} />

      <Panel
        title="Reading order"
        subtitle="A rank is computed from topical fit, jurisdiction, document type, length, open access and whether the indicative APC fits what is left of the budget."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Toggle label="write shortlisted_rank" checked={assignRanks} onChange={setAssignRanks} />
            <ActionButton
              label={assignRanks ? "rank the stored venues" : "score without ranking"}
              onDone={() => { onChanged(); }}
              run={async () => {
                const out = (await api.journals.shortlist(ident, { assign_ranks: assignRanks })) as ShortlistView;
                setRanked(out);
                return out;
              }}
            />
          </div>
        }
      >
        {!ranked && <EmptyState>not ranked yet. Ranking writes bookkeeping columns on the venue rows, so it is a click, not a page load.</EmptyState>}
        {ranked && (
          <>
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <Pill tone="neutral">{formatNumber(ranked.count)} venues</Pill>
              <Pill tone="info">remaining budget {formatNumber(ranked.remaining_budget_inr)} INR</Pill>
              <Pill tone="machine">wrote {ranked.columns_written.join(", ")}</Pill>
              <Pill tone="ok">rejected venues dropped</Pill>
            </div>
            <p className="mt-1 text-[11.5px] text-ink-faint">ranked by: {ranked.ranked_by}</p>
            <div className="mt-2">
            <DataTable
              rows={ranked.shortlist as unknown as JournalRow[]}
              rowKey={(row) => String(row.id ?? (row as unknown as { journal_id: number }).journal_id)}
              isSelected={(row) => Number(row.id) === selected}
              onRowClick={(row) => setSelected(Number(row.id))}
              dense
              columns={[
                { key: "rank", label: "#", align: "right", render: (row) => String(row.shortlisted_rank ?? (row as unknown as { provisional_position?: number }).provisional_position ?? "—") },
                { key: "title", label: "venue", render: (row) => <span className="text-[12.5px] font-serif">{row.title}</span> },
                { key: "match", label: "fit", align: "right", render: (row) => (row.match_score == null ? "—" : `${Math.round(Number(row.match_score) * 100)}%`) },
                { key: "why", label: "why here", render: (row) => <span className="text-[11.5px] text-ink-faint">{row.match_rationale || "—"}</span> },
                { key: "apc", label: "APC est.", align: "right", render: (row) => <span className="text-[12px]">{formatNumber((row as unknown as { apc_estimate?: { amount_inr?: number } }).apc_estimate?.amount_inr ?? 0)}</span> },
                { key: "state", label: "state", render: (row) => <Pill tone={stateTone(row.legitimacy_state)}>{String(row.legitimacy_state).toLowerCase().replace(/_/g, " ")}</Pill> },
                { key: "sel", label: "chosen", render: (row) => (row.selected_for_submission ? <Pill tone="ok">by a person</Pill> : <Pill tone="machine">no</Pill>) },
              ]}
            />
            </div>
            <Assurance items={[ranked.note, ranked.guarantee]} tone="warn" />
          </>
        )}
      </Panel>

      {selected !== null ? (
        <VenueDetail ident={ident} journalId={selected} onChanged={onChanged} onClose={() => setSelected(null)} />
      ) : null}

      <Panel
        title="Stored venues"
        subtitle="A row here is a candidate. Nothing on this page chose a venue for you, and selecting one is a separate human act on the publication tab."
        actions={
          <div className="flex flex-wrap gap-2">
            {Object.entries(tally).map(([state, count]) => (
              <Pill key={state} tone={stateTone(state)}>{state.toLowerCase().replace(/_/g, " ")}: {count}</Pill>
            ))}
            <Button onClick={venues.reload}>refresh</Button>
          </div>
        }
      >
        {venues.error && <ErrorState error={venues.error} retry={venues.reload} />}
        {venues.loading && !venues.data && <Loading />}
        <DataTable
          rows={rows}
          rowKey={(row) => String(row.id)}
          isSelected={(row) => row.id === selected}
          onRowClick={(row) => setSelected(row.id)}
          empty="no venue stored — record one above or run discovery"
          columns={[
            {
              key: "title",
              label: "venue",
              render: (row) => (
                <div>
                  <div className="text-[13px] font-serif">{row.title}</div>
                  <div className="label-caps mt-0.5">
                    {row.code} · {row.publisher || "publisher not stated"} · from {row.source_provider || "unknown"}
                  </div>
                </div>
              ),
            },
            { key: "state", label: "legitimacy", render: (row) => <Pill tone={stateTone(row.legitimacy_state)}>{String(row.legitimacy_state).toLowerCase().replace(/_/g, " ")}</Pill> },
            { key: "verify", label: "verification", render: (row) => <StatePill state={row.verification_status} /> },
            {
              key: "claims",
              label: "indexing claims (venue's word)",
              render: (row) => (
                <span className="text-[11.5px] text-ink-faint">
                  {row.indexing_claims_as_stated_by_the_venue.join(", ") || "none stated"}
                </span>
              ),
            },
            { key: "apc", label: "APC stated", align: "right", render: (row) => <span className="text-[12px]">{row.apc.amount_as_stated || "—"}</span> },
            { key: "flags", label: "flags", align: "right", render: (row) => (row.red_flags.length ? <Pill tone="bad">{row.red_flags.length}</Pill> : <span className="text-ink-faint">0</span>) },
            { key: "rank", label: "rank", align: "right", render: (row) => row.shortlisted_rank ?? "—" },
            { key: "checked", label: "last checked", align: "right", render: (row) => formatTime(row.last_checked_at) },
          ]}
        />
        <p className="mt-2 text-[11.5px] text-oxblood">{venues.data?.no_indexing_claim}</p>
        <Assurance items={[venues.data?.note, venues.data?.guarantee]} tone="warn" />
      </Panel>
    </div>
  );
}
