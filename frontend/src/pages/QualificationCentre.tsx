/**
 * Qualification centre: the ROQE rubric, deterministic assessment and human review.
 *
 * The form sends ratings and gate findings only. Scores, the gate outcome and the pass/hold state
 * are computed by the backend engine; a payload that tries to supply `merit_score` or `outcome` is
 * refused with 422, which this page shows rather than hiding.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  DataTable,
  ErrorState,
  Loading,
  Metric,
  Panel,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, rowsOf, useAction } from "@/pages/growthShared";

interface RubricCriterion {
  key: string;
  label: string;
  weight: number;
  critical: boolean;
}

interface Rubric {
  rubric_version: string;
  thresholds_version: string;
  engine_version: string;
  criteria: RubricCriterion[];
  gates: { code: string; name: string }[];
  eci_components: { key: string; label: string; weight: number }[];
  threshold_profiles: Record<string, Record<string, unknown>>;
  sensitivity_scenarios: string[];
  note: string;
}

function templateFor(rubric: Rubric | null): string {
  const criteriaKeys = rubric?.criteria?.map((c) => c.key) ?? [
    "originality", "research_gap", "evidence_accessibility", "method_feasibility",
    "legal_significance", "scholarly_contribution", "timeliness", "researcher_fit", "venue_fit",
  ];
  const gates = rubric?.gates?.map((g) => g.code) ?? ["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"];
  const eciKeys = rubric?.eci_components?.map((c) => c.key) ?? [
    "authority_quality", "evidence_strength", "jurisdictional_fit",
    "methodological_rigour", "source_accessibility", "originality_support",
  ];
  const payload = {
    gates: gates.map((code) => ({ code, outcome: "PASS", rationale: "assessed against the case file" })),
    criteria: Object.fromEntries(criteriaKeys.map((key) => [key, {
      rating: 4, rationale: "assessed", counterargument: "considered", uncertainty: "low", sources: [],
    }])),
    eci_components: Object.fromEntries(eciKeys.map((key) => [key, 82])),
    disqualifying: [],
    threshold_profile: "PILOT",
  };
  return JSON.stringify(payload, null, 2);
}

export function QualificationCentre() {
  const rubric = useApi<Rubric>(() => api.growth.rubric(), []);
  const candidates = useApi<Record<string, unknown>>(() => api.growth.candidates(), []);
  const rank = useApi<Record<string, unknown>>(() => api.growth.rank(), []);

  const assess = useAction();
  const review = useAction();

  const [candidateId, setCandidateId] = useState("");
  const [payload, setPayload] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);
  const [assessmentId, setAssessmentId] = useState("");
  const [reviewState, setReviewState] = useState("REVIEWED_CONFIRMED");
  const [reviewNote, setReviewNote] = useState("");

  const criteria = rubric.data?.criteria ?? [];
  const gates = rubric.data?.gates ?? [];
  const eci = rubric.data?.eci_components ?? [];
  const profile = rubric.data?.threshold_profiles?.PILOT ?? {};

  const submitAssessment = async () => {
    setParseError(null);
    let body: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(payload || templateFor(rubric.data));
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setParseError("the payload must be a JSON object with gates, criteria and eci_components");
        return;
      }
      body = parsed as Record<string, unknown>;
    } catch {
      setParseError("the payload is not valid JSON");
      return;
    }
    const value = await assess.run(() =>
      api.growth.assessCandidate(candidateId.trim(), { actor: actorName(), ...body }),
    );
    if (value && typeof value === "object") {
      const record = value as Record<string, unknown>;
      const id = record.assessment_id ?? record.id;
      if (id !== undefined && id !== null) setAssessmentId(String(id));
    }
  };

  const submitReview = async () => {
    await review.run(() =>
      api.growth.reviewAssessment(assessmentId.trim(), {
        actor: actorName(),
        state: reviewState.trim().toUpperCase(),
        note: reviewNote,
      }),
    );
  };

  const result = (assess.result ?? null) as Record<string, unknown> | null;
  const candRows = rowsOf(candidates.data, "candidates");
  const rankData = rank.data;

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Opportunities"
        title="Qualification centre"
        lede="Eight non-compensatory gates, nine weighted criteria and six ECI components. Scores and gate outcomes are computed by the deterministic engine — a caller-supplied score or outcome is refused with 422."
        actions={<Button onClick={() => { rubric.reload(); candidates.reload(); rank.reload(); }}>refresh</Button>}
      />

      {rubric.error && <ErrorState error={rubric.error} retry={rubric.reload} />}
      {rubric.loading && !rubric.data && <Loading />}

      {rubric.data && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Metric label="rubric" value={rubric.data.rubric_version} hint={rubric.data.engine_version} />
            <Metric label="thresholds" value={rubric.data.thresholds_version} hint={String(profile.note ?? "")} />
            <Metric label="merit floor" value={String(profile.merit_min ?? "—")} hint="pilot · not calibrated" />
            <Metric label="ECI floor" value={String(profile.eci_min ?? "—")} hint={`leader stability ≥ ${String(profile.min_sensitivity_stability ?? "—")}`} />
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <Panel title="Nine weighted criteria" subtitle="Weights are fixed integers summing to 100. Critical criteria must rate at least 4.">
              <DataTable
                rows={criteria}
                rowKey={(row) => row.key}
                columns={[
                  { key: "label", label: "criterion", render: (row) => row.label },
                  { key: "weight", label: "weight", align: "right", render: (row) => row.weight },
                  { key: "critical", label: "critical", render: (row) => (row.critical ? "yes" : "—") },
                ]}
              />
            </Panel>
            <Panel title="Eight non-compensatory gates" subtitle="A FAIL anywhere fails the candidate; HOLD or INDETERMINATE can never be outweighed by merit.">
              <DataTable
                rows={gates}
                rowKey={(row) => row.code}
                columns={[
                  { key: "code", label: "gate", render: (row) => <code>{row.code}</code> },
                  { key: "name", label: "name", render: (row) => row.name },
                ]}
              />
            </Panel>
            <Panel title="Six ECI components" subtitle="Weights 25/25/15/15/10/10 against a floor of 80. A missing component leaves ECI incomplete.">
              <DataTable
                rows={eci}
                rowKey={(row) => row.key}
                columns={[
                  { key: "label", label: "component", render: (row) => row.label },
                  { key: "weight", label: "weight", align: "right", render: (row) => row.weight },
                ]}
              />
            </Panel>
          </div>
        </>
      )}

      <Panel title="Candidate register" subtitle="Candidates from all three intake engines.">
        {candidates.error && <ErrorState error={candidates.error} retry={candidates.reload} />}
        {candidates.data && <AutoTable rows={candRows} maxColumns={6} empty="no candidates yet — register one in the Opportunity centre" />}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Run a deterministic assessment"
          subtitle="Send gate findings, criterion ratings and ECI component scores. The engine derives merit, ECI, scenario scores and the outcome."
        >
          <div className="space-y-3">
            <TextField label="candidate id" value={candidateId} onChange={setCandidateId} placeholder="1" />
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => setPayload(templateFor(rubric.data))} title="fills a complete payload with all gates PASS and ratings of 4">
                insert template payload
              </Button>
              <Button onClick={() => setPayload("")}>clear</Button>
            </div>
            <TextArea
              label="assessment payload (JSON)"
              value={payload}
              onChange={setPayload}
              rows={12}
              placeholder="insert the template, or paste a payload with gates, criteria, eci_components"
            />
            {parseError && <ErrorState error={new Error(parseError)} />}
            <Button tone="primary" onClick={submitAssessment} disabled={assess.busy || !candidateId.trim()}>
              assess candidate
            </Button>
            <ActionFeedback action={assess} max={2000} />
          </div>
        </Panel>

        <div className="space-y-4">
          <Panel title="Latest computed result" subtitle="Values shown here are the engine's own output.">
            {!result && <p className="text-[13px] text-ink-faint">No assessment submitted in this session yet.</p>}
            {result && (
              <div className="space-y-3">
                <div className="grid gap-3 sm:grid-cols-3">
                  <Metric label="merit score" value={String(result.merit_score ?? "—")} />
                  <Metric label="ECI" value={String(result.eci_score ?? "—")} />
                  <Metric label="outcome" value={String(result.outcome ?? "—")} hint={String(result.gate_outcome ?? "")} />
                </div>
                <p className="text-[12.5px] text-ink-soft">{String(result.outcome_reason ?? "")}</p>
                <p className="text-[11.5px] text-ink-faint">
                  computed by {String(result.computed_by ?? "—")} · version {String(result.engine_version ?? "—")} · thresholds {String(result.thresholds_version ?? "—")}
                </p>
              </div>
            )}
          </Panel>

          <Panel
            title="Human review of an assessment"
            subtitle="Confirm or override the machine's assessment. Only a named person may review; REVIEWED_CONFIRMED and REVIEWED_OVERRIDDEN are the human states."
          >
            <div className="space-y-3">
              <TextField label="assessment id" value={assessmentId} onChange={setAssessmentId} placeholder="1" />
              <TextField label="state" value={reviewState} onChange={setReviewState} hint="REVIEWED_CONFIRMED or REVIEWED_OVERRIDDEN" />
              <TextField label="note" value={reviewNote} onChange={setReviewNote} />
              <Button onClick={submitReview} disabled={review.busy || !assessmentId.trim()}>
                record human review
              </Button>
              <ActionFeedback action={review} max={1500} />
            </div>
          </Panel>
        </div>
      </div>

      <Panel
        title="Ranking and sensitivity stability"
        subtitle="Only PASS candidates may lead; the leader must hold in at least 80% of the deterministic re-weighting scenarios."
      >
        {rank.error && <ErrorState error={rank.error} retry={rank.reload} />}
        {rank.data && (
          <div className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-3">
              <Metric label="leading candidate" value={String(rankData?.leading_candidate_id ?? "—")} />
              <Metric label="outcome" value={String(rankData?.outcome ?? "—")} />
              <Metric label="stability" value={String(rankData?.stability ?? "—")} hint={String(rankData?.reason ?? "")} />
            </div>
            <AutoTable rows={[rankData ?? {}]} maxColumns={6} />
          </div>
        )}
      </Panel>
    </div>
  );
}
