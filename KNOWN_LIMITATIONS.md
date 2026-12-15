# Known limitations

**Status date: 2026-12-13.** These are boundaries of the delivered system, not defects hidden
from the operator. Several are deliberate refusals; the rest are missing scope.

## 1. Missing scope (specified, not fully built)

1. **Publication lifecycle management is partial.** Venue records, submission packages,
   submission tracking and gates exist. Editorial status history, reviewer-report import,
   per-comment revision tasks, response-to-reviewers documents, DOI/publication records,
   the post-publication archive, the academic profile and publication analytics do not.
2. **CFP management UI is partial.** The CFP engine, routes, scheduler jobs and ranking exist,
   and active calls appear in the publication recommendation panel. Creating discovery runs and
   watchlists is API/CLI-only; there is no dedicated CFP tab. Journal discovery is not CFP
   discovery.
3. **Research intelligence (Phase 14) does not exist.** No agent-performance analytics,
   benchmark suite, preference learning or improvement-proposal workflow.
4. **No manuscript revision studio.** The pipeline produces a revision checklist and immutable
   versions; it does not manage a per-comment revision matrix or generate a response document.
5. **No benchmark datasets or held-out evaluation sets** are shipped.
6. **The submission package is narrower than §12.** It contains the anonymised manuscript,
   cover-letter draft, highlights, unchecked checklist, styled bibliography and a do-not-submit
   file. The citation report, source register, evidence ledger, peer-review report, revision
   history and unresolved-verification report are stored in the database and the export bundle,
   but are not all copied into the package folder.

Do not describe these as implemented. They are listed in the feature matrix as missing or
partial.

## 2. Deliberate refusals

- No automatic journal submission, editor correspondence, author signature or fee payment.
- No machine approval of a human gate and no machine verification of a claim.
- No originality certificate; only a bounded overlap comparison.
- No fabricated citations, provisions, holdings, pinpoints or footnotes.
- No claim that a journal is indexed unless a person recorded it from the official list.
- No UGC-CARE "approval" claim; the platform stores a note, not a status.
- No silent model substitution when Ollama is unavailable.
- No paywall circumvention and no redistribution of restricted PDFs.

## 3. Provider and network limits on this workstation

- **DOAJ** returned no records for the pilot queries; the run records the empty provider
  rather than calling it "no literature".
- **e-Gazette** fails TLS verification from this machine; the step records the failure.
- **India Code / RBI / SEBI / IBBI** keyword search returns many recent circulars that are
  not topically relevant. Retrieval is not relevance; screening and human reading remain
  necessary.
- **Scopus, Web of Science, SSCI and UGC-CARE** have no free machine route; they remain
  `NOT_CHECKED` with official URLs for a human to visit.
- **Singapore Statutes Online** returns 403 to this client; the client reports the refusal.
- **Google Scholar and Consensus** have no API here. SSRN is metadata-only.
- Very recent 2026 publications may be missing from indexes; absence of overlap is a search
  boundary, not evidence of novelty.

## 4. Legal research limits

- In-force status, amendments and commencement start `UNKNOWN`/`NOT_VERIFIED` and require
  confirmation against the official source.
- A judgment without a URL is not recorded; case analysis fields are machine-derived.
- Statutory text extraction is literal-substring based; it does not interpret provisions.
- Nothing in the platform is legal advice.

## 5. Model and runtime limits

- The local model is `qwen2.5:7b-instruct` at temperature 0.15. It is a 7B model: useful for
  structuring and critique, not an authority.
- Measured on this CPU-only workstation: about 4.8 eval tokens/s and 21 prompt-eval tokens/s
  (six threads, `size_vram = 0`). Model-dependent steps are bounded by a 600 s call timeout.
- In the live run the `topic_discovery` call hit 600 s and fell back deterministically
  (`status=TIMEOUT`, `fallback_used=1`). The fallback is labelled, never silent. An operator
  who wants long generations to finish can raise `LRP_OLLAMA_TIMEOUT_SECONDS`, at the cost of
  a single step occupying the worker much longer.
- **A complete live gate-to-package journey has not been observed in one sitting on this
  hardware.** The workflow was driven live through topics, protocol, target and into research;
  the remaining phases are covered by tests and the seeded sample, not by a finished CPU run.
- A hosted OpenAI-compatible endpoint removes the CPU ceiling, but it is off by default and no
  key ships with the repository. For a no-cost key, set `LRP_OPENAI_COMPATIBLE_FREE_TIER=true`
  so the cost controller treats the call as a free-key provider; without it the call is
  `OPTIONAL_PAID` and stays refused while paid APIs are disabled. Manuscript text additionally
  needs `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true` and an approved `EXTERNAL_MODEL_UPLOAD`
  gate. `scripts/check_web_ai.py` proves the endpoint answers with inert prompts only. Until an
  operator supplies a key, the one-sitting limitation above stands.
- Model output is labelled `AI_INFERENCE` and `requires_human_review`; it never becomes a
  verified fact.
- Topic-scoring "model alternatives" are suggestions without evidence scores until matched
  to records.
- Run heartbeat is written per chunk (up to 40 steps), not per step, so a long chunk can show
  an old heartbeat while the thread is alive. Recovery uses thread liveness, not the heartbeat.
- **No orchestration-level per-step wall-clock timeout.** Network calls have HTTP/Ollama
  timeouts, but a handler that loops without one is not bounded by the engine.
