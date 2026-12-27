/**
 * The saved researcher profile, edited in place.
 *
 * One record, written once and reused: topic discovery reads the interests and subjects as
 * statements the researcher supplied (so candidates built from them are labelled that way), and
 * venue matching reads the outlet preferences when a project has no override of its own.
 *
 * Nothing here is verified by the platform. An interest is not a finding, an ORCID is not checked
 * against a registry, and a preference is not a promise that a journal exists — the page says so
 * rather than letting the form imply otherwise.
 */
import { useEffect, useState } from "react";

import { ApiError, api, getActor } from "@/api/client";
import type { ProfileHistoryView, ResearcherProfileView } from "@/api/types";
import {
  Assurance,
  Button,
  ErrorState,
  Loading,
  Panel,
  Pill,
  TextField,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";

interface AreaDraft {
  key: string;
  name: string;
  weight: string;
  sub_interests: string;
}

interface ObjectiveDraft {
  priority: string;
  note: string;
}

type ObjectiveKind = "scholarship" | "professional_development" | "policy_impact"
  | "recognition" | "income";

/**
 * §5.1's five purposes, listed apart because they want different things from the same hour.
 * The API accepts exactly these keys and refuses any other by name, so a drifted label shows up
 * as an error on save rather than a silently discarded statement.
 */
const OBJECTIVES: { kind: ObjectiveKind; label: string; hint: string }[] = [
  { kind: "scholarship", label: "advance the scholarly conversation", hint: "an argument the literature does not yet hold" },
  { kind: "professional_development", label: "build teaching, practice or standing", hint: "course material, a practice note, a reputation" },
  { kind: "policy_impact", label: "change how a rule is applied or written", hint: "a consultation response, a reform proposal" },
  { kind: "recognition", label: "awards, invited work, citation", hint: "what the work must be seen to do" },
  { kind: "income", label: "paid consultancy or commissioned research", hint: "work that has to earn" },
];

const EMPTY_OBJECTIVE: ObjectiveDraft = { priority: "", note: "" };

interface Draft {
  display_name: string;
  affiliation: string;
  orcid: string;
  interests: string;
  disciplines: string;
  legal_subjects: string;
  jurisdictions: string;
  primary_jurisdictions: string;
  comparator_jurisdictions: string;
  languages: string;
  skills: string;
  hardware_constraints: string;
  database_access: string;
  model_constraints: string;
  objectives: Record<ObjectiveKind, ObjectiveDraft>;
  technology_interests: string;
  financial_interests: string;
  methodologies: string;
  research_areas: AreaDraft[];
  avoid_areas: string;
  weekly_hours: string;
  budget_inr: string;
  open_access: "" | "yes" | "no";
  max_apc_inr: string;
  preferred_publishers: string;
  required_indexes: string;
}

const emptyObjectives = (): Record<ObjectiveKind, ObjectiveDraft> => ({
  scholarship: { ...EMPTY_OBJECTIVE },
  professional_development: { ...EMPTY_OBJECTIVE },
  policy_impact: { ...EMPTY_OBJECTIVE },
  recognition: { ...EMPTY_OBJECTIVE },
  income: { ...EMPTY_OBJECTIVE },
});

const EMPTY: Draft = {
  display_name: "",
  affiliation: "",
  orcid: "",
  interests: "",
  disciplines: "",
  legal_subjects: "",
  jurisdictions: "",
  primary_jurisdictions: "",
  comparator_jurisdictions: "",
  languages: "",
  skills: "",
  hardware_constraints: "",
  database_access: "",
  model_constraints: "",
  objectives: emptyObjectives(),
  technology_interests: "",
  financial_interests: "",
  methodologies: "",
  research_areas: [],
  avoid_areas: "",
  weekly_hours: "",
  budget_inr: "",
  open_access: "",
  max_apc_inr: "",
  preferred_publishers: "",
  required_indexes: "",
};

const splitList = (value: string) =>
  value.split(",").map((part) => part.trim()).filter(Boolean);

/**
 * Only a purpose the researcher ranked or annotated is sent. A blank row is absence rather than a
 * zero, and the backend keeps that distinction: it drops an unranked, unannotated kind instead of
 * recording it as "not important to me".
 */
function statedObjectives(draft: Record<ObjectiveKind, ObjectiveDraft>) {
  const out: Record<string, { priority: number; note: string }> = {};
  for (const { kind } of OBJECTIVES) {
    const entry = draft[kind] ?? EMPTY_OBJECTIVE;
    const parsed = Number(entry.priority);
    const priority = entry.priority.trim() && Number.isFinite(parsed) ? parsed : 0;
    const note = entry.note.trim();
    if (!priority && !note) continue;
    out[kind] = { priority, note };
  }
  return out;
}

function fromView(profile: ResearcherProfileView["profile"]): Draft {
  const prefs = profile.publication_preferences ?? {};
  return {
    display_name: profile.display_name ?? "",
    affiliation: profile.affiliation ?? "",
    orcid: profile.orcid ?? "",
    interests: (profile.interests ?? []).join(", "),
    disciplines: (profile.disciplines ?? []).join(", "),
    legal_subjects: (profile.legal_subjects ?? []).join(", "),
    jurisdictions: (profile.jurisdictions ?? []).join(", "),
    primary_jurisdictions: (profile.primary_jurisdictions ?? []).join(", "),
    comparator_jurisdictions: (profile.comparator_jurisdictions ?? []).join(", "),
    languages: (profile.languages ?? []).join(", "),
    skills: (profile.skills ?? []).join(", "),
    hardware_constraints: (profile.hardware_constraints ?? []).join(", "),
    database_access: (profile.database_access ?? []).join(", "),
    model_constraints: (profile.model_constraints ?? []).join(", "),
    objectives: Object.fromEntries(OBJECTIVES.map(({ kind }) => {
      const stated = profile.objectives?.[kind];
      return [kind, stated
        ? { priority: String(stated.priority ?? ""), note: stated.note ?? "" }
        : { ...EMPTY_OBJECTIVE }];
    })) as Record<ObjectiveKind, ObjectiveDraft>,
    technology_interests: (profile.technology_interests ?? []).join(", "),
    financial_interests: (profile.financial_interests ?? []).join(", "),
    methodologies: (profile.methodologies ?? []).join(", "),
    research_areas: (profile.research_areas ?? []).map((area) => ({
      key: area.key ?? "",
      name: area.name ?? "",
      weight: String(area.weight ?? 0),
      sub_interests: (area.sub_interests ?? []).join(", "),
    })),
    avoid_areas: (profile.avoid_areas ?? []).join(", "),
    weekly_hours: profile.weekly_hours ? String(profile.weekly_hours) : "",
    budget_inr: profile.budget_inr ? String(profile.budget_inr) : "",
    open_access: prefs.open_access === true ? "yes" : prefs.open_access === false ? "no" : "",
    max_apc_inr: prefs.max_apc_inr != null ? String(prefs.max_apc_inr) : "",
    preferred_publishers: (prefs.preferred_publishers ?? []).join(", "),
    required_indexes: (prefs.required_indexes ?? []).join(", "),
  };
}

export function ResearcherProfilePanel() {
  const profile = useApi<ResearcherProfileView>(() => api.profile.read(), []);
  const history = useApi<ProfileHistoryView>(() => api.profile.history(20), []);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);
  const [revertError, setRevertError] = useState<ApiError | null>(null);
  const [reverting, setReverting] = useState<number | null>(null);
  const [resetError, setResetError] = useState<ApiError | null>(null);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    if (profile.data && draft === null) setDraft(fromView(profile.data.profile));
  }, [profile.data, draft]);

  useEffect(() => {
    if (window.location.hash === "#profile") {
      document.getElementById("profile")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, []);

  const set = (patch: Partial<Draft>) =>
    setDraft((prev) => ({ ...(prev ?? EMPTY), ...patch }));

  const setObjective = (kind: ObjectiveKind, patch: Partial<ObjectiveDraft>) =>
    setDraft((prev) => {
      const base = prev ?? EMPTY;
      return {
        ...base,
        objectives: {
          ...base.objectives,
          [kind]: { ...(base.objectives[kind] ?? EMPTY_OBJECTIVE), ...patch },
        },
      };
    });

  const setArea = (index: number, patch: Partial<AreaDraft>) =>
    setDraft((prev) => {
      const base = prev ?? EMPTY;
      return {
        ...base,
        research_areas: base.research_areas.map((area, i) =>
          i === index ? { ...area, ...patch } : area,
        ),
      };
    });

  const addArea = () =>
    setDraft((prev) => {
      const base = prev ?? EMPTY;
      return {
        ...base,
        research_areas: [
          ...base.research_areas,
          { key: "", name: "", weight: "5", sub_interests: "" },
        ],
      };
    });

  const removeArea = (index: number) =>
    setDraft((prev) => {
      const base = prev ?? EMPTY;
      return {
        ...base,
        research_areas: base.research_areas.filter((_, i) => i !== index),
      };
    });

  const current = draft ?? EMPTY;

  async function save() {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const publication_preferences: Record<string, unknown> = {};
      if (current.open_access === "yes") publication_preferences.open_access = true;
      if (current.open_access === "no") publication_preferences.open_access = false;
      if (current.max_apc_inr.trim()) publication_preferences.max_apc_inr = Number(current.max_apc_inr);
      const publishers = splitList(current.preferred_publishers);
      if (publishers.length) publication_preferences.preferred_publishers = publishers;
      const indexes = splitList(current.required_indexes);
      if (indexes.length) publication_preferences.required_indexes = indexes;

      await api.profile.save({
        display_name: current.display_name,
        affiliation: current.affiliation,
        orcid: current.orcid,
        interests: splitList(current.interests),
        disciplines: splitList(current.disciplines),
        legal_subjects: splitList(current.legal_subjects),
        jurisdictions: splitList(current.jurisdictions),
        primary_jurisdictions: splitList(current.primary_jurisdictions),
        comparator_jurisdictions: splitList(current.comparator_jurisdictions),
        languages: splitList(current.languages),
        skills: splitList(current.skills),
        hardware_constraints: splitList(current.hardware_constraints),
        database_access: splitList(current.database_access),
        model_constraints: splitList(current.model_constraints),
        objectives: statedObjectives(current.objectives),
        technology_interests: splitList(current.technology_interests),
        financial_interests: splitList(current.financial_interests),
        methodologies: splitList(current.methodologies),
        research_areas: current.research_areas
          .filter((area) => area.name.trim())
          .map((area) => ({
            ...(area.key.trim() ? { key: area.key.trim() } : {}),
            name: area.name.trim(),
            weight: area.weight.trim() ? Number(area.weight) : 0,
            sub_interests: splitList(area.sub_interests),
          })),
        avoid_areas: splitList(current.avoid_areas),
        publication_preferences,
        weekly_hours: current.weekly_hours.trim() ? Number(current.weekly_hours) : 0,
        budget_inr: current.budget_inr.trim() ? Number(current.budget_inr) : 0,
        actor: getActor().name,
      });
      setSaved(true);
      profile.reload();
      history.reload();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setBusy(false);
    }
  }

  async function restoreDefaults() {
    setResetting(true);
    setResetError(null);
    setSaved(false);
    try {
      await api.profile.reset({ actor: getActor().name });
      setDraft(null);
      profile.reload();
      history.reload();
    } catch (exc) {
      setResetError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setResetting(false);
    }
  }

  async function revertTo(version: number) {
    setReverting(version);
    setRevertError(null);
    setSaved(false);
    try {
      await api.profile.revert({ version, actor: getActor().name });
      setDraft(null);
      profile.reload();
      history.reload();
    } catch (exc) {
      setRevertError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setReverting(null);
    }
  }

  return (
    <div id="profile">
      <Panel
        title="Researcher profile"
        subtitle="Written once, reused by topic discovery and venue matching. These are your statements of interest, not verified findings."
        actions={
          <div className="flex items-center gap-2">
            <Pill tone={profile.data?.exists ? "ok" : "neutral"}>
              {profile.data?.exists ? "saved on this machine" : "not written yet"}
            </Pill>
            {saved && <Pill tone="ok">saved</Pill>}
          </div>
        }
      >
        {profile.error && <ErrorState error={profile.error} retry={profile.reload} />}
        {profile.loading && !profile.data && <Loading label="reading the profile…" />}
        {draft && (
          <div className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <TextField label="display name" value={current.display_name} onChange={(display_name) => set({ display_name })} />
              <TextField label="affiliation" value={current.affiliation} onChange={(affiliation) => set({ affiliation })} placeholder="university, institute or practice" />
              <TextField label="ORCID" value={current.orcid} onChange={(orcid) => set({ orcid })} placeholder="0000-0000-0000-0000" hint="stored as written; not checked against the registry" />
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <TextField label="research interests" value={current.interests} onChange={(interests) => set({ interests })} placeholder="agentic AI liability, financial regulation" hint="comma separated" />
              <TextField label="academic disciplines" value={current.disciplines} onChange={(disciplines) => set({ disciplines })} placeholder="law, computer science, economics" hint="comma separated" />
              <TextField label="preferred legal subjects" value={current.legal_subjects} onChange={(legal_subjects) => set({ legal_subjects })} hint="comma separated" />
              <TextField label="jurisdictions" value={current.jurisdictions} onChange={(jurisdictions) => set({ jurisdictions })} placeholder="India, United Kingdom" hint="comma separated; a project keeps its own scope" />
              <TextField label="technology interests" value={current.technology_interests} onChange={(technology_interests) => set({ technology_interests })} hint="comma separated" />
              <TextField label="financial and commercial interests" value={current.financial_interests} onChange={(financial_interests) => set({ financial_interests })} hint="comma separated" />
              <TextField label="preferred methodologies" value={current.methodologies} onChange={(methodologies) => set({ methodologies })} placeholder="doctrinal, comparative, empirical" hint="comma separated" />
              <div className="grid grid-cols-2 gap-3">
                <TextField label="weekly research hours" value={current.weekly_hours} onChange={(weekly_hours) => set({ weekly_hours })} hint="used for feasibility statements" />
                <TextField label="budget constraint (INR)" value={current.budget_inr} onChange={(budget_inr) => set({ budget_inr })} hint="a stated ceiling, not a spend" />
              </div>
            </div>

            <div className="surface p-3">
              <p className="label-caps">scope, languages and what you can run</p>
              <p className="mt-1 max-w-[85ch] text-[11.5px] text-ink-faint">
                The split matters in a plan: a primary jurisdiction is where the governing rule
                sits, a comparator is where you contrast it. These bound what a protocol may
                honestly propose; they do not restrict a search or rank a candidate.
              </p>
              <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <TextField label="primary jurisdictions" value={current.primary_jurisdictions} onChange={(primary_jurisdictions) => set({ primary_jurisdictions })} placeholder="India" hint="comma separated" />
                <TextField label="comparator jurisdictions" value={current.comparator_jurisdictions} onChange={(comparator_jurisdictions) => set({ comparator_jurisdictions })} placeholder="United Kingdom, EU" hint="comma separated" />
                <TextField label="languages you read sources in" value={current.languages} onChange={(languages) => set({ languages })} placeholder="English, Hindi, German" hint="the default screen drops non-English records" />
                <TextField label="skills you bring" value={current.skills} onChange={(skills) => set({ skills })} placeholder="comparative method, quantitative content analysis" hint="comma separated" />
                <TextField label="legal databases you can reach" value={current.database_access} onChange={(database_access) => set({ database_access })} placeholder="Manupatra, SCC Online" hint="a source plan needing a subscription absent here is a gap to resolve" />
                <TextField label="model constraints you set" value={current.model_constraints} onChange={(model_constraints) => set({ model_constraints })} placeholder="local models only" hint="confidential text leaves the machine only through an approved gate" />
                <TextField label="equipment you have" value={current.hardware_constraints} onChange={(hardware_constraints) => set({ hardware_constraints })} placeholder="16 GB laptop, no GPU" hint="bounds corpus-scale methods" />
              </div>
            </div>

            <div className="surface p-3">
              <p className="label-caps">what the work is for</p>
              <p className="mt-1 max-w-[85ch] text-[11.5px] text-ink-faint">
                Five purposes ranked separately, because a paper that advances the debate is not a
                paper that wins an award, and commissioned work is not advocacy. Leave a row empty
                to say you have not stated it — that is not the same as ranking it zero.
              </p>
              <div className="mt-3 space-y-2">
                {OBJECTIVES.map(({ kind, label, hint }) => (
                  <div
                    key={kind}
                    className="grid grid-cols-1 items-end gap-2 rounded-sm border border-rule p-2 sm:grid-cols-[1.1fr_0.6fr_1.6fr]"
                  >
                    <span className="pb-1 text-[12.5px]">{label}</span>
                    <TextField
                      label="priority (0–10)"
                      value={current.objectives[kind]?.priority ?? ""}
                      onChange={(priority) => setObjective(kind, { priority })}
                    />
                    <TextField
                      label="note"
                      value={current.objectives[kind]?.note ?? ""}
                      onChange={(note) => setObjective(kind, { note })}
                      placeholder={hint}
                    />
                  </div>
                ))}
              </div>
            </div>

            <div className="surface p-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="label-caps">research intelligence profile</p>
                  <p className="mt-1 max-w-[85ch] text-[11.5px] text-ink-faint">
                    Weighted starting priorities, not restrictions (weight 0–10). Topic discovery
                    and venue matching read these as your own statements; matching an avoided
                    area lowers a ranking rather than removing the topic or venue.
                  </p>
                </div>
                <Button onClick={addArea} disabled={busy}>add area</Button>
              </div>
              <div className="mt-3 space-y-2">
                {current.research_areas.length === 0 && (
                  <p className="text-[12px] text-ink-faint">
                    No research areas are configured; the profile-fit subscore is neutral.
                  </p>
                )}
                {current.research_areas.map((area, index) => (
                  <div
                    key={`${area.key || "area"}-${index}`}
                    className="grid grid-cols-1 items-end gap-2 rounded-sm border border-rule p-2 sm:grid-cols-[1.2fr_0.7fr_2fr_auto]"
                  >
                    <TextField
                      label="area"
                      value={area.name}
                      onChange={(name) => setArea(index, { name })}
                      placeholder="e.g. Environmental law"
                    />
                    <TextField
                      label="weight (0–10)"
                      value={area.weight}
                      onChange={(weight) => setArea(index, { weight })}
                    />
                    <TextField
                      label="particular interests"
                      value={area.sub_interests}
                      onChange={(sub_interests) => setArea(index, { sub_interests })}
                      hint="comma separated"
                    />
                    <Button
                      tone="danger"
                      disabled={busy}
                      onClick={() => removeArea(index)}
                      title={`remove ${area.name || "this area"}`}
                    >
                      remove
                    </Button>
                  </div>
                ))}
              </div>
              <div className="mt-3">
                <TextField
                  label="areas to avoid or deprioritise"
                  value={current.avoid_areas}
                  onChange={(avoid_areas) => set({ avoid_areas })}
                  placeholder="e.g. criminal law, tax"
                  hint="comma separated; lowers profile fit, never removes a topic or venue"
                />
              </div>
            </div>

            <div className="surface p-3">
              <p className="label-caps">publication preferences</p>
              <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <label className="text-[12.5px]">
                  <span className="label-caps">open access</span>
                  <select
                    value={current.open_access}
                    onChange={(event) => set({ open_access: event.target.value as Draft["open_access"] })}
                    className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px]"
                  >
                    <option value="">no preference</option>
                    <option value="yes">prefer open access</option>
                    <option value="no">subscription is acceptable</option>
                  </select>
                </label>
                <TextField label="APC ceiling (INR)" value={current.max_apc_inr} onChange={(max_apc_inr) => set({ max_apc_inr })} hint="ranks affordable outlets higher" />
                <TextField label="preferred publishers" value={current.preferred_publishers} onChange={(preferred_publishers) => set({ preferred_publishers })} hint="comma separated" />
                <TextField label="required indexes" value={current.required_indexes} onChange={(required_indexes) => set({ required_indexes })} hint="only counts as verified when a check is on record" />
              </div>
            </div>

            {error && <ErrorState error={error} />}
            <div className="flex flex-wrap items-center gap-2">
              <Button tone="primary" disabled={busy} onClick={save}>
                {busy ? "saving…" : "save the profile"}
              </Button>
              <Button
                disabled={busy}
                onClick={() => profile.data && setDraft(fromView(profile.data.profile))}
                title="discard unsaved edits and reload what is stored"
              >
                discard edits
              </Button>
              <span className="text-[11.5px] text-ink-faint">
                {getActor().name
                  ? `written as ${getActor().name}`
                  : "no operator name set; the profile is saved without a named author"}
              </span>
            </div>
          </div>
        )}
        {profile.data?.completeness && profile.data.completeness.missing.length > 0 && (
          <p className="mt-3 max-w-[90ch] text-[11.5px] text-ink-faint">
            still unstated:{" "}
            {profile.data.completeness.missing
              .map((group) => group.split(":").slice(1).join(":") || group)
              .join(" · ")}
            {" — "}
            {profile.data.completeness.note}
          </p>
        )}
        <div className="mt-4 border-t border-rule pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="label-caps">profile history</p>
              <p className="mt-1 max-w-[85ch] text-[11.5px] text-ink-faint">
                Every save is kept as a new version. Reverting restores an earlier snapshot as a
                new version; nothing is deleted and no score changes silently.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone="neutral">
                {profile.data?.version ? `current version ${profile.data.version}` : "no versions yet"}
              </Pill>
              <Button
                disabled={busy || resetting || reverting !== null}
                onClick={restoreDefaults}
                title="write the shipped default priorities as a new version; display name, affiliation and ORCID are kept and earlier versions stay in history"
              >
                {resetting ? "restoring defaults…" : "restore defaults"}
              </Button>
            </div>
          </div>
          {history.error && <ErrorState error={history.error} retry={history.reload} />}
          {revertError && <ErrorState error={revertError} />}
          {resetError && <ErrorState error={resetError} />}
          {history.loading && !history.data && <Loading label="reading profile history…" />}
          {history.data && history.data.history.length === 0 && (
            <p className="mt-2 text-[12px] text-ink-faint">No saved versions yet.</p>
          )}
          {history.data && history.data.history.length > 0 && (
            <ul className="mt-2 space-y-2">
              {history.data.history.map((entry) => {
                const isCurrent = entry.version === profile.data?.version;
                return (
                  <li
                    key={entry.version}
                    className="flex flex-wrap items-start justify-between gap-2 rounded-sm border border-rule p-2"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <Pill tone={isCurrent ? "ok" : "neutral"}>v{entry.version}</Pill>
                        <span className="text-[12px] text-ink-faint">
                          {entry.by || "unnamed operator"} · {formatTime(entry.at)}
                        </span>
                        {isCurrent && <Pill tone="info">current</Pill>}
                      </div>
                      {entry.note && <p className="mt-1 text-[12px]">{entry.note}</p>}
                      {entry.changed_fields && entry.changed_fields.length > 0 && (
                        <p className="mt-1 text-[11.5px] text-ink-faint">
                          changed: {entry.changed_fields.join(", ")}
                        </p>
                      )}
                    </div>
                    {!isCurrent && (
                      <Button
                        disabled={reverting !== null || busy}
                        onClick={() => revertTo(entry.version)}
                        title={`restore version ${entry.version} as a new version`}
                      >
                        {reverting === entry.version ? "reverting…" : `revert to v${entry.version}`}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          <Assurance items={[history.data?.note]} />
        </div>
        <Assurance
          items={[
            profile.data?.note,
            "research-area weights rank candidates and venues; they never remove one, verify a topic or make a venue suitable for a particular paper",
          ]}
        />
      </Panel>
    </div>
  );
}
