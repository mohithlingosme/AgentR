/**
 * Platform-level state: the switches that decide what the whole installation is allowed to do.
 *
 * This page reads `/settings`, `/providers`, `/schema` and `/scheduler`. It changes nothing: every
 * value here is set by an environment variable the operator controls, and the page says which one —
 * because a UI that quietly flips a paid-API switch would defeat the guarantee the switch exists for.
 */
import { api } from "@/api/client";
import type { ProvidersView, SchedulerState, SchemaView, SettingsView } from "@/api/types";
import { ResearcherProfilePanel } from "@/components/ResearcherProfile";
import { useApi } from "@/hooks/useApi";
import {
  Assurance,
  Button,
  DataTable,
  ErrorState,
  KeyValue,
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

  const reload = () => {
    settings.reload();
    providers.reload();
    schema.reload();
    scheduler.reload();
  };

  const flat = settings.data;

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Configuration</p>
          <h1 className="page-title mt-1.5">Platform settings</h1>
          <p className="page-lede mt-2 max-w-[70ch]">
            Read from the running process. The researcher profile is the one thing that is yours to
            edit here; the switches are set by the operator in the environment. Secrets are never
            printed — the settings endpoint returns presence flags, not values.
          </p>
        </div>
        <Button onClick={reload}>refresh</Button>
      </header>

      <ResearcherProfilePanel />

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
            Turning a switch here would be the point: none of these values is editable from the browser,
            because each one is an environment variable the operator sets deliberately.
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
