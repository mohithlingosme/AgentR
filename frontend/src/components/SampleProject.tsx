/**
 * The labelled sample project: offered, never assumed.
 *
 * §6 of the phase-3 brief forbids creating a project "for demonstration without user consent", and the
 * backend enforces that: `POST /projects/sample` refuses a machine actor and refuses a `confirm_code`
 * that does not repeat the sample project's own code. This panel is the human half of that contract —
 * it shows what will be written, makes the operator type the code, and reads the counts back from the
 * response rather than reciting a list the UI could have invented.
 *
 * When the sample is already on file the panel offers to open it. It never seeds a second copy, and the
 * re-seed control is marked destructive because it rewrites the sample rows in place.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, getActor } from "@/api/client";
import type { SampleSeedView, SampleStateView } from "@/api/types";
import { ActionButton } from "@/components/Action";
import { Assurance, ErrorState, LinkButton, Loading, Panel, Pill } from "@/components/ui";
import { honestyNotes, useApi } from "@/hooks/useApi";
import { refreshChrome } from "@/hooks/useChrome";

function SeedResult({ result }: { result: SampleSeedView }) {
  const counts = result.counts;
  const seed = result.seed as { network_requests_made?: number } | undefined;
  const entries: [string, number][] = counts
    ? [
        ["research questions", counts.research_questions],
        ["library records", counts.library_records],
        ["legal authorities", counts.legal_authorities],
        ["illustrative claims", counts.claims],
        ["evidence links", counts.evidence_links],
        ["manuscript sections", counts.manuscript_sections],
        ["journal candidates", counts.journal_candidates],
        ["ledger rows, all zero-value", counts.cost_entries],
        ["gates waiting on a person", counts.pending_gates],
        ["workflow steps planned, none executed", counts.workflow_steps_planned],
      ]
    : [];
  return (
    <div className="mt-3 border-t border-rule pt-3">
      <Pill tone={result.status === "already_present" ? "info" : "ok"}>{result.status}</Pill>
      {result.code && (
        <Link
          to={`/projects/${result.code}/overview`}
          className="ml-2 text-[12.5px] text-verdigris underline decoration-rule"
        >
          open {result.code}
        </Link>
      )}
      {entries.length > 0 && (
        <ul className="mt-2 grid gap-x-6 sm:grid-cols-2">
          {entries.map(([label, value]) => (
            <li key={label} className="flex justify-between gap-3 border-b border-rule/50 py-0.5 text-[12.5px]">
              <span className="text-ink-soft">{label}</span>
              <span className="tabular-nums">{value}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-[12px] text-ink-faint">
        network requests made while seeding: {String(seed?.network_requests_made ?? "not reported")}
      </p>
      {result.budget_note && <p className="text-[12px] text-ink-faint">{result.budget_note}</p>}
      {result.note && <p className="mt-1 text-[12px] text-verdigris">{result.note}</p>}
    </div>
  );
}

export function SampleProject({
  compact = false,
  onChanged,
}: {
  compact?: boolean;
  /** Lets the page that hosts this panel refetch its own lists; the chrome is refreshed unconditionally. */
  onChanged?: () => void;
}) {
  const state = useApi<SampleStateView>(() => api.projects.sampleState(), []);
  const [code, setCode] = useState("");
  const [receipt, setReceipt] = useState<SampleSeedView | null>(null);
  const data = state.data;
  const actor = getActor().name;
  const armed = Boolean(data) && code.trim() === data!.code;

  function afterSeed(force: boolean) {
    return async () => {
      const value = (await api.projects.seedSample({
        confirm_code: code.trim(),
        actor,
        force,
      })) as SampleSeedView;
      // Held here rather than in the button's own render slot: a successful seed flips this panel
      // from "create" to "already on file", and the control that produced the receipt unmounts.
      setReceipt(value);
      setCode("");
      state.reload();
      refreshChrome();
      onChanged?.();
      return value;
    };
  }

  return (
    <Panel
      title="Sample research project"
      subtitle={
        compact
          ? "A labelled dataset that shows the whole workflow without waiting for a real run."
          : "Synthetic content, clearly marked. It exists so the pipeline, the ledger and the gates can be walked through on a machine that has no live research yet."
      }
      actions={data ? <Pill tone={data.exists ? "ok" : "warn"}>{data.exists ? "on file" : "not created"}</Pill> : undefined}
    >
      {state.loading && !data && <Loading label="checking the sample project…" />}
      {state.error && <ErrorState error={state.error} retry={state.reload} />}

      {data && (
        <>
          <div className="text-[12.5px] text-ink-soft">
            <p>{data.title}</p>
            <p className="mt-1">
              <code>{data.code}</code> · dataset <code>{data.dataset_version}</code> ·{" "}
              {data.exists ? `${data.planned_tasks} planned tasks on file` : "nothing written yet"}
            </p>
          </div>

          {data.exists ? (
            <div className="mt-3 space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <LinkButton
                  to={`/projects/${data.code}/overview`}
                  tone="primary"
                  title="opening the sample writes nothing"
                >
                  open the sample project
                </LinkButton>
                <span className="text-[11.5px] text-ink-faint">
                  its records are illustrative and unverified
                </span>
              </div>
              <div className="border-t border-rule pt-3">
                <p className="text-[11.5px] text-ink-faint">
                  Re-seeding rewrites the sample rows in place. It touches no other project, deletes no
                  live research, and still makes no network request.
                </p>
                <div className="mt-2">
                  <ActionButton
                    tone="danger"
                    humanOnly
                    label="re-write the sample rows"
                    confirm={data.code}
                    run={afterSeed(true)}
                  />
                </div>
              </div>
            </div>
          ) : (
            <div className="mt-3 space-y-2">
              <p className="text-[12.5px] text-ink-soft">{data.warning}</p>
              <label className="block text-[12.5px]">
                <span className="label-caps">type {data.code} to consent</span>
                <input
                  value={code}
                  onChange={(event) => setCode(event.target.value)}
                  placeholder={data.code}
                  className="mt-1 w-full max-w-xs rounded-sm border border-rule bg-paper-raised px-2 py-1 font-mono text-[12.5px]"
                />
                <span className="mt-1 block text-[11.5px] text-ink-faint">
                  {actor
                    ? `the decision is signed as ${actor}; seeding creates a project, so it needs a named person`
                    : "set an operator name in the header first — the backend refuses an unnamed seed"}
                </span>
              </label>
              <ActionButton
                tone="primary"
                humanOnly
                label="create the sample project"
                disabled={!armed}
                title={
                  armed
                    ? "writes the labelled dataset through the existing idempotent seeder"
                    : "the confirmation code must match the sample project's own code first"
                }
                run={afterSeed(false)}
              />
            </div>
          )}

          {receipt && <SeedResult result={receipt} />}

          <Assurance items={honestyNotes(data)} tone="warn" />
        </>
      )}
    </Panel>
  );
}
