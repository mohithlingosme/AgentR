/**
 * Source access centre: SARRE rights, the ten-step waterfall and the external tool register.
 *
 * Rights start UNKNOWN and remain blocked until a person records an explicit decision. Dimensions
 * are independent — allowing `process` never implies `tdm`, and no bypass technique is offered.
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
import { ActionFeedback, PageHeading, actorName, firstRows, rowsOf, useAction } from "@/pages/growthShared";

const DIMENSIONS = ["read", "retrieve", "process", "tdm", "retain", "export"];

export function SourceAccessCentre() {
  const waterfall = useApi<Record<string, unknown>>(() => api.growth.waterfall(), []);
  const cases = useApi<Record<string, unknown>>(() => api.growth.accessCases(), []);
  const tools = useApi<Record<string, unknown>>(() => api.growth.researchTools(), []);
  const runs = useApi<Record<string, unknown>>(() => api.growth.toolRuns(), []);

  const createCase = useAction();
  const recordRights = useAction();
  const enforce = useAction();
  const attempt = useAction();
  const methodCheck = useAction();
  const snapshot = useAction();

  const [title, setTitle] = useState("");
  const [identifier, setIdentifier] = useState("");
  const [importance, setImportance] = useState("CRITICAL");
  const [neededFor, setNeededFor] = useState("");
  const [caseId, setCaseId] = useState("");
  const [versionKind, setVersionKind] = useState("OFFICIAL_LEGAL");
  const [rightsText, setRightsText] = useState('{"read": "ALLOWED", "retrieve": "ALLOWED", "process": "ALLOWED"}');
  const [rightsError, setRightsError] = useState<string | null>(null);
  const [action, setAction] = useState("extract_text");
  const [step, setStep] = useState("1");
  const [method, setMethod] = useState("official website");
  const [outcome, setOutcome] = useState("SUCCESS");
  const [toolId, setToolId] = useState("sider_scholar");
  const [toolMethod, setToolMethod] = useState("search");

  const refresh = () => {
    cases.reload();
    tools.reload();
    runs.reload();
  };

  const submitCase = async () => {
    const value = await createCase.run(() =>
      api.growth.createAccessCase({
        actor: actorName(),
        title,
        identifier,
        importance,
        needed_for: neededFor,
      }),
    );
    if (value && typeof value === "object") {
      const created = value as Record<string, unknown>;
      if (created.id !== undefined) setCaseId(String(created.id));
      setTitle("");
      setIdentifier("");
      setNeededFor("");
      refresh();
    }
  };

  const submitRights = async () => {
    setRightsError(null);
    let rights: unknown;
    try {
      rights = JSON.parse(rightsText);
    } catch {
      setRightsError("rights must be a JSON object mapping the six dimensions (read, retrieve, process, tdm, retain, export) to ALLOWED, NOT_ALLOWED, CONDITIONAL or UNKNOWN");
      return;
    }
    if (!rights || typeof rights !== "object" || Array.isArray(rights)) {
      setRightsError("rights must be a JSON object");
      return;
    }
    const value = await recordRights.run(() =>
      api.growth.recordRights(caseId.trim(), {
        actor: actorName(),
        version_kind: versionKind.trim().toUpperCase(),
        rights,
      }),
    );
    if (value) refresh();
  };

  const submitEnforce = async () => {
    await enforce.run(() => api.growth.enforceAccess(caseId.trim(), { action }));
  };

  const submitAttempt = async () => {
    const value = await attempt.run(() =>
      api.growth.recordAttempt(caseId.trim(), {
        actor: actorName(),
        step: Number(step) || 1,
        method,
        outcome: outcome.trim().toUpperCase(),
      }),
    );
    if (value) refresh();
  };

  const submitMethodCheck = async () => {
    await methodCheck.run(() => api.growth.toolMethodCheck(toolId.trim(), { method: toolMethod }));
  };

  const caseRows = firstRows(cases.data, "cases", "items");
  const toolRows = rowsOf(tools.data, "tools");
  const runRows = firstRows(runs.data, "runs", "items");
  const waterfallSteps = rowsOf(waterfall.data, "waterfall");
  const enforcement = rowsOf(waterfall.data, "enforcement_matrix");
  const bypass = rowsOf(waterfall.data, "forbidden_bypass_techniques");

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Research Intelligence"
        title="Source access centre"
        lede="SARRE tracks six independent rights dimensions per source version. UNKNOWN blocks the action; nothing here implies a right the record does not grant, and no bypass is offered."
        actions={<Button onClick={() => { waterfall.reload(); refresh(); }}>refresh</Button>}
      />

      <Panel
        title="Rights and enforcement policy"
        subtitle={String((waterfall.data?.policy as string) ?? "Six dimensions, ten waterfall steps, twelve source statuses.")}
      >
        {waterfall.error && <ErrorState error={waterfall.error} retry={waterfall.reload} />}
        {waterfall.loading && !waterfall.data && <Loading />}
        {waterfall.data && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              {DIMENSIONS.map((dim) => <Pill key={dim} tone="info">{dim}</Pill>)}
            </div>
            <div className="grid gap-6 xl:grid-cols-2">
              <div className="xl:col-span-2">
                <h3 className="label-caps mb-2">ten-step access waterfall</h3>
                <AutoTable rows={waterfallSteps} maxColumns={4} empty="waterfall not declared" />
              </div>
              <div>
                <h3 className="label-caps mb-2">action → dimension enforcement</h3>
                <AutoTable rows={enforcement} maxColumns={4} empty="no enforcement rows" />
              </div>
              <div>
                <h3 className="label-caps mb-2">forbidden bypass techniques</h3>
                {bypass.length ? (
                  <ul className="space-y-1 text-[12.5px]">
                    {bypass.map((b, i) => (
                      <li key={i}>{String(b.technique ?? b.name ?? JSON.stringify(b))}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-[12px] text-ink-soft">none recorded</p>
                )}
              </div>
            </div>
          </div>
        )}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Register a source access case"
          subtitle="A new case starts with every right UNKNOWN, so every action is refused until a person records the rights."
        >
          <div className="space-y-3">
            <TextField label="title" value={title} onChange={setTitle} placeholder="Karnataka HC judgment on deepfakes" />
            <TextField label="identifier" value={identifier} onChange={setIdentifier} placeholder="doi / citation / URL" />
            <TextField label="importance" value={importance} onChange={setImportance} hint="CRITICAL, HIGH or CONTEXTUAL" />
            <TextField label="needed for" value={neededFor} onChange={setNeededFor} />
            <Button tone="primary" onClick={submitCase} disabled={createCase.busy || !title.trim()}>
              create case
            </Button>
            <ActionFeedback action={createCase} max={1200} />
          </div>
        </Panel>

        <Panel
          title="Record rights and enforce at the action point"
          subtitle="Rights are recorded per version kind. An action the rights do not allow is refused with rights_refused."
        >
          <div className="space-y-3">
            <TextField label="case id" value={caseId} onChange={setCaseId} placeholder="1" />
            <TextField label="version kind" value={versionKind} onChange={setVersionKind} hint="e.g. OFFICIAL_LEGAL, VERSION_OF_RECORD, ACCEPTED_MANUSCRIPT" />
            <TextArea label="rights (JSON)" value={rightsText} onChange={setRightsText} rows={3} />
            {rightsError && <ErrorState error={new Error(rightsError)} />}
            <div className="flex flex-wrap gap-2">
              <Button onClick={submitRights} disabled={recordRights.busy || !caseId.trim()}>record rights</Button>
            </div>
            <ActionFeedback action={recordRights} max={1200} />
            <div className="border-t border-rule pt-3">
              <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-[220px] flex-1">
                  <TextField label="action" value={action} onChange={setAction} hint="extract_text, tdm_analysis, export_document, quote, …" />
                </div>
                <Button onClick={submitEnforce} disabled={enforce.busy || !caseId.trim()}>check / enforce</Button>
              </div>
              <div className="mt-2">
                <ActionFeedback action={enforce} max={1000} />
              </div>
            </div>
          </div>
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Access cases" subtitle="Every case with its status and version kinds.">
          {cases.error && <ErrorState error={cases.error} retry={cases.reload} />}
          {cases.data && <AutoTable rows={caseRows} maxColumns={7} empty="no access cases yet" />}
        </Panel>
        <Panel title="Record an access attempt" subtitle="Each step of the waterfall is logged; forbidden bypass techniques are refused by the backend.">
          <div className="space-y-3">
            <TextField label="case id" value={caseId} onChange={setCaseId} placeholder="1" />
            <TextField label="step (1–10)" value={step} onChange={setStep} />
            <TextField label="method" value={method} onChange={setMethod} />
            <TextField label="outcome" value={outcome} onChange={setOutcome} hint="SUCCESS, NOT_AVAILABLE, BLOCKED, …" />
            <Button onClick={submitAttempt} disabled={attempt.busy || !caseId.trim()}>record attempt</Button>
            <ActionFeedback action={attempt} max={1200} />
          </div>
        </Panel>
      </div>

      <Panel
        title="External research tool register"
        subtitle="Adapters declare their real status. Sider Scholar is UNAVAILABLE_NOT_VERIFIED; Zotero is loopback-only; vendor legal databases are user-mediated."
      >
        {tools.error && <ErrorState error={tools.error} retry={tools.reload} />}
        {tools.loading && !tools.data && <Loading />}
        {tools.data && <AutoTable rows={toolRows} maxColumns={8} empty="no tools registered" />}
        <div className="mt-4 grid gap-3 lg:grid-cols-2">
          <div className="space-y-2">
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-[180px] flex-1">
                <TextField label="tool id" value={toolId} onChange={setToolId} />
              </div>
              <div className="min-w-[180px] flex-1">
                <TextField label="method" value={toolMethod} onChange={setToolMethod} hint="e.g. search, export, local_api" />
              </div>
              <Button onClick={submitMethodCheck} disabled={methodCheck.busy}>method check</Button>
              <Button onClick={() => snapshot.run(() => api.growth.capabilitySnapshot())} disabled={snapshot.busy}>
                capability snapshot
              </Button>
            </div>
            <ActionFeedback action={methodCheck} max={900} />
            <ActionFeedback action={snapshot} max={600} />
          </div>
          <div>
            <h3 className="label-caps mb-2">tool run log</h3>
            <AutoTable rows={runRows} maxColumns={6} empty="no tool runs recorded" />
          </div>
        </div>
      </Panel>
    </div>
  );
}
