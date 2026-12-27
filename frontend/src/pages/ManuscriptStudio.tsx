/**
 * Manuscript studio: true OOXML footnote maps, venue adaptations and the ten-pass readiness check.
 *
 * Readiness is computed from the review passes and never reaches HUMAN_APPROVED_FINAL here — that
 * state is recorded only when a person approves an assembled package in the Publication centre.
 */
import { useState } from "react";

import { API_PREFIX, api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Metric,
  Panel,
  StatePill,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, useAction } from "@/pages/growthShared";

const SEVERITIES = ["CLEAR", "INFORMATION", "WARNING", "BLOCKING"];
const FALLBACK_PASSES = [
  "legal_correctness", "citation_integrity", "evidence_quality", "literature_coverage", "methodology",
  "originality", "adversarial", "editorial", "ethics_authorship", "rights_confidentiality",
];

export function ManuscriptStudio() {
  const [ident, setIdent] = useState("");
  const project = ident.trim();

  const spec = useApi<Record<string, unknown>>(() => api.growth.publicationSpec(), []);
  const footnoteMaps = useApi<Record<string, unknown>>(
    () => (project ? api.growth.footnoteMaps(project) : Promise.resolve(null)),
    [project],
  );
  const adaptations = useApi<Record<string, unknown>>(
    () => (project ? api.growth.adaptations(project) : Promise.resolve(null)),
    [project],
  );

  const addFootnoteMap = useAction();
  const addAdaptation = useAction();
  const readiness = useAction();

  const [notesText, setNotesText] = useState('[{"marker": 1, "text": "See X v Y (2024)."}]');
  const [notesError, setNotesError] = useState<string | null>(null);
  const [venueName, setVenueName] = useState("");
  const [changesText, setChangesText] = useState('[{"section": "formatting", "change": "venue reference style"}]');
  const [changesError, setChangesError] = useState<string | null>(null);
  const [bodyText, setBodyText] = useState("");
  const [severities, setSeverities] = useState<Record<string, string>>({});

  const passRows = firstRows(spec.data, "review_passes");
  const passes = passRows.length
    ? passRows.map((row) => ({ key: String(row.key), label: String(row.label ?? row.key) }))
    : FALLBACK_PASSES.map((key) => ({ key, label: key }));

  const submitFootnoteMap = async () => {
    setNotesError(null);
    let notes: unknown;
    try {
      notes = JSON.parse(notesText);
    } catch {
      setNotesError("notes must be a JSON list of {marker, text}");
      return;
    }
    if (!Array.isArray(notes)) {
      setNotesError("notes must be a JSON list");
      return;
    }
    const value = await addFootnoteMap.run(() =>
      api.growth.createFootnoteMap(project, { actor: actorName(), notes }),
    );
    if (value) footnoteMaps.reload();
  };

  const submitAdaptation = async () => {
    setChangesError(null);
    let changes: unknown;
    try {
      changes = JSON.parse(changesText);
    } catch {
      setChangesError("changes must be a JSON list");
      return;
    }
    if (!Array.isArray(changes)) {
      setChangesError("changes must be a JSON list");
      return;
    }
    const value = await addAdaptation.run(() =>
      api.growth.createAdaptation(project, {
        actor: actorName(),
        venue_name: venueName,
        stage: "FINAL_VENUE",
        changes,
        body: bodyText,
      }),
    );
    if (value) adaptations.reload();
  };

  const submitReadiness = async () => {
    await readiness.run(() =>
      api.growth.assessReadiness({
        review_passes: passes.map((pass) => ({
          pass: pass.key,
          severity: (severities[pass.key] ?? "CLEAR").toUpperCase(),
        })),
      }),
    );
  };

  const mapRows = firstRows(footnoteMaps.data, "footnote_maps", "maps", "items");
  const adaptationRows = firstRows(adaptations.data, "adaptations", "items");
  const createdMap = (addFootnoteMap.result ?? null) as Record<string, unknown> | null;
  const mapRecord = (createdMap?.footnote_map ?? createdMap) as Record<string, unknown> | null;
  const mapId = mapRecord?.id;
  const readinessResult = (readiness.result ?? null) as Record<string, unknown> | null;

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Manuscripts & Publication"
        title="Manuscript studio"
        lede="Neutral master with real OOXML footnotes, venue derivatives that start from the master, and a ten-pass readiness check whose state reflects the worst pass."
        actions={<Button onClick={() => { if (project) { footnoteMaps.reload(); adaptations.reload(); } spec.reload(); }}>refresh</Button>}
      />

      <Panel title="Open a project" subtitle="Enter the project code to read its footnote maps and adaptations.">
        <div className="min-w-[260px] max-w-[420px]">
          <TextField label="project code" value={ident} onChange={setIdent} placeholder="PRJ-…" />
        </div>
      </Panel>

      {project && (
        <>
          <div className="grid gap-4 xl:grid-cols-2">
            <Panel
              title="Footnote and citation map"
              subtitle="Notes become real OOXML footnotes — separator ids -1 and 0, then 1..n. The generated part is footnotes.xml, not plain text."
            >
              <div className="space-y-3">
                <TextArea label="notes (JSON list of {marker, text})" value={notesText} onChange={setNotesText} rows={4} />
                {notesError && <ErrorState error={new Error(notesError)} />}
                <Button tone="primary" onClick={submitFootnoteMap} disabled={addFootnoteMap.busy}>
                  create footnote map
                </Button>
                <ActionFeedback action={addFootnoteMap} max={1200} />
                {mapId !== undefined && (
                  <p className="text-[12.5px]">
                    <a
                      className="text-navy underline"
                      href={`${API_PREFIX}/manuscript/footnote-maps/${String(mapId)}/footnotes.xml`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      open generated footnotes.xml
                    </a>
                  </p>
                )}
              </div>
            </Panel>

            <Panel title="Footnote maps" subtitle="Stored maps for this project.">
              {footnoteMaps.error && <ErrorState error={footnoteMaps.error} retry={footnoteMaps.reload} />}
              {footnoteMaps.loading && !footnoteMaps.data && <Loading />}
              {footnoteMaps.data && <AutoTable rows={mapRows} maxColumns={6} empty="no footnote maps yet" />}
            </Panel>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel
              title="Venue adaptation"
              subtitle="A derivative starts from the neutral master; changes are recorded, never silently applied to the master."
            >
              <div className="space-y-3">
                <TextField label="venue name" value={venueName} onChange={setVenueName} placeholder="Indian Journal of Law and Technology" />
                <TextArea label="changes (JSON list)" value={changesText} onChange={setChangesText} rows={3} />
                {changesError && <ErrorState error={new Error(changesError)} />}
                <TextArea label="adapted body (optional)" value={bodyText} onChange={setBodyText} rows={3} />
                <Button onClick={submitAdaptation} disabled={addAdaptation.busy || !venueName.trim()}>
                  record adaptation
                </Button>
                <ActionFeedback action={addAdaptation} max={1200} />
              </div>
            </Panel>

            <Panel title="Stored adaptations" subtitle="Venue derivatives for this project.">
              {adaptations.error && <ErrorState error={adaptations.error} retry={adaptations.reload} />}
              {adaptations.loading && !adaptations.data && <Loading />}
              {adaptations.data && <AutoTable rows={adaptationRows} maxColumns={6} empty="no adaptations yet" />}
            </Panel>
          </div>
        </>
      )}

      <Panel
        title="Ten-pass readiness check"
        subtitle="Each pass is rated CLEAR, INFORMATION, WARNING or BLOCKING. A missing pass is NOT_READY; the machine can recommend submission but never mark a manuscript HUMAN_APPROVED_FINAL."
      >
        <div className="space-y-4">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {passes.map((pass) => (
              <label key={pass.key} className="block text-[12.5px]">
                <span className="label-caps">{pass.label}</span>
                <select
                  aria-label={pass.label}
                  value={severities[pass.key] ?? "CLEAR"}
                  onChange={(event) => setSeverities((prev) => ({ ...prev, [pass.key]: event.target.value }))}
                  className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px] text-ink hover:border-ink-faint"
                >
                  {SEVERITIES.map((severity) => (
                    <option key={severity} value={severity}>{severity}</option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          <Button tone="primary" onClick={submitReadiness} disabled={readiness.busy}>
            compute readiness
          </Button>
          {readiness.error != null && <ErrorState error={readiness.error} />}
          {readinessResult && (
            <div className="grid gap-3 sm:grid-cols-3">
              <Metric label="readiness state" value={<StatePill state={String(readinessResult.state ?? "NOT_READY")} />} />
              <Metric label="blocking passes" value={Array.isArray(readinessResult.blocking) ? readinessResult.blocking.length : String(readinessResult.blocking ?? "—")} />
              <Metric label="machine-computed" value={String(readinessResult.computed_by ?? "DETERMINISTIC")} hint={String(readinessResult.reason ?? "")} />
            </div>
          )}
        </div>
      </Panel>
    </div>
  );
}
