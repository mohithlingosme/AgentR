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
import type { ResearcherProfileView } from "@/api/types";
import {
  Assurance,
  Button,
  ErrorState,
  Loading,
  Panel,
  Pill,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";

interface Draft {
  display_name: string;
  affiliation: string;
  orcid: string;
  interests: string;
  disciplines: string;
  legal_subjects: string;
  jurisdictions: string;
  technology_interests: string;
  financial_interests: string;
  methodologies: string;
  weekly_hours: string;
  budget_inr: string;
  open_access: "" | "yes" | "no";
  max_apc_inr: string;
  preferred_publishers: string;
  required_indexes: string;
}

const EMPTY: Draft = {
  display_name: "",
  affiliation: "",
  orcid: "",
  interests: "",
  disciplines: "",
  legal_subjects: "",
  jurisdictions: "",
  technology_interests: "",
  financial_interests: "",
  methodologies: "",
  weekly_hours: "",
  budget_inr: "",
  open_access: "",
  max_apc_inr: "",
  preferred_publishers: "",
  required_indexes: "",
};

const splitList = (value: string) =>
  value.split(",").map((part) => part.trim()).filter(Boolean);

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
    technology_interests: (profile.technology_interests ?? []).join(", "),
    financial_interests: (profile.financial_interests ?? []).join(", "),
    methodologies: (profile.methodologies ?? []).join(", "),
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
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);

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
        technology_interests: splitList(current.technology_interests),
        financial_interests: splitList(current.financial_interests),
        methodologies: splitList(current.methodologies),
        publication_preferences,
        weekly_hours: current.weekly_hours.trim() ? Number(current.weekly_hours) : 0,
        budget_inr: current.budget_inr.trim() ? Number(current.budget_inr) : 0,
        actor: getActor().name,
      });
      setSaved(true);
      profile.reload();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setBusy(false);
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
        <Assurance
          items={[
            profile.data?.note,
            "a profile is a starting point for discovery, not evidence that a topic is novel or that a venue suits a paper",
          ]}
        />
      </Panel>
    </div>
  );
}
