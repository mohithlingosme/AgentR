/**
 * Platform-level state: the switches that decide what the whole installation is allowed to do.
 *
 * This page reads `/settings`, `/providers`, `/schema` and `/scheduler`. It changes nothing: every
 * value here is set by an environment variable the operator controls, and the page says which one —
 * because a UI that quietly flips a paid-API switch would defeat the guarantee the switch exists for.
 */
import { api } from "@/api/client";
import type { CapabilitiesView, DataTransferView, ProvidersView, SchedulerState, SchemaView, SettingsView } from "@/api/types";
import { ResearcherProfilePanel } from "@/components/ResearcherProfile";
import { ResearchIntelligenceConsole } from "@/components/ResearchIntelligenceConsole";
import { useApi } from "@/hooks/useApi";
import {
  Assurance,
  Button,
  DataTable,
  ErrorState,
  KeyValue,
  LinkButton,
  Loading,
  Panel,
  Pill,
  StatePill,
  formatNumber,
} from "@/components/ui";

type Dict = Record<string, unknown>;

/**
 * A switch that grants permission reads as a warning, not an all-clear: `allow_paid_apis` being on is
 * the thing a reader must notice, not the thing that looks normal.
 */
function flagTone(value: unknown): "ok" | "warn" | "bad" | "neutral" {
  if (typeof value === "boolean") return value ? "warn" : "ok";
  return "neutral";
}

const COST_TONE: Record<string, "ok" | "warn" | "bad" | "neutral" | "machine"> = {
  FREE: "ok",
  FREE_KEY_REQUIRED: "neutral",
  LOCAL: "machine",
  HUMAN: "neutral",
  OPTIONAL_PAID: "warn",
  PAID: "bad",
};

