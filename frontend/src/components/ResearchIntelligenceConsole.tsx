/**
 * Research intelligence console: local analytics, the offline evaluation suite, governed change
 * proposals and cross-project preference suggestions.
 *
 * Everything here is local-only: no telemetry is sent anywhere, evaluation runs call no model and
 * spend nothing, and a governance approval records a human decision without rewriting frozen
 * scoring code at runtime.
 */
import { useState } from "react";

import { api, getActor, saveText } from "@/api/client";
import type {
  AnalyticsOverview,
  ChangeProposalRow,
  ChangeProposalsView,
  EvaluationRunRow,
  EvaluationRunsView,
  GovernancePolicyView,
  SuggestionsView,
} from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  AutoTable,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  KeyValue,
  Loading,
  Panel,
  Pill,
  TextArea,
  TextField,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";

function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

function SectionBody({ value }: { value: unknown }) {
  if (Array.isArray(value)) {
    if (value.length && typeof value[0] === "object" && value[0] !== null) {
      return <AutoTable rows={value as Record<string, unknown>[]} />;
    }
    return <p className="text-[12.5px] text-ink-soft">{value.length ? value.map(shown).join(", ") : "none"}</p>;
  }
  if (value && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length && entries.every(([, entry]) => typeof entry !== "object" || entry === null)) {
      return <KeyValue entries={entries.map(([key, entry]) => [key, shown(entry)])} />;
    }
    return (
      <AutoTable
        rows={entries.map(([key, entry]) => ({
          field: key,
          value: typeof entry === "object" && entry !== null ? JSON.stringify(entry) : shown(entry),
        }))}
      />
    );
  }
  return <p className="text-[12.5px] text-ink-soft">{shown(value)}</p>;
}

