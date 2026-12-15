# Disaster Recovery Guide

LexResearch AI 1.3.0 — recovery after Windows restart, process termination, database interruption,
model unavailability and interrupted research runs.

The governing rules: completed work is preserved, a stale row is corrected rather than rewritten,
checkpoints are never deleted by recovery, and resume is a human action.

## 1. Start with status, not a guess

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Diagnose
```

Or open **Operations** (`/operations`). The recovery panel reports running, possibly-interrupted
and failed runs, checkpoints, pending approvals, database check, backup age and the next action.
`GET /api/v1/ops/recovery` returns the same data. Nothing in this report is changed by reading it.

## 2. Windows restart or unexpected process termination

1. Start the machine and run the normal launcher. It detects an occupied port or a stale state
   file, starts a fresh process, and records the new pid in `.run\server.json`.
2. Open Operations. A run that was `RUNNING` when the process disappeared appears under
   **possibly interrupted**.
3. Before reconciling, confirm no old process is still writing:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status
   ```
4. Preview recovery:
   ```powershell
   $env:PYTHONPATH = "src"
   python -m legalresearch.cli ops recovery --reconcile --dry-run --confirm RECONCILE
   ```
5. Apply only after confirming:
   ```powershell
   python -m legalresearch.cli ops recovery --reconcile --confirm RECONCILE --actor "Your Name"
   ```
   This marks the stale run row `FAILED` with an explanation. It does **not** delete checkpoints,
   tasks, evidence, approvals or manuscript versions.
6. Resume from the recorded state:
   ```powershell
   python -m legalresearch.cli resume <PROJECT-CODE> --actor "Your Name"
   ```
   Completed tasks are not duplicated; execution continues from the recorded checkpoint.

**UAT evidence (2026-12-12):** a run was inserted as `RUNNING` with an old start time in an
isolated copy. Dry run listed exactly one candidate; confirmed reconciliation changed the status to
`FAILED` and preserved all 4 current checkpoints with zero foreign-key violations.

## 3. Database interrupted or locked

Symptoms: health reports database unreachable; routes fail; `.run\server-*.err.log` mentions
`database is locked` or `disk I/O error`.

1. Stop the application (`-Stop`). Do not delete the database, `-wal` or `-shm` files.
2. Check integrity read-only:
   ```powershell
   python -m legalresearch.cli ops integrity
   ```
3. If the check fails, restore the newest **verified** backup:
   ```powershell
   python -m legalresearch.cli ops backup --backup-action verify --name <newest>
   python -m legalresearch.cli ops backup --backup-action restore --name <newest> `
     --confirm RESTORE --actor "Your Name"
   ```
   A pre-restore safety backup is created automatically; uploads are not overwritten.
4. Restart and confirm schema and integrity.
5. If the live database is readable but integrity fails, stop writing immediately. Do not run a
   repair that rewrites research rows; preserve the failed file for diagnosis.

## 4. Ollama or the configured model unavailable

Symptoms: header shows local AI **not ready**; Operations reports `unreachable` or
`model_missing`. Research continues deterministically; only model steps are affected.

1. Start Ollama and confirm:
   ```powershell
   ollama list
   ```
2. If `qwen2.5:7b-instruct` is missing, pull it. Do **not** change the model name unless you
   intentionally change `.env`; the application never silently substitutes another model.
3. Reload Operations. `GET /api/v1/system/model` reports `configured_present` and
   `inference_possible`; a missing model is reported as missing.
4. A run that recorded a skipped model call stays labelled as skipped. Re-running model steps is
   a separate human decision; the deterministic output is not relabelled after the fact.

## 5. Interrupted manuscript, CFP or publication work

- Manuscript versions and sections are rows. An interrupted assembly leaves the previous body
  intact; run assembly again from the Manuscript tab or wait for the workflow to resume.
- CFP and publication records are stored with their source URLs, deadlines and assessment state.
  A refresh never converts an unverified record into a verified one.
- Reviewer reports and approval history are append-only history. Recovery does not re-decide a
  gate.
- Scheduled CFP refresh, deadline monitoring and source refresh are ordinary jobs. Re-running a
  failed job does not duplicate completed tasks; inspect `last_status` and `last_error` first.

## 6. Failed migration

The launcher takes a verified backup before any pending migration and stops if that backup fails.
If a migration fails:

1. Stop the application.
2. Read `python -m legalresearch.cli migrate --dry-run` and the applied migration ledger.
3. Restore the pre-migration backup with `RESTORE`; the restore creates another safety backup.
4. Report the failing step; do not edit the database by hand and do not delete migration rows to
   force a re-run.

**UAT evidence (2026-12-12):** on an isolated copy, one ledger row was removed to simulate a
pending step. A pre-migration backup was created, the dry run reported version 3 → 4, and the
apply added the step with `tables re-created: none`, `columns added: none`, `blocked: none`.
No research rows were lost.

## 7. Backups and evidence

- Backups are created with SQLite's online backup API, never by copying a live file.
- A failed backup never overwrites an existing backup.
- Restoring a backup never overwrites an existing uploaded file with an older copy.
- The pre-restore safety backup is named with `-pre-restore` and must be verified before use.

## 8. What recovery never does

- It never deletes a checkpoint, evidence link, approval, manuscript version or source record.
- It never marks a stale run successful.
- It never re-decides an approval or marks a claim human-verified.
- It never silently changes the configured model.
- It never submits a manuscript, contacts an editor or pays a fee.

## 9. Escalation checklist

Preserve, in this order: the database, `-wal`/`-shm`, the newest verified backup, the pre-restore
safety backup, `.run\server-*.err.log`, `logs\lexresearch.log`, the diagnostic export and the
exact commands used. Do not delete anything until those are copied to a separate directory.
