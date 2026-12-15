# Production Deployment Guide

LexResearch AI 1.3.0 — a supported deployment target of **one Windows workstation, one local
user, one process**. "Production" here means daily research use with backup, restore, migration and
recovery discipline. It does not mean a public internet service.

## 1. Topology

```
Windows workstation
├─ install_and_launch.ps1        one-command lifecycle
├─ .venv/                        pinned Python environment (created once)
├─ frontend/dist/                built React client
├─ 127.0.0.1:8030                one Uvicorn process: /  + /api/v1 + /api/v1/docs
├─ data/legalresearch.sqlite3    SQLite, WAL, FTS5
├─ data/uploads/, outputs/, data/backups/, logs/
└─ Ollama 127.0.0.1:11434        qwen2.5:7b-instruct, local inference
```

No Redis, PostgreSQL, Celery, container runtime or cloud account is required or supported by this
deployment guide.

## 2. First deployment

1. Install Python 3.11, Node.js 22 and Ollama; pull `qwen2.5:7b-instruct`.
2. Place the application in a writable directory (avoid a synced OneDrive folder while the app is
   running; SQLite locking and cloud sync do not mix).
3. Run once and follow the browser:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
   ```

4. In `.env` confirm:
   ```dotenv
   LRP_LLM_BACKEND=ollama
   LRP_OLLAMA_BASE_URL=http://127.0.0.1:11434
   LRP_OLLAMA_MODEL=qwen2.5:7b-instruct
   LRP_ALLOW_PAID_APIS=false
   LRP_DEFAULT_PAID_API_BUDGET_INR=0
   LRP_REQUIRE_APPROVAL_FOR_ANY_PAID_CALL=true
   LRP_API_REQUIRE_KEY=false
   ```
   Set `LRP_API_REQUIRE_KEY=true` with a long random `LRP_API_ACCESS_KEY` if any other local
   process or person can reach the port.
5. Create the first backup:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Backup
   ```
6. Confirm **Operations** shows database reachable, schema up to date, local model present,
   providers configured, paid APIs blocked and a verified backup.

## 3. Normal operating commands

```powershell
# start
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1

# status / health
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status
curl.exe -s http://127.0.0.1:8030/api/v1/health

# safe stop
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Stop

# restart
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Restart

# update program files already copied into place
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Update

# diagnostics without changing anything
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Diagnose
```

The launcher hashes `requirements.txt`/`pyproject.toml` and frontend sources. It does not reinstall
dependencies or rebuild the client when nothing changed. `-SkipInstall` guarantees no pip run;
`-ForceInstall` and `-ForceBuild` exist for repair.

## 4. Data protection rules

- The database is backed up with SQLite's online backup API. Do not copy a live
  `legalresearch.sqlite3` file.
- A backup is verified (manifest, SHA-256, integrity, counts) before restore.
- Restore creates a pre-restore safety backup first and requires `RESTORE` plus a named human.
- Project import requires `IMPORT`; it creates a **new** project code, resets `paid_api_approved`,
  and imports scheduled jobs disabled.
- Updates preserve `.env`, the database, uploads, exports, manuscripts and backups.
- Never let a maintenance job delete research sources, evidence, manuscript versions, approvals or
  CFP/publication records. The four maintenance kinds are scoped to backups, cache, integrity
  checks and log rotation.

See [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md) and
[DISASTER_RECOVERY_GUIDE.md](DISASTER_RECOVERY_GUIDE.md).

## 5. Security baseline

- Bind stays `127.0.0.1`. Do not port-forward, publish through a tunnel, or bind `0.0.0.0` for
  this deployment. There is no login; the local account is the security boundary.
- CORS remains empty unless a separate local front-end origin is explicitly allowed.
- Paid APIs remain false and the paid budget remains INR 0.
- No credential belongs in source, `.env.example`, a URL, an export or a log. Real values belong
  only in `.env`.
- Remote model endpoints remain off; `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM` defaults to
  false.
- Review [SECURITY_HARDENING_REPORT.md](SECURITY_HARDENING_REPORT.md) for residual risks.

## 6. Migration policy

- The schema ledger is additive: `CREATE TABLE`, `CREATE INDEX`, `ALTER TABLE … ADD COLUMN`.
  Statements are checked against an allowlist; destructive words and `ALTER` variants other than
  `ADD COLUMN` are refused.
- The launcher backs up before any pending migration and stops if the backup fails.
- `legalresearch migrate --dry-run` shows the pending plan; `legalresearch migrate` applies it.
- The ledger records a checksum per step; an edited step is reported, not silently re-derived.
- Rollback guidance: restore the verified pre-migration backup. Do not edit migration rows to
  force a re-run.

## 7. Monitoring

Operations and `GET /api/v1/ops/diagnostics` report backend, frontend, database, schema, Ollama and
model presence, providers, scheduler, active and failed runs, pending approvals, storage, database
size and backup status. `GET /api/v1/ops/logs` returns a redacted tail. The diagnostic export is
secret-free by construction.

Recommended alerts for a single user: failed run visible, no verified backup in 24 hours, free
disk below 5 GB, model not ready when a run is expected, schema not up to date.

## 8. Performance expectations

Measured on the UAT workstation: health p50 15.7 ms, diagnostics p50 138.5 ms, source list p50
55.1 ms, backend ~141 MB working set. Warm model inference is ~7 s for 35 tokens; cold start
~34 s. A 156,920-word manuscript assembled in 0.48 s and exported to DOCX in 1.03 s. See
[PERFORMANCE_REPORT.md](PERFORMANCE_REPORT.md).

## 9. Deployment acceptance performed

On 2026-12-12, on the actual Windows workstation:

- one-command install/start, restart, status and stop;
- production frontend build and browser load of the Operations page;
- health, database, FTS5, local model and configured-model checks;
- verified backup, restore with pre-restore safety backup, restart and data check;
- additive migration on an isolated copy after a pre-migration backup;
- stale-run reconciliation on an isolated copy with checkpoints preserved;
- real project export (13.6 MB bundle, 432 sources, 381 papers, 6,333 chunks), independent
  verification and isolated import with a new code, paid approval reset and jobs disabled;
- actual cache cleanup with uploads preserved;
- large manuscript assembly/export;
- security checks (loopback bind, CORS, traversal, confirmations);
- dependency audits.

Outstanding limitations are listed in [RELEASE_NOTES.md](RELEASE_NOTES.md). The UAT does not
certify public internet exposure, multi-user authentication or third-party penetration testing.
