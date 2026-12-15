# Windows setup

Everything here was executed on the machine this project was built on: Windows 11 (build
26300), x64, Python 3.11 in `%LOCALAPPDATA%\Programs\Python\Python311`, Git Bash available.
No administrator rights were needed and nothing is installed machine-wide.

For the Phase 13 installation, backup, recovery, maintenance and security procedures, start with
[WINDOWS_INSTALLATION_GUIDE.md](WINDOWS_INSTALLATION_GUIDE.md) and
[PRODUCTION_DEPLOYMENT_GUIDE.md](PRODUCTION_DEPLOYMENT_GUIDE.md).

## The one command

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

What it does, in order:

1. **Finds a real Python.** It probes `py -3.11`, `py -3`, `python`, then the three common
   install folders, and rejects the Microsoft Store alias by requiring a printed version ≥ 3.10.
   (That alias is the usual reason a Windows Python "install" appears to do nothing.)
2. **Creates `.venv`** in the project folder if it is missing, then
   `pip install --upgrade pip` and `pip install -r requirements.txt`.
3. **Installs the package** with `pip install -e .` so `python -m legalresearch.cli` works from
   anywhere in the tree, plus `pytest` and `httpx` for the test suite.
4. **Copies `.env.example` to `.env`** only if `.env` does not already exist — it never
   overwrites a configured file, and it never writes a secret of its own.
5. **Runs `python -m legalresearch.cli init`**, which creates `data/`, `logs/`, `outputs/`, the
   schema (38 declared tables; `GET /api/v1/schema` reports 53 objects once the FTS5 mirrors and
   their shadow tables exist), the FTS5 indexes (or reports the LIKE fallback) and prints the
   budget position. The migration ledger is additive — an existing database gains what is missing
   and loses nothing.
6. **Builds the React workbench** (`npm ci` or `npm install`, then `npm run build`) and starts it
   on **`http://127.0.0.1:8030`**, served by the FastAPI process on the same origin as `/api/v1`,
   so there is no second port and no CORS to configure. The OpenAPI docs are at `/api/v1/docs`.

Useful switches — these are the ones the script actually declares:

| Switch | Effect |
|---|---|
| `-Test` | run the offline test suite before launching |
| `-Offline` | set `LRP_OFFLINE_MODE=true` for the run: no provider is contacted |
| `-SkipInstall` | assume the venv and node_modules are already good |
| `-SkipWeb` | do not build the React client; API only |
| `-Dashboard` | launch the Streamlit dashboard on 8501 instead of the React workbench |
| `-Port <n>` | port for the served app (default **8030**) |
| `-PythonExe <path>` | use a specific interpreter |


## Manual setup, if you prefer the steps

```powershell
cd C:\Users\<you>\Desktop\agent_r
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -e .
python -m pip install pytest httpx
Copy-Item .env.example .env        # only if .env does not exist yet
$env:PYTHONPATH = "src"
python -m legalresearch.cli init
python -m legalresearch.cli seed          # optional: the labelled sample project
python -m legalresearch.cli status PRJ-SAMPLE-AGAI-DL
cd frontend
npm install
npm run build                            # produces frontend\dist
cd ..
python -m legalresearch.cli serve web --port 8030
```

`serve web` serves the built React workbench and `/api/v1` from one origin
(`http://127.0.0.1:8030`). The other two targets are `serve api` (backend only) and
`serve ui` (the legacy Streamlit dashboard on 8501, `python -m streamlit run
src\legalresearch\ui\app.py`). The workbench needs `frontend\dist` to exist; without it the API
still runs and answers on `/api/v1`, and `install_and_launch.ps1` builds it for you.

PowerShell may refuse scripts the first time. For the current user only:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

## Where things live

| Path | Contents |
|---|---|
| `data/legalresearch.sqlite3` | the database (WAL sidecars ` -wal` / ` -shm` appear while running) |
| `data/uploads/` | files you upload, with their extraction state |
| `data/http_cache/` | provider responses, so a repeat search costs no time or money |
| `data/exports/` | manuscript exports and submission packages |
| `outputs/` | run reports and ledgers written by the CLI |
| `logs/` | application log |
| `.env` | your settings. **Never commit this file.** |

Nothing outside the project folder is written.

## Settings that matter

All environment variables use the `LRP_` prefix and `.env` is read automatically.
`.env.example` documents every one of them; these are the ones people change:

```ini
LRP_DEFAULT_PROJECT_BUDGET_INR=200    # per-project ceiling, the brief's limit
LRP_ALLOW_PAID_APIS=false             # leave off unless you truly want a billable path
LRP_DEFAULT_PAID_API_BUDGET_INR=0     # and this at zero with it
LRP_MAX_SINGLE_PAID_CALL_INR=0        # no single call may spend, even if the two above slip
LRP_OFFLINE_MODE=false                # true = no provider contacted at all
LRP_ENABLE_OPENALEX=true              # free scholarly sources
LRP_ENABLE_INDIA_CODE=true            # free Indian primary law
LRP_ENABLE_SSRN=true                  # metadata and links only; it never downloads full text
LRP_LLM_BACKEND=ollama                # none | ollama | openai_compatible
LRP_OLLAMA_BASE_URL=http://127.0.0.1:11434
LRP_OLLAMA_MODEL=qwen2.5:7b-instruct  # named exactly; a missing model is reported, not swapped
LRP_OLLAMA_TIMEOUT_SECONDS=600        # a 7B model on CPU can take minutes
LRP_AUTO_RUN_LLM_TASKS=true           # false = unattended steps stay deterministic
LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=false
LRP_WEB_DIR=frontend/dist             # where the workbench build is served from
LRP_API_CORS_ORIGINS=                 # empty: CORS is off, one origin needs none
LRP_ENABLE_SCHEDULER=false            # timers stay off until you turn them on
LRP_API_REQUIRE_KEY=false             # turn on if the API is bound beyond localhost
```

