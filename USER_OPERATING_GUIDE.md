# User operating guide

Status date: 2026-12-13. This is the operator's short manual for the autonomous research flow.
Commands are PowerShell unless marked otherwise.

## 1. Start once

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

or, with an existing environment:

```powershell
$env:PYTHONPATH = "src"
python -m legalresearch.cli init
python -m legalresearch.cli serve web
```

Open `http://127.0.0.1:8030`. One origin serves the React workbench, `/api/v1` and the API docs.
The legacy Streamlit dashboard is still available with `serve ui`.

## 2. Before the first real project

1. **Researcher profile** — fill interests, disciplines, legal subjects, jurisdictions,
   technology/financial interests, methodologies, weekly hours, budget, and publication
   preferences. Save. The topic generator and protocol derive from this profile; anything the
   profile does not support is marked `needs_input`, not guessed.
2. **Check the local model** — the home console shows the model, the providers and the budget.
   The default is local Ollama; paid APIs are off. If Ollama is unavailable the run records a
   labelled fallback; it does not silently switch providers.

### Using a hosted model instead of the local one

A hosted OpenAI-compatible endpoint is supported. It removes the CPU inference ceiling, which
is useful when a full run must finish in one sitting. Fill in `.env` with your own key:

    LRP_LLM_BACKEND=openai_compatible
    LRP_OPENAI_COMPATIBLE_BASE_URL=<your provider's /v1 endpoint>
    LRP_OPENAI_COMPATIBLE_API_KEY=<your key>        # never commit this
    LRP_OPENAI_COMPATIBLE_MODEL=<model name>
    LRP_OPENAI_COMPATIBLE_FREE_TIER=true            # only for a no-cost key

`FREE_TIER=true` is your assertion that the key sits on a no-cost quota. With it the cost
controller admits the call as a free-key provider and books INR 0. Without it the call is
`OPTIONAL_PAID` and stays refused while `LRP_ALLOW_PAID_APIS=false`. A quota or overage error
from the provider is recorded as a failed call; it is never charged silently or retried as a
paid call. Restart the backend, then verify with `python scripts/check_web_ai.py` — inert
prompts only, it refuses a paid endpoint, and it never prints the key.

Manuscript text is a separate decision. It reaches a hosted endpoint only when you also set
`LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true` **and** approve the project's
`EXTERNAL_MODEL_UPLOAD` gate with your name before START. Without both, drafting steps keep
their deterministic text and record why; approving after a step has run does not rewrite it.

## 3. The one action

On the project home, press **START AUTONOMOUS RESEARCH**.

- The run gets a persistent code (for example `FLOW-19b7dfb161`). Pressing the button again
  returns the same run; a double click cannot start a second one.
- The console shows: run status, current phase, steps done, latest heartbeat, the pending
  approval (if any), and the next machine step. Everything is read from the database.
- The run stops at five human decisions. Each approval resumes it automatically; you do not
  press Continue after every step.

## 4. Approvals, in order

| Gate | What you see | What you decide |
| --- | --- | --- |
| Topic choice | ≥10 candidates with dossiers, 30/25/25/20 scores and provenance | which topic is the project |
| Protocol | fifteen fields, each `derived` or `needs_input` | whether the method is sound |
| Publication target | best/second/third by eight-factor fit, twelve due-diligence dimensions, active CFPs, integrity blocks | which venue (if any) to aim at |
| Evidence review | the claim/evidence ledger and its limits | whether drafting may proceed |
| Final manuscript | the assembled version and its readiness report | whether a version is final |

The approval inbox shows what is being decided, why, the recommendation, the sources, the
limitations and the consequence of approving. Every decision needs your name; a machine cannot
approve.

`JOURNAL_SELECTION`, `CONTACT_EDITOR`, `SUBMIT_PAPER` and `MAKE_PAYMENT` never cause the
software to contact anyone or pay anything. A submission is recorded by you after you have done
it, with the date and the venue's reference.

## 5. While the run is live

- **Machine steps** run in the background. You can close the tab; the run is a database row plus
  a server thread, not a browser process.
- **Cancel** stops the loop after the current step; the reason is recorded.
- **Restart** (crash, reboot, closed server): on the next launch the run is marked `PAUSED` with
  *"interrupted by a process restart; resume to continue"*. Open the flow and press Resume. No
  gate is approved by a restart and nothing runs twice.
- CPU-only local models are slow (single-digit tokens/second on the reference workstation).
  A long step is bounded by the 600 s call timeout and records its limitations; the run then
  continues or parks. Plan a full paper around hours, not minutes, on CPU.

## 6. Manuscript Studio

- Assemble, read, check integrity and export.
- The **Readiness** panel shows `BLOCKING` / `WARNING` / `INFORMATION` / `CLEAR`, counts and the
  findings. `BLOCKING` is a machine finding; it does not mean the law is wrong, but you must
  resolve it (or record your own decision) before calling the version final.
- Markers `[SOURCE NEEDED]`, `[LEGAL VERIFICATION REQUIRED]`, `[PINPOINT REQUIRED]` are meant to
  remain visible until you fix them. The software will not delete them silently.
- Exports: Markdown, DOCX, PDF, bibliography, RIS, BibTeX, ledger CSV. The DOCX uses numbered
  endnotes; convert them to footnotes in Word if the venue demands it (the export says so in a
  formatting note).

## 7. Publication tab

1. **Best venue, with its evidence** — the deterministic recommendation. Expand a pick to see
   the eight factors and the twelve due-diligence dimensions. A venue excluded by the integrity
   screen stays excluded; a score cannot override it.
2. **Build a submission package** — choose a stored venue, give the strings to anonymise, and
   prepare. Files are written locally. "What happens if I ask it to submit" shows the refusal.
3. **Record a submission** — only after the `SUBMIT_PAPER` gate is approved, and only with the
   date and reference the venue gave you.

## 8. Calls for papers

CFP discovery accepts official page or feed URLs (journal, conference, special issue, book
chapter, competition). It respects robots.txt and per-host pacing, stores fields only when they
appear on the page, keeps unknown fields unknown, and never approves or contacts anyone.
Availability is not legitimacy. Active calls with their deadlines appear in the publication
recommendation panel.

## 9. Budget and offline

- INR 200 per paper; paid APIs off; paid budget 0 until you explicitly approve a paid call.
- Offline mode refuses at the HTTP gateway; nothing leaves the machine.
- The manuscript stays local unless you explicitly authorise a destination.

## 10. Backups and recovery

Use the documented backup and restore commands (`BACKUP_AND_RESTORE.md`,
`DISASTER_RECOVERY_GUIDE.md`). Backups include the SQLite database and the data directories.
Restores are additive-safe: research records and manuscript versions are never deleted.

## 11. If something looks wrong

| Symptom | Meaning / action |
| --- | --- |
| Run shows `PAUSED` after you restarted the machine | expected; press Resume |
| `database is locked` | a second process is writing; close duplicate servers, retry; the read paths no longer write |
| Model steps take very long | CPU-only inference; wait for the timeout or resume later |
| Provider errors (403/TLS) | recorded as provider failures; no circumvention is attempted |
| Readiness stays `BLOCKING` | resolve markers or record your own human decision; the machine will not clear it for you |
