/**
 * The guided brief: five steps, then one POST that creates a project.
 *
 * The wizard exists because the alternative is a form with eleven fields and no explanation of why any
 * of them matter. Each step here collects only what `POST /projects` actually accepts, and says what the
 * value changes later. Nothing is created until the last step, and the AI step reads the live state of
 * the machine rather than describing a configuration the operator does not have.
 *
 * Two honesty rules bind this page. A provider is listed as *switched on*, never as *connected*: no
 * endpoint in this build proves a live connection to a source, so the column says what is known. And the
 * paid-API controls are read-only by design — `POST /costs/budget` refuses to turn them on, and no route
 * in this API does, so the wizard shows the switch and names the environment variable that owns it.
 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError, api, getActor } from "@/api/client";
import type { ModelStatusView, ProjectDetail, ProvidersView, ProviderRow } from "@/api/types";
import {
  Assurance,
  Button,
  ErrorState,
  KeyValue,
  LinkButton,
  Loading,
  Panel,
  Pill,
  TextArea,
  TextField,
  formatMoney,
} from "@/components/ui";
import { honestyNotes, useApi } from "@/hooks/useApi";
import { refreshChrome, useChrome } from "@/hooks/useChrome";

interface Draft {
  title: string;
  problem: string;
  jurisdiction: string;
  comparators: string;
  keywords: string;
  code: string;
  cutOff: string;
  budget: string;
  allowNetwork: boolean;
}

const STEPS = [
  { key: "brief", label: "Research brief", blurb: "the question, in the researcher's words" },
  { key: "design", label: "Research design", blurb: "scope, comparators and the date the reading stops" },
  { key: "sources", label: "Research sources", blurb: "what this project may read, and what it may pay for" },
  { key: "ai", label: "AI configuration", blurb: "the model on this machine and the money ceiling" },
  { key: "review", label: "Review and create", blurb: "one page, then one request" },
] as const;

function splitList(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function costTone(classification: ProviderRow["cost_class"]): "ok" | "warn" | "bad" | "neutral" {
  if (classification === "PAID") return "bad";
  if (classification === "OPTIONAL_PAID") return "warn";
  if (classification === "LOCAL" || classification === "HUMAN") return "neutral";
  return "ok";
}

function ProviderTable({ rows }: { rows: ProviderRow[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[12.5px]">
        <thead>
          <tr className="border-b border-rule text-left">
            <th className="label-caps py-1.5">provider</th>
            <th className="label-caps py-1.5">type</th>
            <th className="label-caps py-1.5">cost</th>
            <th className="label-caps py-1.5">access</th>
            <th className="label-caps py-1.5">state on this machine</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className="border-b border-rule/60 align-top last:border-0">
              <td className="py-1.5 pr-3">
                <div>{row.label}</div>
                <code className="text-[11px] text-ink-faint">{row.id}</code>
              </td>
              <td className="py-1.5 pr-3 text-ink-soft">
                {row.capabilities?.length ? row.capabilities.join(", ") : "source adapter"}
              </td>
              <td className="py-1.5 pr-3">
                <Pill tone={costTone(row.cost_class)} title={row.cost_class === "PAID" || row.cost_class === "OPTIONAL_PAID" ? "a call here can incur a charge, so it is refused while the paid switch is off" : "no cash cost"}>
                  {row.cost_class.toLowerCase().replace(/_/g, " ")}
                </Pill>
              </td>
              <td className="py-1.5 pr-3 text-ink-soft" title={row.note}>
                {row.requires_key
                  ? (row.key_configured ? "key present in the environment" : "no key set")
                  : row.cost_class === "FREE_KEY_REQUIRED"
                    ? (row.key_configured ? "optional key present" : "key optional, none set")
                    : "no key needed"}
              </td>
              <td className="py-1.5">
                <Pill tone={row.enabled ? "info" : "machine"} title="counted from the switches in this process; a page cannot prove a live connection to a source">
                  {row.enabled ? "enabled" : "off"}
                </Pill>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ModelCard({ model, loading }: { model: ModelStatusView | null; loading: boolean }) {
  if (loading && !model) return <Loading label="asking the local runtime what it holds…" />;
  if (!model) {
    return (
      <p className="text-[12.5px] text-ink-faint">
        the runtime was not reachable for this read, so nothing about model availability is claimed here.
      </p>
    );
  }
  const configured = model.configured.model || "";
  const installed = model.listing.models ?? [];
  const tone = model.inference_possible ? "ok" : model.status === "unreachable" ? "bad" : "warn";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={tone} title="this is the answer the runtime gave when this page asked it">
          {model.status.replace(/_/g, " ")}
        </Pill>
        <code className="text-[12.5px]">{model.configured.backend}</code>
        <code className="text-[12.5px] text-ink-soft">{configured || "no model configured"}</code>
        <span className="text-[11.5px] text-ink-faint">{installed.length} model(s) installed</span>
      </div>
      {installed.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {installed.map((name) => (
            <Pill
              key={name}
              tone={configured && (name === configured || name.split(":")[0] === configured.split(":")[0]) ? "ok" : "neutral"}
              title={configured && name === configured ? "the configured model" : "installed, but not what this installation is set to use"}
            >
              {name}
            </Pill>
          ))}
        </div>
      )}
      {model.configured.reason && <p className="text-[12px] text-ink-soft">{model.configured.reason}</p>}
      {model.fix && <p className="text-[12px] text-verdigris">to change it: {model.fix}</p>}
      {model.listing.pull_command && (
        <p className="text-[12px] text-ink-soft">
          install the configured model with <code>{model.listing.pull_command}</code>
        </p>
      )}
      <p className="text-[11.5px] text-ink-faint">
        the model name is never substituted: if this model is absent, the run records inference as
        unavailable rather than quietly using another one.
      </p>
    </div>
  );
}

export function NewProjectWizard() {
  const navigate = useNavigate();
  const chrome = useChrome();
  const providers = useApi<ProvidersView>(() => api.system.providers(), []);
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState<Draft>({
    title: "",
    problem: "",
    jurisdiction: "India",
    comparators: "",
    keywords: "",
    code: "",
    cutOff: "",
    budget: "",
    allowNetwork: true,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [made, setMade] = useState<{ project: ProjectDetail; budgetNote: string; network: string } | null>(null);

  const defaults = chrome.settings?.budget;
  const ceiling = draft.budget.trim() === "" ? String(defaults?.default_project_budget_inr ?? 200) : draft.budget;
  const set = (patch: Partial<Draft>) => setDraft((prev) => ({ ...prev, ...patch }));
  const canAdvance = step !== 0 || draft.title.trim().length >= 3;

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {
        title: draft.title.trim(),
        research_problem: draft.problem.trim(),
        jurisdiction: draft.jurisdiction.trim() || "India",
        comparators: splitList(draft.comparators),
        keywords: splitList(draft.keywords),
        budget_inr: Number(ceiling),
      };
      if (draft.code.trim()) body.code = draft.code.trim().toUpperCase();
      if (draft.cutOff) body.cut_off_date = draft.cutOff;

      const created = (await api.projects.create(body)) as {
        project: ProjectDetail;
        budget_note?: string;
      };
      let network = "the project keeps the platform default: free providers may be read, paid ones refused";
      if (!draft.allowNetwork) {
        await api.projects.update(created.project.code, {
          allow_network: false,
          actor: getActor().name,
        });
        network = "outbound lookups are switched off for this project, so it reads local records only";
      }
      setMade({
        project: { ...created.project, allow_network: draft.allowNetwork },
        budgetNote: created.budget_note ?? "",
        network,
      });
      refreshChrome();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setBusy(false);
    }
  }

  if (made) {
    return (
      <div className="space-y-4">
        <Panel
          title={`${made.project.code} exists`}
          subtitle="One row in research_projects, written by one request. No topic, source or claim was invented to make it look started."
          actions={<Pill tone="ok">created</Pill>}
        >
          <KeyValue
            entries={[
              ["title", made.project.title],
              ["jurisdiction", made.project.jurisdiction],
              ["comparators", made.project.comparator_jurisdictions?.join(", ") || "none"],
              ["budget ceiling", formatMoney(made.project.budget_max_inr)],
              ["paid-API budget", `${formatMoney(made.project.paid_api_budget_inr)} — ${made.project.paid_api_approved ? "approved" : "not approved"}`],
              ["network", made.network],
              ["created as", getActor().name || "an unnamed actor (the audit row records the request id)"],
            ]}
          />
          {made.budgetNote && <p className="mt-2 text-[12px] text-ink-faint">{made.budgetNote}</p>}
          <div className="mt-4 space-y-2">
            <p className="label-caps">the next action</p>
            <p className="text-[13px] text-ink-soft">
              Generate scored topics. Topic discovery is the first stage of the workflow, and the protocol
              that follows it is only a plan until a person approves it.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                tone="primary"
                onClick={() => navigate(`/projects/${made.project.code}/overview`, { state: { justCreated: true } })}
              >
                open the workspace
              </Button>
              <Button onClick={() => navigate(`/projects/${made.project.code}/topics`, { state: { justCreated: true } })}>
                go straight to topic discovery
              </Button>
              <LinkButton to="/projects/new">start another brief</LinkButton>
            </div>
          </div>
          <Assurance items={[made.project.guarantees?.[0]]} />
        </Panel>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <header className="page-rise">
        <p className="eyebrow">New project</p>
        <h1 className="page-title mt-1.5">New research project</h1>
        <p className="page-lede mt-2 max-w-[64ch]">
          Five steps. Nothing is written until the last one, and the request that writes it is a single
          <code> POST /projects</code>.
        </p>
      </header>

      <ol className="flex flex-wrap gap-1.5" aria-label="Steps">
        {STEPS.map((entry, index) => (
          <li key={entry.key}>
            <button
              type="button"
              onClick={() => index <= step && setStep(index)}
              disabled={index > step}
              aria-current={index === step ? "step" : undefined}
              className={`inline-flex min-h-[30px] items-center rounded-control border px-2.5 py-1 text-[12.5px] transition-colors ${
                index === step
                  ? "border-navy bg-navy font-medium text-paper"
                  : index < step
                    ? "border-verdigris/40 bg-verdigris/8 text-verdigris"
                    : "border-rule text-ink-faint"
              }`}
              title={index < step ? "return to this step" : entry.blurb}
            >
              {index + 1}. {entry.label}
            </button>
          </li>
        ))}
      </ol>

      {error && <ErrorState error={error} />}

      {step === 0 && (
        <Panel title="Research brief" subtitle="The problem as you would state it in a proposal. Later steps never rewrite this text; the manuscript cites it.">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <TextField
                label="working title"
                value={draft.title}
                onChange={(title) => set({ title })}
                placeholder="Attribution and accountability for agentic AI in Indian financial regulation"
              />
            </div>
            <div className="sm:col-span-2">
              <TextArea
                label="the research problem"
                value={draft.problem}
                onChange={(problem) => set({ problem })}
                rows={5}
                placeholder="What is unsettled, why it matters, and what the paper intends to establish."
              />
            </div>
            <TextField label="primary jurisdiction" value={draft.jurisdiction} onChange={(jurisdiction) => set({ jurisdiction })} />
            <p className="self-end text-[11.5px] text-ink-faint">
              {draft.title.trim().length < 3
                ? "a title of at least three characters is what the backend requires"
                : "the brief can be edited later; the protocol generated from it needs a human approval either way"}
            </p>
          </div>
        </Panel>
      )}

      {step === 1 && (
        <Panel title="Research design" subtitle="Scope, in the two ways scope is actually enforced here: which other jurisdictions count, and where the reading stops.">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <TextField
              label="comparator jurisdictions"
              value={draft.comparators}
              onChange={(comparators) => set({ comparators })}
              placeholder="United Kingdom, European Union, Singapore"
              hint="comma separated; comparative work is reported per jurisdiction, never blended"
            />
            <TextField
              label="keywords"
              value={draft.keywords}
              onChange={(keywords) => set({ keywords })}
              placeholder="algorithmic accountability, digital lending, vicarious liability"
              hint="used to score sources and to shape search strings"
            />
            <label className="text-[12.5px]">
              <span className="label-caps">cut-off date</span>
              <input
                type="date"
                value={draft.cutOff}
                onChange={(event) => set({ cutOff: event.target.value })}
                className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px]"
              />
              <span className="mt-1 block text-[11.5px] text-ink-faint">
                material dated after this is out of scope; leave empty to keep no boundary
              </span>
            </label>
            <TextField
              label="project code (optional)"
              value={draft.code}
              onChange={(code) => set({ code })}
              placeholder="auto-generated if left empty"
              hint="one project, one code — the code is also what a deletion must repeat"
            />
          </div>
        </Panel>
      )}

      {step === 2 && (
        <Panel
          title="Research sources"
          subtitle="Twenty-one adapters ship with this build. The list is what the process has switched on; it is not a claim that any of them answered."
          actions={providers.loading && !providers.data ? <Loading label="reading providers…" /> : undefined}
        >
          {providers.error && <ErrorState error={providers.error} retry={providers.reload} />}
          <label className="flex items-start gap-2 text-[13px]">
            <input
              type="checkbox"
              checked={draft.allowNetwork}
              onChange={(event) => set({ allowNetwork: event.target.checked })}
              className="mt-1"
            />
            <span>
              allow this project to read free online sources
              <span className="block text-[11.5px] text-ink-faint">
                unchecking writes <code>allow_network=false</code> on the project row, so lookups use local
                records only. Paid calls stay refused either way.
              </span>
            </span>
          </label>
          <div className="mt-4">
            <ProviderTable rows={providers.data?.providers ?? []} />
          </div>
          <Assurance
            items={[
              providers.data?.assertion as string,
              providers.data ? `paid-API calls globally ${providers.data.paid_apis_allowed ? "allowed by the switch" : "refused by the switch"}` : "",
              ...honestyNotes(providers.data),
            ]}
            tone="warn"
          />
        </Panel>
      )}

      {step === 3 && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Panel
            title="Local model"
            subtitle="Read from the runtime when this page loaded. A hosted endpoint is never probed from the browser path, so a credential never travels to a third party for a status light."
            actions={<Button onClick={refreshChrome}>re-check</Button>}
          >
            <ModelCard model={chrome.model} loading={chrome.loading} />
          </Panel>
          <Panel title="Money" subtitle="The ceiling is a limit on what a person may choose to spend. Nothing here is charged by the platform.">
            <label className="block text-[12.5px]">
              <span className="label-caps">project budget ceiling (INR)</span>
              <input
                value={draft.budget}
                onChange={(event) => set({ budget: event.target.value.replace(/[^\d.]/g, "").slice(0, 10) })}
                placeholder={String(defaults?.default_project_budget_inr ?? 200)}
                className="mt-1 w-full max-w-[12rem] rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[13px] tabular-nums"
              />
              <span className="mt-1 block text-[11.5px] text-ink-faint">
                blank keeps the platform default of {formatMoney(defaults?.default_project_budget_inr ?? 200)};
                a warning appears at {Math.round(Number(defaults?.spend_warning_threshold ?? 0.8) * 100)}% of it
              </span>
            </label>
            <KeyValue
              entries={[
                ["paid-API budget", formatMoney(defaults?.default_paid_api_budget_inr ?? 0)],
                ["any paid call needs approval", defaults?.require_approval_for_any_paid_call ? "yes" : "no"],
                ["largest single paid call", formatMoney(defaults?.max_single_paid_call_inr ?? 0)],
                ["paid switch (LRP_ALLOW_PAID_APIS)", chrome.settings?.network.allow_paid_apis ? "on" : "off"],
              ]}
            />
            <p className="mt-2 text-[12px] text-ink-soft">
              No route in this API turns paid spend on. It needs the process-wide switch, the project
              column set outside the API, and an approved <code>PAID_API_SPEND</code> gate covering each
              call — so the wizard shows the state and leaves it alone.
            </p>
            {chrome.settings?.text_to_llm.allow_manuscript_text_to_external_llm === false && (
              <p className="mt-2 text-[12px] text-oxblood">
                manuscript text is blocked from any external model on this installation; draft prose stays
                on this machine.
              </p>
            )}
          </Panel>
        </div>
      )}

      {step === 4 && (
        <Panel
          title="Review and create"
          subtitle="Exactly what the request will send. Creating a project writes one row and starts nothing."
          actions={<Pill tone="neutral">step 5 of 5</Pill>}
        >
          <KeyValue
            entries={[
              ["title", draft.title.trim()],
              ["research problem", draft.problem.trim() || "not written yet"],
              ["jurisdiction", draft.jurisdiction.trim() || "India"],
              ["comparators", splitList(draft.comparators).join(", ") || "none"],
              ["keywords", splitList(draft.keywords).join(", ") || "none"],
              ["code", draft.code.trim().toUpperCase() || "generated on create"],
              ["cut-off date", draft.cutOff || "no boundary"],
              ["budget ceiling", formatMoney(ceiling)],
              ["paid-API budget", `${formatMoney(defaults?.default_paid_api_budget_inr ?? 0)} — disabled`],
              ["network", draft.allowNetwork ? "free providers only" : "off for this project"],
              ["model", `${chrome.model?.configured.backend ?? "unknown"} · ${chrome.model?.configured.model ?? "none"} (${chrome.model?.status.replace(/_/g, " ") ?? "not tested"})`],
            ]}
          />
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Button tone="primary" onClick={create} disabled={busy || draft.title.trim().length < 3}>
              {busy ? "creating…" : "create the project"}
            </Button>
            <span className="text-[11.5px] text-ink-faint">
              {getActor().name
                ? `audited as ${getActor().name}`
                : "no operator name is set; the audit row will record the request without a person — set one in the header to be credited"}
            </span>
          </div>
          <Assurance
            items={[
              "the project starts at INR 0 spent with a paid-API budget of zero",
              "no source is contacted by pressing this button",
              "the protocol, the thesis and every verification decision still need a named human",
            ]}
          />
        </Panel>
      )}

      <div className="flex items-center justify-between gap-2">
        <Button onClick={() => setStep((s) => Math.max(0, s - 1))} disabled={step === 0}>
          back
        </Button>
        <div className="flex items-center gap-2">
          <span className="label-caps">
            {step + 1} / {STEPS.length} · {STEPS[step].blurb}
          </span>
          {step < STEPS.length - 1 ? (
            <Button tone="primary" onClick={() => setStep((s) => s + 1)} disabled={!canAdvance} title={canAdvance ? undefined : "a working title of at least three characters is required"}>
              continue
            </Button>
          ) : (
            <LinkButton to="/projects">cancel and list projects</LinkButton>
          )}
        </div>
      </div>
    </div>
  );
}