## Local AI (Ollama)

The application defaults to **local inference and nothing else**. A hosted endpoint is a separate,
explicitly configured path: a ChatGPT or Claude *subscription* is not an API credit and the code
never treats it as one.

```powershell
# 1. install the runtime: https://ollama.com/download/windows  (or:)
winget install Ollama.Ollama

# 2. start it (it usually starts with Windows; this is the manual way)
ollama serve

# 3. pull the model this project is configured to use (~4.7 GB)
ollama pull qwen2.5:7b-instruct

# 4. prove the whole path works, through the application's own gateway and agents
cd C:\Users\mohit\Desktop\agent_r
python scripts\check_local_ai.py
```

The health check reads `.env`, asks the model an inert question (never manuscript text), reports
which provider answered and with which model name, confirms that nothing left the machine,
confirms that `LRP_AUTO_RUN_LLM_TASKS=false` is honoured, and fails if any configured credential
value would appear in its own output. Exit `0` means inference works; `1` means the configuration
is right but this machine is missing the runtime or the model — it prints the exact command; `2`
means a setting or a safety gate is wrong. See `ENV_SETUP_REPORT.md` for what has and has not been
verified on the machine this project was built on.

If 7B is too slow to be useful on CPU-only hardware, change `LRP_OLLAMA_MODEL` to the model you
actually pulled. The application will not silently substitute one for another: an uninstalled
model name is reported as `NO_MODEL` with the `ollama pull` command that would fix it.

Keys are only ever read from the environment. To switch a paid or consent-gated service on you
must put a real key in `.env` **and** set the matching `LRP_ENABLE_*` flag **and**, for anything
that can spend money, approve it per project — three separate acts, by design.

## Verifying the install

```powershell
$env:PYTHONPATH = "src"
python -m pytest -o addopts="" -q                # the suite; no test reaches the network
python scripts\check_local_ai.py                 # the local model path, end to end
python -m legalresearch.cli workflow             # the 47 steps and their gates
python -m legalresearch.cli costs PRJ-SAMPLE-AGAI-DL
```

Expected on a machine with no model runtime installed: `578 passed, 2 skipped, 2 xfailed` and exit
code 0 — the two skips are the live probes behind `--run-network`, the two xfails are the recorded
defects listed in README, and `check_local_ai.py` exits `1` while naming the `ollama pull` command
that would take it to `0`. The workflow prints 47 steps across 16 stages, and costs report
`INR 0.00 of 200.00` with `paid APIs disabled` on a fresh install.

## Troubleshooting

**`python` opens the Microsoft Store.** Use `py -3.11`, or disable the alias in
*Settings → Apps → App execution aliases*. The installer script already refuses that stub.

**`ModuleNotFoundError: legalresearch`.** The package lives under `src/`. Either
`$env:PYTHONPATH = "src"` or run `pip install -e .` (the installer does both).

**Tables show as text instead of grids in the dashboard.** That is the built-in fallback: this
machine's `pyarrow` was built against NumPy 1.x while NumPy 2 is installed, so `st.dataframe`
cannot serialise. `pip install -U "pyarrow>=17"` restores the grid view. The fallback prints the
same rows as Markdown and says why; it changes no data.

**`database is locked`.** One writer at a time is SQLite's rule. Close the second process — a
`cli run` in one terminal plus a dashboard run that is writing, or an antivirus holding the file.
Long read-only work is fine alongside a write. The API's audit writer retries briefly for this
reason, so a locked audit row is not normally lost.

**FTS5 unavailable.** The log says `FTS document search is using the LIKE fallback`. Everything
still searches; quoted-phrase search narrows the LIKE path so it does not return unrelated
paragraphs. `python -m legalresearch.cli init` tries to rebuild the indexes.

**A provider returns nothing.** `python -m legalresearch.cli costs <project>` and the Legal authorities
tab show which adapters were contacted, which returned, and which refused. Documented refusals
(e.g. Singapore Statutes Online answering 403) are a status, not a bug. Network collection can be
turned off per project with `PATCH /api/v1/projects/{ident}` → `allow_network: false`.

**The pipeline stopped at an approval.** That is the design: `python -m legalresearch.cli approvals list
<project>`, read the context, then decide with your own name as the actor. `resume` continues from
the checkpoint.

**`ollama is not reachable`.** The runtime is not running, or nothing is listening on the port in
`LRP_OLLAMA_BASE_URL`. Start it (`ollama serve`, or the tray icon), then re-run
`python scripts\check_local_ai.py`. Until then every analytical step returns its deterministic
result and says so — a missing model degrades the run, it does not fake one.

**`model 'qwen2.5:7b-instruct' is not installed`.** The runtime is up but the model is not:
`ollama pull qwen2.5:7b-instruct`. The name in `.env` and the name you pull must match; nothing is
substituted.

**A step reports `TIMEOUT` rather than an answer.** On CPU-only hardware a 7B model with a long
prompt can exceed the ceiling. Raise `LRP_OLLAMA_TIMEOUT_SECONDS`, lower
`LRP_LLM_MAX_OUTPUT_TOKENS`, or use a smaller model and rename it in `LRP_OLLAMA_MODEL`. A timeout
is recorded as a timeout: no text is invented to cover it.

## Uninstalling

Delete the folder. The only machine-wide artefacts are inside `.venv`, and the only user-level
file Streamlit creates is its own `~\streamlit\config.toml` if you have used Streamlit before.
`data/legalresearch.sqlite3` holds everything the platform knows; delete it to erase the research, or
copy it to move the project to another machine.
