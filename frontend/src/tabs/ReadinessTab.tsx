/**
 * Publication readiness, the human evidence review, unified gate packets and explicit feedback.
 *
 * The readiness machine may reach NOT_READY, MAJOR_REVISIONS or MINOR_REVISIONS on its own. It can
 * never set SUBMISSION_READY: that state is only recorded when a named person approves it after a
 * fresh evaluation passes every mandatory check (including an approved FINAL_MANUSCRIPT gate).
 * Readiness is not an acceptance prediction and nothing here claims acceptance rates, impact
 * factors, review times or guaranteed indexing.
 */
import { useState } from "react";
import type { ReactNode } from "react";

import { api, getActor } from "@/api/client";
import type {
  ApprovalPacketView,
  ApprovalsView,
  EvidenceReviewView,
  FeedbackView,
  ReadinessAssessment,
  ReadinessHistoryView,
  ReadinessView,
  ResearcherProfileView,
  SuggestionsView,
} from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  KeyValue,
  Loading,
  Metric,
  Panel,
  Pill,
  TextArea,
  TextField,
  formatTime,
  type Tone,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { refreshChrome } from "@/hooks/useChrome";
import type { TabProps } from "@/tabs/types";

const READINESS_TONE: Record<string, Tone> = {
  SUBMISSION_READY: "ok",
  MINOR_REVISIONS: "warn",
  MAJOR_REVISIONS: "bad",
  NOT_READY: "machine",
};

const CHECK_TONE: Record<string, Tone> = {
  PASS: "ok",
  FAIL: "bad",
  NOT_RUN: "neutral",
  WARN: "warn",
};

const SEVERITY_TONE: Record<string, Tone> = {
  CRITICAL: "bad",
  BLOCKING: "warn",
  ADVISORY: "machine",
};

function readinessLabel(state: string | undefined): string {
  return String(state || "—").replace(/_/g, " ");
}

function brief(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value.length ? value.map((v) => brief(v)).join(", ") : "none";
  }
  return JSON.stringify(value);
}

function ChecksTable({ assessment }: { assessment: ReadinessAssessment }) {
  const checks = assessment.checks ?? [];
  return (
    <DataTable
      rows={checks}
      rowKey={(row) => row.id}
      dense
      empty="no checks were evaluated"
      columns={[
        { key: "id", label: "check", render: (row) => <code className="text-[12px] text-slate">{row.id}</code> },
        { key: "label", label: "what it asks", render: (row) => <span className="text-[12.5px]">{row.label ?? row.id}</span> },
        {
          key: "status",
          label: "status",
          render: (row) => (
            <Pill tone={CHECK_TONE[String(row.status).toUpperCase()] ?? "neutral"}>
              {String(row.status).toLowerCase().replace(/_/g, " ")}
            </Pill>
          ),
        },
        {
          key: "severity",
          label: "severity",
          render: (row) => (
            <Pill tone={SEVERITY_TONE[String(row.severity ?? "").toUpperCase()] ?? "neutral"}>
              {String(row.severity ?? "—").toLowerCase()}
            </Pill>
          ),
        },
        {
          key: "required",
          label: "mandatory",
          render: (row) => (row.required === false ? <Pill tone="machine">advisory</Pill> : <Pill tone="neutral">yes</Pill>),
        },
        { key: "evidence", label: "evidence on record", render: (row) => <span className="text-[12px] text-ink-soft">{row.evidence || "—"}</span> },
      ]}
    />
  );
}

