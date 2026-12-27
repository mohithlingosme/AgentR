# User guide — one-button research

Illustrated PDF: `docs/LexResearch_AI_User_Guide.pdf` (20 pages, screenshots captured from the
running application). A copy is on the Desktop as `LexResearch AI - User Guide.pdf`.

Full onboarding guide (every screen, all 18 workspace tabs, 48 pages):
`docs/onboarding/LexResearch_AI_Onboarding_Guide.pdf`, built from the HTML source beside it.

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

## 2. Set your researcher profile

Open **Project settings** (or the workbench Settings area) and fill the researcher profile
panel:

- identity: display name, affiliation, ORCID;
- interests, disciplines, legal subjects, jurisdictions, technology interests, financial
  interests, methodologies;
- scope and capability: primary and comparator jurisdictions separately (the plain
  `jurisdictions` list is recomputed as their union, so a project plan can tell where a rule
  sits from where you contrast it), the languages you read sources in, the skills you bring,
  the legal databases you can reach, the equipment you have, and any model constraints you set.
  A stated language is read against the default screen, which drops non-English records;
- what the work is for: five purposes ranked separately — advancing scholarship, professional
  development, policy impact, recognition, income — each with an optional note. Leaving a row
  untouched means you have not stated it, which is deliberately not the same as ranking it zero;
- weekly writing hours, budget in INR (enter ₹500 for the target paper envelope; leaving it
  unset adds no profile-level ceiling), publication preferences;
- weighted research areas. Four defaults ship with the app: corporate/commercial (8.0),
  automobile/mobility (8.0), artificial intelligence/technology (9.0), and financial law and
  regulatory frameworks (9.0), each with sub-interests. You can adjust weights or list
  `avoid_areas`.

Every save is a new version. **History** lists versions and a **revert** creates a new
version from an older one; no history row is deleted. Profile choices are wired into topic
discovery, protocol fields, feasibility statements, timeline/budget citations and venue
matching. Venue matching treats the lower of the project budget and your profile ceiling as
the effective cap.

## 3. Create a project and press START

1. Create a project with a title, research problem, keywords and jurisdiction.
2. Open the **Overview** tab and press **continue the research run** in the guided flow.
3. The run is created once. Pressing it again returns the same run (`created=false`)
   rather than starting a duplicate.
4. The dashboard shows the current phase/stage, steps done, papers discovered/screened,
   authorities, provider/model in use, budget, and the latest error if any.

The run is durable: closing the browser does not stop it; closing the process parks it as
`PAUSED` with the reason *"interrupted by a process restart; resume to continue"*. Press
**Resume** after a restart — completed stages are never re-run.

## 4. What runs automatically

Discovery (all enabled free providers, in parallel across providers), dedup/normalisation,
DOI enrichment, screening, citation harvesting, legal-source collection, provision extraction,
status checks, case treatment, comparative research, methodology, theme classification,
evidence ledger, synthesis, argument challenge, drafting, citation integrity, privacy check,
peer review, revisions, venue discovery/verification/shortlisting, packaging and exports.

Each stage writes its output and an audit row. A failed provider is reported in the run's
error list; it does not stop the stage, and a failed pair is retried on the next round.

## 5. Human gates (by design, not a bug)

The run stops and waits where a person must decide. The five core decision gates — topic,
protocol, publication target, evidence review and final manuscript — are strictly
human-only; approval steps such as `A01 FINAL_THESIS`, `A02 ORIGINALITY_CONCLUSION`,
`A03 DISPUTES` (parked only when a conflict or disputed reading was actually found),
`A04 FINAL_MANUSCRIPT`, `A05 JOURNAL_CHOICE`, `A06 CONTACT_EDITOR`, `A07 SUBMIT_PAPER` and
`A08 MAKE_PAYMENT` are never machine-approved.

