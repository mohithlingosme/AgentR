# User manual

How to run LexResearch AI, what each screen is for, and what the platform will not do for you.

## 0. Install and launch (Windows)

One command, from the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

It creates `.venv`, installs the free dependencies, copies `.env.example` to `.env` if there is
none, builds the SQLite schema and full-text indexes, builds the React workbench, and opens
**http://localhost:8030** — one origin also serves `/api/v1` and `/api/v1/docs`. Flags:
`-Test` (run the suite first), `-Offline` (no outbound request at all), `-SkipInstall`,
`-SkipWeb` (API only), `-Dashboard` (the Streamlit dashboard on 8501 instead), `-Port`,
`-PythonExe`. See
[WINDOWS_SETUP.md](file:///C:/Users/mohit/Desktop/agent_r/WINDOWS_SETUP.md) for the manual path and
for what to do when PowerShell blocks the script.

Before anything else, read the budget line it prints:

```
Budget: INR 200.00 per project · paid API budget INR 0.00 · paid APIs DISABLED
```

## 1. First run

A fresh database contains **no projects**. Nothing is seeded behind your back: `init` builds the
schema and the full-text indexes and then tells you the corpus is empty. The labelled **sample
project** from the brief (§11) is loaded only when you ask for it, and every row it writes is flagged
`is_sample_data` and says SAMPLE where its text is synthetic:

* in the workbench: **Dashboard ‣ explore a sample research project**, where you type the project code
  to confirm it, or
* `.\.venv\Scripts\python.exe -m legalresearch.cli seed` (idempotent — re-running it changes nothing).

To make your own project, use the five-step wizard at **http://localhost:8030/projects/new** — brief,
design, sources, AI configuration, review — or from a terminal:

```powershell
.\.venv\Scripts\python.exe -m legalresearch.cli projects create --code MY-PAPER --title "Your title" --jurisdiction India
.\.venv\Scripts\python.exe -m legalresearch.cli projects list
```

Either way, fill in the research problem and the six or so research questions before running the
workflow — every later step reads them, and a vague question collects vague literature.

## 2. The workbench

The canonical interface is the React app at **http://localhost:8030**, served by the same process as
the API. It reads `/api/v1` only — no fixture files, no number the backend did not return.

A sticky header strip reports backend, database, local-AI, provider-count, offline, paid-API, budget,
gate and API-key state, each with the time it was read, and each loading on its own so a machine with
no Ollama running still shows its projects. **ACTOR ‣ set name** is where you give the name that signs
human-only decisions; it is kept in this browser only. Pages: dashboard `/` · projects `/projects` ·
creation wizard `/projects/new` · approval centre `/approvals` · platform settings `/platform` ·
project workspace `/projects/{code}/{tab}`.

### The guided flow — one button, seven phases

The first panel on the Overview tab is the **guided research flow**. Press **start** once, then
**continue**: it runs the *existing* pipeline steps in seven phases — choose topic → approve
protocol → approve publication target → research → review evidence → manuscript, peer review and
revision → publication package — and stops at every human decision. It sequences the 47 steps; it
is not a second pipeline. Every advance commits its own step results, so an interrupted flow
resumes rather than restarts.

* Candidate topics, the protocol draft and free-register venues are proposed by the backend, with
  their scores and provenance on screen. Promoting a topic, accepting a protocol version, choosing
  a venue and acknowledging the evidence ledger are signed with the ACTOR name and refused for a
  machine-shaped actor (`403 human_actor_required`).
* Gates still park: the flow opens the real approval records (`FINAL_THESIS`,
  `ORIGINALITY_CONCLUSION`, `FINAL_MANUSCRIPT`, `JOURNAL_SELECTION`, …) and cannot decide one. A
  call to `/flow/advance` runs steps and opens gates only — it resolves no approval.
* The closing panel prints the boundary: no manuscript submitted, no editor emailed, no fee paid.
  The flow never executes `A06`/`A07`/`A08`.

The four calls behind it (`GET /projects/{id}/flow`, `POST …/flow/advance`, `POST …/flow/target`,
`POST …/flow/evidence-review`) are documented in [API_INTEGRATION.md](file:///C:/Users/mohit/Desktop/agent_r/API_INTEGRATION.md#3-inbound-the-fastapi-surface).

The workspace has seventeen tabs, in this order:

| # | Tab | What you do there |
|---|---|---|
| 1 | **Overview** | stage, counts, gates, the 47-step task graph, the pipeline runner, export paths |
| 2 | **Topic discovery** | scored candidate problems; promoting one is a human decision |
| 3 | **Research protocol** | the fifteen fields the platform proposes and only you may accept |
| 4 | **Research questions** | what the project undertakes to answer; editing an accepted thesis returns it to `PENDING` |
| 5 | **Literature** | records, screening, full text, dedup review, RIS/BibTeX/DOCX ingest, citation network |
| 6 | **Legal authorities** | statutes and provisions, with what may be cited as binding and what may not |
| 7 | **Case law** | holdings, ratio vs obiter, bench strength, treatment by later courts, conflicts |
| 8 | **Comparative research** | comparator jurisdictions and the depth grade for each comparison |
| 9 | **Research gaps** | what the corpus and the ledger cannot yet carry |
| 10 | **Evidence ledger** | claims, their support with locators, quote checking, and the verification state |
| 11 | **Research synthesis** | themes, coverage, methodology spread |
| 12 | **AI agent monitor** | which agent ran, whether a model actually answered or the code fell back, and what each call cost |
| 13 | **Manuscript** | assembly, citation-integrity report, originality reading, exports |
| 14 | **Peer review** | simulated referee rounds and the derived revision checklist |
| 15 | **Journal discovery** | venues with legitimacy and fit recorded separately, each indexing claim carrying its source and date |
| 16 | **Publication** | submission package, human-recorded outcomes, and the refusal to submit for you |
| 17 | **Project settings** | scope, budget, switches, and deletion behind a typed confirmation |

`ui/` is the legacy Streamlit dashboard (13 tabs over the same services and the same database), kept
for CLI-adjacent inspection and reachable with `install_and_launch.ps1 -Dashboard`. It is not where
new work goes.

Whatever the surface, the same rules show on screen: every table row carries its own
`verification_status`, machine-derived text stays labelled as machine-derived, a `source_url`
appears wherever the record has one, and a backend refusal is printed in full with its `code` and
`request_id` rather than paraphrased. The legacy dashboard additionally falls back to a Markdown
table when a grid cannot render (a NumPy/pyarrow mismatch on some machines) — same data, and the
CSV download still works.

### Reading a status

`NOT_VERIFIED → PARTIALLY_VERIFIED → VERIFIED` is a **human** progression. The UI shows who signed
it and when; a bot cannot get a row past `NOT_VERIFIED`, and the platform will never change an
unverified claim into a verified one on its own.

## 3. Running the workflow

```powershell
.\.venv\Scripts\python.exe -m legalresearch.cli run MY-PAPER --yes --max-steps 24 --actor "Your Name"
.\.venv\Scripts\python.exe -m legalresearch.cli status MY-PAPER
.\.venv\Scripts\python.exe -m legalresearch.cli resume MY-PAPER
```

* `run` plans the 47 steps and executes until a gate, a budget stop, or `--max-steps`. `--yes` is
  the confirmation that a network-touching run may start; without it the command prints the plan
  and does nothing.
* Every step commits its own result. Kill the process mid-run and restart with `resume` — finished
  steps are not repeated, and checkpoints keep 5 versions.
* `--offline` (or `LRP_OFFLINE_MODE=true`) skips fetch steps and reports them as `OFFLINE` rather
  than empty; `pipeline` shows the graph, `--gates` only the human decisions.
* The run stops at a gate and says so: `parked: waiting for approval FINAL_THESIS`. `--gates` prints
  a `blocks_note` for each one: the steps it holds up, or the plain statement that deciding it stalls
  nothing because the act it covers is never performed by this platform.
* A step that uses up its retries stays failed **for that run name**. Start the next attempt with a
  new `--run-name` and those steps are reset to `PENDING`, with the reset written into the run notes
  and the audit row; `--run-name` reused (or `resume`) never refills an attempt budget, so a retry is
  a deliberate act rather than a loop that hammers a rate-limited provider.
* A step that legitimately does nothing records why. `SKIPPED` is never a blank: `S29-citation-integrity`
  on a project with no drafted text says *"no manuscript version exists to check"*.

### The seven gates

| Gate | Step | Question it asks you |
|---|---|---|
| `FINAL_THESIS` | A01 | Is this the working thesis you want to argue? |
| `ORIGINALITY_CONCLUSION` | A02 | Do you accept the originality reading, with its search limits? |
| `FINAL_MANUSCRIPT` | A04 | Is this draft final? |
| `JOURNAL_SELECTION` | A05 | Which venue? |
| `CONTACT_EDITOR` | A06 | May you contact an editor? (You do the contacting.) |
| `SUBMIT_PAPER` | A07 | Are you submitting? (You do it, on the journal's site.) |
| `MAKE_PAYMENT` | A08 | Did you pay, or do you authorise a fee you will pay yourself? |

Deciding a gate **records your decision and performs no act**. That is a guarantee, not a
limitation of the current build: there is no submission, email or payment code path to enable.

```powershell
.\.venv\Scripts\python.exe -m legalresearch.cli approvals list --project MY-PAPER
.\.venv\Scripts\python.exe -m legalresearch.cli approvals approve --project MY-PAPER --approval-id 3 --actor "Your Name" --note "why"
```

`--actor` must be a human name. An automated signer is refused with `human_actor_required`.

## 4. Money and cost control

```powershell
.\.venv\Scripts\python.exe -m legalresearch.cli costs MY-PAPER
.\.venv\Scripts\python.exe -m legalresearch.cli costs MY-PAPER --history 20
.\.venv\Scripts\python.exe -m legalresearch.cli costs MY-PAPER --manual 1500 --item "APC at XYZ Journal" --actor "Your Name" --note "paid by hand"
```

* Default project budget INR 200, default **paid-API budget INR 0**, `LRP_ALLOW_PAID_APIS=false`.
  The budget is set when the project is created (`projects create --budget 500`).
* The ledger holds API calls (all ₹0.00 on free providers), refusals, and money a human declares
  they spent elsewhere. A machine cannot write a spend entry: `--manual` requires `--actor` with a
  person's name, and the row is recorded as a human declaration.
* `GET /api/v1/projects/{id}/costs/precheck?provider=consensus` answers whether a call would be
  allowed **before** anything is attempted — useful after you change a switch.
* Raising the budget is human-only (`costs --budget` requires `--actor` with a person's name).

## 5. Your own documents

Upload **PDF, DOCX, TXT, CSV, RIS, BibTeX** from Academic literature → ingest, or from the API
(`POST /api/v1/projects/{ident}/documents`). Exports:

```powershell
.\.venv\Scripts\python.exe -m legalresearch.cli export MY-PAPER --style OSCOLA --dir outputs/exports
```

Uploads are validated (extension allowlist, size cap, magic bytes, DOCX zip-bomb ratio, sanitised
filename) and stay under `data/uploads/`. The export bundle lands in
`outputs/exports/<PROJECT>-export/`:

```
manuscript.md / manuscript.docx   the draft, notes as numbered citations
bibliography.md                   grouped, OSCOLA-rendered
library.ris / library.bib         the whole collected corpus
evidence_ledger.csv               claim → evidence, with locators and verification state
citation_network_<id>.json        the harvested citation graph
manifest.json                     what was written, counts, and the warnings each file carries
```

Step `S38` additionally writes the run report — what ran, what is parked on an approval, what the
corpus still cannot support, and the cost statement — to
`outputs/<PROJECT-CODE>/run/run_report.md` (and `.json`).

## 6. The HTTP API

```powershell
.\.venv\Scripts\python.exe -m legalresearch.cli serve api --port 8030      # backend on 127.0.0.1:8030
.\.venv\Scripts\python.exe -m legalresearch.cli serve ui --port 8501        # the dashboard, same as the launcher
```

OpenAPI at http://127.0.0.1:8030/api/v1/docs. 147 operations; see
[API_INTEGRATION.md](file:///C:/Users/mohit/Desktop/agent_r/API_INTEGRATION.md) for the shape of a
refusal and the actor headers. Quick checks:

```powershell
Invoke-RestMethod http://localhost:8030/api/v1/health | ConvertTo-Json -Depth 6
Invoke-RestMethod -Method Post `
  -Uri "http://localhost:8030/api/v1/projects/MY-PAPER/journals/1/submit" `
  -Headers @{"X-Actor"="Your Name"}
# → 409 submission_not_automated, by design. The route exists so the refusal is legible, not narrow.
```

## 7. Making the platform useful

* **Add a contact email** in `.env` (`LRP_RESEARCHER_EMAIL`) — Crossref and OpenAlex give polite
  traffic a faster pool.
* **Point at a local model** if you want the analytical steps to do more than the deterministic
  fallback: `LRP_LLM_BACKEND=ollama`, `LRP_OLLAMA_MODEL=qwen2.5:7b-instruct`. Nothing leaves the
  machine and nothing costs money. With `none` (the default) those steps say "no model configured"
  instead of inventing analysis — the run still completes.
* **Never assume a ChatGPT subscription gives API credits.** It does not. An API key with billing
  you accepted is a different service, gated separately.
* Add High Courts in [config/official_high_courts.yaml](file:///C:/Users/mohit/Desktop/agent_r/config/official_high_courts.yaml),
  not in source.

## 8. Troubleshooting

| Symptom | Meaning and fix |
|---|---|
| `database is locked` | Another process holds the DB — a second dashboard, an API server, or a `run` in another window. One writer at a time; the app retries for 8 s first |
| A provider shows 0 records | Check its row in the collection report. `HTTP_4xx`/`ERROR` means the provider changed or blocked us; `OFFLINE` means the switch; `SKIPPED` means robots.txt or budget. None of these means "nothing is published" |
| `BlockedByBudget: paid APIs are disabled` | Correct behaviour. Enable it only if you mean to spend, then approve the per-project `PAID_API_SPEND` gate |
| Steps stay `PENDING` after a run | A gate upstream is unapproved. `cli approvals <project>` |
| `human_actor_required` | You signed with something machine-shaped (`agent`, `agent-7`, `api-client`, `s07-…`). Use your name |
| A view vanishes behind "could not be displayed" | The legacy dashboard wraps each view so one broken tab cannot blank the page; the box names the view and the exception. `QueuePool limit … reached` means a process is holding connections — close the other dashboard/API/run window, or use "Re-open database" in the sidebar |
| Unicode mojibake in a redirected log | The CLI reconfigures stdout to UTF-8; if you pipe through another tool, set `$env:PYTHONIOENCODING="utf-8"` |
| Legacy dashboard shows a Markdown table instead of a grid | pyarrow/NumPy incompatibility on that machine; `pip install -U pyarrow` or just use the table/CSV |
| Need to start over | Copy `data/legalresearch.sqlite3` aside first. Deleting a project requires typing its code twice; nothing else is destructive by default |

## 9. Backups

Copy `data/legalresearch.sqlite3`, `data/uploads/`, and `outputs/`. That is the entire state. No cloud,
no server-side store, no account.
