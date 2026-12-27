/**
 * Opportunity centre: the three intake engines and the Opportunity Register.
 *
 * Engine A discovers from the saved profile version; Engine B registers externally found calls by
 * identifier; Engine C registers a researcher's own topic. None of them creates a project — a
 * candidate becomes a project only after an assessment and a named human's commit.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Panel,
  Pill,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, useAction } from "@/pages/growthShared";

const TYPES = "RESEARCH_TOPIC, CFP, CONFERENCE, GRANT, CONSULTANCY, FELLOWSHIP, PUBLICATION_CALL";

export function OpportunityCentre() {
  const opportunities = useApi<Record<string, unknown>>(() => api.growth.opportunities(), []);
  const candidates = useApi<Record<string, unknown>>(() => api.growth.candidates(), []);
  const runs = useApi<Record<string, unknown>>(() => api.growth.discoveryRuns(), []);

  const discovery = useAction();
  const external = useAction();
  const intake = useAction();
  const decision = useAction();
  const commit = useAction();

  const [externalText, setExternalText] = useState(
    '[{"title": "Call for papers on AI regulation", "url": "https://example.org/cfp", "identifier": "doi:10.1000/example"}]',
  );
  const [externalError, setExternalError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [oppType, setOppType] = useState("RESEARCH_TOPIC");
  const [candidateId, setCandidateId] = useState("");
  const [verdict, setVerdict] = useState("QUALIFY");
  const [reason, setReason] = useState("");
  const [confirmTitle, setConfirmTitle] = useState("");
  const [commitNote, setCommitNote] = useState("");

  const refresh = () => {
    opportunities.reload();
    candidates.reload();
    runs.reload();
  };

  const runDiscovery = async () => {
    const value = await discovery.run(() => api.growth.discover({ actor: actorName() }));
    if (value) refresh();
  };

  const importExternal = async () => {
    setExternalError(null);
    let items: unknown;
    try {
      items = JSON.parse(externalText);
    } catch {
      setExternalError("the payload must be a JSON list of items");
      return;
    }
    if (!Array.isArray(items)) {
      setExternalError("the payload must be a JSON list of items");
      return;
    }
    const value = await external.run(() =>
      api.growth.externalOpportunity({ actor: actorName(), items }),
    );
    if (value) refresh();
  };

  const registerIntake = async () => {
    const value = await intake.run(() =>
      api.growth.intakeOpportunity({
        actor: actorName(),
        title,
        description,
        opportunity_type: oppType.trim().toUpperCase(),
      }),
    );
    if (value) {
      setTitle("");
      setDescription("");
      refresh();
    }
  };

  const recordDecision = async () => {
    const value = await decision.run(() =>
      api.growth.decideCandidate(candidateId.trim(), {
        actor: actorName(),
        decision: verdict.trim().toUpperCase(),
        reason,
      }),
    );
    if (value) refresh();
  };

  const commitCandidate = async () => {
    const value = await commit.run(() =>
      api.growth.commitCandidate(candidateId.trim(), {
        actor: actorName(),
        confirm_title: confirmTitle,
        note: commitNote,
      }),
    );
    if (value) {
      setConfirmTitle("");
      setCommitNote("");
      refresh();
    }
  };

  const oppRows = firstRows(opportunities.data, "opportunities", "items");
  const candRows = firstRows(candidates.data, "candidates", "items");
  const runRows = firstRows(runs.data, "runs", "discovery_runs", "items");

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Opportunities"
        title="Opportunity centre"
        lede="Discovery, external import and user intake all land in one register. A candidate is not a project: it needs an assessment and a named human's commit."
        actions={<Button onClick={refresh}>refresh</Button>}
      />

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel
          title="Engine A · profile discovery"
          subtitle="Runs against the latest immutable ResearchProfileVersion. Nothing is spent when paid APIs are off."
        >
          <div className="space-y-3">
            <Button tone="primary" onClick={runDiscovery} disabled={discovery.busy}>
              run discovery
            </Button>
            <ActionFeedback action={discovery} />
          </div>
        </Panel>

        <Panel
          title="Engine B · external calls"
          subtitle="CFPs, conferences, grants and consultancies found elsewhere. Items without an identifier are refused rather than guessed."
        >
          <div className="space-y-3">
            <TextArea label="items (JSON list)" value={externalText} onChange={setExternalText} rows={4} />
            {externalError && <ErrorState error={new Error(externalError)} />}
            <Button onClick={importExternal} disabled={external.busy}>
              register external items
            </Button>
            <ActionFeedback action={external} />
          </div>
        </Panel>

        <Panel
          title="Engine C · user-initiated intake"
          subtitle="Your own topic or call. Registers an opportunity and a candidate; creates no project."
        >
          <div className="space-y-3">
            <TextField label="title" value={title} onChange={setTitle} placeholder="Deepfake liability under the IT Act" />
            <TextField
              label="opportunity type"
              value={oppType}
              onChange={setOppType}
              hint={`one of: ${TYPES}`}
            />
            <TextArea label="description" value={description} onChange={setDescription} rows={2} />
            <Button tone="primary" onClick={registerIntake} disabled={intake.busy || !title.trim()}>
              register intake
            </Button>
            <ActionFeedback action={intake} />
          </div>
        </Panel>
      </div>

      <Panel
        title="Opportunity register"
        subtitle="Every opportunity from all three engines, newest first."
        actions={<Pill tone="neutral">{oppRows.length} recorded</Pill>}
      >
        {opportunities.error && <ErrorState error={opportunities.error} retry={opportunities.reload} />}
        {opportunities.loading && !opportunities.data && <Loading />}
        {opportunities.data && (
          <AutoTable
            rows={oppRows}
            maxColumns={7}
            empty="no opportunities yet — run discovery or register an intake"
          />
        )}
      </Panel>

      <Panel
        title="Candidates"
        subtitle="Each candidate carries the engine that proposed it and its decision state."
        actions={<Pill tone="neutral">{candRows.length} recorded</Pill>}
      >
        {candidates.error && <ErrorState error={candidates.error} retry={candidates.reload} />}
        {candidates.loading && !candidates.data && <Loading />}
        {candidates.data && <AutoTable rows={candRows} maxColumns={7} empty="no candidates yet" />}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Human qualification decision"
          subtitle="A named person qualifies or declines a candidate. A machine actor is refused with 403."
        >
          <div className="space-y-3">
            <TextField label="candidate id" value={candidateId} onChange={setCandidateId} placeholder="1" />
            <TextField label="decision" value={verdict} onChange={setVerdict} hint="QUALIFY or DECLINE" />
            <TextField label="reason" value={reason} onChange={setReason} />
            <Button onClick={recordDecision} disabled={decision.busy || !candidateId.trim()}>
              record decision
            </Button>
            <ActionFeedback action={decision} />
          </div>
        </Panel>

        <Panel
          title="Human topic approval · commit to project"
          subtitle="Needs a passing, human-reviewed assessment above the thresholds. Type the candidate's exact title to confirm; the backend refuses a mismatch or a machine actor."
        >
          <div className="space-y-3">
            <TextField label="candidate id" value={candidateId} onChange={setCandidateId} placeholder="1" />
            <TextField label="confirm title" value={confirmTitle} onChange={setConfirmTitle} />
            <TextField label="note" value={commitNote} onChange={setCommitNote} />
            <Button tone="primary" onClick={commitCandidate} disabled={commit.busy || !candidateId.trim() || !confirmTitle}>
              commit to new project
            </Button>
            <ActionFeedback action={commit} />
          </div>
        </Panel>
      </div>

      <Panel title="Discovery runs" subtitle="Each run is pinned to the profile version it read.">
        {runs.error && <ErrorState error={runs.error} retry={runs.reload} />}
        {runs.data && <AutoTable rows={runRows} maxColumns={7} empty="no discovery runs yet" />}
      </Panel>
    </div>
  );
}
