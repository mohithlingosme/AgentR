# Windows quick start

LexResearch AI 1.3.0 runs locally on Windows 10/11 with Python 3.11. It needs no cloud
account, no database server and no internet connection to start. Internet access is used
only when you run a research step that queries a free provider.

## 1. One-time installation

Open PowerShell in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

The script creates `.venv`, installs `requirements.txt`, copies `.env.example` to `.env` when
`.env` does not exist, builds the database schema, builds the React workbench and opens the
browser at:

```
http://127.0.0.1:8030
```

It does not seed a project, does not enable paid APIs and does not overwrite an existing
`.env`, database, uploads or outputs.

## 2. Everyday launch

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

Later launches reuse the environment and start in seconds. If you changed Python
dependencies or the frontend source, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Update
```

`-Update` preserves the database, `.env`, uploads, caches and exports.

## 3. Useful switches

| Switch | Effect |
|---|---|
| `-Status` | Is an instance running, on which port, in which mode |
| `-Stop` | Stop the instance this script started |
| `-Restart` | Stop, then start again |
| `-Diagnose` | Write a secret-free diagnostic report and print its path |
| `-Backup` | Create a verified backup (database, optionally uploads) |
| `-Test` | Run the test suite once during launch |
| `-Port 8040` | Use another port if 8030 is taken |
| `-Offline` | Force offline mode for this launch |
| `-Dashboard` | Legacy Streamlit dashboard instead of the React workbench |
| `-SkipInstall` / `-SkipWeb` | Skip install or skip the frontend build |

## 4. Check local AI

```powershell
curl http://127.0.0.1:11434/api/tags
```

The configured model is `qwen2.5:7b-instruct` (`LRP_LLM_MODEL`). If Ollama is not running,
the platform records the model-dependent steps as deterministic fallbacks; it does not
substitute a different model silently. Check the current status in the app:
**Settings → AI backend** or `GET /api/v1/system/status`.

## 5. First project

1. Open `http://127.0.0.1:8030`.
2. **New project** → enter title, jurisdiction, keywords and budget (default INR 200).
3. Open the project → **Topic discovery**.
4. Run the pipeline from **Overview**, or step through Topic discovery → Protocol →
   Literature → Authorities → Evidence → Manuscript.
5. Approve gates yourself in **Approval Centre**. A gate stays pending until a named
   person decides it; the scheduler cannot approve anything.

The sample project `PRJ-SAMPLE-AGAI-DL` is loaded only if you run
`python -m legalresearch.cli seed`; every row is marked `SAMPLE`. Do not treat it as
research output.

## 6. Command-line alternative

```powershell
$env:PYTHONPATH = "src"
python -m legalresearch.cli init
python -m legalresearch.cli projects
python -m legalresearch.cli run <PROJECT> --yes --actor "Your Name"
python -m legalresearch.cli serve web
```

## 7. Where the data lives

| Path | Content |
|---|---|
| `data/legalresearch.sqlite3` | The research record (projects, sources, claims, runs, approvals) |
| `data/uploads/` | Uploaded documents, confidential by default |
| `data/http_cache/` | Provider responses, reusable but never authoritative |
| `outputs/` | Manuscripts, exports, submission packages, diagnostics |
| `data/backups/` | Verified database backups |
| `logs/` | Redacted rotating application log |

Back up before updating the application, and never copy only the `.sqlite3` file while the
server is running: use `-Backup` or `ops backup`, which uses the SQLite online backup API.
See `BACKUP_AND_RECOVERY.md`.

## 8. If something fails

- Port busy: `-Port 8040`.
- Python missing: install 3.11 x64 and re-run.
- Frontend not rebuilding: `-ForceBuild`.
- Model not answering: start Ollama, then re-run the step; the failed step records a
  fallback rather than inventing content.
- Database problem: `-Diagnose`, then `GET /api/v1/ops/diagnostics`; restore only through
  the human-confirmed restore path.