Each gate exposes one **unified evidence packet** on the **Readiness & gates** tab (or the
Gates tab). Packets are provisional evidence, never an approval: they are marked
`is_approval=false` and `performs_action=false`. The evidence review has its own human-only
record. Decisions require a named human actor (`actor_kind == "USER"`); a machine/agent actor
is refused with `human_actor_required` (or `refused_by_policy`). Decisions are atomic and
resumable, and approving a gate automatically resumes the run. Gate timings separate machine
work from human decision time. The platform never contacts an editor, submits a paper or pays
a fee on your behalf.

## 6. Readiness and journal verification

The **Readiness & gates** tab (`ReadinessTab`) reports the four-state readiness machine:

- `NOT_READY`
- `MAJOR_REVISIONS`
- `MINOR_REVISIONS`
- `SUBMISSION_READY`

Mandatory checks have one of four statuses: `PASS`, `FAIL`, `UNKNOWN`, `NOT_RUN`. Machine
assessment can never go above `MINOR_REVISIONS`. `SUBMISSION_READY` requires every mandatory
check to be a fresh `PASS`, an approved `FINAL_MANUSCRIPT` gate and a named human (`USER`)
approval. A human approval attempt while mandatory checks fail is refused (409
`readiness_not_approvable`).

Readiness is a publication-preparation judgment, not an acceptance prediction. The platform
never claims acceptance rates or probability, impact factors or citation metrics, review
times, guaranteed indexing, or journal interest. Journal legitimacy/indexing is shown with
provenance and dated sources; an indexing claim is made only from a dated verified record.
If the offline workflow has no verified claim sources or journal verification, readiness
correctly stays `NOT_READY`.

## 7. Research Intelligence

Open the **Research Intelligence** console in Settings (project settings area):

- **Feedback:** record explicit `PREFER`, `AVOID` or `NEUTRAL` signals on topics, areas or
  sources. Feedback never edits your profile or any score by itself.
- **Preference proposals:** after at least three consistent signals, the system may propose
  a profile adjustment (each proposal is capped at 0.5). It stays `PROPOSED` until a named
  human applies or dismisses it. Applying goes through the versioned profile write path;
  dismissing writes no version. Deterministic scoring stays frozen.
- **Analytics:** local-only agent-performance view (zero spend, no telemetry sent) and a
  sanitised local OTel span view; private notes do not appear in overviews or spans.
- **Evaluation:** an offline deterministic regression suite (`core` / `core-1`, 19 checks)
  with a pinned baseline. It is a regression signal, not a quality or scholarship claim.
- **Governance:** policy snapshots carry a version. Scoring/rubric changes need a completed
  evaluation run with zero regressions plus human review; feedback alone never changes the
  rubric.

## 8. Budget

The shipped configuration sets a ₹500 per-paper ceiling
(`LRP_DEFAULT_PROJECT_BUDGET_INR=500` in `.env.example`), paid APIs disabled (₹0). The
compiled fallback in `config.py` remains ₹200, and the researcher profile leaves `budget_inr`
unset until you enter it (₹500 in the acceptance profile), because existing money-control and
journal-cost tests pin those defaults. An existing `.env` keeps whatever value it already sets
— the installer never overwrites `.env`. To apply the ₹500 project default to an older `.env`,
set `LRP_DEFAULT_PROJECT_BUDGET_INR=500` yourself. Every outbound call is checked before it
leaves the machine; a paid-class call is refused rather than downgraded silently. Change the
ceiling deliberately in Settings/`.env`; the ledger records estimates and actuals.

## 9. Outputs

When the pipeline reaches the package stage, outputs are written under `outputs/` (exports
under `outputs/exports/`): manuscript DOCX/PDF/Markdown, bibliography, RIS/BibTeX, review
matrix, claim-evidence ledger, authorities register, source manifest, peer-review report,
journal suitability, protocol and a run report with outstanding issues and the cost statement.

