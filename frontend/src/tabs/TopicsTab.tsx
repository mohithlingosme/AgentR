/**
 * Topic discovery, as the backend computed it.
 *
 * The composite score decides the order of a list a human reads — nothing more. The rubric weights,
 * the signals behind each subscore and the ten-candidate floor are all printed, because a score that
 * cannot be interrogated is a claim. Approval and promotion are separate acts: promoting is what turns
 * a candidate into something the project undertakes to answer, and only a person may do either.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type { Envelope } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  DataTable,
  ErrorState,
  Loading,
  Panel,
  Pill,
  StatePill,
  formatNumber,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

export interface TopicRow extends Record<string, unknown> {
  id: number;
  code: string;
  working_title: string;
  problem_statement: string;
  friction_type: string;
  origin: string;
  jurisdiction: string;
  comparator_jurisdictions: string[];
  draft_questions: string[];
  interdisciplinary_links: string[];
  scores: Record<string, number>;
  composite: number;
  rank: number;
  basis: string[];
  limitations: string[];
  status: string;
  decided_by: string | null;
  decision_note: string;
  promoted_question_id: number | null;
  model_used: string;
  generation_note: string;
  is_sample_data: boolean;
}

interface TopicTally {
  count?: number;
  by_status?: Record<string, number>;
  top_composite?: number;
}

interface TopicsView extends Envelope {
  count: number;
  statuses_allowed: string[];
  rubric: Record<string, number>;
  rubric_note: string;
  floor: number;
  tally: TopicTally;
  topics: TopicRow[];
}

function ScoreBar({ label, value, weight }: { label: string; value: number; weight: number }) {
  const pct = Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div className="flex items-center gap-2 text-[11.5px]" title={`${label}: ${pct}/100 × ${weight}`}>
      <span className="w-28 shrink-0 text-ink-faint">{label}</span>
      <span className="h-1.5 w-20 shrink-0 overflow-hidden rounded-full bg-rule">
        <span className="block h-full bg-slate" style={{ width: `${pct}%` }} />
      </span>
      <span className="tabular-nums text-ink-soft">{pct}</span>
    </div>
  );
}

function TopicDetail({ topic }: { topic: TopicRow }) {
  return (
    <div className="mt-2 space-y-2 border-l-2 border-rule pl-3">
      <p className="text-[12.5px] text-ink-soft">{topic.problem_statement}</p>
      {topic.draft_questions.length > 0 && (
        <div>
          <div className="label-caps">draft questions</div>
          <ul className="mt-1 list-disc pl-5 text-[12.5px]">
            {topic.draft_questions.map((q) => (
              <li key={q.slice(0, 60)}>{q}</li>
            ))}
          </ul>
        </div>
      )}
      <div>
        <div className="label-caps">subscores</div>
        {Object.entries(topic.scores).map(([key, value]) => (
          <ScoreBar key={key} label={key.replace(/_/g, " ")} value={Number(value)} weight={1} />
        ))}
      </div>
      {topic.basis.length > 0 && (
        <p className="text-[11.5px] text-ink-faint">
          basis: {topic.basis.map((b) => b.replace(/_/g, " ")).join(", ")}
        </p>
      )}
      {topic.limitations.length > 0 && (
        <p className="text-[11.5px] text-amber">limits: {topic.limitations.join(" · ")}</p>
      )}
      {topic.interdisciplinary_links.length > 0 && (
        <p className="text-[11.5px] text-ink-soft">
          links: {topic.interdisciplinary_links.join(", ")}
        </p>
      )}
      <p className="text-[11px] text-ink-faint">
        origin <code>{topic.origin}</code> · scored by <code>{topic.model_used || "deterministic signals"}</code>
        {topic.is_sample_data ? " · sample data, not discovered literature" : ""}
      </p>
      {topic.decided_by && (
        <p className="text-[11.5px] text-verdigris">
          decided by {topic.decided_by}: {topic.decision_note || "no note"}
        </p>
      )}
      {topic.promoted_question_id != null && (
        <p className="text-[11.5px] text-verdigris">promoted to question #{topic.promoted_question_id}</p>
      )}
    </div>
  );
}

export function TopicsTab({ ident, onChanged }: TabProps) {
  const topics = useApi<TopicsView>(() => api.planning.topics(ident), [ident]);
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const actor = getActor().name;

  const rows = topics.data?.topics ?? [];
  const rubric = topics.data?.rubric ?? {};
  const floor = topics.data?.floor ?? 10;

  return (
    <div className="space-y-4">
      <Panel
        title="Candidate research problems"
        subtitle="Ranked by a transparent weighted sum over signals this project actually recorded — record counts, theme spread, gaps, authority coverage."
        actions={
          <ActionButton
            tone="primary"
            label="generate candidates"
            onDone={() => {
              topics.reload();
              onChanged();
            }}
            run={async () =>
              (await api.planning.generateTopics(ident, { actor, persist: true })) as never}
          />
        }
      >
        {topics.error && <ErrorState error={topics.error} retry={topics.reload} />}
        {topics.loading && !topics.data && <Loading />}

        <div className="flex flex-wrap items-center gap-2 text-[12px]">
          <Pill tone="info">{formatNumber(rows.length)} stored</Pill>
          <Pill tone={rows.length >= floor ? "ok" : "warn"} title="the brief asks for at least ten">
            floor {floor}: {rows.length >= floor ? "met" : "not met"}
          </Pill>
          {Object.entries(rubric).map(([key, weight]) => (
            <Pill key={key} tone="neutral" title="weight applied to this subscore">
              {key.replace(/_/g, " ")} {weight}
            </Pill>
          ))}
          {Object.entries(topics.data?.tally?.by_status ?? {}).map(([status, count]) => (
            <Pill key={status} tone={status === "APPROVED" ? "ok" : status === "REJECTED" ? "bad" : "machine"}>
              {status.replace(/_/g, " ").toLowerCase()} {count}
            </Pill>
          ))}
          {topics.data?.tally?.top_composite !== undefined && (
            <Pill tone="machine" title="the highest composite among stored candidates">
              best score {topics.data.tally.top_composite}
            </Pill>
          )}
        </div>
        <p className="mt-2 text-[11.5px] text-ink-faint">{topics.data?.rubric_note}</p>
      </Panel>

      <Panel title="Ranked candidates" subtitle="Expand a row to see the subscores, the basis and the limits. A decision is recorded, never inferred.">
        <DataTable
          rows={rows}
          rowKey={(row) => row.code}
          empty="no candidates yet — generate them from the recorded signals"
          columns={[
            {
              key: "rank",
              label: "#",
              width: "40px",
              render: (row) => <span className="tabular-nums text-ink-faint">{row.rank}</span>,
            },
            {
              key: "title",
              label: "working title",
              render: (row) => (
                <div>
                  <button
                    type="button"
                    onClick={() => setOpen(open === row.code ? null : row.code)}
                    className="text-left text-[13.5px] hover:underline"
                  >
                    {row.working_title}
                  </button>
                  <div className="label-caps mt-0.5">
                    {row.friction_type} · {row.jurisdiction}
                    {row.comparator_jurisdictions.length ? ` + ${row.comparator_jurisdictions.join(", ")}` : ""}
                  </div>
                  {open === row.code && <TopicDetail topic={row} />}
                </div>
              ),
            },
            {
              key: "composite",
              label: "score",
              align: "right",
              width: "76px",
              render: (row) => (
                <span title="composite of the four subscores, not a claim of originality">
                  {row.composite.toFixed(3)}
                </span>
              ),
            },
            { key: "status", label: "status", width: "104px", render: (row) => <StatePill state={row.status} /> },
            {
              key: "decision",
              label: "decision",
              width: "190px",
              render: (row) => (
                <div className="flex flex-wrap gap-1.5">
                  <ActionButton
                    humanOnly
                    tone="primary"
                    label="approve"
                    disabled={row.status === "APPROVED" || !actor}
                    onDone={() => {
                      topics.reload();
                      onChanged();
                    }}
                    run={() =>
                      api.planning.decideTopic(ident, row.code, { approve: true, actor, note }) as never}
                  />
                  <ActionButton
                    humanOnly
                    tone="danger"
                    label="reject"
                    disabled={row.status === "REJECTED" || !actor}
                    onDone={() => {
                      topics.reload();
                      onChanged();
                    }}
                    run={() =>
                      api.planning.decideTopic(ident, row.code, { approve: false, actor, note }) as never}
                  />
                  <ActionButton
                    humanOnly
                    label="promote → question"
                    disabled={row.status !== "APPROVED" || !actor || row.promoted_question_id != null}
                    title={
                      row.status !== "APPROVED"
                        ? "approve the candidate first"
                        : "creates a research question attributed to you"
                    }
                    onDone={() => {
                      topics.reload();
                      onChanged();
                    }}
                    run={() => api.planning.promoteTopic(ident, row.code, { actor }) as never}
                  />
                </div>
              ),
            },
          ]}
        />
        <label className="mt-3 block text-[12px]">
          <span className="label-caps">note attached to your decision</span>
          <input
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="why this one — stored with the decision and the signer"
            className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px]"
          />
        </label>
        <Assurance items={[topics.data?.note]} />
      </Panel>
    </div>
  );
}
