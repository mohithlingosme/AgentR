/**
 * One button, seven phases: the contract's single research path.
 *
 * This panel only renders what `/flow` says is next. It does not decide anything on its own: a
 * machine may press **continue** (generation, discovery, step execution, gate *requests*), and every
 * authorial act — a topic, the protocol, the venue, each gate, the evidence acknowledgement — is a
 * `humanOnly` control that the backend refuses unless a named person signs it. The panel also prints
 * the boundary at the end: the package is prepared locally, and contact, submission and payment
 * remain the researcher's own acts.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type { FlowRunView } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  EmptyState,
  ErrorState,
  KeyValue,
  Loading,
  Panel,
  Pill,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi, usePoll } from "@/hooks/useApi";

interface PhaseRow {
  key: string;
  title: string;
  detail: string;
  state: "done" | "current" | "pending";
  steps_total: number;
  steps_done: number;
}

interface Candidate {
  id: number;
  code: string;
  working_title?: string;
  problem_statement?: string;
  composite?: number | null;
  title?: string;
  publisher?: string;
  issn?: string;
  legitimacy_state?: string;
  verification_status?: string;
  match_score?: number;
  match_rationale?: string;
  apc_amount?: string;
  source_provider?: string;
  basis?: string[];
  limitations?: string[];
  selected_for_submission?: boolean;
}

interface NextAction {
  type: string;
  requires?: "machine" | "human";
  phase?: string;
  label?: string;
  note?: string;
  reason?: string;
  candidates?: Candidate[];
  approval_id?: number | null;
  gate?: string;
  task_code?: string;
  title?: string;
  detail?: string;
  protocol?: { code: string; version: number; state: string; filled: number; missing_fields: string[] };
  ledger?: {
    claims?: number;
    claims_with_evidence?: number;
    claims_without_evidence?: number;
    human_verified_claims?: number;
    manuscript_versions?: number;
  };
  human_steps?: string[];
  steps?: { code: string; status: string; error: string }[];
  guarantee?: string;
}

interface FlowView {
  status: string;
  project: string;
  phases: PhaseRow[];
  current_phase: string;
  progress: { phases_done: number; phases_total: number; steps_done: number; steps_total: number };
  next_action: NextAction;
  chosen: {
    topic: { code: string; working_title: string; decided_by: string } | null;
    protocol: { code: string; version: number; state: string; approved_by: string } | null;
    journal: { id: number; code: string; title: string; legitimacy_state: string } | null;
  };
  checkpoints: { evidence_reviewed_by: string; evidence_reviewed_at: string };
  venue_scan: { attempted?: boolean; reason?: string; stored?: number };
  ledger: { claims?: number; claims_with_evidence?: number; human_verified_claims?: number };
  policy: string;
  run?: FlowRunView | null;
  run_active?: boolean;
}

const PHASE_TONE = { done: "ok", current: "warn", pending: "neutral" } as const;

function PhaseRail({ phases, current }: { phases: PhaseRow[]; current: string }) {
  return (
    <ol className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4">
      {phases.map((phase, index) => (
        <li
          key={phase.key}
          className={`rounded-sm border p-2.5 ${
            phase.key === current ? "border-amber/50 bg-amber/8" : "border-rule bg-paper"
          }`}
        >
          <div className="flex items-center gap-2">
            <span className="label-caps">{String(index + 1).padStart(2, "0")}</span>
            <Pill tone={PHASE_TONE[phase.state]}>{phase.state}</Pill>
            {phase.steps_total > 0 && (
              <span className="ml-auto text-[11px] text-ink-faint tabular-nums">
                {formatNumber(phase.steps_done)}/{formatNumber(phase.steps_total)} steps
              </span>
            )}
          </div>
          <div className="mt-1 text-[13px] leading-tight">{phase.title}</div>
          <p className="mt-1 text-[11.5px] leading-snug text-ink-faint">{phase.detail}</p>
        </li>
      ))}
    </ol>
  );
}

function stepList(steps: NextAction["steps"]) {
  if (!steps?.length) return null;
  return (
    <ul className="mt-2 space-y-1">
      {steps.map((step) => (
        <li key={step.code} className="text-[12px] text-ink-soft">
          <code className="text-oxblood">{step.code}</code> {step.status}
          {step.error ? <span className="text-ink-faint"> — {step.error}</span> : null}
        </li>
      ))}
    </ul>
  );
}

export function DirectedFlow({ ident, onChanged }: { ident: string; onChanged?: () => void }) {
  const flow = useApi<FlowView>(() => api.flow.status(ident), [ident]);
  const [topicCode, setTopicCode] = useState("");
  const [journalId, setJournalId] = useState("");
  const [note, setNote] = useState("");
  const actor = getActor();

  const reload = () => {
    flow.reload();
    onChanged?.();
  };

  const data = flow.data;
  const run = data?.run ?? null;
  const live = Boolean(run && (run.status === "RUNNING" || run.status === "QUEUED"));
  usePoll(flow.reload, live);

  const noteField = (
    <input
      value={note}
      onChange={(event) => setNote(event.target.value)}
      placeholder="why — stored with the decision (optional)"
      className="w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
    />
  );

  function renderAction(next: NextAction) {
    switch (next.type) {
      case "run": {
        const notStarted = (data?.progress.steps_done ?? 0) === 0 && !data?.chosen?.topic;
        if (live) {
          return (
            <div className="space-y-2">
              <p className="text-[13px]">
                the backend is executing this phase — {String(run?.status).toLowerCase()},{" "}
                {formatNumber(run?.steps_done ?? 0)} step(s), heartbeat {formatTime(run?.heartbeat_at ?? "")}.
                This panel will show the next human decision when the run parks.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <ActionButton
                  tone="danger"
                  label="cancel the run"
                  confirm="CANCEL"
                  onDone={reload}
                  run={() => api.flow.cancel(ident, {
                    actor: actor.name || "directed-flow",
                    note: "cancelled from the guided flow",
                  })}
                />
                <span className="text-[11.5px] text-ink-faint">
                  a running run stops at its next step boundary; nothing already written is deleted
                </span>
              </div>
            </div>
          );
        }
        if (run?.status === "PAUSED" && run.can_resume) {
          return (
            <div className="space-y-2">
              <p className="text-[13px]">
                the run is paused{run.stop_reason ? ` — ${run.stop_reason}` : ""}. Resuming continues
                machine work only.
              </p>
              <ActionButton
                tone="primary"
                label="resume the research run"
                onDone={reload}
                run={() => api.flow.resume(ident, { actor: actor.name || "directed-flow" })}
              />
            </div>
          );
        }
        return (
          <div className="space-y-2">
            <p className="text-[13px]">{next.label ?? "continue the flow"}</p>
            <ActionButton
              tone="primary"
              label={notStarted ? "start autonomous research" : "continue the research run"}
              onDone={reload}
              run={() => api.flow.start(ident, { actor: actor.name || "directed-flow", max_steps: 40 })}
            />
            <p className="text-[11.5px] text-ink-faint">
              opens a durable backend run that executes the existing workflow and parks at the next
              human decision; it resolves no approval, verifies no claim and spends nothing
            </p>
          </div>
        );
      }

      case "choose_topic": {
        const candidates = next.candidates ?? [];
        const selected = topicCode || candidates[0]?.code || "";
        return (
          <div className="space-y-2">
            <p className="text-[13px]">{next.label}</p>
            {candidates.length === 0 ? (
              <EmptyState>no candidate topic is on file yet</EmptyState>
            ) : (
              <ul className="space-y-1.5">
                {candidates.map((candidate) => (
                  <li key={candidate.code}>
                    <label className="flex items-start gap-2 text-[12.5px]">
                      <input
                        type="radio"
                        name="directed-topic"
                        checked={selected === candidate.code}
                        onChange={() => setTopicCode(candidate.code)}
                        className="mt-1"
                      />
                      <span>
                        <span className="text-ink">{candidate.working_title || candidate.code}</span>
                        {candidate.composite != null && (
                          <span className="ml-2 text-ink-faint">score {candidate.composite}</span>
                        )}
                        {candidate.problem_statement && (
                          <span className="block text-[11.5px] text-ink-faint">{candidate.problem_statement}</span>
                        )}
                        {candidate.basis?.length ? (
                          <span className="block text-[11px] text-ink-faint">
                            basis: {candidate.basis.slice(0, 6).join(", ")}
                          </span>
                        ) : null}
                        {candidate.limitations?.length ? (
                          <span className="block text-[11px] text-amber">
                            limits: {candidate.limitations.slice(0, 3).join("; ")}
                          </span>
                        ) : null}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
            {noteField}
            <ActionButton
              tone="primary"
              humanOnly
              label="approve this topic"
              disabled={!selected}
              onDone={reload}
              run={() =>
                api.planning.decideTopic(ident, selected, {
                  approve: true,
                  actor: actor.name,
                  note,
                })
              }
            />
            <p className="text-[11.5px] text-ink-faint">
              approving records the authorial choice; it does not claim the topic is unexamined
            </p>
          </div>
        );
      }

      case "approve_protocol": {
        const protocol = next.protocol;
        return (
          <div className="space-y-2">
            <p className="text-[13px]">
              {next.label}
              {protocol ? ` — version ${protocol.version}, ${protocol.filled} fields filled` : ""}
            </p>
            {protocol?.missing_fields?.length ? (
              <p className="text-[12px] text-amber">
                missing: {protocol.missing_fields.join(", ")}
              </p>
            ) : null}
            {noteField}
            <ActionButton
              tone="primary"
              humanOnly
              label="approve the protocol"
              disabled={!protocol}
              onDone={reload}
              run={() =>
                api.planning.approveProtocol(ident, protocol?.code ?? "", {
                  approve: true,
                  actor: actor.name,
                  note,
                })
              }
            />
            <p className="text-[11.5px] text-ink-faint">
              edit or regenerate a new version on the Research protocol tab first if the method needs changes
            </p>
          </div>
        );
      }

      case "choose_target": {
        const candidates = next.candidates ?? [];
        const selected = journalId || String(candidates[0]?.id ?? "");
        return (
          <div className="space-y-2">
            <p className="text-[13px]">{next.label}</p>
            {candidates.length === 0 ? (
              <EmptyState>no candidate venue is stored yet</EmptyState>
            ) : (
              <ul className="space-y-1.5">
                {candidates.map((candidate) => (
                  <li key={candidate.id}>
                    <label className="flex items-start gap-2 text-[12.5px]">
                      <input
                        type="radio"
                        name="directed-venue"
                        checked={selected === String(candidate.id)}
                        onChange={() => setJournalId(String(candidate.id))}
                        className="mt-1"
                      />
                      <span>
                        <span className="text-ink">{candidate.title || candidate.code}</span>
                        <span className="ml-2 text-[11px] text-ink-faint">
                          {candidate.legitimacy_state || "UNVERIFIED"}
                          {candidate.match_score != null ? ` · fit ${candidate.match_score}` : ""}
                          {candidate.apc_amount ? ` · APC ${candidate.apc_amount}` : ""}
                        </span>
                        {candidate.issn ? (
                          <span className="block text-[11.5px] text-ink-faint">ISSN {candidate.issn}</span>
                        ) : null}
                        {candidate.publisher ? (
                          <span className="block text-[11.5px] text-ink-faint">
                            {candidate.publisher}
                            {candidate.source_provider ? ` · found via ${candidate.source_provider}` : ""}
                          </span>
                        ) : null}
                        {candidate.match_rationale ? (
                          <span className="block text-[11px] text-ink-faint">
                            {candidate.match_rationale.slice(0, 240)}
                          </span>
                        ) : null}
                        <span className="block text-[11px] text-amber">
                          legitimacy is a separate check; availability in a register is not approval
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
            {noteField}
            <ActionButton
              tone="primary"
              humanOnly
              label="choose this venue"
              disabled={!selected}
              onDone={reload}
              run={() =>
                api.flow.chooseTarget(ident, { journal_id: Number(selected), actor: actor.name, note })
              }
            />
            <p className="text-[11.5px] text-ink-faint">
              the choice resolves the JOURNAL_SELECTION gate under your name; no journal is contacted,
              reserved or paid
            </p>
          </div>
        );
      }

      case "approve_gate":
        return (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <code className="text-[12.5px] text-slate">{next.gate}</code>
              <span className="text-[13px]">{next.title || next.label}</span>
            </div>
            {next.detail && <p className="text-[12px] text-ink-soft">{next.detail}</p>}
            {noteField}
            <div className="flex flex-wrap gap-2">
              <ActionButton
                tone="primary"
                humanOnly
                label="approve the gate"
                onDone={reload}
                run={() =>
                  api.approvals.decide(next.approval_id ?? 0, {
                    decision: "APPROVED",
                    actor: actor.name,
                    note,
                  })
                }
              />
              <ActionButton
                tone="danger"
                humanOnly
                label="reject the gate"
                onDone={reload}
                run={() =>
                  api.approvals.decide(next.approval_id ?? 0, {
                    decision: "REJECTED",
                    actor: actor.name,
                    note,
                  })
                }
              />
            </div>
            <p className="text-[11.5px] text-ink-faint">
              approving records your decision and performs no gated act
            </p>
          </div>
        );

      case "review_evidence": {
        const ledger = next.ledger ?? {};
        return (
          <div className="space-y-2">
            <p className="text-[13px]">{next.label}</p>
            <KeyValue
              entries={[
                ["claims extracted", formatNumber(ledger.claims ?? 0)],
                ["claims with evidence", formatNumber(ledger.claims_with_evidence ?? 0)],
                ["claims without evidence", formatNumber(ledger.claims_without_evidence ?? 0)],
                ["human-verified claims", formatNumber(ledger.human_verified_claims ?? 0)],
                ["manuscript versions", formatNumber(ledger.manuscript_versions ?? 0)],
              ]}
            />
            {noteField}
            <ActionButton
              tone="primary"
              humanOnly
              label="I have reviewed the evidence"
              onDone={reload}
              run={() => api.flow.reviewEvidence(ident, { actor: actor.name, note })}
            />
            <p className="text-[11.5px] text-ink-faint">
              this records that you read the ledger; it verifies no claim — each claim keeps its own
              verification status
            </p>
          </div>
        );
      }

      case "inspect_failure":
        return (
          <div className="space-y-2">
            <p className="text-[13px] text-oxblood">{next.label}</p>
            {stepList(next.steps)}
            <p className="text-[11.5px] text-ink-faint">
              the flow stops rather than skipping a failed step; fix its inputs on the owning tab, then continue
            </p>
          </div>
        );

      case "blocked":
        return (
          <div className="space-y-2">
            <p className="text-[13px] text-oxblood">{next.reason || next.label}</p>
            {next.human_steps?.length ? (
              <ul className="list-disc space-y-1 pl-5 text-[12px] text-ink-soft">
                {next.human_steps.map((step) => (
                  <li key={step.slice(0, 50)}>{step}</li>
                ))}
              </ul>
            ) : null}
          </div>
        );

      case "complete":
        return (
          <div className="space-y-2">
            <p className="text-[13px]">{next.label}</p>
            {next.human_steps?.length ? (
              <ul className="list-disc space-y-1 pl-5 text-[12px] text-ink-soft">
                {next.human_steps.map((step) => (
                  <li key={step.slice(0, 50)}>{step}</li>
                ))}
              </ul>
            ) : null}
            {next.guarantee && <p className="text-[12px] text-verdigris">{next.guarantee}</p>}
          </div>
        );

      default:
        return <p className="text-[12.5px] text-ink-soft">the backend sent an action the panel does not know</p>;
    }
  }

  return (
    <Panel
      title="Guided research flow"
      subtitle="Start once and continue; the flow runs the existing pipeline in phases and stops at every human decision."
      actions={
        data && (
          <Pill tone="info">
            {formatNumber(data.progress.phases_done)}/{formatNumber(data.progress.phases_total)} phases ·{" "}
            {formatNumber(data.progress.steps_done)}/{formatNumber(data.progress.steps_total)} steps
          </Pill>
        )
      }
    >
      {flow.error && <ErrorState error={flow.error} retry={flow.reload} />}
      {flow.loading && !data && <Loading />}
      {data && (
        <div className="space-y-3">
          <PhaseRail phases={data.phases} current={data.current_phase} />

          {data.run && (
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-ink-soft">
              <Pill tone={data.run.status === "WAITING_HUMAN" ? "warn" : data.run.status === "RUNNING" ? "info" : "neutral"}>
                run {String(data.run.status).toLowerCase().replace(/_/g, " ")}
              </Pill>
              <span>{formatNumber(data.run.steps_done)} step(s) · {formatNumber(data.run.chunks)} chunk(s)</span>
              <span className="text-ink-faint">heartbeat {formatTime(data.run.heartbeat_at)}</span>
              {data.run.status === "WAITING_HUMAN" && (
                <span className="text-amber">
                  parked at a human decision — your approval wakes it automatically
                </span>
              )}
              {data.run.stop_reason && <span className="text-ink-faint">· {data.run.stop_reason}</span>}
            </div>
          )}

          <div className="surface p-3">
            <div className="label-caps">next action</div>
            <div className="mt-1.5">{renderAction(data.next_action)}</div>
          </div>

          {(data.chosen.topic || data.chosen.protocol || data.chosen.journal) && (
            <KeyValue
              entries={[
                ["topic", data.chosen.topic?.working_title || "—"],
                [
                  "protocol",
                  data.chosen.protocol
                    ? `v${data.chosen.protocol.version} · ${data.chosen.protocol.state.toLowerCase()}`
                    : "—",
                ],
                ["target venue", data.chosen.journal?.title || "—"],
                [
                  "evidence review",
                  data.checkpoints.evidence_reviewed_by
                    ? `read by ${data.checkpoints.evidence_reviewed_by}`
                    : "not recorded",
                ],
              ]}
            />
          )}

          {data.venue_scan?.attempted === false && data.venue_scan.reason && (
            <p className="text-[12px] text-amber">venue discovery: {data.venue_scan.reason}</p>
          )}

          <Assurance items={[data.policy]} />
        </div>
      )}
    </Panel>
  );
}
