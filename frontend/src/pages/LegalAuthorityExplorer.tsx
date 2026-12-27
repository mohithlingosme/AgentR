/**
 * Legal authority explorer: as-of snapshots and contrary-authority reports.
 *
 * A snapshot keeps the in-force state honest: commencement is never inferred from enactment, so a
 * missing commencement date stays UNKNOWN. Contrary authority is recorded as a first-class report.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Panel,
  StatePill,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, useAction } from "@/pages/growthShared";

export function LegalAuthorityExplorer() {
  const snapshots = useApi<Record<string, unknown>>(() => api.growth.snapshots(), []);
  const createSnapshot = useAction();
  const contrary = useAction();

  const [instrumentTitle, setInstrumentTitle] = useState("");
  const [provisionRef, setProvisionRef] = useState("");
  const [asOfDate, setAsOfDate] = useState("2025-06-01");
  const [enactmentDate, setEnactmentDate] = useState("2025-01-01");
  const [commencementDate, setCommencementDate] = useState("");
  const [commencementSource, setCommencementSource] = useState("");
  const [lookupId, setLookupId] = useState("");

  const [ident, setIdent] = useState("");
  const [proposition, setProposition] = useState("");
  const [citation, setCitation] = useState("");
  const [treatment, setTreatment] = useState("CONTRARY");
  const [stance, setStance] = useState("CONTRARY");

  const project = ident.trim();
  const snapshotLookup = useApi<Record<string, unknown>>(
    () => (lookupId.trim() ? api.growth.snapshot(lookupId.trim()) : Promise.resolve(null)),
    [lookupId],
  );
  const contraryReports = useApi<Record<string, unknown>>(
    () => (project ? api.growth.contraryReports(project) : Promise.resolve(null)),
    [project],
  );

  const submitSnapshot = async () => {
    const value = await createSnapshot.run(() =>
      api.growth.createSnapshot({
        actor: actorName(),
        instrument_title: instrumentTitle,
        provision_ref: provisionRef,
        as_of_date: asOfDate,
        enactment_date: enactmentDate || null,
        commencement_date: commencementDate || null,
        commencement_source: commencementSource,
      }),
    );
    if (value && typeof value === "object") {
      const id = (value as Record<string, unknown>).id;
      if (id !== undefined) setLookupId(String(id));
      snapshots.reload();
    }
  };

  const submitContrary = async () => {
    const value = await contrary.run(() =>
      api.growth.createContraryReport(project, {
        actor: actorName(),
        proposition,
        authorities: [{ citation, treatment: treatment.trim().toUpperCase(), stance: stance.trim().toUpperCase() }],
      }),
    );
    if (value) contraryReports.reload();
  };

  const snapshotRows = firstRows(snapshots.data, "snapshots", "items");
  const reportRows = firstRows(contraryReports.data, "reports", "contrary_reports", "items");
  const created = (createSnapshot.result ?? null) as Record<string, unknown> | null;
  const looked = snapshotLookup.data ?? null;

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Research Intelligence"
        title="Legal authority explorer"
        lede="Point-in-time legal snapshots with honest commencement states, and contrary-authority reports that sit beside the argument rather than under the rug."
        actions={<Button onClick={() => snapshots.reload()}>refresh</Button>}
      />

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Create an as-of snapshot"
          subtitle="Commencement is never inferred from the enactment date. Leave it blank when unknown and the state stays UNKNOWN."
        >
          <div className="space-y-3">
            <TextField label="instrument title" value={instrumentTitle} onChange={setInstrumentTitle} placeholder="Example Act 2025" />
            <TextField label="provision reference" value={provisionRef} onChange={setProvisionRef} placeholder="s 66D" />
            <div className="grid gap-3 sm:grid-cols-2">
              <TextField label="as-of date" value={asOfDate} onChange={setAsOfDate} placeholder="YYYY-MM-DD" />
              <TextField label="enactment date" value={enactmentDate} onChange={setEnactmentDate} placeholder="YYYY-MM-DD" />
              <TextField label="commencement date" value={commencementDate} onChange={setCommencementDate} placeholder="leave blank if unknown" />
              <TextField label="commencement source" value={commencementSource} onChange={setCommencementSource} placeholder="notification citation" />
            </div>
            <Button tone="primary" onClick={submitSnapshot} disabled={createSnapshot.busy || !instrumentTitle.trim() || !asOfDate.trim()}>
              create snapshot
            </Button>
            <ActionFeedback action={createSnapshot} max={1400} />
            {created && (
              <p className="text-[12.5px] text-ink-soft">
                in-force state: <StatePill state={String(created.in_force_state ?? "UNKNOWN")} />
              </p>
            )}
          </div>
        </Panel>

        <Panel title="Look up a snapshot" subtitle="Read a stored snapshot by id, including repeal and savings notes.">
          <div className="space-y-3">
            <TextField label="snapshot id" value={lookupId} onChange={setLookupId} placeholder="1" />
            {snapshotLookup.error && <ErrorState error={snapshotLookup.error} retry={snapshotLookup.reload} />}
            {lookupId.trim() && snapshotLookup.loading && <Loading />}
            {looked && <AutoTable rows={[looked]} maxColumns={8} />}
          </div>
        </Panel>
      </div>

      <Panel title="Stored snapshots" subtitle="Newest first.">
        {snapshots.error && <ErrorState error={snapshots.error} retry={snapshots.reload} />}
        {snapshots.data && <AutoTable rows={snapshotRows} maxColumns={7} empty="no snapshots recorded yet" />}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Contrary-authority report"
          subtitle="Records a proposition and the authorities that cut against it. Attached to an existing project."
        >
          <div className="space-y-3">
            <TextField label="project code" value={ident} onChange={setIdent} placeholder="PRJ-…" />
            <TextArea label="proposition" value={proposition} onChange={setProposition} rows={2} placeholder="Section 66D applies to AI-generated voice clones" />
            <TextField label="authority citation" value={citation} onChange={setCitation} placeholder="X v Y (2024)" />
            <div className="grid gap-3 sm:grid-cols-2">
              <TextField label="treatment" value={treatment} onChange={setTreatment} hint="CONTRARY, DISTINGUISHED, OVERRULED, …" />
              <TextField label="stance" value={stance} onChange={setStance} />
            </div>
            <Button onClick={submitContrary} disabled={contrary.busy || !project || !proposition.trim() || !citation.trim()}>
              record contrary report
            </Button>
            <ActionFeedback action={contrary} max={1400} />
          </div>
        </Panel>

        <Panel title="Reports for this project" subtitle="First-class contrary authority, listed with each report's state.">
          {!project && <p className="text-[13px] text-ink-faint">Enter a project code to read its reports.</p>}
          {contraryReports.error && <ErrorState error={contraryReports.error} retry={contraryReports.reload} />}
          {project && contraryReports.data && (
            <AutoTable rows={reportRows} maxColumns={6} empty="no contrary reports for this project yet" />
          )}
        </Panel>
      </div>
    </div>
  );
}
