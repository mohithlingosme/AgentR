/**
 * Continuous operations: the state of this installation, and the few actions that change it.
 *
 * Everything on this page is read from, or asked of, the local backend. Destructive actions are
 * refused by the backend unless a named human is the actor and a literal confirmation string is
 * present; the controls below collect both rather than hiding the requirement. Nothing here submits
 * research, approves a gate, contacts an editor or spends money.
 */
import { useState } from "react";

import { api, getActor, setActor } from "@/api/client";
import { useApi } from "@/hooks/useApi";
import {
  Assurance,
  Button,
  DataTable,
  ErrorState,
  KeyValue,
  Loading,
  Metric,
  Panel,
  Pill,
  TextField,
  formatMoney,
  formatNumber,
  formatTime,
} from "@/components/ui";

type Dict = Record<string, unknown>;

function obj(value: unknown): Dict {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Dict) : {};
}

function rows(value: unknown): Dict[] {
  return Array.isArray(value) ? value.map(obj) : [];
}

function text(value: unknown): string {
  return value === null || value === undefined ? "" : String(value);
}

function actionsText(value: unknown): string {
  const list = rows(value)
    .map((entry) => [text(entry.priority), text(entry.action), text(entry.detail)]
      .filter(Boolean).join(" — "))
    .filter(Boolean);
  return list.length ? list.join("; ") : "no action required";
}

function num(value: unknown): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function mb(value: unknown): string {
  return `${formatNumber(num(value))} MB`;
}