export function ReadinessTab({ ident, onChanged }: TabProps) {
  const readiness = useApi<ReadinessView>(
    () => api.intelligence.readiness(ident, { fresh: true }),
    [ident],
  );
  const history = useApi<ReadinessHistoryView>(
    () => api.intelligence.readinessHistory(ident, { limit: 20 }),
    [ident],
  );
  const review = useApi<EvidenceReviewView>(
    () => api.intelligence.evidenceReview(ident),
    [ident],
  );
  const gates = useApi<ApprovalsView>(() => api.approvals.list(ident, { limit: 200 }), [ident]);
  const profile = useApi<ResearcherProfileView>(() => api.profile.read(), []);
  const [gate, setGate] = useState("");
  const packet = useApi<ApprovalPacketView>(
    () => api.intelligence.packet(ident, gate ? { gate } : undefined),
    [ident, gate],
  );
  const feedback = useApi<FeedbackView>(
    () => api.intelligence.feedback(ident, { limit: 100 }),
    [ident],
  );
  const suggestions = useApi<SuggestionsView>(() => api.profile.suggestions({}), [ident]);

  const [approveNote, setApproveNote] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [signal, setSignal] = useState("PREFER");
  const [targetType, setTargetType] = useState("topic_candidate");
  const [targetId, setTargetId] = useState("");
  const [targetLabel, setTargetLabel] = useState("");
  const [reasonCode, setReasonCode] = useState("");
  const [areaKey, setAreaKey] = useState("");
  const [feedbackNote, setFeedbackNote] = useState("");
  const [suggestionNote, setSuggestionNote] = useState("");

  const actor = getActor();
  const evaluation = readiness.data?.evaluation ?? readiness.data?.current ?? null;
  const current = readiness.data?.current ?? null;
  const reviewStatus = review.data?.review;
  const packetData = packet.data?.packet;
  const areas = profile.data?.profile.research_areas ?? [];
  const gateRows = gates.data?.approvals ?? [];
  const gateNames = Array.from(new Set(gateRows.map((row) => String(row.gate))));

  const reloadAll = () => {
    readiness.reload();
    history.reload();
    review.reload();
    gates.reload();
    packet.reload();
    feedback.reload();
    suggestions.reload();
    onChanged();
    refreshChrome();
  };

  const recordFeedbackBody = () => ({
    signal,
    target_type: targetType,
    target_id: targetId,
    target_label: targetLabel,
    reason_code: reasonCode,
    note: feedbackNote,
    area_key: areaKey,
    actor: actor.name,
  });

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric
          label="machine state"
          value={readinessLabel(evaluation?.state ?? current?.state)}
          hint="the highest a machine may reach is MINOR REVISIONS"
        />
        <Metric
          label="human readiness approval"
          value={current?.human_approved ? "recorded" : "not recorded"}
          hint={current?.approved_by ? `signed by ${current.approved_by}` : "SUBMISSION_READY needs a named human"}
        />
        <Metric
          label="mandatory checks passing"
          value={`${(assessmentMandatory(evaluation))}`}
          hint="every mandatory check must pass before human approval is accepted"
        />
        <Metric
          label="acceptance prediction"
          value="no"
          hint="readiness is not a forecast of acceptance"
        />
      </div>

      <Panel
        title="Publication readiness"
        subtitle="Four states, evidence-backed. A machine assessment can never set SUBMISSION_READY: that requires a fresh all-pass evaluation and a named human approval."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              label="record assessment"
              title="evaluates the current records and stores an immutable assessment row"
              onDone={() => {
                readiness.reload();
                history.reload();
                onChanged();
              }}
              run={() => api.intelligence.assessReadiness(ident, { persist: true, actor: actor.name })}
            />
            <Button onClick={reloadAll}>refresh</Button>
          </div>
        }
      >
        {readiness.error && <ErrorState error={readiness.error} retry={readiness.reload} />}
        {readiness.loading && !readiness.data && <Loading />}
        {readiness.data && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={READINESS_TONE[evaluation?.state ?? ""] ?? "neutral"}>
                {readinessLabel(evaluation?.state)}
              </Pill>
              {evaluation?.human_approved && <Pill tone="ok">human approved</Pill>}
              <span className="text-[11.5px] text-ink-faint">
                states: {(readiness.data.states ?? []).join(" → ")}
              </span>
              <span className="label-caps ml-auto">rubric {readiness.data.rubric_version}</span>
            </div>
            {evaluation?.all_mandatory_pass !== undefined && (
              <div className="flex flex-wrap gap-2 text-[12px]">
                <Pill tone={evaluation.all_mandatory_pass ? "ok" : "warn"}>
                  mandatory checks {evaluation.all_mandatory_pass ? "all pass" : "not all passing"}
                </Pill>
                <Pill tone={evaluation.final_manuscript_approved ? "ok" : "warn"}>
                  final manuscript gate {evaluation.final_manuscript_approved ? "approved" : "not approved"}
                </Pill>
                <Pill tone="machine">machine ceiling {readinessLabel(evaluation.machine_max_state)}</Pill>
                {evaluation.advisory_score !== undefined && (
                  <Pill tone="neutral">advisory score {Math.round(Number(evaluation.advisory_score) * 100)}%</Pill>
                )}
              </div>
            )}
            {evaluation && evaluation.advisory_note && (
              <p className="text-[12px] text-ink-faint">{String(evaluation.advisory_note)}</p>
            )}
            {evaluation && (evaluation.blockers ?? []).length > 0 && (
              <div>
                <p className="label-caps">blocking checks</p>
                <ul className="mt-1 space-y-1 text-[12.5px]">
                  {(evaluation.blockers ?? []).map((blocker) => (
                    <li key={blocker.id} className="flex flex-wrap gap-2">
                      <Pill tone={SEVERITY_TONE[String(blocker.severity ?? "").toUpperCase()] ?? "bad"}>
                        {String(blocker.severity ?? "blocking").toLowerCase()}
                      </Pill>
                      <Pill tone={CHECK_TONE[String(blocker.status).toUpperCase()] ?? "bad"}>
                        {String(blocker.status ?? "blocked").toLowerCase().replace(/_/g, " ")}
                      </Pill>
                      <code className="text-[12px] text-slate">{blocker.id}</code>
                      <span className="text-ink-soft">{blocker.label || blocker.evidence || ""}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {evaluation && <ChecksTable assessment={evaluation} />}

            {evaluation && ((evaluation.unresolved_claims ?? []).length > 0
              || (evaluation.unverified_sources ?? []).length > 0) && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {(evaluation.unresolved_claims ?? []).length > 0 && (
                  <div>
                    <p className="label-caps">unresolved claims</p>
                    <ul className="mt-1 space-y-1 text-[12px]">
                      {(evaluation.unresolved_claims ?? []).map((claim) => (
                        <li key={claim.code} className="flex flex-wrap gap-2">
                          <code className="text-slate">{claim.code}</code>
                          <span className="text-ink-soft">{String(claim.verification_status).toLowerCase().replace(/_/g, " ")}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {(evaluation.unverified_sources ?? []).length > 0 && (
                  <div>
                    <p className="label-caps">unverified sources</p>
                    <ul className="mt-1 space-y-1 text-[12px]">
                      {(evaluation.unverified_sources ?? []).map((source) => (
                        <li key={source.code} className="flex flex-wrap gap-2">
                          <code className="text-slate">{source.code}</code>
                          <span className="text-ink-soft">{source.title || source.code}</span>
                          <span className="text-ink-faint">{String(source.verification_status).toLowerCase().replace(/_/g, " ")}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}

            {(evaluation?.limitations ?? readiness.data.limitations ?? []).length > 0 && (
              <Assurance
                items={(evaluation?.limitations ?? readiness.data.limitations ?? []).map(
                  (item) => `limitation: ${item}`,
                )}
              />
            )}

            <div className="surface p-3">
              <p className="label-caps">human approval of SUBMISSION_READY</p>
              <p className="mt-1 text-[12px] text-ink-soft">
                This records a named person's judgement after reading the checks. It is refused unless every
                mandatory check passes on a fresh evaluation and the FINAL_MANUSCRIPT gate is approved. It
                submits nothing and predicts nothing.
              </p>
              <div className="mt-2">
                <TextArea
                  label="note stored with the approval"
                  value={approveNote}
                  onChange={setApproveNote}
                  rows={2}
                  placeholder="why you judge this manuscript ready to submit"
                />
              </div>
              <div className="mt-2">
                <ActionButton
                  tone="primary"
                  humanOnly
                  label="approve SUBMISSION_READY"
                  onDone={() => {
                    readiness.reload();
                    history.reload();
                    review.reload();
                    onChanged();
                  }}
                  run={() =>
                    api.intelligence.approveReadiness(ident, { actor: actor.name, note: approveNote })
                  }
                />
              </div>
            </div>

            {(readiness.data.never_claimed ?? []).length > 0 && (
              <Assurance
                tone="warn"
                items={[
                  ...(readiness.data.never_claimed ?? []).map((item) => `never claimed: ${item}`),
                  "publication readiness is distinct from acceptance prediction",
                ]}
              />
            )}
            <Assurance items={[readiness.data.note]} />
          </div>
        )}
      </Panel>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel
          title="Evidence review"
          subtitle="A person's acknowledgement that they read the ledger at a particular hash. It verifies no claim and approves no gate; if the ledger changes afterwards the review is shown as stale."
          actions={<Button onClick={() => review.reload()}>refresh</Button>}
        >
          {review.error && <ErrorState error={review.error} retry={review.reload} />}
          {review.loading && !review.data && <Loading />}
          {review.data && reviewStatus && (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone={reviewStatus.recorded ? "ok" : "machine"}>
                  {reviewStatus.recorded ? "recorded" : "not recorded"}
                </Pill>
                {reviewStatus.recorded && reviewStatus.stale === true && (
                  <Pill tone="warn">stale — ledger changed since review</Pill>
                )}
                {reviewStatus.recorded && reviewStatus.stale === false && (
                  <Pill tone="ok">matches current ledger</Pill>
                )}
              </div>
              {reviewStatus.latest && (
                <KeyValue
                  entries={[
                    ["reviewed by", reviewStatus.latest.actor],
                    ["reviewed at", formatTime(reviewStatus.latest.reviewed_at)],
                    ["note", reviewStatus.latest.note || "—"],
                    ["ledger hash at review", reviewStatus.latest.ledger_hash],
                    ["current ledger hash", reviewStatus.current_ledger_hash || "—"],
                  ]}
                />
              )}
              {reviewStatus.stale_note && (
                <p className="text-[12px] text-amber">{reviewStatus.stale_note}</p>
              )}
              {reviewStatus.note && <p className="text-[12px] text-ink-faint">{reviewStatus.note}</p>}
              <TextArea
                label="review note"
                value={reviewNote}
                onChange={setReviewNote}
                rows={2}
                placeholder="what you checked in the ledger"
              />
              <ActionButton
                tone="primary"
                humanOnly
                label="record that I reviewed the ledger"
                onDone={() => {
                  review.reload();
                  onChanged();
                }}
                run={() =>
                  api.intelligence.recordEvidenceReview(ident, { actor: actor.name, note: reviewNote })
                }
              />
              <Assurance items={[review.data.note]} tone="warn" />
            </div>
          )}
        </Panel>

        <Panel
          title="Readiness history"
          subtitle="Immutable rows: every assessment and every human approval is kept, newest first."
          actions={<Button onClick={() => history.reload()}>refresh</Button>}
        >
          {history.error && <ErrorState error={history.error} retry={history.reload} />}
          {history.loading && !history.data && <Loading />}
          {history.data && (
            <DataTable
              rows={history.data.assessments ?? []}
              rowKey={(row, index) => String(row.id ?? index)}
              dense
              empty="no readiness assessment has been stored yet"
              columns={[
                {
                  key: "state",
                  label: "state",
                  render: (row) => (
                    <Pill tone={READINESS_TONE[row.state] ?? "neutral"}>{readinessLabel(row.state)}</Pill>
                  ),
                },
                {
                  key: "human",
                  label: "human approved",
                  render: (row) =>
                    row.human_approved ? (
                      <Pill tone="ok">{row.approved_by || "yes"}</Pill>
                    ) : (
                      <Pill tone="machine">no</Pill>
                    ),
                },
                {
                  key: "blockers",
                  label: "blockers",
                  align: "right",
                  render: (row) => String((row.blockers ?? []).length),
                },
                {
                  key: "when",
                  label: "recorded",
                  align: "right",
                  render: (row) => formatTime(String(row.created_at ?? row.assessed_at ?? "")),
                },
              ]}
            />
          )}
        </Panel>
      </div>

      <Panel
        title="Unified evidence packet"
        subtitle="One read-only packet gathering the project's artefacts, ledger state, unknowns and gate meaning. It is provisional and is never an approval."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-[12px]">
              <span className="label-caps mr-2">gate</span>
              <select
                value={gate}
                onChange={(event) => setGate(event.target.value)}
                className="rounded-control border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
              >
                <option value="">whole project</option>
                {gateNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <Button onClick={() => packet.reload()}>refresh packet</Button>
          </div>
        }
      >
        {packet.error && <ErrorState error={packet.error} retry={packet.reload} />}
        {packet.loading && !packet.data && <Loading />}
        {packetData && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <Pill tone="machine">{packetData.packet_version}</Pill>
              {packetData.gate.gate && <code className="text-slate">{packetData.gate.gate}</code>}
              <Pill tone={packetData.gate.is_human_gate ? "info" : "machine"}>
                {packetData.gate.is_human_gate ? "human gate" : "not a human gate"}
              </Pill>
              <Pill tone={packetData.provisional ? "warn" : "ok"}>provisional</Pill>
              <Pill tone={packetData.is_approval ? "bad" : "ok"}>
                {packetData.is_approval ? "is an approval" : "not an approval"}
              </Pill>
              <span className="ml-auto text-[11.5px] text-ink-faint">
                generated {formatTime(packetData.generated_at)}
              </span>
            </div>
            <KeyValue
              entries={[
                ["decidable by", packetData.gate.decidable_by],
                ["effect of approving", packetData.gate.effect_of_approving],
                ["approving does not", packetData.gate.does_not_do],
                ["ledger hash", brief(packetData.evidence.ledger_hash)],
                ["claims", brief(packetData.evidence.claims)],
                ["claims verified", brief(packetData.evidence.claims_verified)],
                ["claims missing evidence", brief(packetData.evidence.claims_missing_evidence)],
                ["authorities", brief(packetData.evidence.authorities)],
                ["unconfirmed authorities", brief(packetData.evidence.unconfirmed_authorities)],
              ]}
            />
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              <div>
                <p className="label-caps">artefact versions</p>
                <KeyValue
                  entries={Object.entries(packetData.artifact_versions ?? {}).map(([key, value]) => [
                    key,
                    brief(value),
                  ] as [string, ReactNode])}
                />
              </div>
              <div>
                <p className="label-caps">unknowns</p>
                {Array.isArray(packetData.unknowns) && packetData.unknowns.length ? (
                  <ul className="mt-1 list-disc space-y-1 pl-4 text-[12.5px] text-ink-soft">
                    {(packetData.unknowns as unknown[]).map((item, index) => (
                      <li key={index}>{brief(item)}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-1 text-[12.5px] text-ink-soft">{brief(packetData.unknowns)}</p>
                )}
              </div>
            </div>
            <Assurance items={[packetData.note, packet.data?.note]} tone="warn" />
          </div>
        )}
      </Panel>

      <Panel
        title="Explicit feedback"
        subtitle="Record what you thought of a candidate, venue, claim or section. Feedback is a statement you made; it never changes a score or the profile by itself."
        actions={<Button onClick={() => feedback.reload()}>refresh</Button>}
      >
        {feedback.error && <ErrorState error={feedback.error} retry={feedback.reload} />}
        {feedback.loading && !feedback.data && <Loading />}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block text-[12.5px]">
            <span className="label-caps">signal</span>
            <select
              value={signal}
              onChange={(event) => setSignal(event.target.value)}
              className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px]"
            >
              {(feedback.data?.signals_allowed ?? ["PREFER", "AVOID", "NEUTRAL"]).map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-[12.5px]">
            <span className="label-caps">target type</span>
            <select
              value={targetType}
              onChange={(event) => setTargetType(event.target.value)}
              className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px]"
            >
              {(feedback.data?.target_types_allowed ?? ["topic_candidate", "journal", "protocol_field", "claim", "manuscript_section", "other"]).map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <TextField label="target code or id" value={targetId} onChange={setTargetId} placeholder="e.g. TOP-0001 or JRN-0003" />
          <TextField label="target label" value={targetLabel} onChange={setTargetLabel} placeholder="what you are reacting to" />
          <TextField label="reason code" value={reasonCode} onChange={setReasonCode} placeholder="e.g. scope_mismatch" />
          <label className="block text-[12.5px]">
            <span className="label-caps">research area (optional)</span>
            <select
              value={areaKey}
              onChange={(event) => setAreaKey(event.target.value)}
              className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px]"
            >
              <option value="">not tied to an area</option>
              {areas.map((area) => (
                <option key={area.key || area.name} value={area.key || ""}>
                  {area.name}
                </option>
              ))}
            </select>
          </label>
          <div className="sm:col-span-2 lg:col-span-2">
            <TextField label="note" value={feedbackNote} onChange={setFeedbackNote} placeholder="your reason, in your own words" />
          </div>
        </div>
        <div className="mt-2">
          <ActionButton
            tone="primary"
            label="record feedback"
            onDone={() => {
              feedback.reload();
              setFeedbackNote("");
              onChanged();
            }}
            run={() => api.intelligence.recordFeedback(ident, recordFeedbackBody())}
          />
        </div>
        {(feedback.data?.feedback ?? []).length === 0 ? (
          <div className="mt-3">
            <EmptyState>no feedback has been recorded for this project</EmptyState>
          </div>
        ) : (
          <div className="mt-3">
            <DataTable
              rows={feedback.data?.feedback ?? []}
              rowKey={(row) => String(row.id)}
              dense
              columns={[
                {
                  key: "signal",
                  label: "signal",
                  render: (row) => (
                    <Pill tone={row.signal === "PREFER" ? "ok" : row.signal === "AVOID" ? "bad" : "neutral"}>
                      {row.signal.toLowerCase()}
                    </Pill>
                  ),
                },
                { key: "target", label: "target", render: (row) => `${row.target_type}${row.target_id ? ` · ${row.target_id}` : ""}` },
                { key: "label", label: "label", render: (row) => row.target_label || "—" },
                { key: "area", label: "area", render: (row) => row.area_key || "—" },
                { key: "note", label: "note", render: (row) => <span className="text-[12px] text-ink-soft">{row.note || "—"}</span> },
                { key: "by", label: "recorded by", render: (row) => `${row.actor} (${row.actor_kind})` },
                { key: "at", label: "when", align: "right", render: (row) => formatTime(row.occurred_at) },
              ]}
            />
          </div>
        )}
        <Assurance items={[feedback.data?.note]} />
      </Panel>

      <Panel
        title="Preference suggestions"
        subtitle="After enough explicit feedback on one area, the platform proposes a bounded weight change or a new avoided area. A proposal is not a change: only a named human can apply or dismiss it."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              label="derive suggestions"
              title="reads recorded feedback and proposes changes; never edits the profile"
              onDone={() => suggestions.reload()}
              run={() => api.profile.deriveSuggestions({ project: ident, persist: true })}
            />
            <Button onClick={() => suggestions.reload()}>refresh</Button>
          </div>
        }
      >
        {suggestions.error && <ErrorState error={suggestions.error} retry={suggestions.reload} />}
        {suggestions.loading && !suggestions.data && <Loading />}
        {(suggestions.data?.suggestions ?? []).length === 0 ? (
          <EmptyState>no preference proposals yet — they need several explicit signals on the same area</EmptyState>
        ) : (
          <div className="space-y-2.5">
            <div className="max-w-[60ch]">
              <TextField
                label="note stored with an apply or dismiss"
                value={suggestionNote}
                onChange={setSuggestionNote}
                placeholder="why you accepted or declined the proposal"
              />
            </div>
            {(suggestions.data?.suggestions ?? []).map((row) => (
              <div key={row.fingerprint} className="surface p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <code className="text-[12px] text-slate">{row.kind}</code>
                  <Pill tone={row.status === "APPLIED" ? "ok" : row.status === "DISMISSED" ? "neutral" : "warn"}>
                    {row.status.toLowerCase()}
                  </Pill>
                  <span className="text-[13px]">{row.area_name || row.area_key}</span>
                  <span className="text-[12px] text-ink-faint">
                    {brief(row.current_value)} → {brief(row.proposed_value)}
                  </span>
                  <span className="ml-auto text-[11.5px] text-ink-faint">
                    {row.sample_size ?? 0} signals · {formatTime(row.created_at)}
                  </span>
                </div>
                {row.rationale && <p className="mt-1 text-[12px] text-ink-soft">{row.rationale}</p>}
                {row.status === "PROPOSED" ? (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <ActionButton
                      tone="primary"
                      humanOnly
                      label="approve and apply to profile"
                      onDone={() => {
                        suggestions.reload();
                        profile.reload();
                        onChanged();
                      }}
                      run={() =>
                        api.profile.decideSuggestion(row.fingerprint, {
                          approve: true,
                          actor: actor.name,
                          note: suggestionNote,
                        })
                      }
                    />
                    <ActionButton
                      tone="danger"
                      humanOnly
                      label="dismiss"
                      onDone={() => suggestions.reload()}
                      run={() =>
                        api.profile.decideSuggestion(row.fingerprint, {
                          approve: false,
                          actor: actor.name,
                          note: suggestionNote,
                        })
                      }
                    />
                  </div>
                ) : (
                  <p className="mt-1 text-[12px] text-ink-faint">
                    {row.decided_by ? `decided by ${row.decided_by}` : "decided"}
                    {row.applied_profile_version ? ` · applied in profile version ${row.applied_profile_version}` : ""}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
        <Assurance items={[suggestions.data?.note]} />
      </Panel>
    </div>
  );
}

function assessmentMandatory(assessment: ReadinessAssessment | null): string {
  if (!assessment) return "—";
  return assessment.all_mandatory_pass ? "all passing" : "not all passing";
}
