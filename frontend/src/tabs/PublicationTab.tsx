/**
 * The publication package: prepared here, transmitted nowhere.
 *
 * Packaging writes files under the configured export directory and opens the `JOURNAL_SELECTION` gate
 * as PENDING. Submitting is not a feature of this product — the button below exists to show the guard's
 * own refusal, because a 404 would leave a researcher guessing whether the capability is merely hidden.
 * A package becomes "submitted" only when a person records the date and the reference the venue gave,
 * and only once `SUBMIT_PAPER` is actually APPROVED.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type {
  ActiveCFPRow,
  ApprovalsView,
  GateRow,
  JournalsView,
  PublicationRecommendation,
  PublicationPick,
  RecommendationVenue,
  SubmissionsView,
  SubmissionRow,
} from "@/api/types";
import { GateList } from "@/components/Gates";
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
  TextArea,
  TextField,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const PUBLICATION_GATES = ["JOURNAL_SELECTION", "CONTACT_EDITOR", "SUBMIT_PAPER", "MAKE_PAYMENT"];
const TODAY = new Date().toISOString().slice(0, 10);

interface PackageResult extends Record<string, unknown> {
  status?: string;
  package?: {
    code?: string;
    files?: { name?: string; path?: string; bytes?: number; purpose?: string }[];
    directory?: string;
    approval_gate?: Record<string, unknown>;
    checklist?: unknown[];
    [key: string]: unknown;
  };
  submission?: SubmissionRow;
  written_under?: string;
  transmitted?: boolean;
  submitted?: boolean;
  apc_estimate?: Record<string, unknown>;
  remaining_budget_inr?: number;
  gates_opened?: unknown[];
  human_steps?: string[];
  note?: string;
  guarantee?: string;
}

function PackageForm({ ident, venues, onDone }: { ident: string; venues: JournalsView | null; onDone: () => void }) {
  const [journalId, setJournalId] = useState("");
  const [directory, setDirectory] = useState("");
  const [identity, setIdentity] = useState("");
  const [result, setResult] = useState<PackageResult | null>(null);
  const actor = getActor();
  const rows = venues?.journals ?? [];
  const chosen = rows.find((row) => String(row.id) === journalId) ?? null;

  return (
    <Panel
      title="Build a submission package"
      subtitle="Anonymised body, cover-letter draft, highlights, an unchecked checklist, the styled bibliography and a file that says do not submit automatically. All of it stays on this machine."
    >
      {rows.length === 0 ? (
        <EmptyState>no venue is stored for this project yet — record or discover one on the journal discovery tab.</EmptyState>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="block text-[12.5px]">
              <span className="label-caps">venue</span>
              <select
                value={journalId}
                onChange={(event) => setJournalId(event.target.value)}
                className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
              >
                <option value="">choose a stored venue</option>
                {rows.map((row) => (
                  <option key={row.id} value={String(row.id)}>
                    {row.title} — {String(row.legitimacy_state).toLowerCase().replace(/_/g, " ")}
                  </option>
                ))}
              </select>
            </label>
            <TextField label="sub-directory under export_dir" value={directory} onChange={setDirectory} placeholder="blank = export_dir itself" />
            <div className="sm:col-span-2">
              <TextField
                label="strings to strip for anonymisation (comma separated: name, ORCID, email, affiliation)"
                value={identity}
                onChange={setIdentity}
                placeholder="the machine pass cannot know your identifiers"
              />
            </div>
          </div>
          {chosen && (
            <p className="mt-2 text-[11.5px] text-ink-faint">
              <Pill tone={chosen.legitimacy_state === "VERIFIED_LEGITIMATE" ? "ok" : "warn"}>
                {String(chosen.legitimacy_state).toLowerCase().replace(/_/g, " ")}
              </Pill>{" "}
              APC as the venue states it: {chosen.apc.amount_as_stated || "not stated"} ·{" "}
              {chosen.selected_for_submission
                ? "a person marked this venue as chosen"
                : "no person has marked this venue as chosen yet"}
            </p>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <ActionButton
              tone="primary"
              label="prepare the package"
              disabled={!journalId}
              confirm="prepare"
              onDone={onDone}
              run={async () => {
                const out = (await api.journals.package(ident, journalId, {
                  directory,
                  author_identity: identity.split(",").map((item) => item.trim()).filter(Boolean),
                  actor: actor.name || "workspace",
                  submit: false,
                  transmit: false,
                })) as PackageResult;
                setResult(out);
                return out;
              }}
            />
            <ActionButton
              tone="danger"
              label="what happens if I ask it to submit"
              title="a documented refusal, not a missing feature"
              disabled={!journalId}
              run={async () => {
                // The route always answers 409; letting it reject puts the guard's own words, and its
                // human_steps list, on screen through ErrorState.
                return api.journals.submit(ident, journalId, {});
              }}
            />
            <span className="text-[11.5px] text-ink-faint">signed as <code>{actor.name || "unnamed"}</code></span>
          </div>

          {result && (
            <div className="mt-3 border-t border-rule pt-3">
              <div className="flex flex-wrap items-center gap-2 text-[12px]">
                <Pill tone={result.status === "refused" ? "bad" : "ok"}>{result.status ?? "done"}</Pill>
                {result.written_under && <code className="text-[11.5px] text-ink-faint">{result.written_under}</code>}
                {result.submitted === false && <Pill tone="machine">submitted: no</Pill>}
                {result.transmitted === false && <Pill tone="machine">transmitted: no</Pill>}
                {typeof result.remaining_budget_inr === "number" && (
                  <Pill tone="neutral">budget left {formatMoney(result.remaining_budget_inr)}</Pill>
                )}
              </div>

              {result.package?.files?.length ? (
                <ul className="mt-2 space-y-1">
                  {result.package.files.map((file, index) => (
                    <li key={`${file.name ?? index}`} className="text-[12.5px]">
                      <code className="text-slate">{file.name}</code>
                      {typeof file.bytes === "number" ? <span className="text-ink-faint"> · {formatNumber(file.bytes)} bytes</span> : null}
                      {file.purpose ? <span className="text-ink-faint"> · {file.purpose}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : null}

              {result.human_steps?.length ? (
                <div className="mt-2">
                  <p className="label-caps">what a person still has to do</p>
                  <ol className="list-decimal pl-5 text-[12.5px] text-ink-soft">
                    {result.human_steps.map((step) => <li key={step.slice(0, 40)}>{step}</li>)}
                  </ol>
                </div>
              ) : null}

              {result.note && <p className="mt-2 text-[12px] text-oxblood">{result.note}</p>}
              {result.guarantee && <p className="mt-1 text-[12px] text-ink-faint">{result.guarantee}</p>}
            </div>
          )}
        </>
      )}
    </Panel>
  );
}

function SubmissionCard({
  row,
  onChanged,
}: {
  row: SubmissionRow;
  onChanged: () => void;
}) {
  const actor = getActor();
  const [open, setOpen] = useState(false);
  const [when, setWhen] = useState(TODAY);
  const [reference, setReference] = useState("");
  const [status, setStatus] = useState("SUBMITTED_BY_AUTHOR");
  const [note, setNote] = useState("");
  const canRecord = Boolean(actor.name) && reference.trim().length > 0 && Boolean(when);

  return (
    <li className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <code className="text-[12.5px] text-slate">{row.code}</code>
        <span className="text-[13px] font-serif">{row.journal_title || row.journal_code}</span>
        <StatePill state={row.status} />
        {row.submitted ? <Pill tone="ok">recorded as submitted</Pill> : <Pill tone="machine">not submitted</Pill>}
        {!row.state_consistency.consistent && (
          <Pill tone="bad" title="the service's own consistency check disagrees with the row">
            inconsistent state
          </Pill>
        )}
        <span className="label-caps ml-auto">v{row.manuscript_version ?? "—"} · {formatTime(row.created_at)}</span>
      </div>

      <div className="mt-1.5 flex flex-wrap gap-2 text-[11.5px] text-ink-faint">
        <span>files at <code className="text-[11px]">{row.package_path || "—"}</code></span>
        <span>· {formatNumber(row.checklist_items)} checklist boxes, all unchecked by default</span>
        <span>· fees expected {formatMoney(row.fees_expected_inr)}</span>
        {row.word_limit ? <span>· word limit {formatNumber(row.word_limit)}</span> : null}
      </div>

      {!row.state_consistency.consistent && (
        <p className="mt-1.5 text-[12px] text-oxblood">{row.state_consistency.detail}</p>
      )}

      {row.compliance_gaps.length ? (
        <div className="mt-2">
          <p className="label-caps">gaps between the draft and this venue</p>
          <ul className="list-disc pl-5 text-[12px] text-amber">
            {row.compliance_gaps.map((gap) => <li key={gap.slice(0, 40)}>{gap}</li>)}
          </ul>
        </div>
      ) : null}

      {row.formatting_notes && <p className="mt-2 text-[12px] text-ink-faint">{row.formatting_notes}</p>}

      {row.submitted ? (
        <p className="mt-2 text-[12px] text-ink-soft">
          recorded by <code>{row.submitted_by || "—"}</code> on {formatTime(row.submitted_manually_on)}
          {row.submission_reference ? <> · reference <code>{row.submission_reference}</code></> : null}
        </p>
      ) : (
        <>
          <div className="mt-2 flex gap-2">
            <Button onClick={() => setOpen((v) => !v)}>{open ? "hide" : "record that I submitted this"}</Button>
            <span className="self-center text-[11.5px] text-ink-faint">
              the {row.gates.SUBMIT_PAPER} gate must be APPROVED first
            </span>
          </div>
          {open && (
            <div className="mt-2 space-y-2">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <TextField label="date the portal accepted it (ISO)" value={when} onChange={setWhen} placeholder={TODAY} />
                <TextField label="reference the venue gave you" value={reference} onChange={setReference} placeholder="manuscript id / confirmation number" />
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <TextField label="status string" value={status} onChange={setStatus} hint="stored as you type it; the platform cannot read a journal's dashboard" />
                <div className="self-end text-[11.5px] text-ink-faint">
                  signed as <code>{actor.name || "unnamed"}</code> ({actor.kind})
                </div>
              </div>
              <TextArea label="note" value={note} onChange={setNote} rows={2} placeholder="anything future-you will want to know" />
              <ActionButton
                humanOnly
                tone="primary"
                label="record the submission"
                disabled={!canRecord}
                onDone={onChanged}
                run={() =>
                  api.journals.recordSubmission(row.code, {
                    submitted: true,
                    submitted_on: when,
                    reference: reference.trim(),
                    status,
                    note,
                    actor: actor.name,
                  })}
              />
            </div>
          )}
        </>
      )}
    </li>
  );
}

const DIMENSION_TONE = (state: string): "ok" | "warn" | "bad" | "neutral" => {
  const upper = state.toUpperCase();
  if (upper === "VERIFIED") return "ok";
  if (upper === "DISCONTINUED" || upper === "NO_RECORD") return upper === "DISCONTINUED" ? "bad" : "neutral";
  if (upper === "PARTIAL" || upper === "UNVERIFIED" || upper === "INSUFFICIENT") return "warn";
  return "neutral";
};

function prettyKey(key: string): string {
  return key.replace(/_/g, " ");
}

function VenueCard({ venue, label }: { venue: PublicationPick | RecommendationVenue; label?: string }) {
  const components = Object.entries(venue.components ?? {});
  const dimensions = Object.entries(venue.verification ?? {});
  return (
    <li className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        {label && <Pill tone="info">{label}</Pill>}
        <span className="text-[13px] font-serif">{venue.title}</span>
        <Pill tone="machine">{venue.score.toFixed(1)} / 100</Pill>
        <Pill tone={DIMENSION_TONE(venue.integrity.state)} title={venue.integrity.note}>
          {venue.integrity.state.toLowerCase().replace(/_/g, " ")}
        </Pill>
        {venue.integrity.blocking && <Pill tone="bad">integrity blocks this pick</Pill>}
        <code className="ml-auto text-[11px] text-ink-faint">{venue.code}</code>
      </div>
      <p className="mt-1 text-[11.5px] text-ink-faint">
        {venue.publisher || "publisher not recorded"}
        {venue.issn ? <> · ISSN {venue.issn}</> : null}
        {venue.homepage ? (
          <>
            {" · "}
            <a className="underline decoration-rule underline-offset-2 hover:text-ink" href={venue.homepage} target="_blank" rel="noreferrer">
              venue page
            </a>
          </>
        ) : null}
      </p>
      {venue.fit_rationale && <p className="mt-1.5 text-[12.5px] text-ink-soft">{venue.fit_rationale}</p>}
      {venue.integrity.warnings.length ? (
        <p className="mt-1.5 text-[12px] text-amber">flags: {venue.integrity.warnings.join(", ")}</p>
      ) : null}
      <details className="mt-2">
        <summary className="cursor-pointer text-[12px] text-slate">eight weighted factors · twelve due-diligence dimensions</summary>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <div>
            <p className="label-caps">weighted factors (Python)</p>
            <ul className="mt-1 space-y-1">
              {components.map(([key, factor]) => (
                <li key={key} className="text-[12px] text-ink-soft">
                  <span className="text-ink-faint">{prettyKey(key)}</span> · {Number(factor.score).toFixed(2)}
                  {typeof factor.note === "string" && factor.note ? <span className="text-ink-faint"> — {factor.note}</span> : null}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <p className="label-caps">due diligence</p>
            <ul className="mt-1 space-y-1">
              {dimensions.map(([key, dim]) => (
                <li key={key} className="text-[12px] text-ink-soft">
                  <span className="text-ink-faint">{prettyKey(key)}</span> ·{" "}
                  <span className={dim.state.toUpperCase() === "VERIFIED" ? "text-verdigris" : dim.state.toUpperCase() === "UNVERIFIED" || dim.state.toUpperCase() === "PARTIAL" ? "text-amber" : "text-ink-faint"}>
                    {dim.state.toLowerCase().replace(/_/g, " ")}
                  </span>
                  {dim.evidence ? <span> — {dim.evidence}</span> : null}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </details>
    </li>
  );
}

function CFPRow({ row }: { row: ActiveCFPRow }) {
  return (
    <li className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[13px] font-serif">{row.title}</span>
        {row.opportunity_type && <Pill tone="neutral">{row.opportunity_type.toLowerCase().replace(/_/g, " ")}</Pill>}
        {typeof row.days_remaining === "number" && (
          <Pill tone={row.days_remaining <= 14 ? "warn" : "neutral"}>
            {row.days_remaining} days left
          </Pill>
        )}
        {row.status && <Pill tone="machine">{row.status.toLowerCase()}</Pill>}
        <code className="ml-auto text-[11px] text-ink-faint">{row.code}</code>
      </div>
      <p className="mt-1 text-[11.5px] text-ink-faint">
        {row.venue || row.organiser || "venue not recorded"}
        {row.deadline ? <> · deadline {row.deadline}</> : row.deadline_text ? <> · {row.deadline_text}</> : <> · deadline not recorded</>}
        {row.source_name ? <> · seen via {row.source_name}</> : null}
        {row.url ? (
          <>
            {" · "}
            <a className="underline decoration-rule underline-offset-2 hover:text-ink" href={row.url} target="_blank" rel="noreferrer">
              official notice
            </a>
          </>
        ) : null}
      </p>
    </li>
  );
}

function RecommendationPanel({ ident }: { ident: string }) {
  const rec = useApi<PublicationRecommendation>(
    () => api.journals.recommendation(ident, { cfp_limit: 5 }),
    [ident],
  );
  const data = rec.data;
  return (
    <Panel
      title="Best venue, with its evidence"
      subtitle="Python computes the eight-factor fit and the integrity screen; a model may only explain. The picks below are a reading order — the target is your decision on the JOURNAL_SELECTION gate."
      actions={<Button onClick={rec.reload}>refresh</Button>}
    >
      {rec.error && <ErrorState error={rec.error} retry={rec.reload} />}
      {rec.loading && !data && <Loading />}
      {data && (
        <>
          <p className="text-[12px] text-ink-soft">{data.score_basis}.</p>
          <p className="mt-0.5 text-[11.5px] text-ink-faint">
            {formatNumber(data.considered)} venue(s) scored · {formatNumber(data.eligible)} eligible after the integrity screen
            {data.manuscript ? (
              <> · against manuscript v{data.manuscript.version} ({formatNumber(data.manuscript.words)} words)</>
            ) : (
              <> · no manuscript stored yet, so the project text was used</>
            )}
            {typeof data.remaining_budget_inr === "number" ? <> · budget left {formatMoney(data.remaining_budget_inr)}</> : null}
          </p>

          {data.picks.length === 0 ? (
            <EmptyState>
              no venue cleared the integrity screen — record or discover venues on the journal discovery tab first; a blocked venue stays blocked until a named person changes its legitimacy verdict.
            </EmptyState>
          ) : (
            <ul className="mt-3 space-y-2.5">
              {data.picks.map((pick) => <VenueCard key={pick.journal_id} venue={pick} label={pick.label} />)}
            </ul>
          )}

          {data.alternatives.length > 0 && (
            <div className="mt-3 border-t border-rule pt-3">
              <p className="label-caps">also considered</p>
              <ul className="mt-1 space-y-1">
                {data.alternatives.map((venue) => (
                  <li key={venue.journal_id} className="text-[12.5px] text-ink-soft">
                    {venue.title} <span className="text-ink-faint">· {venue.score.toFixed(1)} · {venue.integrity.state.toLowerCase().replace(/_/g, " ")}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {data.blocked.length > 0 && (
            <div className="mt-3 border-t border-rule pt-3">
              <p className="label-caps">excluded by the integrity screen</p>
              <ul className="mt-1 space-y-1">
                {data.blocked.map((venue) => (
                  <li key={venue.journal_id} className="text-[12.5px] text-oxblood">
                    {venue.title} · {venue.integrity.warnings.length ? venue.integrity.warnings.join(", ") : venue.integrity.state.toLowerCase().replace(/_/g, " ")}
                  </li>
                ))}
              </ul>
              {data.integrity_warnings_cannot_be_overridden && (
                <p className="mt-1 text-[11.5px] text-ink-faint">an integrity warning cannot be overridden by a score or a model.</p>
              )}
            </div>
          )}

          <div className="mt-3 border-t border-rule pt-3">
            <p className="label-caps">active calls for papers ({formatNumber(data.cfp_count)})</p>
            {data.active_cfps.length === 0 ? (
              <p className="mt-1 text-[12px] text-ink-faint">no open call is stored for this project.</p>
            ) : (
              <ul className="mt-2 space-y-2.5">
                {data.active_cfps.map((row) => <CFPRow key={row.code} row={row} />)}
              </ul>
            )}
            {data.cfp_availability_is_not_legitimacy && (
              <p className="mt-1.5 text-[11.5px] text-ink-faint">a call being open is not evidence that the venue is legitimate.</p>
            )}
          </div>

          <Assurance
            items={[
              data.human_gate.statement,
              data.never_claimed.length
                ? `this recommendation never claims: ${data.never_claimed.join(", ")}.`
                : undefined,
            ]}
            tone="warn"
          />
        </>
      )}
    </Panel>
  );
}

export function PublicationTab({ ident, onChanged }: TabProps) {
  const venues = useApi<JournalsView>(() => api.journals.venues({ project: ident, limit: 200 }), [ident]);
  const packages = useApi<SubmissionsView>(() => api.journals.submissions(ident), [ident]);
  const gates = useApi<ApprovalsView>(() => api.approvals.list(ident, { limit: 200 }), [ident]);

  const refreshAll = () => {
    venues.reload();
    packages.reload();
    gates.reload();
    onChanged();
  };

  const rows = packages.data?.submissions ?? [];
  const pubGates = (gates.data?.approvals ?? []).filter((gate: GateRow) =>
    PUBLICATION_GATES.includes(String(gate.gate).toUpperCase()),
  );

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="packages prepared" value={formatNumber(packages.data?.prepared_count ?? 0)} hint="built on this machine, transmitted by no one" />
        <Metric label="recorded as submitted" value={formatNumber(packages.data?.submitted_count ?? 0)} hint="only ever a person's own statement" />
        <Metric label="rows that contradict themselves" value={formatNumber((packages.data?.inconsistent_rows ?? []).length)} hint="the service's own consistency check, not mine" />
        <Metric label="publication gates waiting" value={formatNumber(pubGates.filter((gate) => String(gate.state).toUpperCase() === "PENDING").length)} hint="venue choice, submission, payment" />
      </div>

      <RecommendationPanel ident={ident} />

      <PackageForm ident={ident} venues={venues.data} onDone={refreshAll} />

      <Panel
        title="Packages on file"
        subtitle="A package is prepared work product. Nothing here opens a journal portal, uploads a file, emails an editor or pays a fee."
        actions={<Button onClick={() => { packages.reload(); gates.reload(); }}>refresh</Button>}
      >
        {packages.error && <ErrorState error={packages.error} retry={packages.reload} />}
        {packages.loading && !packages.data && <Loading />}
        {rows.length === 0 ? (
          <EmptyState>no package has been built. Packaging needs a stored venue and an assembled manuscript.</EmptyState>
        ) : (
          <ul className="space-y-2.5">
            {rows.map((row) => <SubmissionCard key={row.id} row={row} onChanged={refreshAll} />)}
          </ul>
        )}
        <Assurance items={[packages.data?.note, packages.data?.guarantee]} tone="warn" />
      </Panel>

      <GateList
        gates={pubGates}
        onDecided={refreshAll}
        title="Publication gates"
        subtitle="Approving a gate records your decision and nothing else: it does not select a venue in the database, does not submit, and pays nothing."
        empty="no publication gate is open for this project — one appears when a package is built"
      />

      <Panel title="Reading the state of a package" subtitle="How the columns on a submission row should be interpreted.">
        <DataTable
          rows={[
            {
              thing: "submitted: false",
              means: "no person has recorded a date and a reference. The package may still be perfect — it just has not been sent.",
            },
            {
              thing: "submitted: true",
              means: "a named person said they submitted it and gave the venue's reference. The platform never performed the act and cannot confirm it.",
            },
            {
              thing: "checklist items, all unchecked",
              means: "the software cannot know whether you removed author identifiers from a figure or bought the copyright. The boxes start empty on purpose.",
            },
            {
              thing: "fees expected",
              means: "an indicative figure from a register, converted to INR. No payment instruction exists anywhere in this product.",
            },
            {
              thing: "inconsistent state",
              means: "the row claims something its own evidence does not support. Fix the row; do not approve your way past it.",
            },
          ]}
          rowKey={(row) => row.thing}
          dense
          columns={[
            { key: "thing", label: "column", render: (row) => <code className="text-[12px] text-slate">{row.thing}</code> },
            { key: "means", label: "what it means", render: (row) => <span className="text-[12.5px] text-ink-soft">{row.means}</span> },
          ]}
        />
      </Panel>
    </div>
  );
}