/** Money is shown as recorded, including zero; a zero ceiling is never hidden or rounded up. */
function inr(value: number | null | undefined): string {
  return `₹${Number(value ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

function SwitchTable({ section }: { section: Dict }) {
  const entries = Object.entries(section).sort(([a], [b]) => a.localeCompare(b));
  return (
    <DataTable
      rows={entries}
      rowKey={([key]) => key}
      columns={[
        { key: "k", label: "setting", render: ([key]) => <code>{key}</code> },
        {
          key: "v",
          label: "value",
          render: ([, value]) => {
            const shown = typeof value === "boolean" ? (value ? "on" : "off") : Array.isArray(value) ? `${value.length} listed` : String(value);
            return <Pill tone={flagTone(value)}>{shown}</Pill>;
          },
        },
      ]}
      dense
    />
  );
}

export function PlatformSettings() {
  const settings = useApi<SettingsView | null>(() => api.system.settings(), []);
  const providers = useApi<ProvidersView | null>(() => api.system.providers(), []);
  const schema = useApi<SchemaView | null>(() => api.system.schema(), []);
  const scheduler = useApi<SchedulerState | null>(() => api.jobs.scheduler(), []);
  const capabilities = useApi<CapabilitiesView | null>(() => api.system.capabilities(), []);
  const transfer = useApi<DataTransferView | null>(() => api.system.dataTransfer(), []);

  const reload = () => {
    settings.reload();
    providers.reload();
    schema.reload();
    scheduler.reload();
    capabilities.reload();
    transfer.reload();
  };

  const flat = settings.data;

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Configuration</p>
          <h1 className="page-title mt-1.5">Platform settings</h1>
          <p className="page-lede mt-2 max-w-[70ch]">
            A read-only view of the running process. Edit allowlisted settings and credentials on the
            dedicated Environment configuration page; this overview never prints secrets — it shows
            presence flags, not values. Saved changes there require a restart to apply.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <LinkButton to="/platform/environment" tone="primary">environment configuration</LinkButton>
          <Button onClick={reload}>refresh</Button>
        </div>
      </header>

      <Panel
        title="External transfer disclosure"
        subtitle="Shown before any model call could leave this machine: where text would go, which data categories need approval, the purpose, known retention and training terms, and the approval version bound to this destination."
        actions={
          <Pill tone={transfer.data?.destination.external ? "warn" : "ok"}>
            {transfer.data?.destination.external ? "external endpoint" : "local only"}
          </Pill>
        }
      >
        {transfer.error && <ErrorState error={transfer.error} retry={transfer.reload} />}
        {transfer.loading && !transfer.data && <Loading label="reading the transfer disclosure…" />}
        {transfer.data && (
          <div className="space-y-3">
            <KeyValue
              entries={[
                ["destination", transfer.data.destination.destination_id || "none configured"],
                ["backend / model", `${transfer.data.destination.backend}${transfer.data.destination.model ? ` · ${transfer.data.destination.model}` : ""}`],
                ["local by default", transfer.data.local_by_default ? "yes" : "no"],
                ["purpose", transfer.data.purpose],
                ["retention", transfer.data.terms.retention],
                ["training", transfer.data.terms.training],
                ["restricted documents", formatNumber(transfer.data.restricted_document_count)],
              ]}
            />
            <DataTable
              rows={transfer.data.data_categories}
              rowKey={(row) => row.id}
              columns={[
                { key: "category", label: "data category", render: (row) => <code>{row.id}</code> },
                { key: "gate", label: "approval gate", render: (row) => <code>{row.approval_gate}</code> },
                { key: "switch", label: "global switch", render: (row) => <Pill tone={row.global_switch_enabled ? "warn" : "ok"}>{row.global_switch_enabled ? "on" : "off"}</Pill> },
                {
                  key: "approval",
                  label: "approval",
                  render: (row) => (
                    <span>
                      {row.approval.state}
                      {row.approval.approval_version ? ` · ${row.approval.approval_version}` : " · no approval record"}
                    </span>
                  ),
                },
              ]}
              dense
            />
            <p className="mt-2 text-[12px] text-ink-faint">{transfer.data.approval_rule} Nothing is sent by reading this panel.</p>
          </div>
        )}
      </Panel>

      <ResearcherProfilePanel />

      <Panel
        title="Capability and budget snapshot"
        subtitle="One read-only answer to what this machine can reach and what it may spend. Querying it sends no provider request, writes nothing and returns no credential values."
        actions={<Pill tone="neutral">read-only</Pill>}
      >
        {capabilities.error && <ErrorState error={capabilities.error} retry={capabilities.reload} />}
        {capabilities.loading && !capabilities.data && <Loading label="reading the capability snapshot…" />}
        {capabilities.data && (
          <div className="space-y-3">
            <KeyValue
              entries={[
                [
                  "providers",
                  `${formatNumber(capabilities.data.providers.enabled.length)} of ${formatNumber(capabilities.data.providers.count)} enabled`,
                ],
                [
                  "paid path",
                  <Pill key="paid" tone={capabilities.data.network.allow_paid_apis ? "bad" : "ok"}>
                    {capabilities.data.network.allow_paid_apis ? "paid APIs allowed" : "paid APIs blocked"}
                  </Pill>,
                ],
                [
                  "offline mode",
                  <Pill key="offline" tone={capabilities.data.network.offline_mode ? "ok" : "warn"}>
                    {capabilities.data.network.offline_mode ? "on" : "off"}
                  </Pill>,
                ],
                [
                  "environment configuration",
                  capabilities.data.environment.status === "ok"
                    ? `${capabilities.data.environment.setting_count ?? 0} allowlisted settings in ${capabilities.data.environment.group_count ?? 0} groups; values and secrets never included`
                    : `${capabilities.data.environment.status}: ${capabilities.data.environment.message ?? ""}`,
                ],
                [
                  "pending restart settings",
                  capabilities.data.environment.pending?.length
                    ? capabilities.data.environment.pending.join(", ")
                    : "none",
                ],
                [
                  "backups on disk",
                  `${formatNumber(capabilities.data.backups.count)} — ${capabilities.data.backups.healthy ? "latest bundle matches the backup format" : "no verified-format backup on disk"}`,
                ],
              ]}
            />

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div className="surface p-3">
                <p className="label-caps">budget ceilings (defaults)</p>
                <KeyValue
                  entries={[
                    ["project budget", inr(capabilities.data.budget.defaults.project_budget_inr)],
                    ["paid API budget", inr(capabilities.data.budget.defaults.paid_api_budget_inr)],
                    ["max single paid call", inr(capabilities.data.budget.defaults.max_single_paid_call_inr)],
                    [
                      "approval for any paid call",
                      String(capabilities.data.budget.defaults.require_approval_for_any_paid_call),
                    ],
                  ]}
                />
              </div>
              <div className="surface p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="label-caps">project budgets</p>
                  <Pill tone={(capabilities.data.budget.zero_budget_projects ?? 0) > 0 ? "warn" : "neutral"}>
                    {formatNumber(capabilities.data.budget.zero_budget_projects ?? 0)} zero-budget
                  </Pill>
                </div>
                {capabilities.data.budget.projects.length === 0 ? (
                  <p className="mt-2 text-[12px] text-ink-faint">
                    No projects yet. The default ceilings above still apply, and a zero ceiling is
                    shown as {inr(0)} rather than treated as unlimited.
                  </p>
                ) : (
                  <div className="mt-2">
                    <DataTable
                      rows={capabilities.data.budget.projects}
                      rowKey={(row) => `${row.project_id}`}
                      columns={[
                        { key: "code", label: "project", render: (row) => <code>{row.code}</code> },
                        { key: "budget", label: "project budget", align: "right", render: (row) => inr(row.budget_max_inr) },
                        { key: "spent", label: "spent", align: "right", render: (row) => inr(row.spent_inr) },
                        { key: "paid", label: "paid API budget", align: "right", render: (row) => inr(row.paid_api_budget_inr) },
                        {
                          key: "state",
                          label: "ceiling",
                          render: (row) =>
                            row.zero_budget ? <Pill tone="warn">zero budget</Pill> : <Pill tone="ok">recorded</Pill>,
                        },
                      ]}
                      dense
                    />
                  </div>
                )}
              </div>
            </div>
            <p className="text-[12px] text-ink-soft">{capabilities.data.budget.note}</p>
            <Assurance
              items={[
                capabilities.data.note,
                capabilities.data.providers.assertion,
                capabilities.data.environment.note,
                capabilities.data.backups.note,
              ]}
            />
          </div>
        )}
      </Panel>

      <ResearchIntelligenceConsole />

      {settings.error && <ErrorState error={settings.error} retry={settings.reload} />}
      {settings.loading && !settings.data && <Loading />}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel title="Money" subtitle="The ceiling that applies before any project-level approval.">
          <SwitchTable section={(flat?.budget ?? {}) as Dict} />
          <p className="mt-2 text-[12px] text-ink-faint">
            {flat?.paid_providers_enabled?.length
              ? `providers whose paid path is switched on: ${flat.paid_providers_enabled.join(", ")}`
              : "no provider has a paid path switched on"}
          </p>
        </Panel>
        <Panel title="Network" subtitle="What the platform may reach, and whether it may pay for the privilege.">
          <SwitchTable section={(flat?.network ?? {}) as Dict} />
          <p className="mt-2 text-[12px] text-amber">
            These values are shown read-only on this overview. Supported variables can be changed by a
            named human operator on the Environment configuration page; each save is validated first and
            reported as requiring a restart.
          </p>
        </Panel>
        <Panel title="Uploads and text sent to a model" subtitle="Local documents are not handed to a remote model unless the operator allows it.">
          <KeyValue
            entries={[
              ...Object.entries((flat?.uploads ?? {}) as Dict).map(([k, v]) => [k, Array.isArray(v) ? v.join(", ") : String(v)] as [string, string]),
              ...Object.entries((flat?.text_to_llm ?? {}) as Dict).map(([k, v]) => [k, String(v)] as [string, string]),
            ]}
          />
        </Panel>
        <Panel title="Security and audit" subtitle="The API key itself is never returned by any endpoint.">
          <SwitchTable section={(flat?.security ?? {}) as Dict} />
          <KeyValue
            entries={[["audit_retention_days", String(flat?.audit_retention_days ?? "—")], ...Object.entries((flat?.flags ?? {}) as Dict).map(([k, v]) => [k, String(v)] as [string, string])]}
          />
          <p className="mt-2 text-[12px] text-ink-faint">
            <code>api_access_key</code> is reported as{" "}
            <code>{String(((flat?.security ?? {}) as Dict).api_access_key || "not set")}</code> — the
            presence of a key, never its value.
          </p>
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel
          title="Providers"
          subtitle="What each integration is configured to do on this machine. This table reports configuration; it does not send a request, so nothing here is a live reachability test."
          actions={
            <div className="flex items-center gap-2">
              <Pill tone="neutral">
                {providers.data?.enabled?.length ?? 0} of {providers.data?.providers.length ?? 0} enabled
              </Pill>
              <Pill tone={providers.data?.paid_apis_allowed ? "bad" : "ok"} title="LRP_ALLOW_PAID_APIS">
                {providers.data?.paid_apis_allowed ? "paid path allowed" : "paid path blocked"}
              </Pill>
            </div>
          }
        >
          {providers.error && <ErrorState error={providers.error} retry={providers.reload} />}
          {providers.loading && !providers.data && <Loading />}
          <DataTable
            rows={providers.data?.providers ?? []}
            rowKey={(row, index) => String(row.id ?? index)}
            empty="the registry returned no adapters"
            columns={[
              {
                key: "label",
                label: "provider",
                render: (row) => (
                  <div>
                    <div>{row.label || row.id}</div>
                    <code className="text-[11px] text-ink-faint">{row.id}</code>
                  </div>
                ),
              },
              {
                key: "cost_class",
                label: "cost class",
                render: (row) => (
                  <Pill tone={COST_TONE[row.cost_class] ?? "neutral"} title="declared by the adapter, checked at import">
                    {row.cost_class.toLowerCase().replace(/_/g, " ")}
                  </Pill>
                ),
              },
              {
                key: "key",
                label: "key",
                render: (row) =>
                  !row.requires_key ? (
                    <span className="text-[12px] text-ink-faint">none needed</span>
                  ) : row.key_configured ? (
                    <Pill tone="ok" title="a key is present in the environment; its value is never returned">
                      configured
                    </Pill>
                  ) : (
                    <Pill tone="warn">key missing</Pill>
                  ),
              },
              {
                key: "state",
                label: "state on this machine",
                render: (row) => (
                  <Pill tone={row.enabled ? "info" : "machine"} title={row.note}>
                    {row.enabled ? "enabled" : "off"}
                  </Pill>
                ),
              },
              {
                key: "capabilities",
                label: "what it offers",
                align: "right",
                render: (row) => (
                  <span className="text-[11.5px] text-ink-faint" title={(row.capabilities ?? []).join("\n")}>
                    {(row.capabilities ?? []).length} capability(ies)
                  </span>
                ),
              },
              { key: "throttle", label: "min gap", align: "right", render: (row) => `${row.min_interval_ms ?? 0} ms` },
            ]}
            dense
          />
          <Assurance items={[providers.data?.assertion, providers.data?.note]} />
        </Panel>

        <Panel title="Schema and migrations" subtitle="The ledger is additive: no step drops, renames or truncates anything.">
          {schema.error && <ErrorState error={schema.error} retry={schema.reload} />}
          {schema.loading && !schema.data && <Loading />}
          <KeyValue
            entries={[
              ["version on this database", String(schema.data?.current_version ?? "—")],
              ["head of the migration list", String(schema.data?.head_version ?? "—")],
              [
                "applied steps",
                <span key="applied" title={(schema.data?.applied ?? []).map((s) => `${s.version}: ${s.name}`).join("\n")}>
                  {formatNumber(schema.data?.applied.length ?? 0)} recorded
                </span>,
              ],
              ["pending steps", String(schema.data?.pending.length ?? 0)],
              ["step text changed since applied", String(schema.data?.modified_steps.length ?? 0)],
              ["drift to repair", String(((schema.data?.drift?.missing_tables ?? []).length + Object.keys(schema.data?.drift?.missing_columns ?? {}).length + Object.keys(schema.data?.drift?.missing_indexes ?? {}).length) || 0)],
              ["tables", String(schema.data?.table_count ?? "—")],
              [
                "state",
                <StatePill key="s" state={schema.data?.up_to_date ? "CURRENT" : "MIGRATION_PENDING"} />,
              ],
            ]}
          />
          {(schema.data?.pending.length ?? 0) > 0 && (
            <div className="mt-3">
              <p className="label-caps">waiting to be applied</p>
              <ul className="mt-1 space-y-0.5 text-[12px] text-ink-soft">
                {(schema.data?.pending ?? []).map((step) => (
                  <li key={step.version}>
                    <code>{step.version}</code> {step.name} — {step.summary}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="mt-2 text-[12px] text-ink-soft">
            apply with <code>python -m legalresearch.cli migrate</code> —{" "}
            <code>--dry-run</code> first shows what would change.
          </p>
          <Assurance items={[schema.data?.note, schema.data?.policy, schema.data?.startup_behaviour]} />
        </Panel>
      </div>

      <Panel title="Scheduler" subtitle="Timed jobs are off until the operator says so, and enabling a job is a human act.">
        {scheduler.error && <ErrorState error={scheduler.error} retry={scheduler.reload} />}
        {scheduler.loading && !scheduler.data && <Loading />}
        <KeyValue
          entries={[
            ["apscheduler installed", String(scheduler.data?.library_installed ?? "—")],
            ["version", String(scheduler.data?.library_version ?? "—")],
            ["switch", String(scheduler.data?.switch ?? "—")],
            ["switch value", String(scheduler.data?.switch_value ?? "—")],
            ["timer running", String(scheduler.data?.running ?? "—")],
            ["enabled jobs", String(scheduler.data?.enabled_jobs ?? "—")],
            ["fallback", String(scheduler.data?.fallback ?? "—")],
          ]}
        />
        <Assurance items={[scheduler.data?.note as string, scheduler.data?.how_to_enable as string, scheduler.data?.guarantee as string]} />
      </Panel>
    </div>
  );
}
