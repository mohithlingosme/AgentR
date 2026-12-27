/**
 * Research gaps: what the collected literature does not settle.
 *
 * A gap is a finding about absence, which makes it the easiest thing in a legal paper to overstate. So
 * each row carries the evidence it was inferred from, the competing work that was checked, a confidence
 * value with its reason, and a `requires_human_review` flag that stays set until a person records a view.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type { CompetingWorkEntry, GapRow, GapsView } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  EmptyState,
  ErrorState,
  Loading,
  Metric,
  Panel,
  Pill,
  StatePill,
  TextField,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const GAP_STATUSES = ["OPEN", "ADDRESSED", "REJECTED", "OUT_OF_SCOPE", "DEFERRED"];

/** A gap's closest work is either a bare citation typed in the register or a structured API entry. */
function competingText(entry: string | CompetingWorkEntry): string {
  return typeof entry === "string" ? entry : entry.citation;
}

function GapCard({ ident, gap, onSaved }: { ident: string; gap: GapRow; onSaved: () => void }) {
  const actor = getActor().name;
  const [status, setStatus] = useState(gap.status || "OPEN");
  const [unresolved, setUnresolved] = useState(gap.unresolved);
  const [clearReview, setClearReview] = useState(false);
  const [note, setNote] = useState("");
  const [closest, setClosest] = useState("");
  const [closestWhy, setClosestWhy] = useState("");

  return (
    <li className="surface p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{gap.code}</code>
        <Pill tone="neutral">{(gap.gap_type || "unspecified").replace(/_/g, " ")}</Pill>
        <StatePill state={gap.status} />
        {gap.unresolved ? <Pill tone="warn">unresolved</Pill> : <Pill tone="ok">marked resolved</Pill>}
        {gap.requires_human_review && <Pill tone="bad">needs a person's view</Pill>}
        {gap.is_sample_data && <Pill tone="warn">sample data</Pill>}
        <span className="label-caps ml-auto">found by {gap.created_by || "—"}</span>
      </div>

      <h4 className="mt-1.5 text-[14px]">{gap.title}</h4>
      <p className="mt-1 text-[13px] text-ink-soft whitespace-pre-wrap">{gap.description}</p>

      <div className="mt-2 grid gap-2 lg:grid-cols-2">
        <div>
          <p className="label-caps">evidence this gap was inferred from</p>
          {gap.evidence_basis.length ? (
            <ul className="list-disc pl-5 text-[12.5px]">
              {gap.evidence_basis.map((e) => <li key={e.slice(0, 60)}>{e}</li>)}
            </ul>
          ) : (
            <p className="text-[12.5px] text-oxblood">no evidence basis recorded — treat this gap as a hunch</p>
          )}
        </div>
        <div>
          <p className="label-caps">competing work checked</p>
          {gap.competing_work.length ? (
            <ul className="list-disc pl-5 text-[12.5px]">
              {gap.competing_work.map((entry, index) => (
                <li key={`${competingText(entry).slice(0, 60)}:${index}`}>
                  {typeof entry === "string" ? (
                    entry
                  ) : (
                    <>
                      <span>{entry.citation}</span>
                      <span className="text-ink-faint">
                        {" — "}
                        {(entry.relation || "closest").replace(/_/g, " ")}
                        {entry.why ? `; ${entry.why}` : ""}
                        {entry.recorded_by ? ` · recorded by ${entry.recorded_by}` : ""}
                      </span>
                    </>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[12.5px] text-amber">nothing was checked against — an absence claim without this is weak</p>
          )}
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-3 text-[12px]">
        <span className="label-caps">confidence</span>
        <Pill tone={gap.confidence >= 0.66 ? "ok" : gap.confidence >= 0.33 ? "warn" : "bad"}>
          {(gap.confidence * 100).toFixed(0)}%
        </Pill>
        <span className="text-ink-soft">{gap.confidence_rationale || "no reason given"}</span>
        {gap.supporting_claim_ids.length ? (
          <span className="text-ink-faint">claims: {gap.supporting_claim_ids.join(", ")}</span>
        ) : null}
        {gap.addressed_by_question && (
          <span className="text-ink-faint">answered by question {gap.addressed_by_question}</span>
        )}
      </div>

      {gap.notes && (
        <pre className="mt-2 font-sans text-[12px] whitespace-pre-wrap text-ink-faint">{gap.notes}</pre>
      )}

      <div className="mt-3 space-y-2 border-t border-rule pt-3">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <label className="block">
            <span className="label-caps">my status for this gap</span>
            <select
              value={status}
              onChange={(event) => setStatus(event.target.value)}
              className="mt-1 w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[12.5px]"
            >
              {Array.from(new Set([...GAP_STATUSES, gap.status])).filter(Boolean).map((s) => (
                <option key={s} value={s}>{s.toLowerCase().replace(/_/g, " ")}</option>
              ))}
            </select>
          </label>
          <TextField label="note (required)" value={note} onChange={setNote} placeholder="what you checked, and why you read it this way" />
          <div className="flex flex-col justify-end gap-1 text-[12.5px]">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={unresolved} onChange={(event) => setUnresolved(event.target.checked)} />
              still unresolved
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={clearReview} onChange={(event) => setClearReview(event.target.checked)} />
              I have reviewed it (clears the human-review flag)
            </label>
          </div>
        </div>
        <ActionButton
          humanOnly
          tone="primary"
          label="record my review"
          disabled={!actor || note.trim().length < 5}
          onDone={onSaved}
          run={() =>
            api.questions.reviewGap(ident, gap.id, {
              actor,
              note: note.trim(),
              status,
              unresolved,
              requires_human_review: !clearReview,
            })}
        />

        <div className="border-t border-rule pt-2">
          <p className="label-caps">name the closest study</p>
          <p className="text-[12px] text-ink-faint">
            This is the closest-work leg of a gap claim: until the nearest study is on the record, the
            originality assessment can only call the gap uncertain. Recording it is an observation about
            the literature, so it does not settle the gap and cannot.
          </p>
          <div className="mt-1 grid grid-cols-1 items-end gap-2 lg:grid-cols-3">
            <TextField label="citation" value={closest} onChange={setClosest} placeholder="Healey 2023 — vendor liability only" />
            <TextField label="what it still leaves missing" value={closestWhy} onChange={setClosestWhy} placeholder="tests the vendor, never the deploying entity" />
            <ActionButton
              label="record closest work"
              disabled={!actor || closest.trim().length < 3}
              onDone={onSaved}
              run={() =>
                api.questions.recordCompetingWork(ident, gap.id, {
                  actor,
                  citation: closest.trim(),
                  why: closestWhy.trim(),
                })}
            />
          </div>
        </div>
      </div>
    </li>
  );
}

export function GapsTab({ ident, onChanged }: TabProps) {
  const view = useApi<GapsView>(() => api.questions.gaps(ident), [ident]);
  const [onlyUnresolved, setOnlyUnresolved] = useState(false);
  const gaps = view.data?.gaps ?? [];
  const shown = onlyUnresolved ? gaps.filter((g) => g.unresolved) : gaps;
  const needingReview = gaps.filter((g) => g.requires_human_review).length;
  const grounded = gaps.filter((g) => g.evidence_basis.length && g.competing_work.length).length;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="gaps recorded" value={formatNumber(gaps.length)} hint="each one a claim about what is missing" />
        <Metric label="unresolved" value={formatNumber(gaps.filter((g) => g.unresolved).length)} hint="still open at the time of reading" />
        <Metric label="need your review" value={formatNumber(needingReview)} hint="an automated finding is never self-confirming" />
        <Metric label="fully grounded" value={formatNumber(grounded)} hint="have both an evidence basis and checked competing work" />
      </div>

      <Panel
        title="Research gaps"
        subtitle="A gap becomes a contribution claim only after a person has read what it rests on."
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-[12px]">
              <input type="checkbox" checked={onlyUnresolved} onChange={(event) => setOnlyUnresolved(event.target.checked)} />
              unresolved only
            </label>
            <Button onClick={view.reload}>refresh</Button>
          </div>
        }
      >
        {view.error && <ErrorState error={view.error} retry={view.reload} />}
        {view.loading && !view.data && <Loading />}
        {shown.length ? (
          <ul className="space-y-3">
            {shown.map((gap) => (
              <GapCard key={gap.code} ident={ident} gap={gap} onSaved={() => { view.reload(); onChanged(); }} />
            ))}
          </ul>
        ) : (
          <EmptyState>
            {gaps.length
              ? "nothing matches — every gap here is marked resolved."
              : "no gaps recorded yet. They come out of the literature review once enough has been read."}
          </EmptyState>
        )}
        {gaps.length ? (
          <p className="mt-2 text-[11.5px] text-ink-faint">
            {gaps.filter((g) => !g.requires_human_review).length} of {gaps.length} have a recorded human view.
          </p>
        ) : null}
        <Assurance items={[view.data?.note, view.data?.guarantee]} />
      </Panel>
    </div>
  );
}
