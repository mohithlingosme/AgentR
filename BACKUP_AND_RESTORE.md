# Backup and Restore

LexResearch AI 1.3.0 — SQLite online backups, verification, retention and restore.

## What is protected

A backup is a directory under `data\backups` (configurable with `LRP_BACKUP_DIR`) containing:

- `legalresearch.sqlite3` written with **SQLite's online backup API**, not by copying a live file;
- a manifest with format `lexresearch.backup/1`, SHA-256 of the database, table counts and a
  redacted configuration snapshot;
- uploaded files, when `LRP_BACKUP_INCLUDE_UPLOADS=true` (default). Those are copied from
  `data\uploads` and are not overwritten during a restore.

The database holds every project, question, protocol version, source, legal authority, evidence
link, claim, manuscript version and section, reviewer report, CFP publication record, approval,
checkpoint, cost entry and audit row. `.env` and credentials are **not** copied into a backup;
only non-secret configuration is recorded in the manifest.

## Create a backup

From the launcher, without starting the app:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Backup
```

From the CLI:

```powershell
$env:PYTHONPATH = "src"
python -m legalresearch.cli ops backup --backup-action create --label manual
```

From the API or Operations page: **Backups → create backup**. Creation of a second backup never
overwrites the first; a failed creation removes only its own staging directory.

## List and verify

```powershell
python -m legalresearch.cli ops backup --backup-action list
python -m legalresearch.cli ops backup --backup-action verify --name <backup-name>
```

Verification reads the manifest, checks its self-checksum, checks the database SHA-256, runs
SQLite integrity checks and compares recorded table counts. It changes nothing. A backup that
fails verification must not be restored.

`GET /api/v1/ops/backups` lists bundles; `POST /api/v1/ops/backups/{name}/verify` accepts a
bundle **name inside the configured backup directory only** — absolute paths and traversal are
refused.

## Retention

- Default: keep the newest 10 bundles (`LRP_BACKUP_RETENTION`).
- Pruning only considers bundles this platform wrote and always keeps the newest one.
- Manual prune: `python -m legalresearch.cli ops backup --backup-action prune --keep 10`.
- A scheduled `BACKUP` maintenance job can create backups and apply the same retention.

## Restore

**Stop the application first.** Restoring replaces the live database.

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Stop

$env:PYTHONPATH = "src"
python -m legalresearch.cli ops backup --backup-action restore `
  --name lexresearch-backup-20261212T143357Z-phase13-uat `
  --confirm RESTORE --actor "Your Name"
```

The literal confirmation string `RESTORE` and a named human are required. Before writing, the
service:

1. verifies the chosen backup;
2. creates a **pre-restore safety backup** of the current database;
3. replaces the database through SQLite;
4. leaves uploaded files in place and never overwrites an existing upload with an older copy;
5. reports that a restart is required.

From the API: `POST /api/v1/ops/backups/restore` with `{"name": "...", "confirm": "RESTORE",
"actor": "Your Name"}`. The same rules apply.

Restart afterwards:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -SkipInstall
```

Then confirm **Operations → Schema up to date**, project counts, and a successful
`integrity check`.

## Restore test performed on 2026-12-12

- Created `lexresearch-backup-20261212T143357Z-phase13-uat` (9,646,080 database bytes, SHA-256
  `19fe8ac9…d8541`, 53 tables, manifest self-check true).
- Verified it before restore.
- Stopped the server, restored with `RESTORE`, and received safety backup
  `lexresearch-backup-20261212T143421Z-pre-restore`.
- Verified the safety backup (manifest self-check true).
- Restarted: health was reachable in 4 seconds; projects, sources and evidence were present;
  schema reported up to date.

## Scheduled backups

Create a platform maintenance job (it starts disabled, and only a named human enables it):

```json
POST /api/v1/ops/maintenance/jobs
{
  "kind": "BACKUP",
  "name": "Nightly database backup",
  "schedule_type": "INTERVAL",
  "interval_minutes": 1440,
  "payload": {"label": "scheduled"},
  "actor": "Your Name"
}
```

Enable it with `POST /api/v1/jobs/{id}/enable` using a human actor. Maintenance kinds are
`BACKUP`, `CACHE_CLEANUP`, `DB_INTEGRITY` and `LOG_ROTATION`; each contract states what it never
touches. Scheduled executions are visible in Operations and the job history.

## Rules

- Never copy `legalresearch.sqlite3` while the server is writing. Use the backup command.
- Never restore a bundle that failed verification.
- Never delete the newest verified backup.
- Backups do not contain `.env` or API keys; keep those separately and securely.
- A restore is not an approval of any manuscript and does not mark anything verified.