Preparing the submission package again for the same journal and manuscript reuses the
existing package folder (`reused=true`) instead of creating a duplicate submission code,
folder, approval gate or submission row. Nothing is submitted automatically.

Machine checks are labelled as machine checks. A gate approval is a human decision; neither
implies the other.

## 10. Models

- Local Ollama (default): private, CPU-slow. An ad-hoc probe with `qwen2.5:7b-instruct`
  generated about 7 tokens/s (~20 s for 84 tokens) on this workstation; full multi-section
  prose in one sitting is impractical on CPU. With `offline_mode=true` the local model is not
  called.
- Hosted free-tier endpoint: set `LRP_LLM_BACKEND=openai_compatible`, the base URL, key and
  model, and `LRP_OPENAI_COMPATIBLE_FREE_TIER=true`. Verify with
  `scripts/check_web_ai.py`. Sending manuscript text off-machine needs an additional explicit
  switch and an approved upload gate. No hosted key exists on this workstation.
- Without a working model, deterministic Python fallbacks label their output as such; the
  pipeline reports text that still needs drafting rather than inventing prose. The offline
  acceptance manuscript is a structure-only scaffold explicitly labelled as containing no
  generated prose.

## 11. Environment configuration

Open **Settings** (`/platform`) and press **environment configuration** (or go directly to
`/platform/environment`). This is a typed settings page over the backend's allowlist of the 93
supported `LRP_*` variables — not a raw `.env` editor. The eight groups are: general application
settings; local LLM configuration; AI provider credentials; academic research providers; legal
research providers; storage and directory configuration; network and security configuration; and
budget and spending controls. Every setting card shows its display name, variable name,
description, input type, required/optional state, compiled default, validation rules,
restart-required flag, configuration source and current status. Variables outside the schema are
refused; no field accepts an arbitrary file path.

### Provider setup

- **Local model:** set `LRP_LLM_BACKEND=ollama`, keep `LRP_OLLAMA_BASE_URL` on a loopback address
  (default `http://127.0.0.1:11434`), set `LRP_OLLAMA_MODEL` (default `qwen2.5:7b-instruct`) and
  adjust `LRP_OLLAMA_TIMEOUT_SECONDS` if CPU generation is slow. Only loopback local-LLM URLs are
  accepted. `LRP_OFFLINE_MODE=true` blocks all outbound collection.
- **Hosted OpenAI-compatible endpoint:** set `LRP_LLM_BACKEND=openai_compatible`, an HTTPS
  `LRP_OPENAI_COMPATIBLE_BASE_URL` (a `/v1` path is allowed), `LRP_OPENAI_COMPATIBLE_MODEL` and
  the write-only `LRP_OPENAI_COMPATIBLE_API_KEY`. Set `LRP_OPENAI_COMPATIBLE_FREE_TIER=true`
  only when the endpoint really has no-cost quota; otherwise paid controls stay off and a call
  is refused. Sending manuscript text off-machine additionally needs
  `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true` and an approved upload gate.
- **Academic sources:** OpenAlex (`LRP_OPENALEX_API_KEY`), DOAJ (`LRP_DOAJ_API_KEY`) and Semantic
  Scholar (`LRP_SEMANTIC_SCHOLAR_API_KEY`) keys are optional; enable switches
  (`LRP_ENABLE_*`) decide whether an implemented adapter is used. `LRP_RESEARCHER_EMAIL` is
  used for polite pools. CourtListener needs `LRP_COURTLISTENER_API_TOKEN` and its enable switch.
  Consensus is off by default and remains governed by paid controls. Zotero uses
  `LRP_ZOTERO_API_KEY`, `LRP_ZOTERO_LIBRARY_ID` and an optional `LRP_ZOTERO_BASE_URL` (HTTPS by
  default; `http://127.0.0.1:23119` is the local desktop exception).
