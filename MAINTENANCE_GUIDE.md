# Maintenance Guide

LexResearch AI 1.3.0 — scheduled maintenance, storage hygiene and routine checks.

All maintenance uses the existing in-process scheduler. It is disabled until
`LRP_ENABLE_SCHEDULER=true` and a timer is started; creating a job always leaves it **disabled**,
and enabling one requires a named human. A scheduled actor can never approve, verify, pay,
restore or import.

## 1. Platform maintenance jobs

API:

```http
GET  /api/v1/ops/maintenance/jobs
POST /api/v1/ops/maintenance/jobs
```

Create a job (starts disabled):

```json
{
  "kind": "BACKUP",
  "name": "Nightly database backup",
  "schedule_type": "INTERVAL",
  "interval_minutes": 1440,
  "payload": {"label": "scheduled"},
  "actor": "Your Name"
}
```

Then enable it with `POST /api/v1/jobs/{id}/enable` as a named human. Supported platform kinds:

| Kind | Does | Never |
|---|---|---|
| `BACKUP` | verified SQLite online backup with manifest; applies retention | overwrite an existing backup, copy `.env`, delete research rows |
| `CACHE_CLEANUP` | removes reusable HTTP-cache files older than the configured age, then trims to the cache cap | touch uploads, outputs, exports, backups, logs, database or evidence |
| `DB_INTEGRITY` | read-only `quick_check`, `integrity_check`, `foreign_key_check` | repair, rewrite or delete anything |
| `LOG_ROTATION` | rolls `logs\lexresearch.log`, keeping the configured number of old files | delete a log manually or write manuscript text into one |

Project-level jobs are separate: `PIPELINE_RUN`, `LIBRARY_REFRESH`, `COST_REPORT`. They run within
one project and cannot decide gates or make paid calls that the budget blocks.

## 2. Scheduled source and CFP refresh

- **Source refresh:** schedule `LIBRARY_REFRESH` for a project (acquisition steps only, never
  screening re-decisions) or a `PIPELINE_RUN` limited to the relevant acquisition step.
- **Journal / CFP opportunity refresh:** schedule a project `PIPELINE_RUN` with
  `{"only": "S33-journal-discovery"}`. It re-runs the free register discovery step and records
  new claims with their source URLs; verification (`S34-journal-verify`) remains optional and
  separate.
- **Deadline monitoring:** there is no automatic deadline reminder in 1.3.0 because the journal
  record does not carry a verified CFP deadline field. Publication and CFP pages show the dates
  that were collected, with their source. Do not infer a deadline from a search snippet. A future
  deadline job must only read a verified, stored date.

Every run is visible in the job row (`last_status`, `last_error`, history) and in Operations.

## 3. Backup and retention

See [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md). Typical settings:

```dotenv
LRP_BACKUP_DIR=data/backups
LRP_BACKUP_RETENTION=10
LRP_BACKUP_INCLUDE_UPLOADS=true
```

Retention keeps the newest N bundles; pruning never touches another program's directories and
never deletes the newest bundle.

## 4. Cache cleanup

Dry run by default:

```powershell
$env:PYTHONPATH = "src"
python -m legalresearch.cli ops cleanup --dry-run --days 30
```

Apply (literal confirmation required):

```powershell
python -m legalresearch.cli ops cleanup --yes --days 30 --confirm "CLEAN CACHE" --actor "Your Name"
```

The API equivalent is `POST /api/v1/ops/cache-cleanup` with `dry_run` and `confirm`. In UAT,
dry run reported one old candidate, a run without confirmation was refused with
`confirmation_required`, and the confirmed run removed exactly that file while uploads stayed at
8 files.

Never use File Explorer or a generic cleanup tool on `data\`; only the cache operation is scoped
to reusable files.

## 5. Database integrity

```powershell
python -m legalresearch.cli ops integrity
```

Or **Operations → integrity check**. Expected: `quick_check ok`, `integrity_check ok`,
`foreign_key_violations 0`. A failure is a restore point, not a repair prompt. Use the backup
procedure in [DISASTER_RECOVERY_GUIDE.md](DISASTER_RECOVERY_GUIDE.md).

## 6. Logs

- Location: `logs\lexresearch.log` (and `.run\server-*.out/err.log` for the process).
- Rotating handler; `LRP_LOG_BACKUP_COUNT` controls old files.
- Credential-shaped values, authorization headers and manuscript bodies are redacted.
- The Operations page exposes a redacted tail and a secret-free diagnostic export. Share the
  export, not the raw log, when reporting a problem.

## 7. Storage dashboard

**Operations → Storage** reports database, uploads, documents, exports, cache, backups and logs.
The categories that must never be auto-deleted are labelled. The database figure includes SQLite
WAL state and may exceed the single `.sqlite3` file size.

## 8. Routine checklist

| Frequency | Check |
|---|---|
| Daily or before a long run | Operations status; newest backup verified; free disk |
| Weekly | integrity check; review failed runs and pending approvals |
| Monthly | verify a restore on a copy; review `.env` and provider switches; dependency audit |
| After an update | schema version, project counts, local model present, frontend build |

## 9. Dependencies

```powershell
.venv\Scripts\python.exe -m pip_audit -r requirements.txt
cd frontend; npm audit --omit=dev
```

UAT on 2026-12-12 reported no known Python vulnerabilities and 0 frontend production
vulnerabilities. Re-run these; an audit is a point-in-time result.

## 10. What is deliberately absent

No Redis, PostgreSQL, Celery, message broker or cloud metrics service. The measured workload does
not require them. Adding one would add a second thing to back up, secure and keep alive on a
single workstation.
