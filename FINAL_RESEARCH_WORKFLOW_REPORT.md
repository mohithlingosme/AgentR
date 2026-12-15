# Final research workflow report

Status date: 2026-12-13. This report describes the persistent autonomous workflow as built and
what was actually exercised on this workstation. It distinguishes demonstrated behaviour from
code that exists but has not yet been driven end to end.

## 1. The one action

`POST /api/v1/projects/{ident}/flow/start` is the single entry point. It is bound to the React
button **START AUTONOMOUS RESEARCH** and, in the Streamlit UI, to the equivalent flow control.

- The route returns immediately. A backend daemon thread does the work
  (`src/legalresearch/orchestration/flow_runner.py`).
- Calling it twice while a run is live is not an error: the second call returns the same run
  with `created=false`, so a double click cannot start competing loops.
- A run row lives in the `flow_runs` table (durable), not in `settings_overrides`. The project
  holds at most one active slot, which is the per-project lock.
- The worker processes at most `MAX_STEPS_PER_ADVANCE = 40` workflow steps per chunk, writes a
  heartbeat per chunk, and stops at the next human gate, budget stop, error or cancellation.

## 2. Run lifecycle

States: `QUEUED`, `RUNNING`, `WAITING_HUMAN`, `PAUSED`, `FAILED`, `CANCELLED`, `COMPLETED`.

| Transition | Trigger |
| --- | --- |
| QUEUED → RUNNING | worker thread picks the row |
| RUNNING → WAITING_HUMAN | a USER-only gate becomes PENDING |
| WAITING_HUMAN → RUNNING | the human decision route calls `resume_after_decision(project_id)` |
| RUNNING → PAUSED | budget stop, model/provider stop, or process restart recovered at startup |
| RUNNING → FAILED | an unrecoverable step error after retries |
| RUNNING → CANCELLED | `POST /flow/cancel` (the current step finishes, then the loop stops) |
| RUNNING → COMPLETED | all 47 steps terminal-OK and no gate remains |

`POST /flow/resume` refuses with `409 no_paused_run` when there is nothing to resume. It never
approves a gate; a human decision at the gate is the only way a `WAITING_HUMAN` run continues.

## 3. Gates that interrupt the run

Seven phase rail (`directed.py`): topics → protocol → publication target → research → evidence
review → manuscript/peer review/revision → publication package.

Human interrupts:

1. **Topic choice** — at least ten differentiated candidates, each with dossier, deterministic
   30/25/25/20 score and provenance.
2. **Protocol approval** — fifteen fields, each marked `derived` or `needs_input`.
3. **Publication target** — best/second/third by the eight-factor fit, active CFPs, integrity
   blocks that cannot be overridden. The gate payload carries recommendation, sources and
   limitations into the approval inbox.
4. **Evidence review** — a person acknowledges what the ledger can and cannot support.
5. **Final manuscript approval** — a named human calls a version final.
6. **Submission and payment gates** — exist to be refused by the software; there is no code
   path that submits, emails an editor or pays a fee.

Every decision route requires a human signature (`deps.human_signature`); a machine actor gets
`403 human_actor_required`. Approving a gate resumes the waiting run automatically.

## 4. Restart recovery — demonstrated four times

`recover_stale()` runs once at application startup. It marks rows left `RUNNING` by a dead
process as `PAUSED` with the reason *"interrupted by a process restart; resume to continue"*.
It never resumes by itself: a restart is not a human decision.

Observed on this workstation during the pilot:

- First kill: the backend was terminated mid-step. At the next start the run was `PAUSED` with
  the restart reason; `POST /flow/resume` continued it.
- Second kill: repeated under a live model call; same result.
- Third and fourth kills (during test runs): same reason string, and the interrupted step was
  re-executed from `PENDING` with `attempts` incremented; no gate was approved by any restart.

The run `FLOW-19b7dfb161` (project `PRJ-52B8A4`, the agentic-AI/India financial-sector pilot)
was started from the UI with topics → protocol → target already approved, and entered the
research phase. At the time of this report it is inside `S02-topic-scores`, a local-model step.

## 5. Why the live pilot is slow, stated plainly

The workstation runs Ollama `qwen2.5:7b-instruct` CPU-only (six threads, `size_vram = 0`). The
model server reports about 4.8 eval tokens/s and 21 prompt-eval tokens/s; the configured call
timeout is 600 s. A full 47-step run therefore cannot finish in a sitting on this hardware.

The design consequence: every long model step is bounded by the timeout, the step records its
limitations/fallback honestly, and the run parks at the next gate rather than spinning. The
workflow was exercised live through three human gates and into research; **the complete
gate-by-gate journey to a packaged manuscript has not been observed on this CPU-only machine
in one session**. That is an infrastructure limit, not a hidden failure — and it is recorded
in `KNOWN_LIMITATIONS.md`.

## 6. What the workflow does inside the research phase (47 steps, 16 stages)

`S01-scope … S26-synthesis` (research), `S27-argument-map … S32-revisions` (manuscript),
`S33-journal-discovery … S38-run-report` (publication). Per-step behaviour includes:

- literature discovery across configured providers, screening, dedup, citation harvest;
- official legal-source discovery, instrument/provision extraction, status checks, case-law
  analysis and treatment flags — each row keeps its verification status;
- comparative jurisdiction pass, methodology, themes, claim/evidence ledger, synthesis;
- argument map, section-by-section drafting with `[SOURCE NEEDED]`,
  `[LEGAL VERIFICATION REQUIRED]` and `[PINPOINT REQUIRED]` markers preserved verbatim,
  citation-integrity checks, privacy scan, peer review, revision;
- journal discovery/verification/shortlist, package, exports and run report.

Each step is checkpointed (`commit_steps=True`); the RUNNING marker is committed **before** the
handler so a long model call never holds the single SQLite writer — a defect found and fixed
during this phase (see `FINAL_IMPLEMENTATION_REPORT.md` §3).

## 7. Cancellation, duplicates, errors, budget

- **Duplicate start** returns the same run (`created=false`).
- **Cancel** flips `cancel_requested`; the loop stops after the current step and records why.
- **Errors** retry per step, then `FAILED` with `last_error`; the next action tells the human.
- **Budget**: paid APIs are off; the cost controller halts the run on a budget stop instead of
  spending silently. Unknown usage is not counted as zero.

## 8. How to see this yourself

1. Launch once (`START_LEGALRESEARCH.bat` or `legalresearch serve api` + `npm run dev`).
2. Open the project and press **START AUTONOMOUS RESEARCH** on the home screen.
3. The console shows real run state (DB-derived), the pending approval and the next act.
4. Approve topics, protocol and target from the approval inbox; each approval resumes the run.
5. Kill the backend mid-run and restart it: the run is `PAUSED` with the restart reason; press
   Resume. Nothing is duplicated and no gate is auto-approved.

See `USER_OPERATING_GUIDE.md` for the full journey with the exact screens.
