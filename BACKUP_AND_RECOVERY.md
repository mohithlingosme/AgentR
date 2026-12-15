# Backup and recovery

The database is the research record. A backup is not a copy of the `.sqlite3` file taken
while the server is writing; it is a verified snapshot produced by the SQLite online backup
API. Use the paths below only through the application.

## 1. Create a backup

Launcher (recommended on Windows):

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Backup
```

CLI:

```powershell
$env:PYTHONPATH = "src"
python -m legalresearch.cli ops backup --backup-action create --label before-pilot
python -m legalresearch.cli ops backup --backup-action create --label db-only --no-uploads
python -m legalresearch.cli ops backup --backup-action list
```

API:

```
POST /api/v1/ops/backups   {"label": "before-pilot", "actor": "Your Name"}
```

Each backup writes a database copy with SHA-256 and table counts, and (unless `--no-uploads`)
the upload archive. A failed backup never overwrites a previous one. Retention is shown by
`--backup-action list`.

## 2. Verify without changing anything

```powershell
python -m legalresearch.cli ops backup --backup-action verify --name <backup-name>
```

```
POST /api/v1/ops/backups/{name}/verify
```

The verifier opens the copy, runs integrity and foreign-key checks and reports table counts.
It never returns row contents. A names with path separators or an absolute path is refused
with `409`.

## 3. Restore (human only, literal confirmation)

```powershell
python -m legalresearch.cli ops backup --backup-action restore --name <backup-name> `
  --actor "Your Name" --confirm RESTORE
```

```
POST /api/v1/ops/backups/restore
{"name": "<backup-name>", "actor": "Your Name", "confirm": "RESTORE",
 "restore_uploads": false}
```

The service:
1. refuses an unnamed or machine actor with `403 human_actor_required`;
2. refuses a missing/incorrect confirmation with `409 confirmation_required`;
3. writes a **safety backup of the current database first**;
4. replaces the live database and reports `restart_required`.

Restart the app after a restore. Restoring uploads is an explicit flag; otherwise only the
database is replaced.

## 4. Prune old backups

```powershell
python -m legalresearch.cli ops backup --backup-action prune --keep 10
```

Pruning removes only files matching the backup naming scheme in the backup directory; it
does not touch `data/uploads`, `outputs` or the live database.

## 5. Project-level portability

Export one project as a checksummed bundle:

```powershell
python -m legalresearch.cli ops project-export --project <CODE> --label handover
python -m legalresearch.cli ops project-export --project <CODE> --uploads
```

Import (creates a new project; never merges into an existing one):

```powershell
python -m legalresearch.cli ops project-import --bundle <bundle-path> `
  --actor "Your Name" --confirm IMPORT
```

The importer verifies the manifest and checksums, remaps foreign keys, refuses a bundle
whose rows point at rows the bundle does not carry, and resets any paid-API approval. It
does not overwrite the source project.

## 6. Interrupted runs

Read first:

```
GET /api/v1/ops/recovery?stale_minutes=30
```

Resume:

```powershell
python -m legalresearch.cli resume <PROJECT> --actor "Your Name"
```

If a run cannot be resumed, mark it interrupted — a human judgement:

```powershell
python -m legalresearch.cli ops recovery --reconcile --actor "Your Name" `
  --confirm RECONCILE --stale-minutes 30
```

Dry-run is the default; nothing moves until the confirmation is supplied.

## 7. Diagnostics

```powershell
python -m legalresearch.cli ops diagnose --json --export
```

or `GET /api/v1/ops/diagnostics` and `POST /api/v1/ops/diagnostics/export`. A diagnostic
report contains paths, versions, counts and check results; it never contains manuscript
bodies, keys or row contents.

## 8. Integrity check

```powershell
python -m legalresearch.cli ops integrity
```

```
POST /api/v1/ops/integrity-check
```

Runs `PRAGMA integrity_check` and `PRAGMA foreign_key_check` against the live database and
reports the result. It changes nothing.

## 9. What is never deleted automatically

- Research sources, documents, claims and evidence links.
- Manuscript versions and approvals.
- Uploaded files.
- Backups (only explicit prune does that).

Cache cleanup removes reusable HTTP cache files only, dry-run by default, and requires
`confirm="CLEAN CACHE"` plus a named human to apply.

## 10. Recovery after a lost machine

1. Reinstall the application (same or newer version).
2. Restore the latest verified backup.
3. Run `python -m legalresearch.cli migrate` to apply any newer additive migrations.
4. Run the integrity check.
5. Open the recovery report and resume or reconcile interrupted runs.
6. Re-grant any paid-API permission — imports and restores reset it deliberately.
