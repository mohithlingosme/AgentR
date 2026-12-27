/**
 * Research cycle console: ARCS charter versions, iterations, change requests and stale outputs.
 *
 * Material charter changes need a named human's approval; when a change is approved the affected
 * outputs are marked stale, never deleted, and only a person may clear a stale mark.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Panel,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, useAction } from "@/pages/growthShared";

const OUTCOMES = "CONTINUE, REFRAME_MINOR, CHANGE_REVIEW_REQUIRED, HOLD_CRITICAL_EVIDENCE, SUFFICIENT_WITH_LIMITATIONS, STOP_NO_GO, COMPLETED";

export function ResearchCycleConsole() {
  const [ident, setIdent] = useState("");
  const project = ident.trim();

  const overview = useApi<Record<string, unknown>>(
    () => (project ? api.growth.controlOverview(project) : Promise.resolve(null)),
    [project],
  );
  const charter = useApi<Record<string, unknown>>(
    () => (project ? api.growth.charter(project) : Promise.resolve(null)),
    [project],
  );
  const iterations = useApi<Record<string, unknown>>(
    () => (project ? api.growth.iterations(project) : Promise.resolve(null)),
    [project],
  );
  const changes = useApi<Record<string, unknown>>(
    () => (project ? api.growth.changeRequests(project) : Promise.resolve(null)),
    [project],
  );
  const stale = useApi<Record<string, unknown>>(
    () => (project ? api.growth.staleOutputs(project) : Promise.resolve(null)),
    [project],
  );

  const approveCharter = useAction();
  const editCharter = useAction();
  const startIteration = useAction();
  const completeIteration = useAction();
  const decideChange = useAction();
  const clearStale = useAction();

  const [versionId, setVersionId] = useState("");
  const [approveNote, setApproveNote] = useState("");
  const [researchQuestion, setResearchQuestion] = useState("");
  const [charterReason, setCharterReason] = useState("");
  const [affectedText, setAffectedText] = useState('[{"output_type": "manuscript_section", "output_ref": "draft-1"}]');
  const [objective, setObjective] = useState("");
  const [iterationId, setIterationId] = useState("");
  const [outcome, setOutcome] = useState("CONTINUE");
  const [outcomeReason, setOutcomeReason] = useState("");
  const [requestId, setRequestId] = useState("");
  const [decision, setDecision] = useState("APPROVED");
  const [decisionNote, setDecisionNote] = useState("");
  const [affectedError, setAffectedError] = useState<string | null>(null);
  const [markId, setMarkId] = useState("");
  const [markNote, setMarkNote] = useState("");

  const refresh = () => {
    overview.reload();
    charter.reload();
    iterations.reload();
    changes.reload();
    stale.reload();
  };

  const parseAffected = (): Record<string, unknown>[] | null => {
    setAffectedError(null);
    try {
      const parsed: unknown = JSON.parse(affectedText || "[]");
      if (!Array.isArray(parsed)) {
        setAffectedError("affected outputs must be a JSON list");
        return null;
      }
      return parsed as Record<string, unknown>[];
    } catch {
      setAffectedError("affected outputs must be valid JSON");
      return null;
    }
  };

  const submitApprove = async () => {
    const value = await approveCharter.run(() =>
      api.growth.approveCharter(versionId.trim(), { actor: actorName(), note: approveNote }),
    );
    if (value) refresh();
  };

  const submitCharterChange = async () => {
    const affected = parseAffected();
    if (affected === null) return;
    const value = await editCharter.run(() =>
      api.growth.updateCharter(project, {
        actor: actorName(),
        fields: { research_question: researchQuestion },
        reason: charterReason,
        affected_outputs: affected,
      }),
    );
    if (value) refresh();
  };

  const submitStartIteration = async () => {
    const value = await startIteration.run(() =>
      api.growth.startIteration(project, { actor: actorName(), objective }),
    );
    if (value) {
      const row = (value as Record<string, unknown>).iteration as Record<string, unknown> | undefined;
      if (row?.id !== undefined) setIterationId(String(row.id));
      setObjective("");
      refresh();
    }
  };

  const submitComplete = async () => {
    const value = await completeIteration.run(() =>
      api.growth.completeIteration(iterationId.trim(), {
        actor: actorName(),
        outcome: outcome.trim().toUpperCase(),
        outcome_reason: outcomeReason,
      }),
    );
    if (value) refresh();
  };

  const submitDecide = async () => {
    const affected = parseAffected();
    if (affected === null) return;
    const value = await decideChange.run(() =>
      api.growth.decideChangeRequest(requestId.trim(), {
        actor: actorName(),
        decision: decision.trim().toUpperCase(),
        note: decisionNote,
        affected_outputs: affected,
      }),
    );
    if (value) refresh();
  };

  const submitClear = async () => {
    const value = await clearStale.run(() =>
      api.growth.clearStaleOutput(markId.trim(), { actor: actorName(), note: markNote }),
    );
    if (value) {
      setMarkId("");
      setMarkNote("");
      refresh();
    }
  };

  const latest = (charter.data?.latest ?? null) as Record<string, unknown> | null;
  const versionRows = firstRows(charter.data, "versions", "charter_versions");
  const iterationRows = firstRows(iterations.data, "iterations", "items");
  const changeRows = firstRows(changes.data, "change_requests", "requests", "items");
  const staleRows = firstRows(stale.data, "stale_outputs", "items");

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Research Intelligence"
        title="Research cycle console"
        lede="Charter versions with a human approval gate, bounded iterations, change requests that mark affected outputs stale without deleting them, and a stop-rule vocabulary on every outcome."
        actions={<Button onClick={refresh} disabled={!project}>refresh</Button>}
      />

      <Panel title="Open a project" subtitle="Enter the project code. Nothing here changes a project until a named human approves it.">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[260px] flex-1">
            <TextField label="project code" value={ident} onChange={setIdent} placeholder="PRJ-…" />
          </div>
          {overview.data && (
            <p className="pb-2 text-[12.5px] text-ink-soft">
              active stale outputs: <strong>{String(overview.data.active_stale_count ?? 0)}</strong>
            </p>
          )}
        </div>
        {overview.error && <ErrorState error={overview.error} retry={overview.reload} />}
        {project && overview.loading && !overview.data && <Loading />}
      </Panel>

      {project && (
        <>
          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Current charter" subtitle="The latest Research Charter version for this project.">
              {charter.error && <ErrorState error={charter.error} retry={charter.reload} />}
              {charter.loading && !charter.data && <Loading />}
              {charter.data && (
                <div className="space-y-3">
                  {latest ? <AutoTable rows={[latest]} maxColumns={8} /> : <p className="text-[13px] text-ink-faint">No charter version yet.</p>}
                  {versionRows.length > 0 && (
                    <>
                      <h3 className="label-caps">versions</h3>
                      <AutoTable rows={versionRows} maxColumns={6} />
                    </>
                  )}
                </div>
              )}
            </Panel>

            <Panel
              title="Charter approval gate"
              subtitle="Only a named human may approve a charter version; a machine actor is refused. Approving a material change marks the listed outputs stale."
            >
              <div className="space-y-3">
                <div className="flex flex-wrap items-end gap-2">
                  <div className="min-w-[160px] flex-1">
                    <TextField label="charter version id" value={versionId} onChange={setVersionId} placeholder="1" />
                  </div>
                  <Button onClick={() => latest?.id !== undefined && setVersionId(String(latest.id))} disabled={!latest}>
                    use latest
                  </Button>
                </div>
                <TextField label="note" value={approveNote} onChange={setApproveNote} />
                <Button tone="primary" onClick={submitApprove} disabled={approveCharter.busy || !versionId.trim()}>
                  approve charter version (human)
                </Button>
                <ActionFeedback action={approveCharter} max={1200} />
              </div>
            </Panel>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel
              title="Propose a charter change"
              subtitle="A material field or any non-human edit becomes PENDING_APPROVAL. A research question change is material."
            >
              <div className="space-y-3">
                <TextArea label="research question" value={researchQuestion} onChange={setResearchQuestion} rows={2} placeholder="A materially different question" />
                <TextField label="reason" value={charterReason} onChange={setCharterReason} />
                <TextArea label="affected outputs (JSON list)" value={affectedText} onChange={setAffectedText} rows={2} />
                {affectedError && <ErrorState error={new Error(affectedError)} />}
                <Button onClick={submitCharterChange} disabled={editCharter.busy || !researchQuestion.trim()}>
                  propose change
                </Button>
                <ActionFeedback action={editCharter} max={1400} />
              </div>
            </Panel>

            <Panel title="Start an iteration" subtitle="An iteration records its objective; completing it chooses one of the fixed outcomes.">
              <div className="space-y-3">
                <TextField label="objective" value={objective} onChange={setObjective} placeholder="map statutory provisions" />
                <Button onClick={submitStartIteration} disabled={startIteration.busy || !objective.trim()}>
                  start iteration
                </Button>
                <ActionFeedback action={startIteration} max={1200} />
              </div>
            </Panel>
          </div>

          <Panel title="Iterations" subtitle="Every iteration and its outcome.">
            {iterations.error && <ErrorState error={iterations.error} retry={iterations.reload} />}
            {iterations.data && <AutoTable rows={iterationRows} maxColumns={7} empty="no iterations for this project yet" />}
          </Panel>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Complete an iteration" subtitle="CHANGE_REVIEW_REQUIRED or REFRAME_MINOR raises a change request for a human.">
              <div className="space-y-3">
                <TextField label="iteration id" value={iterationId} onChange={setIterationId} placeholder="1" />
                <TextField label="outcome" value={outcome} onChange={setOutcome} hint={OUTCOMES} />
                <TextField label="outcome reason" value={outcomeReason} onChange={setOutcomeReason} />
                <Button onClick={submitComplete} disabled={completeIteration.busy || !iterationId.trim() || !outcome.trim()}>
                  complete iteration
                </Button>
                <ActionFeedback action={completeIteration} max={1400} />
              </div>
            </Panel>

            <Panel
              title="Decide a change request"
              subtitle="APPROVED marks affected outputs stale; nothing is deleted. Only a named human may decide."
            >
              <div className="space-y-3">
                <TextField label="change request id" value={requestId} onChange={setRequestId} placeholder="1" />
                <TextField label="decision" value={decision} onChange={setDecision} hint="APPROVED or REJECTED" />
                <TextField label="note" value={decisionNote} onChange={setDecisionNote} />
                <Button tone="primary" onClick={submitDecide} disabled={decideChange.busy || !requestId.trim()}>
                  decide change request (human)
                </Button>
                <ActionFeedback action={decideChange} max={1400} />
              </div>
            </Panel>
          </div>

          <Panel title="Change requests" subtitle="Raised by material changes or by an iteration outcome.">
            {changes.error && <ErrorState error={changes.error} retry={changes.reload} />}
            {changes.data && <AutoTable rows={changeRows} maxColumns={7} empty="no change requests for this project" />}
          </Panel>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Stale outputs" subtitle="Marked, never deleted. A person clears a mark once the output is re-checked.">
              {stale.error && <ErrorState error={stale.error} retry={stale.reload} />}
              {stale.data && <AutoTable rows={staleRows} maxColumns={6} empty="no stale outputs" />}
            </Panel>
            <Panel title="Clear a stale mark" subtitle="Human only.">
              <div className="space-y-3">
                <TextField label="stale mark id" value={markId} onChange={setMarkId} placeholder="1" />
                <TextField label="note" value={markNote} onChange={setMarkNote} />
                <Button onClick={submitClear} disabled={clearStale.busy || !markId.trim()}>
                  clear stale mark (human)
                </Button>
                <ActionFeedback action={clearStale} max={1200} />
              </div>
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
