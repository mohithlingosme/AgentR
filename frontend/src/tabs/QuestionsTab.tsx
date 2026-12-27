/**
 * The questions this project undertakes to answer.
 *
 * Questions can arrive from a promoted topic or be written here. The tab keeps `answer_state`
 * visible next to each question: a question with no answer recorded is shown as unanswered rather
 * than silently disappearing from the list.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type { QuestionRow, QuestionsView } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  Loading,
  Panel,
  Pill,
  StatePill,
  TextField,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const STATUSES = ["OPEN", "ANSWERED", "PARTIAL", "DROPPED", "PARKED"];

function Editor({
  row,
  types,
  onSaved,
}: {
  row: QuestionRow;
  types: string[];
  onSaved: () => void;
}) {
  const actor = getActor().name;
  const [question, setQuestion] = useState(row.question);
  const [answer, setAnswer] = useState(row.answer_summary ?? "");
  const [answerState, setAnswerState] = useState(row.answer_state || "");
  const [status, setStatus] = useState(row.status);
  const [qtype, setQtype] = useState(row.question_type);

  return (
    <div className="space-y-2 rounded-sm bg-paper-sunken p-3">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <code className="text-slate">{row.code}</code>
        <Pill tone="neutral">{row.question_type}</Pill>
        <Pill tone="neutral">priority {row.priority}</Pill>
        <StatePill state={row.status} />
        <span className="label-caps ml-auto">
          linked: {row.linked_authority_ids.length} authorities · {row.linked_claim_ids.length} claims
        </span>
      </div>

      <label className="label-caps block">question</label>
      <textarea
        rows={3}
        value={question}
        onChange={(event) => setQuestion(event.target.value)}
        className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[13px]"
      />

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <div>
          <label className="label-caps block">type</label>
          <select
            value={qtype}
            onChange={(event) => setQtype(event.target.value)}
            className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1 text-[13px]"
          >
            {Array.from(new Set([...types, row.question_type])).map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>
        </div>
        <div>
          <label className="label-caps block">status</label>
          <select
            value={status}
            onChange={(event) => setStatus(event.target.value)}
            className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1 text-[13px]"
          >
            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
        <div>
          <label className="label-caps block">answer state</label>
          <input
            value={answerState}
            onChange={(event) => setAnswerState(event.target.value)}
            placeholder="e.g. supported by 3 records"
            className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1 text-[13px]"
          />
        </div>
      </div>

      <label className="label-caps block">answer summary (your words, not a model's)</label>
      <textarea
        rows={3}
        value={answer}
        onChange={(event) => setAnswer(event.target.value)}
        className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[13px]"
      />

      <div className="flex flex-wrap gap-2">
        <ActionButton
          tone="primary"
          label="save question"
          disabled={!actor}
          onDone={onSaved}
          run={() =>
            api.questions.update(String(row.id), {
              question, question_type: qtype, status, answer_state: answerState,
              answer_summary: answer, actor,
            })}
        />
        <ActionButton
          humanOnly
          tone="danger"
          label="delete"
          confirm={row.code}
          onDone={onSaved}
          run={() => api.questions.remove(String(row.id), { actor, confirm_code: row.code })}
        />
      </div>
      {!actor && <p className="text-[11.5px] text-oxblood">set an operator name in the header before editing.</p>}
      <p className="text-[11.5px] text-ink-faint">
        created {formatTime(row.created_at)} · last changed {formatTime(row.updated_at)}
      </p>
    </div>
  );
}

export function QuestionsTab({ ident, project, onChanged }: TabProps) {
  const view = useApi<QuestionsView>(() => api.questions.list(ident), [ident]);
  const [open, setOpen] = useState<string | null>(null);
  const actor = getActor().name;
  const [draft, setDraft] = useState({ question: "", question_type: "doctrinal", rationale: "", jurisdiction: project?.jurisdiction ?? "", priority: "3" });
  const questions = view.data?.questions ?? [];
  const types = view.data?.question_types_allowed ?? ["doctrinal", "comparative", "empirical", "theoretical", "reform", "typology"];

  const tally = questions.reduce<Record<string, number>>((acc, q) => {
    acc[q.status] = (acc[q.status] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="space-y-4">
      <Panel
        title="Research questions"
        subtitle="Each one is something this project promises to answer. Status and answer state stay on the record."
        actions={<Button onClick={view.reload}>refresh</Button>}
      >
        {view.error && <ErrorState error={view.error} retry={view.reload} />}
        {view.loading && !view.data && <Loading />}
        <div className="flex flex-wrap gap-2">
          <Pill tone="neutral">{questions.length} recorded</Pill>
          {Object.entries(tally).map(([status, count]) => (
            <StatePill key={status} state={status} label={`${status.toLowerCase()} ${count}`} />
          ))}
        </div>
        <Assurance items={[view.data?.note]} />
      </Panel>

      <Panel
        title="Write a question"
        subtitle="Topic promotion creates questions too; this is for one you want to add yourself."
      >
        <div className="space-y-2">
          <textarea
            rows={2}
            placeholder="State the question. At least eight characters."
            value={draft.question}
            onChange={(event) => setDraft({ ...draft, question: event.target.value })}
            className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[13px]"
          />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
            <TextField label="type" value={draft.question_type} onChange={(v) => setDraft({ ...draft, question_type: v })} />
            <TextField label="jurisdiction" value={draft.jurisdiction} onChange={(v) => setDraft({ ...draft, jurisdiction: v })} />
            <TextField label="priority 1–5" value={draft.priority} onChange={(v) => setDraft({ ...draft, priority: v })} />
            <TextField label="why it matters" value={draft.rationale} onChange={(v) => setDraft({ ...draft, rationale: v })} />
          </div>
          <ActionButton
            humanOnly
            tone="primary"
            label="add question"
            disabled={!actor || draft.question.trim().length < 8}
            onDone={() => {
              setDraft({ ...draft, question: "", rationale: "" });
              view.reload();
              onChanged();
            }}
            run={() =>
              api.questions.create(ident, {
                question: draft.question.trim(),
                question_type: draft.question_type,
                rationale: draft.rationale,
                jurisdiction: draft.jurisdiction,
                priority: Number(draft.priority) || 3,
                actor,
              })}
          />
        </div>
      </Panel>

      <Panel title="The list" subtitle="Click a row to edit it. Nothing here is generated for you.">
        {questions.length === 0 && !view.loading ? (
          <EmptyState>
            no questions yet — approve a topic and promote it, or write one above.
          </EmptyState>
        ) : (
          <DataTable
            rows={questions}
            rowKey={(q) => q.code}
            onRowClick={(q) => setOpen(open === q.code ? null : q.code)}
            columns={[
              { key: "code", label: "code", render: (q) => <code>{q.code}</code> },
              { key: "question", label: "question", render: (q) => <span className="text-[13px]">{q.question}</span> },
              { key: "type", label: "type", render: (q) => <Pill tone="neutral">{q.question_type}</Pill> },
              { key: "priority", label: "pri", align: "right", render: (q) => q.priority },
              { key: "status", label: "status", render: (q) => <StatePill state={q.status} /> },
              {
                key: "answer",
                label: "answered",
                render: (q) =>
                  q.answer_state ? (
                    <Pill tone={/unanswered|none|open/i.test(q.answer_state) ? "warn" : "info"}>{q.answer_state}</Pill>
                  ) : (
                    <span className="text-[11.5px] text-amber">no answer state set</span>
                  ),
              },
            ]}
          />
        )}
        {questions.filter((q) => q.code === open).map((q) => (
          <div key={q.code} className="mt-3">
            <Editor
              row={q}
              types={types}
              onSaved={() => {
                view.reload();
                onChanged();
              }}
            />
          </div>
        ))}
      </Panel>
    </div>
  );
}