- **Discovery concurrency is per provider, not per query.** A provider's own queries run
  sequentially so its rate limit is preserved; only different providers run in parallel. A
  paid-capable provider forces the whole round onto the session-owning sequential path,
  because a session-less worker gateway cannot run the spend precheck.
- **S11 citation harvest and S11b full-text retrieval remain sequential** per paper.
- `LRP_FLOW_CONCURRENCY` (default 2) bounds concurrent runs, but there is no dedicated mutex
  serialising two projects' local-model generations.
- Discovery checkpoints are committed in batches of 8 when the caller requests commits; a
  crash can re-run up to 7 searches. Dedup keeps that from duplicating records.
- Concurrency speed-ups were measured with simulated latency (see
  `docs/PERFORMANCE_RESULTS.md`), not against live providers under real rate limits.

## 6. Manuscript and review limits

- Peer review is an in-platform simulation, not a journal's peer review.
- Citation integrity checks resolve against the local ledger, not against publisher
  databases.
- DOCX/PDF export reflects the stored Markdown. The DOCX writer cannot create real Word
  footnote parts: citations are numbered endnotes with a formatting note instructing the
  operator to convert them. Journal house styles are not implemented.
- The originality engine's lexical overlap can misrank works (for example, a technical
  "Payment Systems" chapter scored as the closest record on the pilot). A human must read
  the closest works before accepting a differentiation claim.

## 7. Operational limits

- Single-user, single-machine design. No login layer; whoever holds the Windows account can
  use the app. Bind is `127.0.0.1` only.
- SQLite is not encrypted at rest. Use BitLocker/EFS if the disk is shared.
- **No private-IP/DNS-rebinding SSRF guard.** The HTTP gateway validates http/https and the
  CFP extractor keeps links on the same host, but an operator-supplied URL aimed at an internal
  address would be fetched. Do not point discovery at internal services.
- No OCR: scanned PDFs without a text layer are flagged, not guessed.
- No cloud sync, no multi-user collaboration, no Redis/Postgres/Celery.
- Windows is the tested platform; the code is not formally tested on Linux or macOS.
- The scheduler is off by default; enabling a job cannot approve, verify, submit or pay.

## 8. Pilot-run observations (2026-12-12)

- Ten topic candidates were generated; with only project rows as signals, all scored 1.35.
  The ranking is therefore uninformative until literature and legal rows are added.
- `TOP-0004` was already `APPROVED` before this session. Treat it as a prior human decision,
  not as a result of today's run.
- The pilot search collected 29 scholarly records from OpenAlex, Crossref and DOAJ
  (DOAJ empty), including several directly overlapping 2026 works.
- Legal discovery collected 46 authority records from 75 sources in total, of which the
  relevant official instrument found so far is the RBI RAAI Guidance (2026). Most other legal
  hits are unrelated recent circulars and require screening. The `S13` model call timed out at
  600 s, so the records were classified deterministically; no model output was used for them.
- **Live autonomous run `FLOW-19b7dfb161`** (project `PRJ-52B8A4`, isolated test instance,
  database `.run/ui-check/ui.db`): topics, protocol and publication target approved by a named
  human; run entered research (`S01-scope` completed, `S02-topic-scores` ran for minutes inside
  the 600 s per-call timeout, then the next steps began). Restart recovery was observed twice:
  killing the backend mid-step left the run `PAUSED` with *"interrupted by a process restart;
  resume to continue"*, and Resume continued it without duplication or gate bypass. The real
  `data/legalresearch.sqlite3` was never touched by this instance.
- The write-lock defect found during this run (a RUNNING step holding the SQLite writer across
  a long model call, breaking seeding and read endpoints) was fixed and regression-tested.

## 9. What must be true before calling a paper publication-ready

- Evidence ledger complete, with human verification for every cited proposition.
- Citation integrity and privacy checks passing.
- Final manuscript approved by a named human.
- Target journal selected by a human, with indexing checked by a human.
- Submission done by the author in the publisher's portal, not by this platform.

## 10. Desktop application (2026-12-13)

- The Desktop/Start Menu icon is a shortcut to the repository's `.venv` and
  `desktop/desktop_app.py`, not a signed standalone installer. Moving or deleting the
  repository breaks it; a fresh machine needs `install_and_launch.ps1` first.
- `dist_app\LexResearchAI.exe` is the standalone build: it needs no Python, but it is
  unsigned, so Windows SmartScreen may ask for confirmation on first launch. One-file
  startup is slower than the repository shortcut because the bundle unpacks first.
- The executable keeps writable data in `%LOCALAPPDATA%\LexResearch AI`; the repository
  shortcut keeps using the repository's `data\` folder. They are two stores by design, so
  a project created in one is not visible in the other until its database file is copied
  deliberately. Set `LRP_HOME` or `LRP_DATABASE_PATH` to point both at one file if that is
  what you want; nothing is migrated or merged automatically.
- The native window uses Microsoft Edge WebView2. If pywebview cannot start, the launcher
  opens an Edge `--app` window instead; if neither can open, it shows an error dialog and
  points at the log (`%LOCALAPPDATA%\LexResearch AI\logs\desktop.log` for the executable).
- One local server per port. Starting the icon again while an instance is running opens a
  second window attached to that instance; closing it does not stop the original server.
- The desktop probe mode (`--probe-window`, used for verification) closes the window
  automatically; normal launches stay open until the user closes them.
- The taskbar entry belongs to `pythonw.exe` (or `LexResearchAI.exe` for the standalone
  build); pinning the installed shortcut to the taskbar keeps the LexResearch AI icon.
