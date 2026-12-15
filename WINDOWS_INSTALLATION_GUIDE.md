# Windows Installation Guide

LexResearch AI 1.3.0 — local-first Windows installation.

This guide covers a clean Windows 11 machine, a normal start, a safe stop, restart, update and
first-line diagnostics. It does not require Docker, WSL, Redis, PostgreSQL, a cloud account or an
API key.

## 1. Prerequisites

| Component | Version used in UAT | Check |
|---|---|---|
| Windows | 11 (build 26300) | `winver` |
| PowerShell | 5.1 or later | `$PSVersionTable.PSVersion` |
| Python | 3.11 (64-bit) | `python --version` |
| Node.js + npm | Node 22.20.0, npm 10 | `node -v`, `npm -v` |
| Ollama | current Windows build | `ollama --version` |
| Free disk | at least 10 GB recommended | |
| Model | `qwen2.5:7b-instruct` (~4.7 GB) | `ollama list` |

Python and Node must be on `PATH` for the first run. The launcher creates `.venv` itself; you do
not create or activate it manually.

## 2. First-time installation

1. Put the application folder somewhere writable, for example
   `C:\Users\<you>\Desktop\agent_r`.
2. Start Ollama once and confirm the model:

   ```powershell
   ollama pull qwen2.5:7b-instruct
   ollama list
   ```

3. From the application folder:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
   ```

The launcher will:

- create `.venv` and install the pinned Python dependencies;
- copy `.env.example` to `.env` **only if `.env` is absent**;
- create directories, tables, indexes and FTS5 mirrors;
- build the React client into `frontend/dist`;
- start one detached process serving the API and the built client at
  `http://127.0.0.1:8030/`;
- record pid, port and log paths in `.run\server.json`.

The browser opens automatically unless `-NoBrowser` is passed. First run is the only run that
installs dependencies; later starts reuse them.

If `.env` already exists it is never overwritten. Set at least:

```dotenv
LRP_LLM_BACKEND=ollama
LRP_OLLAMA_BASE_URL=http://127.0.0.1:11434
LRP_OLLAMA_MODEL=qwen2.5:7b-instruct
LRP_ALLOW_PAID_APIS=false
LRP_DEFAULT_PAID_API_BUDGET_INR=0
```

Do not put credentials in source, in a URL, or in a log. Real keys belong only in `.env`.

## 3. Normal startup

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

Useful variants:

| Command | Effect |
|---|---|
| `-SkipInstall` | never run pip, even if the dependency hash changed |
| `-NoBrowser` | do not open a browser |
| `-Port 8040` | use another localhost port if 8030 is occupied |
| `-Offline` | set `LRP_OFFLINE_MODE=true`; no provider is contacted |
| `-SkipWeb` | API only; the built client is not required |
| `-Dashboard` | legacy Streamlit dashboard on port 8501 |

## 4. Safe shutdown

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Stop
```

The launcher stops the recorded process and waits for the port to be released. Stop the
application before restoring a backup, copying the database by hand, or changing the Python
environment.

## 5. Restart and update

Restart:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Restart
```

Update (replace the program files first; this command does not download source):

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Update
```

Update stops the server, checks dependencies, rebuilds the frontend, takes a verified
pre-migration backup if the schema ledger has pending steps, applies only additive migrations,
and restarts. Existing `.env`, the database, uploads, exports, manuscripts and backups are not
replaced.

## 6. Diagnostics

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Diagnose
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Backup
```

`-Status` reports pid, port, URL and health. `-Diagnose` prints backend, database, schema, model,
providers, runs, approvals, spend, scheduler, storage and backup state plus the tail of the error
log; it changes nothing. `-Backup` creates and verifies an online backup without starting the app.

The same information is in the workbench at **Operations** (`/operations`), with buttons for a
secret-free diagnostic export, integrity check, backup, recovery and cache cleanup.

## 7. First-run checks

1. `http://127.0.0.1:8030/` loads and the header reports backend **up**, database **readable**,
   local AI **ready**.
2. `http://127.0.0.1:8030/api/v1/docs` opens the API documentation.
3. **Operations** shows schema **up to date**, a backup path, and model
   `qwen2.5:7b-instruct` present.
4. Create a project from **Projects → New** and confirm it appears in the list.

Health can also be checked directly:

```powershell
curl.exe -s http://127.0.0.1:8030/api/v1/health
```

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| Port already in use | `-Status`; another program may own 8030. Use `-Port 8040`. |
| Backend not ready | `.run\server-*.err.log`; run `-Diagnose`. |
| Local AI **not ready** | `ollama list`; confirm the configured model name matches exactly. The app never substitutes another model. |
| Dependency error | run once with `-ForceInstall`; if it still fails, read the pip output. |
| Frontend stale | `-ForceBuild`, then reload with cache disabled. |
| Database locked | stop the app, run `legalresearch ops backup --backup-action list`; do not copy the live SQLite file. |
| Schema out of date | run `-Update`; it backs up before applying additive steps. |

## 9. Uninstall

Stop the app, then remove the program folder. To keep research, copy `data\`, `outputs\` and
`.env` first. Uninstalling never deletes a backup on its own; backups live under `data\backups`
unless `LRP_BACKUP_DIR` says otherwise.

## 10. Verified UAT on this workstation

- Launcher start after a verified restore on 2026-12-12: frontend build reused/updated in 3.76 s,
  health reachable, one process on `127.0.0.1:8030`.
- Restart after a full stop: health reachable in 4 s; existing projects and counts intact.
- Production frontend build completed with `npm run build` after the Operations fix.
- Windows-specific path handling was exercised for backup restore, migration, project
  import/export and large manuscript export.