- **Legal sources:** the India, EU and Singapore enable switches are free and enabled by default
  except where noted; `LRP_HIGH_COURT_DEFAULT` selects from the courts configured in
  `config/official_high_courts.yaml`.
- Entering a credential does not mark a provider operational: enable switches, offline mode,
  budget controls and human gates still decide what can run.

### Credentials: replace and clear

Secrets are API keys/tokens and the API access key. Existing values are never returned to the
browser: only **configured** or **not configured** and the active source are shown. The input is
always empty, has no reveal button, and its value is never written to browser storage or URLs.

- **Replace:** type a new value in the secret field and press **save** (validate first if you
  wish). The new value overwrites the saved `LRP_*` entry in `.env`; the field clears again.
- **Clear:** press **clear saved entry…**, then the explicit **confirm clear LRP_...** button.
  Clearing removes the saved `.env` entry only after that confirmation.
- If a variable is supplied by the process environment, that source takes precedence over `.env`.
  The card shows **process environment**, and a saved `.env` change is reported as pending with an
  override warning. Remove the environment variable outside the app and restart to apply the file
  value. An environment-only variable cannot be cleared from this page
  (`managed_by_environment`).

### Validation, status and restart

Each save is validated on the backend before any file write: booleans accept only
true/false/1/0/yes/no/on/off; budgets must be within allowed non-negative bounds; URLs must satisfy
the provider URL policy (no embedded credentials, query or fragment); upload extensions and the
JSON rate table are normalised; directory paths are validated against the project root; and
secret strings reject whitespace, control characters and excessive length. Invalid input returns
validation errors without changing the file. A malformed `.env` shows **Validation failed** and
writes are refused until it is repaired directly; the last valid file is not overwritten.

Statuses mean: **Applied** — the running process matches the effective configuration;
**Saved — restart required** — saved configuration differs from what the running process loaded
(including an environment override); **Validation failed** — the saved entry is invalid;
**Not configured** — no value is present (typically for a missing secret). The process reads
configuration once at startup, so every supported setting is classified restart-required and no
change is claimed to be live before a restart. There is no in-app restart button. Restart with
your usual procedure (`install_and_launch.ps1 -Restart`, the desktop icon after closing the
window, or stop and start `legalresearch serve web`), then reload the page and check that
**Configuration status** reports no pending settings. Saving only happens on an explicit action;
opening the page never modifies `.env`.

## 12. Troubleshooting

| Symptom | Meaning / action |
|---|---|
| `PAUSED — interrupted by a process restart` | press Resume |
| `per-run request ceiling reached` | resume (the round continues where it stopped) |
| `OFFLINE` provider rows | `LRP_OFFLINE_MODE=true`; turn it off to collect |
| `provider exploded / HTTP 429` | transient; the pair retries next round |
| START returns `created=false` | an active run already exists for this project |
| Readiness stays `NOT_READY`, approval returns 409 | mandatory checks fail; verify claims/sources and journal provenance, or switch off offline mode and collect/verify evidence first |
| No venues found offline | add a venue manually; discovery needs network |
| `/profile` save refused with 403 | actions require a named human actor (`actor_kind == "USER"`) |
| Environment setting shows `Saved — restart required` after reload | the running process still has the old value; restart with your usual launch procedure and check Configuration status again |
| Save or clear refused with `human_actor_required` | enter a named human operator on the Environment configuration page; machine-shaped names are refused |
| Clear refused with `managed_by_environment` | the variable is set in the process environment, not `.env`; remove it there and restart |
| `Validation failed` / config file cannot be read safely | repair `.env` directly from a known-good copy (do not paste secrets into chat or logs); the page refuses writes until the file is valid |
| Local LLM URL rejected | use a loopback host only (`127.0.0.1`, `localhost` or `::1`); remote URLs must be HTTPS and pass the provider URL policy |
| Save refused with `cross_origin_refused` | open the workbench from the same origin (for example `http://127.0.0.1:8030`) or a configured loopback dev origin |
