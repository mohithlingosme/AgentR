/**
 * Settings -> Environment configuration.
 *
 * A typed form over the backend's allowlisted configuration schema, not a raw .env editor. Secret
 * fields are write-only password inputs: the API never returns their values, they are never copied
 * into browser storage or URLs, there is no reveal control, and the input is cleared after a save.
 * Every save is validated by the backend and reported honestly as restart-required until the
 * process is restarted.
 */
import { useEffect, useState } from "react";

import { ApiError, getActor, setActor, api } from "@/api/client";
import type {
  EnvironmentConfigView,
  EnvironmentInputType,
  EnvironmentMutationView,
  EnvironmentSettingView,
  EnvironmentValidateView,
} from "@/api/types";
import { useApi } from "@/hooks/useApi";
import {
  Assurance,
  Button,
  ErrorState,
  LinkButton,
  Loading,
  Panel,
  Pill,
  TextField,
} from "@/components/ui";
import type { Tone } from "@/components/ui";

const INPUT_CLASS =
  "mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px] text-ink hover:border-ink-faint aria-[invalid=true]:border-oxblood/60";

const STATUS_TONE: Record<string, Tone> = {
  applied: "ok",
  saved_restart_required: "warn",
  validation_failed: "bad",
  not_configured: "machine",
};

const SOURCE_LABEL: Record<string, string> = {
  environment: "process environment",
  dotenv: ".env file",
  default: "compiled default",
  runtime: "runtime value",
  not_configured: "not configured",
};

function inputFromValue(value: string | number | boolean | null | undefined): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function defaultLabel(setting: EnvironmentSettingView): string {
  if (setting.secret) return "never displayed";
  if (setting.default === null || setting.default === undefined || setting.default === "") {
    return setting.required ? "none" : "empty";
  }
  return String(setting.default);
}

function describeError(exc: unknown): string {
  if (exc instanceof ApiError) {
    const raw = (exc.details as { errors?: unknown }).errors;
    const details = Array.isArray(raw) ? raw.map(String).filter(Boolean) : [];
    const suffix = details.length ? ` (${details.join("; ")})` : "";
    return `${exc.message}${suffix}`;
  }
  return exc instanceof Error ? exc.message : String(exc);
}

