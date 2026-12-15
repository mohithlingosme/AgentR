# User guide — one-button research

Illustrated PDF: `docs/LexResearch_AI_User_Guide.pdf` (20 pages, screenshots captured from the
running application). A copy is on the Desktop as `LexResearch AI - User Guide.pdf`.

## 1. Start the application

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

The first run creates `.venv`, installs dependencies, copies `.env.example` to `.env` if
missing, builds the React workbench, prepares the SQLite database and opens
`http://127.0.0.1:8030`. It never overwrites an existing `.env`, database, uploads or outputs.
Use `-Update` after pulling new code, `-Status`/`-Stop`/`-Restart` to manage the instance.

### Desktop icon

To launch LexResearch AI from the Desktop instead of a browser tab:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_desktop_shortcut.ps1
```

Double-click **LexResearch AI** on the Desktop (or open it from the Start Menu). The app
starts the local server and shows the workbench in its own window; closing the window stops
the server. If the server is already running, the window attaches to it. Use `-Remove` to
remove both shortcuts. The desktop launcher log is `logs\desktop.log`.

### Standalone executable

`dist_app\LexResearchAI.exe` runs without Python or a virtual environment. Double-click it
from anywhere; the first start takes a little longer while the bundle unpacks. A copy of this
build is on the Desktop as `LexResearch AI.exe`. Your data is
kept in `%LOCALAPPDATA%\LexResearch AI` (`data\`, `outputs\`, `logs\`, plus the WebView
profile), not beside the executable. Set `LRP_HOME` before launching to use a different
folder. The executable is unsigned, so SmartScreen may ask once; there is no installer,
registry entry or background service, and closing the window ends the process.

## 2. Create a project and press START

1. Create a project with a title, research problem, keywords and jurisdiction.
2. Open the **Overview** tab and press **continue the research run** in the guided flow.
3. The run is created once. Pressing it again returns the same run (`created=false`)
   rather than starting a duplicate.
4. The dashboard shows the current phase/stage, steps done, papers discovered/screened,
   authorities, provider/model in use, budget, and the latest error if any.

The run is durable: closing the browser does not stop it; closing the process parks it as
`PAUSED` with the reason *"interrupted by a process restart; resume to continue"*. Press
**Resume** after a restart — completed stages are never re-run.

## 3. What runs automatically

Discovery (all enabled free providers, in parallel across providers), dedup/normalisation,
DOI enrichment, screening, citation harvesting, legal-source collection, provision extraction,
status checks, case treatment, comparative research, methodology, theme classification,
evidence ledger, synthesis, argument challenge, drafting, citation integrity, privacy check,
peer review, revisions, venue discovery/verification/shortlisting, packaging and exports.

Each stage writes its output and an audit row. A failed provider is reported in the run's
error list; it does not stop the stage, and a failed pair is retried on the next round.

## 4. Human gates (by design, not a bug)

The run stops and waits where a person must decide:

- `A01 FINAL_THESIS`, `A02 ORIGINALITY_CONCLUSION`, `A03 DISPUTES` (parked only when a
  conflict or disputed reading was actually found), `A04 FINAL_MANUSCRIPT`,
  `A05 JOURNAL_CHOICE`, `A06 CONTACT_EDITOR`, `A07 SUBMIT_PAPER`, `A08 MAKE_PAYMENT`;
- the research protocol approval, the evidence-ledger review and the target-journal choice.

Decisions require a named human actor; a machine/agent actor is refused with
`human_actor_required`. Approving a gate automatically resumes the run. The platform never
contacts an editor, submits a paper or pays a fee on your behalf.

## 5. Budget

Default ceiling ₹200 per project, paid APIs disabled (₹0). Every outbound call is checked
before it leaves the machine; a paid-class call is refused rather than downgraded silently.
Change the ceiling deliberately in Settings/`.env`; the ledger records estimates and actuals.

## 6. Outputs

When the pipeline reaches the package stage, outputs are written under `outputs/` (exports
under `outputs/exports/`): manuscript DOCX/PDF/Markdown, bibliography, RIS/BibTeX, review
matrix, claim-evidence ledger, authorities register, source manifest, peer-review report,
journal suitability, protocol and a run report with outstanding issues and the cost statement.

Machine checks are labelled as machine checks. A gate approval is a human decision; neither
implies the other.

## 7. Models

- Local Ollama (default): private, CPU-slow (~4.8 tok/s on this workstation).
- Hosted free-tier endpoint: set `LRP_LLM_BACKEND=openai_compatible`, the base URL, key and
  model, and `LRP_OPENAI_COMPATIBLE_FREE_TIER=true`. Verify with
  `scripts/check_web_ai.py`. Sending manuscript text off-machine needs an additional explicit
  switch and an approved upload gate.
- Without a working model, deterministic Python fallbacks label their output as such; the
  pipeline reports text that still needs drafting rather than inventing prose.

## 8. Troubleshooting

| Symptom | Meaning / action |
|---|---|
| `PAUSED — interrupted by a process restart` | press Resume |
| `per-run request ceiling reached` | resume (the round continues where it stopped) |
| `OFFLINE` provider rows | `LRP_OFFLINE_MODE=true`; turn it off to collect |
| `provider exploded / HTTP 429` | transient; the pair retries next round |
| START returns `created=false` | an active run already exists for this project |
| No venues found offline | add a venue manually; discovery needs network |