export function ResearchIntelligenceConsole() {
  const actor = getActor();
  const analytics = useApi<AnalyticsOverview>(() => api.intelligence.analytics(), []);
  const runs = useApi<EvaluationRunsView>(() => api.intelligence.evaluationRuns({ limit: 20 }), []);
  const policy = useApi<GovernancePolicyView>(() => api.intelligence.policy(), []);
  const proposals = useApi<ChangeProposalsView>(() => api.intelligence.proposals({ limit: 100 }), []);
  const suggestions = useApi<SuggestionsView>(() => api.profile.suggestions({ limit: 100 }), []);

  const [detailCode, setDetailCode] = useState("");
  const [kind, setKind] = useState("rubric_weight");
  const [title, setTitle] = useState("");
  const [rationale, setRationale] = useState("");
  const [currentVersion, setCurrentVersion] = useState("");
  const [proposedVersion, setProposedVersion] = useState("");
  const [evaluationRunId, setEvaluationRunId] = useState("");
  const [diffText, setDiffText] = useState("");
  const [changeNote, setChangeNote] = useState("");
  const [suggestionNote, setSuggestionNote] = useState("");

  const runRows = runs.data?.runs ?? [];
  const completedRuns = runRows.filter((run) => String(run.status).toUpperCase() === "COMPLETED");
  const chosenCode = detailCode || (runRows[0]?.code ? String(runRows[0].code) : "");
  const detail = useApi<{ run: EvaluationRunRow }>(
    () => (chosenCode ? api.intelligence.evaluationRun(chosenCode) : Promise.resolve(null as never)),
    [chosenCode],
  );

  const sections = analytics.data?.sections ?? {};
  const proposalRows = proposals.data?.proposals ?? [];
  const currentPolicyVersion = policy.data?.policy_version ?? "";

  const refreshAll = () => {
    analytics.reload();
    runs.reload();
    policy.reload();
    proposals.reload();
    suggestions.reload();
  };

  return (
    <div className="space-y-4">
      <Panel
        title="Research intelligence: local analytics and evaluation"
        subtitle="Agent performance is measured from records on this machine only. No telemetry leaves the workstation; the OTel export is a local download."
        actions={<Button onClick={refreshAll}>refresh</Button>}
      >
        {analytics.error && <ErrorState error={analytics.error} retry={analytics.reload} />}
        {analytics.loading && !analytics.data && <Loading />}
        {analytics.data && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <Pill tone={analytics.data.scope.local_only ? "ok" : "bad"}>local only</Pill>
              <Pill tone={analytics.data.scope.telemetry_sent ? "bad" : "ok"}>
                telemetry {analytics.data.scope.telemetry_sent ? "sent" : "not sent"}
              </Pill>
              <span className="ml-auto text-[11.5px] text-ink-faint">
                generated {formatTime(analytics.data.generated_at)}
              </span>
            </div>
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {Object.entries(sections).map(([name, value]) => (
                <div key={name} className="surface p-3">
                  <p className="label-caps">{name.replace(/_/g, " ")}</p>
                  <div className="mt-2">
                    <SectionBody value={value} />
                  </div>
                </div>
              ))}
            </div>
            {analytics.data.label_legend && (
              <KeyValue
                entries={Object.entries(analytics.data.label_legend).map(([key, entry]) => [key, entry])}
              />
            )}
            <div>
              <ActionButton
                label="download sanitised OTel JSON"
                title="local-only export of spans; no prompt, manuscript or note text is included"
                run={async () => {
                  const payload = await api.intelligence.otel();
                  saveText("lexresearch-otel-local.json", JSON.stringify(payload, null, 2), "application/json");
                  return { status: "downloaded", note: "saved to your downloads folder; nothing was transmitted" };
                }}
              />
            </div>
            <Assurance items={[analytics.data.note]} />
          </div>
        )}
      </Panel>

      <Panel
        title="Offline evaluation suite"
        subtitle="A deterministic, offline benchmark of the platform's own rules: no network, no model call, no spend. Every run is stored with its policy version."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              tone="primary"
              label="run offline evaluation"
              onDone={() => runs.reload()}
              run={() => api.intelligence.runEvaluation({ suite: "core", actor: actor.name || "evaluation_harness" })}
            />
            <Button onClick={() => runs.reload()}>refresh</Button>
          </div>
        }
      >
        {runs.error && <ErrorState error={runs.error} retry={runs.reload} />}
        {runs.loading && !runs.data && <Loading />}
        {runs.data && (
          <>
            <DataTable
              rows={runRows}
              rowKey={(row) => String(row.code ?? row.id ?? "")}
              dense
              empty="no offline evaluation run has been stored yet"
              columns={[
                { key: "code", label: "run", render: (row) => <code className="text-slate">{row.code}</code> },
                { key: "status", label: "status", render: (row) => <Pill tone={String(row.status).toUpperCase() === "COMPLETED" ? "ok" : "bad"}>{String(row.status ?? "").toLowerCase()}</Pill> },
                { key: "total", label: "passed", align: "right", render: (row) => `${row.passed ?? 0}/${row.total ?? 0}` },
                { key: "score", label: "score", align: "right", render: (row) => `${Math.round(Number(row.score ?? 0) * 100)}%` },
                { key: "policy", label: "policy version", render: (row) => <code className="text-[11.5px] text-ink-faint">{row.policy_version || "—"}</code> },
                { key: "by", label: "created by", render: (row) => row.created_by || "—" },
                {
                  key: "detail",
                  label: "detail",
                  align: "right",
                  render: (row) => (
                    <Button onClick={() => setDetailCode(String(row.code ?? ""))} title="read the per-task results">
                      inspect
                    </Button>
                  ),
                },
                { key: "when", label: "finished", align: "right", render: (row) => formatTime(String(row.finished_at ?? row.created_at ?? "")) },
              ]}
            />
            <Assurance items={[runs.data.note]} />
            {chosenCode && (
              <div className="mt-3 border-t border-rule pt-3">
                <p className="label-caps">run detail · {chosenCode}</p>
                {detail.error && <ErrorState error={detail.error} retry={detail.reload} />}
                {detail.loading && !detail.data && <Loading />}
                {detail.data?.run && (
                  <>
                    <KeyValue
                      entries={[
                        ["suite", `${detail.data.run.suite ?? "—"} / ${detail.data.run.suite_version ?? "—"}`],
                        ["environment", shown(detail.data.run.environment)],
                        ["metrics", shown(detail.data.run.metrics)],
                      ]}
                    />
                    <div className="mt-2">
                      <DataTable
                        rows={detail.data.run.results ?? []}
                        rowKey={(row) => row.id}
                        dense
                        columns={[
                          { key: "id", label: "task", render: (row) => <code className="text-[12px] text-slate">{row.id}</code> },
                          { key: "description", label: "what it checks", render: (row) => row.description || "—" },
                          {
                            key: "passed",
                            label: "result",
                            render: (row) => (
                              <Pill tone={row.passed ? "ok" : "bad"}>{row.passed ? "passed" : "failed"}</Pill>
                            ),
                          },
                          { key: "error", label: "error", render: (row) => <span className="text-[12px] text-oxblood">{row.error || "—"}</span> },
                          { key: "ms", label: "ms", align: "right", render: (row) => String(row.duration_ms ?? "—") },
                        ]}
                      />
                    </div>
                  </>
                )}
              </div>
            )}
          </>
        )}
      </Panel>

      <Panel
        title="Governed continuous improvement"
        subtitle="The deterministic rubrics are frozen. A change is proposed against a completed evaluation run, and only a named human can approve or reject it; approval never rewrites frozen code at runtime."
        actions={<Button onClick={() => { policy.reload(); proposals.reload(); }}>refresh</Button>}
      >
        {policy.error && <ErrorState error={policy.error} retry={policy.reload} />}
        {policy.loading && !policy.data && <Loading />}
        {policy.data && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <Pill tone="info">policy {policy.data.policy_version}</Pill>
              <span className="text-ink-faint">
                evaluation required for: {(policy.data.evaluation_required_kinds ?? []).join(", ") || "none"}
              </span>
            </div>
            <div className="surface p-3">
              <p className="label-caps">frozen policy snapshot</p>
              <div className="mt-2">
                <SectionBody value={policy.data.snapshot} />
              </div>
            </div>
            <div className="surface p-3">
              <p className="label-caps">propose a change</p>
              <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <label className="block text-[12.5px]">
                  <span className="label-caps">kind</span>
                  <select
                    value={kind}
                    onChange={(event) => setKind(event.target.value)}
                    className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px]"
                  >
                    {(policy.data.change_kinds ?? []).map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </select>
                </label>
                <TextField label="title" value={title} onChange={setTitle} placeholder="what would change" />
                <TextField label="current version" value={currentVersion} onChange={setCurrentVersion} placeholder={currentPolicyVersion || "current"} />
                <TextField label="proposed version" value={proposedVersion} onChange={setProposedVersion} placeholder="e.g. rubric-2" />
                <label className="block text-[12.5px]">
                  <span className="label-caps">evaluation run (required for rubric, venue and verification changes)</span>
                  <select
                    value={evaluationRunId}
                    onChange={(event) => setEvaluationRunId(event.target.value)}
                    className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px]"
                  >
                    <option value="">none selected</option>
                    {completedRuns.map((run) => (
                      <option key={String(run.id)} value={String(run.id)}>
                        {run.code} — {run.passed}/{run.total} passed
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="mt-2 grid grid-cols-1 gap-3 lg:grid-cols-2">
                <TextArea label="rationale" value={rationale} onChange={setRationale} rows={2} placeholder="why this change is worth making" />
                <TextArea label="diff (JSON object, optional)" value={diffText} onChange={setDiffText} rows={2} placeholder='{"profile_fit": 0.15}' />
              </div>
              <div className="mt-2">
                <ActionButton
                  tone="primary"
                  label="submit proposal"
                  disabled={!title.trim() || !proposedVersion.trim()}
                  onDone={() => {
                    proposals.reload();
                    setTitle("");
                    setRationale("");
                    setProposedVersion("");
                    setDiffText("");
                  }}
                  run={() => {
                    let diff: Record<string, unknown> = {};
                    if (diffText.trim()) {
                      let parsed: unknown;
                      try {
                        parsed = JSON.parse(diffText);
                      } catch (exc) {
                        throw new Error(`diff is not valid JSON: ${exc instanceof Error ? exc.message : String(exc)}`);
                      }
                      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
                        throw new Error("diff must be a JSON object");
                      }
                      diff = parsed as Record<string, unknown>;
                    }
                    return api.intelligence.propose({
                      kind,
                      title,
                      rationale,
                      current_version: currentVersion || currentPolicyVersion,
                      proposed_version: proposedVersion,
                      diff,
                      evaluation_run_id: evaluationRunId ? Number(evaluationRunId) : null,
                      proposed_by: actor.name || "simplification_agent",
                    });
                  }}
                />
              </div>
            </div>

            <div>
              <p className="label-caps">proposals</p>
              {proposals.error && <ErrorState error={proposals.error} retry={proposals.reload} />}
              {proposalRows.length === 0 ? (
                <EmptyState>no governed change has been proposed yet</EmptyState>
              ) : (
                <div className="mt-1 space-y-2.5">
                  <div className="max-w-[60ch]">
                    <TextField label="note stored with an approve or reject" value={changeNote} onChange={setChangeNote} />
                  </div>
                  {proposalRows.map((row: ChangeProposalRow) => (
                    <div key={String(row.id ?? row.code)} className="surface p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <code className="text-[12px] text-slate">{row.code}</code>
                        <Pill tone={row.status === "APPROVED" ? "ok" : row.status === "REJECTED" ? "bad" : "warn"}>
                          {String(row.status).toLowerCase()}
                        </Pill>
                        <Pill tone="machine">{row.kind}</Pill>
                        <span className="text-[13px]">{row.title}</span>
                        <span className="text-[11.5px] text-ink-faint">
                          {row.current_version || "—"} → {row.proposed_version || "—"}
                        </span>
                        <span className="ml-auto text-[11.5px] text-ink-faint">{formatTime(row.created_at)}</span>
                      </div>
                      {row.rationale && <p className="mt-1 text-[12px] text-ink-soft">{row.rationale}</p>}
                      <p className="mt-1 text-[11.5px] text-ink-faint">
                        applied at runtime: {row.applied_at_runtime ? "yes" : "no"}
                        {row.evaluation_run_id ? ` · evaluation run #${row.evaluation_run_id}` : " · no evaluation run"}
                      </p>
                      {row.status === "PROPOSED" ? (
                        <div className="mt-2 flex flex-wrap gap-2">
                          <ActionButton
                            tone="primary"
                            humanOnly
                            label="approve"
                            onDone={() => proposals.reload()}
                            run={() =>
                              api.intelligence.decideProposal(row.id ?? row.code ?? "", {
                                approve: true,
                                actor: actor.name,
                                note: changeNote,
                              })
                            }
                          />
                          <ActionButton
                            tone="danger"
                            humanOnly
                            label="reject"
                            onDone={() => proposals.reload()}
                            run={() =>
                              api.intelligence.decideProposal(row.id ?? row.code ?? "", {
                                approve: false,
                                actor: actor.name,
                                note: changeNote,
                              })
                            }
                          />
                        </div>
                      ) : (
                        <p className="mt-1 text-[12px] text-ink-faint">
                          decided by {row.approved_by || row.decided_by || "—"}
                          {row.decision_note ? ` · ${row.decision_note}` : ""}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
            <Assurance items={[policy.data.note]} />
          </div>
        )}
      </Panel>

      <Panel
        title="Preference suggestions across projects"
        subtitle="Proposals derived from explicit feedback. Only a named human can apply or dismiss one; applying goes through the versioned profile write path."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              label="derive suggestions"
              onDone={() => suggestions.reload()}
              run={() => api.profile.deriveSuggestions({ persist: true })}
            />
            <Button onClick={() => suggestions.reload()}>refresh</Button>
          </div>
        }
      >
        {suggestions.error && <ErrorState error={suggestions.error} retry={suggestions.reload} />}
        {suggestions.loading && !suggestions.data && <Loading />}
        {(suggestions.data?.suggestions ?? []).length === 0 ? (
          <EmptyState>no preference proposals yet — record several explicit signals on one area first</EmptyState>
        ) : (
          <div className="space-y-2.5">
            <div className="max-w-[60ch]">
              <TextField label="note stored with an apply or dismiss" value={suggestionNote} onChange={setSuggestionNote} />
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
                    {shown(row.current_value)} → {shown(row.proposed_value)}
                  </span>
                  <span className="ml-auto text-[11.5px] text-ink-faint">
                    {row.sample_size ?? 0} signals · {formatTime(row.created_at)}
                  </span>
                </div>
                {row.rationale && <p className="mt-1 text-[12px] text-ink-soft">{row.rationale}</p>}
                {row.status === "PROPOSED" && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <ActionButton
                      tone="primary"
                      humanOnly
                      label="approve and apply to profile"
                      onDone={() => suggestions.reload()}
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
