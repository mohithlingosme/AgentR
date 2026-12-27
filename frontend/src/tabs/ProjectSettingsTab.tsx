/**
 * Project settings: scope, thesis, switches, money and the one destructive act the API exposes.
 *
 * Two things are deliberately absent from this page. There is no control that turns paid APIs on — that
 * is a global environment switch plus a named human gate, and the backend refuses it with 409 rather
 * than ignoring it — and there is no bulk delete anywhere in the product. The redacted settings block is
 * read from `/settings`, which masks anything credential-shaped and never echoes the environment.
 */
import { useState } from "react";

import { api, getActor } from "@/api/client";
import type {
  CostsView,
  ProjectDetail,
  ProvidersView,
  SettingsView,
} from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  DataTable,
  Metric,
  Panel,
  Pill,
  StatePill,
  TextArea,
  TextField,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const NOT_WRITABLE = [
  ["paid_api_budget_inr", "set by the environment, and unlocked by a human PAID_API_SPEND approval"],
  ["paid_api_approved", "a person's decision, never an API field"],
  ["budget_spent_inr", "derived from ledger rows; declaring a cost is a separate act"],
  ["thesis_approved_by", "written only by the FINAL_THESIS gate decision"],
  ["thesis_approved_at", "written only by the FINAL_THESIS gate decision"],
  ["verification_status", "comes from who verified the underlying record"],
  ["is_sample_data", "set when the row was made; the UI cannot relabel demo data as real"],
];

/**
 * An override is a scalar or a short list. The API already keeps run history out of this field, but a
 * value is still previewed rather than pasted whole: a panel that dumps 200 kB is unreadable, not
 * informative.
 */
function previewOverride(value: unknown): string {
  if (value === null || value === undefined) return "—";
  const text = typeof value === "object" ? JSON.stringify(value) : String(value);
  return text.length > 220 ? `${text.slice(0, 220)} …(${text.length} chars)` : text;
}