export function OperationsPage() {
  const diagnostics = useApi<Dict>(() => api.ops.diagnostics(), []);
  const storage = useApi<Dict>(() => api.ops.storage(), []);
  const backups = useApi<Dict>(() => api.ops.backups(), []);
  const recovery = useApi<Dict>(() => api.ops.recovery(), []);
  const jobs = useApi<Dict>(() => api.ops.maintenanceJobs(), []);
  const version = useApi<Dict>(() => api.ops.version(), []);

  const [actorName, setActorName] = useState(getActor().name);
  const [busy, setBusy] = useState("");
  const [result, setResult] = useState<{ label: string; data: unknown } | null>(null);
  const [diagPreview, setDiagPreview] = useState<Dict | null>(null);
  const [failure, setFailure] = useState("");
  const [restoreName, setRestoreName] = useState("");
  const [restoreConfirm, setRestoreConfirm] = useState("");
  const [cleanupConfirm, setCleanupConfirm] = useState("");
  const [reconcileConfirm, setReconcileConfirm] = useState("");
  const [exportProject, setExportProject] = useState("");
  const [exportUploads, setExportUploads] = useState(false);
  const [importName, setImportName] = useState("");
  const [importConfirm, setImportConfirm] = useState("");
  const [newKind, setNewKind] = useState("BACKUP");
  const [newCron, setNewCron] = useState("0 2 * * *");
  const [newName, setNewName] = useState("Daily verified backup");

  const actor = actorName.trim();

  const reloadAll = () => {
    diagnostics.reload();
    storage.reload();
    backups.reload();
    recovery.reload();
    jobs.reload();
    version.reload();
  };

  const run = async (label: string, action: () => Promise<unknown>) => {
    setBusy(label);
    setFailure("");
    try {
      const data = await action();
      setResult({ label, data });
      reloadAll();
    } catch (exc) {
      setResult(null);
      setFailure(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy("");
    }
  };

  const rememberActor = (name: string) => {
    setActorName(name);
    setActor(name, "USER");
  };

  const diag = diagnostics.data ?? {};
  const database = obj(diag.database);
  const schema = obj(diag.schema);
  const model = obj(diag.model);
  const runState = obj(diag.runs);
  const approvalState = obj(diag.approvals);
  const spend = obj(diag.spend);
  const scheduler = obj(diag.scheduler);
  const timer = obj(scheduler.timer);
  const failedRuns = Array.isArray(obj(recovery.data?.runs).failed)
    ? (obj(recovery.data?.runs).failed as unknown[])
    : [];
  const runningRuns = Array.isArray(obj(recovery.data?.runs).running)
    ? (obj(recovery.data?.runs).running as unknown[])
    : [];
  const interruptedRuns = Array.isArray(obj(recovery.data?.runs).possibly_interrupted)
    ? (obj(recovery.data?.runs).possibly_interrupted as unknown[])
    : [];
  const backupState = backups.data ?? obj(diag.backups);
  const storageData = obj(storage.data ?? diag.storage);
  const storageDirs = obj(storageData.directories);
  const disk = obj(storageData.disk);
  const alerts = rows(diag.alerts);
  const maintenance = rows(jobs.data?.jobs);
  const backupRows = rows(backupState.backups);

  return (
    <div className="space-y-5">
      <header className="page-rise flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Installation</p>
          <h1 className="page-title mt-1.5">Operations</h1>
          <p className="page-lede mt-2 max-w-[68ch]">
            Diagnostics, storage, verified backups, recovery and maintenance for this local
            installation. Read every value from the running process; secrets are not printed.
          </p>
        </div>
        <div className="flex items-end gap-2">
          <div className="w-56">
            <TextField
              label="named operator"
              value={actorName}
              onChange={rememberActor}
              placeholder="your name"
              hint="human-only actions are refused without this"
            />
          </div>
          <Button onClick={reloadAll}>refresh</Button>
        </div>
      </header>

      {!actor && (
        <div className="surface border-amber/50 bg-amber/5 p-3 text-[13px]">
          No named operator is set. Read-only panels still work; backup creation, restore, cleanup,
          reconcile and import will be refused as machine requests.
        </div>
      )}
      {diagnostics.error && (
        <ErrorState error={diagnostics.error} retry={diagnostics.reload} />
      )}
      {failure && (
        <div className="surface border-oxblood/40 bg-oxblood/5 p-3 text-[13px]">
          {failure}
        </div>
      )}

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Metric
          label="database"
          value={text(database.reachable === true ? "reachable" : (database.reachable === false ? "unreachable" : "reading"))}
          hint={text(database.path)}
        />
        <Metric
          label="local model"
          value={model.configured_present === true ? text(model.configured_model) : "not installed"}
          hint={
            model.reachable
              ? (model.configured_present === true
                  ? "runtime up; configured model present"
                  : `runtime up; ${text(model.configured_model)} is missing`)
              : text(model.error || "Ollama is not answering")
          }
        />
        <Metric
          label="active runs"
          value={formatNumber(num(runState.running))}
          hint={`${formatNumber(num(runState.scanned))} scanned in this report`}
        />
        <Metric
          label="pending approvals"
          value={formatNumber(num(approvalState.pending ?? approvalState.count))}
          hint="gates waiting on a named human"
        />
        <Metric
          label="spend (all projects)"
          value={formatMoney(num(spend.spent_inr))}
          hint={`budgets ${formatMoney(num(spend.project_budgets_inr))}; paid budget ${formatMoney(num(spend.paid_api_budgets_inr))}`}
        />
        <Metric
          label="backups"
          value={formatNumber(num(backupState.count))}
          hint={
            backupState.latest
              ? `newest ${formatTime(text(obj(backupState.latest).created_at))}`
              : "none taken yet"
          }
        />
        <Metric
          label="schema"
          value={text(schema.up_to_date === false ? "migration pending" : "up to date")}
          hint={text(version.data?.app_version)}
        />
        <Metric
          label="free disk"
          value={`${formatNumber(num(disk.free_gb))} GB`}
          hint={`cache ${mb(obj(storageDirs.cache).mb)}`}
        />
      </div>

      {alerts.length > 0 && (
        <Panel
          title="Alerts"
          subtitle="Derived by the backend from the same readings below. None of these is a permission decision."
        >
          <ul className="space-y-1.5 text-[13px]">
            {alerts.map((alert, index) => {
              const severity = text(alert.severity || alert.level);
              return (
                <li key={`${severity}-${index}`} className="flex gap-2">
                  <Pill tone={severity === "bad" || severity === "error" ? "bad" : "warn"}>
                    {severity || "notice"}
                  </Pill>
                  <span>{text(alert.message || alert.text || alert)}</span>
                </li>
              );
            })}
          </ul>
        </Panel>
      )}

      {(diagnostics.loading && !diagnostics.data) && <Loading />}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel
          title="Diagnostics"
          subtitle="A secret-free snapshot. The exported report contains the same fields, not logs of manuscript text."
          actions={
            <>
              <Button
                disabled={busy !== ""}
                onClick={() =>
                  run("diagnostic preview", async () => {
                    const data = obj(await api.ops.previewDiagnostics());
                    setDiagPreview(data);
                    return data;
                  })
                }
              >
                preview report
              </Button>
              <Button
                disabled={busy !== "" || !diagPreview || !text(diagPreview.preview_sha256)}
                onClick={() =>
                  run("diagnostic report", () =>
                    api.ops.exportDiagnostics({
                      actor,
                      preview_sha256: text(diagPreview?.preview_sha256),
                    }),
                  )
                }
              >
                export report
              </Button>
              <Button
                disabled={busy !== ""}
                onClick={() => run("integrity check", () => api.ops.integrity())}
              >
                integrity check
              </Button>
            </>
          }
        >
          <KeyValue
            entries={[
              ["backend", text(obj(diag.app).status || diag.status)],
              ["app version", text(obj(diag.app).version || version.data?.app_version)],
              ["database", text(database.path)],
              ["journal mode", text(database.journal_mode)],
              ["configured model", text(model.configured_model)],
              ["model present", text(model.configured_present)],
              ["offline mode", text(obj(diag.settings).offline_mode)],
              ["export preview", diagPreview
                ? `${text(diagPreview.preview_sha256).slice(0, 16)}… · writes file ${text(diagPreview.writes_file)}`
                : "not previewed yet"],
              ["timer switch", text(timer.switch_value)],
              ["timer running", text(timer.running)],
              ["definition count", `${formatNumber(num(scheduler.count))} (${formatNumber(num(scheduler.enabled))} enabled)`],
              ["log file", text(obj(diag.logs).path)],
            ]}
          />
          <Assurance
            items={[
              text(obj(diag.model).note),
              "an unavailable model is reported, never replaced by a different one",
              "provider sections show configured presence, not key values",
            ]}
          />
        </Panel>

        <Panel
          title="Recovery"
          subtitle="What was interrupted, what is resumable, and what reconciling changes."
          actions={
            <Button
              disabled={busy !== "" || !actor}
              onClick={() =>
                run("recovery dry run", () =>
                  api.ops.reconcile({ actor, dry_run: true, stale_minutes: 30 }),
                )
              }
            >
              dry run
            </Button>
          }
        >
          <KeyValue
            entries={[
              ["running", formatNumber(runningRuns.length)],
              ["possibly interrupted", formatNumber(interruptedRuns.length)],
              ["failed runs (recent)", formatNumber(failedRuns.length)],
              ["checkpoints", formatNumber(num(obj(recovery.data?.checkpoints).count))],
              ["pending approvals", formatNumber(num(obj(recovery.data?.pending_approvals).count))],
              ["database check", obj(recovery.data?.database).ok === true ? "ok" : text(obj(recovery.data?.database).message || "not read")],
              ["backup age", obj(recovery.data?.backup).age_hours === null
                ? "no backup yet"
                : `${formatNumber(num(obj(recovery.data?.backup).age_hours))} hours`],
              ["next step", actionsText(recovery.data?.actions)],
            ]}
          />
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <div className="w-48">
              <TextField
                label="type RECONCILE to apply"
                value={reconcileConfirm}
                onChange={setReconcileConfirm}
                placeholder="RECONCILE"
              />
            </div>
            <Button
              tone="danger"
              disabled={busy !== "" || !actor || reconcileConfirm.trim().toUpperCase() !== "RECONCILE"}
              onClick={() =>
                run("reconcile", () =>
                  api.ops.reconcile({
                    actor,
                    dry_run: false,
                    confirm: reconcileConfirm,
                    stale_minutes: 30,
                  }),
                )
              }
            >
              reconcile stale runs
            </Button>
          </div>
          <Assurance
            items={[
              "reconciling marks stale run rows FAILED; it deletes no checkpoint, task, evidence or approval",
              "resume starts from recorded task state; completed tasks are not duplicated",
            ]}
          />
        </Panel>
      </div>

      <Panel
        title="Backups"
        subtitle="Created with SQLite's online backup API. Every bundle carries a manifest and SHA-256; creation never overwrites."
        actions={
          <Button
            disabled={busy !== "" || !actor}
            onClick={() => run("backup created", () => api.ops.createBackup({ actor, label: "manual" }))}
          >
            create backup
          </Button>
        }
      >
        <DataTable
          rows={backupRows}
          rowKey={(row) => text(row.name)}
          empty="no backups on disk"
          columns={[
            { key: "name", label: "name", render: (row) => <code>{text(row.name)}</code> },
            { key: "created", label: "created", render: (row) => formatTime(text(row.created_at)) },
            {
              key: "size",
              label: "database",
              align: "right",
              render: (row) => mb(obj(row.database).mb ?? num(obj(row.database).bytes) / 1_048_576),
            },
            {
              key: "format",
              label: "format",
              render: (row) => (
                <Pill tone={text(row.format).includes("backup") ? "ok" : "bad"}>
                  {text(row.format || "unreadable")}
                </Pill>
              ),
            },
            {
              key: "actions",
              label: "actions",
              align: "right",
              render: (row) => (
                <div className="flex justify-end gap-1.5">
                  <Button
                    disabled={busy !== ""}
                    onClick={() =>
                      run(`verify ${text(row.name)}`, () => api.ops.verifyBackup(text(row.name)))
                    }
                  >
                    verify
                  </Button>
                  <Button
                    tone="danger"
                    disabled={busy !== ""}
                    onClick={() => {
                      setRestoreName(text(row.name));
                      setRestoreConfirm("");
                    }}
                  >
                    select for restore
                  </Button>
                </div>
              ),
            },
          ]}
        />
        {restoreName && (
          <div className="mt-3 border-t border-rule pt-3">
            <p className="text-[12.5px] text-ink-soft">
              Restoring <code>{restoreName}</code> replaces the live database. The backend first
              takes a pre-restore safety backup, then asks for a restart.
            </p>
            <div className="mt-2 flex flex-wrap items-end gap-2">
              <div className="w-48">
                <TextField
                  label="type RESTORE to confirm"
                  value={restoreConfirm}
                  onChange={setRestoreConfirm}
                  placeholder="RESTORE"
                />
              </div>
              <Button
                tone="danger"
                disabled={busy !== "" || !actor || restoreConfirm.trim().toUpperCase() !== "RESTORE"}
                onClick={() =>
                  run("restore", () =>
                    api.ops.restoreBackup({ actor, name: restoreName, confirm: restoreConfirm }),
                  )
                }
              >
                restore this backup
              </Button>
              <Button onClick={() => setRestoreName("")}>cancel</Button>
            </div>
          </div>
        )}
        <Assurance
          items={[
            text(backupState.how),
            `retention keeps the newest ${formatNumber(num(backupState.retention))}; pruning only touches bundles this platform wrote`,
            "a failed creation removes only its staging directory; an earlier backup is never overwritten",
          ]}
        />
      </Panel>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel
          title="Storage"
          subtitle="Measured from the filesystem. Research sources, evidence, manuscripts and approvals are listed as never automatically removed."
          actions={
            <Button
              disabled={busy !== ""}
              onClick={() =>
                run("cache cleanup dry run", () => api.ops.cleanup({ actor, dry_run: true }))
              }
            >
              cache dry run
            </Button>
          }
        >
          <DataTable
            rows={Object.entries(storageDirs).map(([name, value]): Dict => ({ name, ...obj(value) }))}
            rowKey={(row) => text(row.name)}
            empty="no directories measured"
            dense
            columns={[
              { key: "name", label: "area", render: (row) => text(row.name) },
              { key: "files", label: "files", align: "right", render: (row) => formatNumber(num(row.files)) },
              { key: "mb", label: "size", align: "right", render: (row) => mb(row.mb) },
            ]}
          />
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <div className="w-56">
              <TextField
                label="type CLEAN CACHE to apply"
                value={cleanupConfirm}
                onChange={setCleanupConfirm}
                placeholder="CLEAN CACHE"
              />
            </div>
            <Button
              tone="danger"
              disabled={busy !== "" || !actor || cleanupConfirm.trim().toUpperCase() !== "CLEAN CACHE"}
              onClick={() =>
                run("cache cleanup", () =>
                  api.ops.cleanup({ actor, dry_run: false, confirm: cleanupConfirm }),
                )
              }
            >
              clean cache only
            </Button>
          </div>
          <Assurance
            items={[
              "cleanup walks only the configured cache directory",
              "sources, evidence, manuscripts, approvals and backups are never candidates",
            ]}
          />
        </Panel>

        <Panel
          title="Logs"
          subtitle="The rotating local log, redacted before it is read. Manuscript bodies and secrets are not written to it."
          actions={
            <Button
              disabled={busy !== ""}
              onClick={() => run("log tail", () => api.ops.logs({ lines: 200 }))}
            >
              read last 200 lines
            </Button>
          }
        >
          {result?.label === "log tail" ? (
            <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-sm bg-paper-sunken p-2 text-[11.5px]">
              {text(obj(result.data).text || obj(result.data).lines || JSON.stringify(result.data, null, 2))}
            </pre>
          ) : (
            <p className="text-[13px] text-ink-soft">
              Log lines are returned through the redacting reader, never by opening the file from
              the browser.
            </p>
          )}
        </Panel>
      </div>

      <Panel
        title="Maintenance schedule"
        subtitle="Platform-level timed work. Creating a job leaves it disabled; enabling it is a separate human decision."
        actions={
          <Button
            disabled={busy !== ""}
            onClick={() => run("run due", () => api.jobs.runDue({ actor }))}
          >
            run due now
          </Button>
        }
      >
        <DataTable
          rows={maintenance}
          rowKey={(row) => text(row.code || row.id)}
          empty="no maintenance jobs defined"
          columns={[
            { key: "code", label: "code", render: (row) => <code>{text(row.code)}</code> },
            { key: "name", label: "name", render: (row) => text(row.name) },
            { key: "kind", label: "kind", render: (row) => <Pill tone="machine">{text(row.kind)}</Pill> },
            {
              key: "enabled",
              label: "enabled",
              render: (row) => (
                <Pill tone={row.enabled ? "warn" : "ok"}>{row.enabled ? "on timer" : "disabled"}</Pill>
              ),
            },
            { key: "next", label: "next", render: (row) => formatTime(text(row.next_run_at)) },
            {
              key: "actions",
              label: "actions",
              align: "right",
              render: (row) => (
                <div className="flex justify-end gap-1.5">
                  {!row.enabled && (
                    <Button
                      disabled={busy !== "" || !actor}
                      onClick={() =>
                        run("enable", () =>
                          api.jobs.enable(num(row.id), { actor, note: "enabled from operations" }),
                        )
                      }
                    >
                      enable
                    </Button>
                  )}
                  <Button
                    disabled={busy !== "" || !actor}
                    onClick={() =>
                      run("run now", () =>
                        api.jobs.runNow(num(row.id), { actor, note: "run from operations" }),
                      )
                    }
                  >
                    run now
                  </Button>
                </div>
              ),
            },
          ]}
        />
        <div className="mt-3 grid gap-2 border-t border-rule pt-3 sm:grid-cols-4">
          <TextField label="name" value={newName} onChange={setNewName} />
          <TextField
            label="kind"
            value={newKind}
            onChange={setNewKind}
            hint="BACKUP | CACHE_CLEANUP | DB_INTEGRITY | LOG_ROTATION"
          />
          <TextField label="cron (UTC)" value={newCron} onChange={setNewCron} hint="five fields" />
          <div className="flex items-end">
            <Button
              disabled={busy !== "" || !actor || newName.trim().length < 3}
              onClick={() =>
                run("maintenance job created", () =>
                  api.ops.createMaintenanceJob({
                    actor,
                    name: newName,
                    kind: newKind.trim().toUpperCase(),
                    schedule_type: "cron",
                    cron: newCron,
                  }),
                )
              }
            >
              create (disabled)
            </Button>
          </div>
        </div>
        <Assurance
          items={[
            "maintenance kinds can back up, check the database, rotate logs or clean caches",
            "no maintenance kind can approve a gate, verify a claim, contact an editor or pay",
            text(jobs.data?.note),
          ]}
        />
      </Panel>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel
          title="Export a project"
          subtitle="A portable bundle with a versioned manifest and per-file checksums. Provenance and approval history travel with it."
        >
          <div className="flex flex-wrap items-end gap-2">
            <div className="w-56">
              <TextField
                label="project code"
                value={exportProject}
                onChange={setExportProject}
                placeholder="PILOT-AGENTIC-AI-FS"
              />
            </div>
            <label className="mb-1 flex items-center gap-2 text-[12.5px]">
              <input
                type="checkbox"
                checked={exportUploads}
                onChange={(event) => setExportUploads(event.target.checked)}
              />
              include uploaded files
            </label>
            <Button
              disabled={busy !== "" || !exportProject.trim()}
              onClick={() =>
                run("project exported", () =>
                  api.ops.exportProject(exportProject.trim(), {
                    include_uploads: exportUploads,
                    actor,
                  }),
                )
              }
            >
              export
            </Button>
          </div>
          <Assurance
            items={[
              "the bundle is a copy for portability; it does not mark anything approved",
              "importing resets paid-API approval and leaves imported jobs disabled",
            ]}
          />
        </Panel>

        <Panel
          title="Import a project bundle"
          subtitle="Only bundles this platform wrote and verified can be imported. The import is a new project, never an overwrite."
        >
          <div className="flex flex-wrap items-end gap-2">
            <div className="w-64">
              <TextField
                label="bundle name"
                value={importName}
                onChange={setImportName}
                placeholder="from GET /ops/projects/{code}/export"
              />
            </div>
            <div className="w-40">
              <TextField
                label="type IMPORT"
                value={importConfirm}
                onChange={setImportConfirm}
                placeholder="IMPORT"
              />
            </div>
            <Button
              tone="danger"
              disabled={busy !== "" || !actor || importConfirm.trim().toUpperCase() !== "IMPORT"}
              onClick={() =>
                run("project imported", () =>
                  api.ops.importProject({ actor, name: importName.trim(), confirm: importConfirm }),
                )
              }
            >
              import as new project
            </Button>
          </div>
          <Assurance
            items={[
              "imports preserve provenance and approval history but never carry a paid-API approval",
              "a failed import leaves the new project absent; it does not partially overwrite an existing one",
            ]}
          />
        </Panel>
      </div>

      {result && (
        <Panel title={`Result: ${result.label}`} subtitle="The backend payload, verbatim.">
          <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-sm bg-paper-sunken p-2 text-[11.5px]">
            {JSON.stringify(result.data, null, 2)}
          </pre>
        </Panel>
      )}

      <Panel title="Version" subtitle="What this installation is, and whether its schema is at the head the code expects.">
        <KeyValue
          entries={[
            ["application", text(version.data?.app_version)],
            ["schema current", text(obj(version.data?.schema).current)],
            ["schema head", text(obj(version.data?.schema).head)],
            ["pending migrations", formatNumber(num(obj(version.data?.schema).pending))],
            ["backup format", text(version.data?.backup_format)],
            ["project format", text(version.data?.project_format)],
            ["free disk", `${formatNumber(num(version.data?.free_disk_gb))} GB`],
          ]}
        />
        <Assurance items={[text(version.data?.data_version_note)]} />
      </Panel>
    </div>
  );
}