function SettingCard({
  setting,
  actorReady,
  onChanged,
}: {
  setting: EnvironmentSettingView;
  actorReady: boolean;
  onChanged: () => void;
}) {
  const id = `env-${setting.env_name.toLowerCase()}`;
  const [draft, setDraft] = useState(() => (setting.secret ? "" : inputFromValue(setting.value)));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<"" | "validate" | "save" | "clear">("");
  const [result, setResult] = useState<{ tone: Tone; message: string } | null>(null);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    if (!dirty) {
      setDraft(setting.secret ? "" : inputFromValue(setting.value));
    }
  }, [setting.value, setting.secret, dirty]);

  const edit = (next: string) => {
    setDraft(next);
    setDirty(true);
    setResult(null);
  };

  const validate = async () => {
    setBusy("validate");
    try {
      const response = (await api.environment.validate(setting.env_name, draft)) as EnvironmentValidateView;
      if (response.valid) {
        const normalized =
          !response.secret && response.normalized !== null && response.normalized !== undefined
            ? ` Normalized value: ${response.normalized}`
            : "";
        setResult({ tone: "ok", message: `${response.message}${normalized} Nothing was written.` });
      } else {
        const errors = response.errors.length ? ` ${response.errors.join("; ")}` : "";
        setResult({ tone: "bad", message: `${response.message}${errors}` });
      }
    } catch (exc) {
      setResult({ tone: "bad", message: describeError(exc) });
    } finally {
      setBusy("");
    }
  };

  const save = async () => {
    setBusy("save");
    const sent = draft;
    try {
      const response = (await api.environment.update(setting.env_name, sent)) as EnvironmentMutationView;
      setResult({ tone: response.restart_required ? "warn" : "ok", message: response.message });
      setDirty(false);
      setDraft(setting.secret ? "" : sent);
      if (setting.secret) setConfirming(false);
      onChanged();
    } catch (exc) {
      setResult({ tone: "bad", message: describeError(exc) });
    } finally {
      setBusy("");
    }
  };

  const clear = async () => {
    setBusy("clear");
    try {
      const response = (await api.environment.clear(setting.env_name, setting.env_name)) as EnvironmentMutationView;
      setResult({ tone: response.restart_required ? "warn" : "ok", message: response.message });
      setConfirming(false);
      setDirty(false);
      setDraft(setting.secret ? "" : inputFromValue(response.setting.value));
      onChanged();
    } catch (exc) {
      setResult({ tone: "bad", message: describeError(exc) });
    } finally {
      setBusy("");
    }
  };

  const secretEmpty = setting.secret && draft.length === 0;
  const actionsDisabled = busy !== "" || !actorReady || secretEmpty;
  const invalid = result?.tone === "bad" || setting.validation_errors.length > 0;
  const describedBy = `${id}-description ${id}-rules ${id}-validation ${id}-result`;
  const sourceLabel = SOURCE_LABEL[setting.source] ?? setting.source.replace(/_/g, " ");
  const rules = setting.validation.rules.join(" ");

  const control = () => {
    const shared = {
      id,
      value: draft,
      "aria-invalid": invalid || undefined,
      "aria-describedby": describedBy,
    };
    if (setting.secret) {
      return (
        <input
          {...shared}
          type="password"
          onChange={(event) => edit(event.target.value)}
          autoComplete="new-password"
          spellCheck={false}
          autoCapitalize="off"
          data-1p-ignore="true"
          placeholder={
            setting.configured
              ? "Configured — enter a new value to replace it"
              : "Not configured — enter a value"
          }
          className={INPUT_CLASS}
        />
      );
    }
    const type: EnvironmentInputType = setting.input_type;
    if (type === "select" || type === "boolean") {
      const choices =
        type === "boolean"
          ? ["true", "false"]
          : setting.validation.choices && setting.validation.choices.length
            ? setting.validation.choices
            : [];
      return (
        <select
          {...shared}
          onChange={(event) => edit(event.target.value)}
          className={INPUT_CLASS}
        >
          {!choices.includes(draft) && <option value={draft}>{draft || "—"}</option>}
          {choices.map((choice) => (
            <option key={choice} value={choice}>
              {choice}
            </option>
          ))}
        </select>
      );
    }
    if (type === "json") {
      return (
        <textarea
          {...shared}
          rows={2}
          onChange={(event) => edit(event.target.value)}
          placeholder='{"openalex": 250}'
          className={`${INPUT_CLASS} font-mono text-[12.5px]`}
        />
      );
    }
    if (type === "number") {
      const isInteger = setting.validation.type === "integer";
      return (
        <input
          {...shared}
          type="number"
          step={isInteger ? 1 : "any"}
          min={setting.validation.min ?? undefined}
          max={setting.validation.max ?? undefined}
          onChange={(event) => edit(event.target.value)}
          className={INPUT_CLASS}
        />
      );
    }
    const placeholder =
      type === "list"
        ? ".pdf,.docx,.txt"
        : type === "url"
          ? "https://…"
          : type === "path"
            ? "relative/path or absolute path"
            : type === "boolean"
              ? "true or false"
              : "";
    return (
      <input
        {...shared}
        type={type === "url" ? "url" : "text"}
        onChange={(event) => edit(event.target.value)}
        placeholder={placeholder}
        spellCheck={false}
        autoComplete="off"
        className={INPUT_CLASS}
      />
    );
  };

  return (
    <article className="min-w-0 rounded-card border border-rule bg-paper/45 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-[14.5px] leading-snug">{setting.label}</h3>
          <code className="mt-0.5 block text-[11.5px] text-ink-faint">{setting.env_name}</code>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Pill tone={STATUS_TONE[setting.status] ?? "neutral"}>{setting.status_label}</Pill>
          <Pill tone="neutral" title="Where the active value comes from">
            source: {sourceLabel}
          </Pill>
        </div>
      </div>

      <p id={`${id}-description`} className="mt-2 text-[12.5px] leading-relaxed text-ink-soft">
        {setting.description}
      </p>

      <div id={`${id}-rules`} className="mt-2 space-y-1 text-[11.5px] text-ink-faint">
        <p className="flex flex-wrap items-center gap-1.5">
          <Pill tone={setting.secret ? "info" : "neutral"}>{setting.secret ? "write-only secret" : setting.input_type}</Pill>
          <Pill tone="neutral">{setting.required ? "required" : "optional"}</Pill>
          {setting.restart_required && (
            <Pill tone="machine" title="The process loads configuration at startup; saving never applies live.">
              restart required
            </Pill>
          )}
          <span>
            default: <code>{defaultLabel(setting)}</code>
          </span>
          {setting.secret ? (
            <Pill tone={setting.configured ? "ok" : "machine"}>
              {setting.configured ? "configured — value hidden" : "not configured"}
            </Pill>
          ) : null}
        </p>
        <p>{rules}</p>
      </div>

      <label htmlFor={id} className="label-caps mt-3 block">
        {setting.secret ? "new secret value (existing value is never shown)" : "value"}
      </label>
      {control()}

      {setting.in_environment && (
        <p className="mt-2 text-[11.5px] text-amber">
          Also supplied by the process environment, which takes precedence over <code>.env</code> until
          it is removed there and the application is restarted.
        </p>
      )}

      {setting.validation_errors.length > 0 && (
        <p id={`${id}-validation`} role="alert" className="mt-2 text-[12px] text-oxblood">
          Saved configuration is invalid: {setting.validation_errors.join("; ")}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          onClick={validate}
          disabled={actionsDisabled}
          title={!actorReady ? "Enter your operator name first" : "Validate without writing"}
        >
          {busy === "validate" ? "validating…" : "validate"}
        </Button>
        <Button
          tone="primary"
          onClick={save}
          disabled={actionsDisabled}
          title={
            !actorReady
              ? "Enter your operator name first"
              : setting.secret && secretEmpty
                ? "Enter a new secret value to save"
                : "Validate and save to .env; reported as restart-required"
          }
        >
          {busy === "save" ? "saving…" : "save"}
        </Button>
        {setting.in_dotenv && (
          <Button
            tone="danger"
            onClick={() => setConfirming(true)}
            disabled={busy !== "" || !actorReady}
            title="Remove this saved entry from .env after explicit confirmation"
          >
            clear saved entry…
          </Button>
        )}
        {setting.secret && setting.configured && (
          <span className="text-[11.5px] text-ink-faint">
            Enter a new value to replace; clearing removes the saved entry.
          </span>
        )}
      </div>

      {confirming && (
        <div
          role="alertdialog"
          aria-label={`Confirm clearing ${setting.env_name}`}
          className="mt-3 rounded-card border border-oxblood/45 bg-oxblood/6 p-3"
        >
          <p className="text-[12.5px] text-ink">
            Remove <code>{setting.env_name}</code> from <code>.env</code>? This cannot be undone from the
            page; you would have to enter the value again.
          </p>
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <Button tone="danger" onClick={clear} disabled={busy !== "" || !actorReady}>
              {busy === "clear" ? "clearing…" : `confirm clear ${setting.env_name}`}
            </Button>
            <Button onClick={() => setConfirming(false)} disabled={busy !== ""}>
              cancel
            </Button>
          </div>
        </div>
      )}

      <div id={`${id}-result`} aria-live="polite">
        {result && (
          <p
            role={result.tone === "bad" ? "alert" : "status"}
            className={`mt-2 text-[12px] ${
              result.tone === "bad" ? "text-oxblood" : result.tone === "warn" ? "text-amber" : "text-verdigris"
            }`}
          >
            {result.message}
          </p>
        )}
      </div>
    </article>
  );
}

export function EnvironmentConfiguration() {
  const overview = useApi<EnvironmentConfigView | null>(() => api.environment.overview(), []);
  const [actorName, setActorName] = useState(() => getActor().name);
  const actorReady = actorName.trim().length > 0;
  const data = overview.data;
  const totalSettings = data?.groups.reduce((count, group) => count + group.settings.length, 0) ?? 0;

  const changeActor = (next: string) => {
    setActorName(next);
    setActor(next, "USER");
  };

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Settings</p>
          <h1 className="page-title mt-1.5">Environment configuration</h1>
          <p className="page-lede mt-2 max-w-[76ch]">
            Manage the supported configuration variables and API credentials from a typed form instead
            of editing files by hand. Only recognised settings appear here; each value is validated by
            the backend before a safe, atomic save. Secret values are write-only and are never returned
            to this page. The running service loads configuration at startup, so saved changes are
            reported as requiring a restart.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <LinkButton to="/platform">platform overview</LinkButton>
          <Button onClick={overview.reload}>refresh</Button>
        </div>
      </header>

      <Panel
        title="Operator identity"
        subtitle="Saving, validating or clearing uses this named human operator in the audit trail. Machine-shaped names are refused by the backend."
      >
        <div className="max-w-md">
          <TextField
            label="Named human operator"
            value={actorName}
            onChange={changeActor}
            placeholder="your name"
            hint={
              actorReady
                ? "Recorded on each saved change. Changing this only updates your local operator name."
                : "Enter a name before saving, validating or clearing settings."
            }
          />
        </div>
      </Panel>

      {overview.error && <ErrorState error={overview.error} retry={overview.reload} />}
      {overview.loading && !data && <Loading />}

      {data && (
        <>
          <Panel
            title="Configuration status"
            subtitle={`Allowlisted settings read from ${data.config_file || ".env"} by the backend. Secret values are never included in this response.`}
            actions={
              <div className="flex flex-wrap items-center gap-1.5">
                <Pill tone={data.config_exists ? "ok" : "machine"}>
                  {data.config_file} {data.config_exists ? "present" : "not created yet"}
                </Pill>
                <Pill tone="neutral">{totalSettings} recognised settings</Pill>
              </div>
            }
          >
            {data.config_file_error && (
              <div role="alert" className="mb-3 rounded-card border border-oxblood/45 bg-oxblood/6 p-3 text-[12.5px] text-oxblood">
                The saved configuration file could not be read safely: {data.config_file_error} Writes are
                refused until the file is repaired directly.
              </div>
            )}
            <div
              role="status"
              className={`rounded-card border p-3 text-[12.5px] ${
                data.restart.required
                  ? "border-amber/50 bg-amber/10 text-ink"
                  : "border-verdigris/40 bg-verdigris/8 text-ink"
              }`}
            >
              <p>{data.restart.message}</p>
              {data.restart.pending.length > 0 && (
                <p className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <span className="text-ink-soft">waiting for restart:</span>
                  {data.restart.pending.map((name) => (
                    <code key={name} className="rounded border border-amber/40 bg-paper/60 px-1.5 py-[1px] text-[11px]">
                      {name}
                    </code>
                  ))}
                </p>
              )}
              {data.invalid.length > 0 && (
                <p className="mt-1.5 text-oxblood">
                  invalid saved values: {data.invalid.join(", ")}
                </p>
              )}
            </div>
            <p className="mt-2 text-[12px] text-ink-faint">
              Saving never restarts the service. Use your usual launch procedure to restart the
              application and apply saved values; values saved here are not claimed to be live before
              then.
            </p>
            <Assurance items={[data.policy, data.secrets_policy]} />
          </Panel>

          {data.groups.map((group) => (
            <Panel
              key={group.id}
              title={group.label}
              subtitle={group.description}
              actions={<Pill tone="neutral">{group.settings.length} settings</Pill>}
            >
              <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                {group.settings.map((setting) => (
                  <SettingCard
                    key={setting.env_name}
                    setting={setting}
                    actorReady={actorReady}
                    onChanged={overview.reload}
                  />
                ))}
              </div>
            </Panel>
          ))}
        </>
      )}
    </div>
  );
}