export function ProjectSettingsTab({ ident, project, onChanged }: TabProps) {
  const detail = useApi<{ project: ProjectDetail }>(() => api.projects.one(ident), [ident]);
  const costs = useApi<CostsView>(() => api.costs.budget(ident), [ident]);
  const stages = useApi<{ stages: string[]; current: string }>(() => api.projects.stages(ident), [ident]);
  const global = useApi<SettingsView>(() => api.system.settings(), []);
  const providers = useApi<ProvidersView>(() => api.system.providers(), []);

  const row = detail.data?.project ?? project;
  /** Detail-only columns: the list view does not carry them, so they read from `GET /projects/{ident}`. */
  const full = detail.data?.project;
  const actor = getActor();
  const [edits, setEdits] = useState<Record<string, unknown>>({});
  const [budget, setBudget] = useState("");
  const [reason, setReason] = useState("");
  const [costItem, setCostItem] = useState("");
  const [costAmount, setCostAmount] = useState("");
  const [costReceipt, setCostReceipt] = useState("");
  const [costProvider, setCostProvider] = useState("");
  const [stage, setStage] = useState("");
  const [confirmCode, setConfirmCode] = useState("");

  function field(key: string, fallback: string | null | undefined): string {
    const next = edits[key];
    if (next !== undefined) return String(next ?? "");
    return String(row?.[key] ?? fallback ?? "");
  }

  function patch(key: string, value: unknown) {
    setEdits((prev) => ({ ...prev, [key]: value }));
  }

  const dirty = Object.keys(edits).length > 0;

  async function saveScope() {
    const body: Record<string, unknown> = { actor: actor.name };
    for (const key of ["title", "research_problem", "abstract", "jurisdiction", "thesis_statement", "status", "cut_off_date"]) {
      if (edits[key] !== undefined && String(edits[key]).trim() !== "") body[key] = String(edits[key]).trim();
    }
    for (const key of ["comparators", "keywords"]) {
      if (edits[key] !== undefined) {
        body[key] = String(edits[key]).split(",").map((item) => item.trim()).filter(Boolean);
      }
    }
    if (edits.allow_network !== undefined) body.allow_network = Boolean(edits.allow_network);
    return api.projects.update(ident, body);
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="ceiling" value={formatMoney(row?.budget_max_inr ?? 0)} hint={`spent ${formatMoney(row?.budget_spent_inr ?? 0)} · remaining ${formatMoney(row?.budget_remaining_inr ?? 0)}`} />
        <Metric
          label="paid-API budget"
          value={formatMoney(row?.paid_api_budget_inr ?? 0)}
          hint={row?.paid_api_approved ? "a person approved a ceiling" : "zero, and no control here can raise it"}
        />
        <Metric label="network for this project" value={row?.allow_network ? "allowed" : "blocked"} hint={global.data?.network.offline_mode ? "global offline mode overrides it" : "free providers only"} />
        <Metric label="LLM backend" value={global.data?.text_to_llm.backend ?? "—"} hint="local Ollama or an OpenAI-compatible endpoint; never required" />
      </div>

      <Panel
        title="Scope and identity"
        subtitle="Only the boxes you touched are sent. A new thesis statement drops the thesis back to PENDING until a human approves the FINAL_THESIS gate."
        actions={
          <div className="flex flex-wrap gap-2">
            <ActionButton
              tone="primary"
              label="save changes"
              disabled={!dirty || !actor.name}
              onDone={() => {
                setEdits({});
                detail.reload();
                onChanged();
              }}
              run={saveScope}
            />
            <Button onClick={() => setEdits({})} disabled={!dirty}>discard</Button>
            <Button onClick={detail.reload}>refresh</Button>
          </div>
        }
      >
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <TextField label="title" value={field("title", "")} onChange={(v) => patch("title", v)} />
          </div>
          <div className="sm:col-span-2">
            <TextArea label="research problem" value={field("research_problem", "")} onChange={(v) => patch("research_problem", v)} rows={2} />
          </div>
          <div className="sm:col-span-2">
            <TextArea label="abstract" value={field("abstract", "")} onChange={(v) => patch("abstract", v)} rows={2} />
          </div>
          <TextField label="primary jurisdiction" value={field("jurisdiction", "India")} onChange={(v) => patch("jurisdiction", v)} />
          <TextField label="cut-off date (ISO)" value={field("cut_off_date", "")} onChange={(v) => patch("cut_off_date", v)} placeholder="2026-12-31" />
          <div className="sm:col-span-2">
            <TextField label="comparator jurisdictions (comma separated)" value={field("comparators", "") || (row?.comparator_jurisdictions ?? []).join(", ")} onChange={(v) => patch("comparators", v)} />
          </div>
          <div className="sm:col-span-2">
            <TextField label="keywords (comma separated)" value={field("keywords", "") || (full?.keywords ?? []).join(", ")} onChange={(v) => patch("keywords", v)} />
          </div>
          <label className="flex items-center gap-2 text-[12.5px]">
            <input
              type="checkbox"
              checked={edits.allow_network === undefined ? Boolean(row?.allow_network) : Boolean(edits.allow_network)}
              onChange={(event) => patch("allow_network", event.target.checked)}
            />
            allow outbound calls to free providers for this project
          </label>
          <div className="self-center text-[11.5px] text-ink-faint">
            {dirty ? `${Object.keys(edits).length} field(s) staged` : "nothing staged"} · signed as <code>{actor.name || "unnamed"}</code> ({actor.kind})
          </div>
        </div>
        <div className="mt-3 border-t border-rule pt-3">
          <TextArea
            label="thesis statement — the claim the whole ledger has to carry"
            value={field("thesis_statement", "")}
            onChange={(v) => patch("thesis_statement", v)}
            rows={3}
          />
          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11.5px] text-ink-faint">
            state <StatePill state={row?.thesis_state} /> · approval is a gate decision, not a field on this form
          </p>
        </div>
      </Panel>

      <Panel title="Pipeline stage" subtitle="Bookkeeping only: setting a stage runs no step and opens no approval.">
        <div className="flex flex-wrap items-end gap-2">
          <label className="block text-[12.5px]">
            <span className="label-caps">stage</span>
            <select
              value={stage || String(row?.current_stage ?? "")}
              onChange={(event) => setStage(event.target.value)}
              className="mt-1 w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
            >
              {(stages.data?.stages ?? []).map((option) => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
          </label>
          <ActionButton
            label="move to stage"
            disabled={!stage || stage === String(row?.current_stage ?? "")}
            onDone={() => {
              setStage("");
              detail.reload();
              onChanged();
            }}
            run={() =>
              api.projects.setStage(ident, {
                stage,
                actor: actor.name || "workspace",
                // Name the stage this panel actually read, so a pipeline step that moved the project
                // while the form sat open answers 409 instead of quietly overwriting it.
                expected_stage: String(row?.stage_version ?? row?.current_stage ?? ""),
              })
            }
          />
          <span className="text-[11.5px] text-ink-faint">currently {String(row?.current_stage || "not started")} · {formatNumber(stages.data?.stages.length ?? 0)} stages defined</span>
        </div>
      </Panel>

      <Panel
        title="Money"
        subtitle="The ceiling is a human act recorded in the audit trail. Spending is declared by the person who paid; the platform only ever records what it observed itself."
      >
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_2fr]">
          <TextField label="new total ceiling (INR)" value={budget} onChange={setBudget} placeholder={String(row?.budget_max_inr ?? 0)} type="number" />
          <TextField label="why the ceiling is changing" value={reason} onChange={setReason} placeholder="stored with the audit entry" />
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          <ActionButton
            humanOnly
            tone="primary"
            label="set the ceiling"
            disabled={!budget || Number(budget) < 0}
            onDone={() => {
              setBudget("");
              detail.reload();
              costs.reload();
              onChanged();
            }}
            run={() => api.costs.setBudget(ident, { budget_max_inr: Number(budget), reason, actor: actor.name })}
          />
          <ActionButton
            humanOnly
            label="declare money I spent"
            disabled={costItem.trim().length < 2 || !costAmount || Number(costAmount) <= 0}
            onDone={() => {
              setCostItem("");
              setCostAmount("");
              setCostReceipt("");
              detail.reload();
              costs.reload();
              onChanged();
            }}
            run={() =>
              api.costs.recordManual(ident, {
                item: costItem.trim(),
                amount_inr: Number(costAmount),
                provider: costProvider.trim(),
                receipt: costReceipt.trim(),
                actor: actor.name,
              })}
          />
        </div>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <TextField label="what was paid for" value={costItem} onChange={setCostItem} placeholder="e.g. ILRR copy of 12 law-report pages" />
          <div className="grid grid-cols-2 gap-2">
            <TextField label="amount (INR)" value={costAmount} onChange={setCostAmount} type="number" placeholder="0" />
            <TextField label="receipt / reference" value={costReceipt} onChange={setCostReceipt} />
          </div>
          <TextField label="who was paid" value={costProvider} onChange={setCostProvider} placeholder="optional" />
        </div>

        <div className="mt-3 border-t border-rule pt-3">
          <p className="label-caps">fields no API call may write</p>
          <DataTable
            rows={NOT_WRITABLE.map(([name, why]) => ({ name, why }))}
            rowKey={(r) => r.name}
            dense
            columns={[
              { key: "name", label: "column", render: (r) => <code className="text-[12px] text-slate">{r.name}</code> },
              { key: "why", label: "because", render: (r) => <span className="text-[12px] text-ink-soft">{r.why}</span> },
            ]}
          />
          <p className="mt-2 text-[12px] text-ink-faint">
            {costs.data?.money_may_leave_this_platform === false
              ? "nothing on this page can move money. A declared cost is a record of money that already left, by hand, somewhere else."
              : ""}
          </p>
        </div>
        <Assurance items={[costs.data?.note, global.data?.redaction]} tone="warn" />
      </Panel>

      <Panel
        title="Effective machine settings"
        subtitle="Read from the running process. Credential-shaped values arrive masked; the environment itself is never returned."
        actions={<Button onClick={() => { global.reload(); providers.reload(); }}>refresh</Button>}
      >
        {global.data && (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div>
              <p className="label-caps">budget</p>
              <ul className="text-[12.5px] text-ink-soft">
                <li>default project ceiling: {formatMoney(global.data.budget.default_project_budget_inr)}</li>
                <li>default paid-API budget: {formatMoney(global.data.budget.default_paid_api_budget_inr)}</li>
                <li>largest single paid call: {formatMoney(global.data.budget.max_single_paid_call_inr)}</li>
                <li>approval needed for any paid call: {global.data.budget.require_approval_for_any_paid_call ? "yes" : "no"}</li>
              </ul>
            </div>
            <div>
              <p className="label-caps">network and model</p>
              <ul className="text-[12.5px] text-ink-soft">
                <li>offline mode: <Pill tone={global.data.network.offline_mode ? "ok" : "warn"}>{global.data.network.offline_mode ? "on" : "off"}</Pill></li>
                <li>paid APIs allowed: <Pill tone={global.data.network.allow_paid_apis ? "bad" : "ok"}>{global.data.network.allow_paid_apis ? "allowed" : "blocked"}</Pill></li>
                <li>requests per run: {formatNumber(global.data.network.max_requests_per_run)}</li>
                <li>manuscript text to an external LLM: {global.data.text_to_llm.allow_manuscript_text_to_external_llm ? "permitted (review this)" : "refused"}</li>
              </ul>
            </div>
            <div>
              <p className="label-caps">uploads and audit</p>
              <ul className="text-[12.5px] text-ink-soft">
                <li>largest upload: {formatNumber(global.data.uploads.upload_max_mb)} MB</li>
                <li>accepted extensions: {global.data.uploads.allow_upload_extensions.join(", ")}</li>
                <li>audit retention: {formatNumber(global.data.audit_retention_days)} days</li>
                <li>API key required: {global.data.security.api_require_key ? "yes" : "no"}</li>
              </ul>
            </div>
            <div>
              <p className="label-caps">where files live</p>
              <ul className="text-[12.5px] text-ink-soft">
                <li><code className="text-[11.5px]">{global.data.security.database_path}</code></li>
                <li>exports: <code className="text-[11.5px]">{global.data.security.export_dir}</code></li>
                <li>paid providers enabled: {global.data.paid_providers_enabled.length ? global.data.paid_providers_enabled.join(", ") : "none"}</li>
              </ul>
            </div>
          </div>
        )}

        <div className="mt-3 border-t border-rule pt-3">
          <p className="label-caps">providers</p>
          <DataTable
            rows={providers.data?.providers ?? []}
            rowKey={(row2) => row2.id}
            dense
            columns={[
              { key: "label", label: "source", render: (r) => <span className="text-[12.5px]">{r.label}</span> },
              { key: "cost", label: "cost class", render: (r) => <Pill tone={r.cost_class === "FREE" || r.cost_class === "LOCAL" ? "ok" : r.cost_class === "HUMAN" ? "neutral" : "warn"}>{r.cost_class}</Pill> },
              { key: "on", label: "enabled", render: (r) => (r.enabled ? <Pill tone="info">yes</Pill> : <Pill tone="machine">no</Pill>) },
              { key: "key", label: "key", render: (r) => (r.requires_key ? (r.key_configured ? <Pill tone="ok">configured</Pill> : <Pill tone="warn">missing</Pill>) : <span className="text-ink-faint">none needed</span>) },
              { key: "caps", label: "what it gives", render: (r) => <span className="text-[11.5px] text-ink-faint">{(r.capabilities ?? []).join(", ") || "—"}</span> },
              { key: "note", label: "", render: (r) => <span className="text-[11.5px] text-ink-faint">{r.note}</span> },
            ]}
            empty="the registry is empty"
          />
          <p className="mt-1 text-[11.5px] text-ink-faint">{providers.data?.assertion}</p>
          <p className="mt-1 text-[11.5px] text-oxblood">
            a key shown as "configured" was supplied by you through the environment. This interface never
            displays, stores or transmits it.
          </p>
        </div>
      </Panel>

      <Panel title="Project overrides" subtitle="Anything this project carries that differs from the machine defaults, with credential-shaped values masked.">
        <DataTable
          rows={Object.entries(full?.settings_overrides ?? {}).map(([key, value]) => ({ key, value: previewOverride(value) }))}
          rowKey={(r) => r.key}
          dense
          empty="no per-project overrides — this project runs on the machine defaults"
          columns={[
            { key: "key", label: "setting", render: (r) => <code className="text-[12px] text-slate">{r.key}</code> },
            { key: "value", label: "value", render: (r) => <span className="text-[12px] text-ink-soft">{r.value}</span> },
          ]}
        />
        <p className="mt-2 text-[11.5px] text-ink-faint">
          guarantees the platform holds to regardless of these values: {full?.guarantees.length ?? 0} recorded
          {(full?.guarantees.length ?? 0) > 0 ? ` — ${full?.guarantees.slice(0, 3).join(" · ")}…` : ""}
        </p>
      </Panel>

      <Panel
        title="Delete this project"
        subtitle="The widest destructive operation this API offers is a single named project, confirmed by typing its own code. The evidence ledger of a project cannot be reconstructed, so read that twice."
      >
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <TextField label={`type ${row?.code ?? ident} to arm the button`} value={confirmCode} onChange={setConfirmCode} placeholder={row?.code ?? ident} />
          <div className="self-end text-[11.5px] text-ink-faint">
            rows removed: everything joined to project id {formatNumber(row?.id ?? 0)} · other projects untouched
          </div>
        </div>
        <div className="mt-2">
          <ActionButton
            humanOnly
            tone="danger"
            label="delete the project"
            confirm={row?.code ?? ident}
            disabled={confirmCode !== (row?.code ?? "") || !actor.name}
            run={() => api.projects.remove(ident, { confirm_code: confirmCode, actor: actor.name })}
          />
        </div>
        <Assurance items={[full?.note, ...(full?.guarantees ?? []).slice(0, 1)]} tone="warn" />
      </Panel>

      <p className="text-[11.5px] text-ink-faint">
        project row last read {formatTime(row?.updated_at)} · code <code>{row?.code ?? ident}</code> · id{" "}
        {formatNumber(row?.id ?? 0)}
      </p>
    </div>
  );
}
