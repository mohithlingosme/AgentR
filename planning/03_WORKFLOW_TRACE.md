# 03 — Workflow Trace: Declarative Steps, Execution and Gate Behaviour

**Scope:** the 47-step workflow, the 7 directed-flow phases, the in-process runner, retries, checkpoints, human-gate parking and the gaps between what the workflow declares and what the runner does.

**Evidence base:** `src/legalresearch/orchestration/{workflow,engine,handlers,directed,flow_runner}.py`, `src/legalresearch/db/models_flow.py`, `src/legalresearch/api/routes/{flow,pipeline,jobs}.py`, `tests/test_{workflow,directed_flow,flow_runner,scheduler}.py`.

---

## 1. Execution entry points

| Entry point | Route | What happens | Concurrency guard |
|---|---|---|---|
| Start Research (UI) | `POST /projects/{code}/flow/start` | inserts/reuses `FlowRun(QUEUED, active_slot=1)`, spawns daemon thread | unique `(project_id, active_slot)`; duplicate start returns same run |
| Advance | `POST /projects/{code}/flow/advance` | runs one bounded chunk synchronously | refuses while flow row is `RUNNING` |
| Resume | `POST /projects/{code}/flow/resume` | lifts `PAUSED` only | none beyond row status |
| Cancel | `POST /projects/{code}/flow/cancel` | sets `cancel_requested`; immediate only for `QUEUED`/`WAITING_HUMAN` | none |
| Pipeline run | `POST /pipeline/run` | executes engine synchronously inside the HTTP request | **none** |
| Pipeline resume | `POST /pipeline/resume` | executes engine synchronously | **none** |
| Scheduler run-now | `POST /scheduler/jobs/{id}/run-now` | executes job inline | none |
| Scheduler run-due | `POST /scheduler/run-due` | executes due jobs inline; human signature required | none |

**Finding:** the same `research_tasks` rows are shared by the threaded flow and `/pipeline/run`. Because the task table is unique per `(project_id, code)` and there is no atomic claim, a flow chunk and a synchronous pipeline call can execute the same task concurrently. This is the single most important runtime defect in the workflow layer.

---

## 2. Step table (47 steps)

Legend: **D** deterministic, **L** LLM analytical, **X** external fetch, **H** human approval. "Gate" is the declared `ApprovalGate`; conditional gates in parentheses are raised by the handler, not declared on the step.

| # | Code | Stage | Kind | Depends on | Gate | Handler notes |
|---:|---|---|---|---|---|---|
| 1 | S01-scope | Topic discovery | D | — | — | records scope, providers, budget |
| 2 | S02-topic-scores | Topic discovery | L | S01 | — | agent `topic_discovery` |
| 3 | S03-problem | Problem formulation | L | S02 | — | agent `research_director` |
| 4 | A01-thesis | Problem formulation | H | S03 | FINAL_THESIS | blocks nothing downstream |
| 5 | S04-pilot-search | Originality | X | S03 | — | OpenAlex/Crossref/DOAJ |
| 6 | S05-originality | Originality | L | S04 | — | agent `originality_position` |
| 7 | A02-originality | Originality | H | S05 | ORIGINALITY_CONCLUSION | pure bookkeeping |
| 8 | S06-search-plan | Literature discovery | D | S05 | — | stores query strategy |
| 9 | S07-discovery | Literature discovery | X | S06 | — | six scholarly providers |
| 10 | S08-enrich | Literature discovery | X | S07 | — | optional; fills empty fields only |
| 11 | S09-screening | Literature screening | D | S07 | — | include/exclude/defer + matched terms |
| 12 | S10-dedup-review | Literature screening | D | S09 | — | lists candidates; merges nothing (`pairs[:0]`) |
| 13 | S11-citation-harvest | Citation network | X | S09 | — | optional |
| 14 | S11b-fulltext | Literature discovery | X | S09 | — | optional; no paywall circumvention |
| 15 | S12-citation-network | Citation network | D | S09 | — | foundational works, bridges, clusters |
| 16 | S13-legal-discovery | Statutory research | X | S03 | — | India Code/e-Gazette/RBI/SEBI/IBBI/MCA/MeitY |
| 17 | S14-provisions | Statutory research | D | S13 | — | literal substrings with locators |
| 18 | S15-legal-status | Statutory research | D | S14 | — | starts UNKNOWN/NOT_VERIFIED |
| 19 | A03-disputes | Statutory research | D | S15 | (DISPUTED_INTERPRETATION_SETTLED) | raises only when conflicts exist |
| 20 | S16-case-discovery | Case law | X | S15 | — | Supreme Court/High Court/CourtListener |
| 21 | S17-case-analysis | Case law | L | S16 | — | agent `case_law_analyst` |
| 22 | S18-case-treatment | Case law | D | S17 | — | treatment matrix with fragments |
| 23 | S19-comparators | Comparative | L | S14, S18 | — | agent `comparative_research` |
| 24 | S20-foreign-instruments | Comparative | X | S19 | — | optional; returns SKIPPED payload |
| 25 | S21-comparison-depth | Comparative | D | S19 | — | grades superficiality |
| 26 | S22-methodology | Methodology | L | S09, S19 | (HUMAN_SUBJECTS) | agent `research_director` |
| 27 | S23-themes | Synthesis | D | S09 | — | keyword evidence per bucket |
| 28 | S24-evidence | Synthesis | L | S23, S17 | — | agent `evidence_auditor`; AI_EXTRACTION |
| 29 | S25-ledger | Synthesis | D | S24 | — | unsupported claims listed |
| 30 | S26-synthesis | Synthesis | L | S25, S21 | — | agent `academic_literature` |
| 31 | S27-argument-map | Legal analysis | L | S26, S18, S15 | — | agent `critical_review` |
| 32 | S28-draft | Manuscript drafting | L | S27, S22 | — | agent `scholarly_writing` |
| 33 | S29-citation-integrity | Manuscript drafting | D | S28 | — | unresolved markers, missing pinpoints |
| 34 | S30-privacy | Manuscript drafting | D | S28 | (EXTERNAL_MODEL_UPLOAD) | raises if external upload needed |
| 35 | A04-final-manuscript | Manuscript drafting | H | S29, S32 | FINAL_MANUSCRIPT | marks final; may raise SKIPPED |
| 36 | S31-peer-review | Peer review | L | S29 | — | agent `peer_review`; cannot accept |
| 37 | S32-revisions | Peer review | D | S31, S27 | — | blocking-first checklist |
| 38 | S33-journal-discovery | Journal discovery | X | S31 | — | DOAJ/OpenAlex/Crossref |
| 39 | S34-journal-verify | Journal discovery | X | S33 | — | optional; returns SKIPPED payload |
| 40 | S35-shortlist | Journal discovery | D | S33 | — | caveats recorded |
| 41 | A05-journal | Journal discovery | H | S35 | JOURNAL_SELECTION | blocks nothing; side-effect selects venue |
| 42 | S36-package | Publication preparation | D | S35, A04 | — | local files only; transmits nothing |
| 43 | S37-exports | Publication preparation | D | S29, S31 | — | DOCX/MD/RIS/BibTeX/network |
| 44 | S38-run-report | Publication preparation | D | S37, S32, S35 | — | cost statement, pending decisions |
| 45 | A06-contact-editor | Publication preparation | H | S36 | CONTACT_EDITOR | `transmitted: False` |
| 46 | A07-submit | Publication preparation | H | A06 | SUBMIT_PAPER | records author-reported submission |
| 47 | A08-payment | Publication preparation | H | A07 | MAKE_PAYMENT | records human payment; platform pays nothing |

**Kind totals:** D 19, L 11, X 10, H 7. All steps `FREE`.

**Optional steps:** S08, S11, S11b, S20, S34, A08 (`optional=True`). Optional affects only `halt_on_block` behaviour.

---

## 3. Engine semantics

### 3.1 Planning

`Orchestrator.plan(project_id)`:
- reads the workflow;
- converts a leftover `RUNNING` task to `PENDING` (`engine.py:291-293`);
- optionally releases gate tasks whose approval is `APPROVED` (`release_approved`, `:283-290`);
- does not plan on read-only endpoints.

### 3.2 Execution

For each ready task (`PENDING`, dependencies satisfied):

1. **Gate handling** — a human-approval step creates an `ApprovalRecord` and parks at `WAITING_APPROVAL` (`engine.py:414-435`).
2. **External guard** — network-facing steps are skipped when offline (`:444-456`).
3. **Budget guard** — the cost controller is consulted per step (`:438`, `:457-467`).
4. **Idempotency** — a repeated key returns the prior result (`:478-491`).
5. **Claim marker** — status is set to `RUNNING` and committed **before** the handler (`:493-503`).
6. **Handler** — returns a payload or raises.
7. **Settle** — commits the step result (`:397-408`).
8. **Retry** — on retryable failure, `retry_at` is set with 2^attempts backoff plus jitter (`:520-550`).
9. **Checkpoint** — versioned checkpoint rows are written and pruned to `checkpoint_keep_versions` (`:675-716`).

A step is recorded `COMPLETED` whenever the handler returns, regardless of the payload's own `status` field.

### 3.3 What the engine does not do

| Missing | Consequence |
|---|---|
| `UPDATE … WHERE status='PENDING'` claim | two workers can run the same task |
| Per-step wall-clock timeout | one hung handler blocks the chunk indefinitely |
| Durable queue row separate from `research_tasks` | no priority, position, ETA or lease |
| Heartbeat write | a crashed worker is indistinguishable from a slow one across processes |
| Automatic resume after restart | every run parks `PAUSED` |

---

## 4. Flow runner semantics

- `MAX_CHUNKS=300`, `MAX_RETRIES=3`, concurrency from `LRP_FLOW_CONCURRENCY` (default 2), idle-chunk parking after 3 no-progress chunks (`flow_runner.py:61-64`, `:310-438`).
- Statuses: `QUEUED`, `RUNNING`, `WAITING_HUMAN`, `PAUSED`, `FAILED`, `CANCELLED`, `COMPLETED`.
- `resume` lifts only `PAUSED`; `resume_after_decision` lifts only `WAITING_HUMAN`.
- Cancel is cooperative: a running chunk is not interrupted mid-handler.
- Shutdown kills daemon threads; the next start calls `recover_stale()` and parks the run `PAUSED`.

---

## 5. Directed flow (7 phases)

| Phase | Human acts inside it | Machine acts inside it | Stop condition |
|---|---|---|---|
| topics | choose/promote topic | topic scoring | topic decision |
| protocol | approve protocol | draft protocol | approval |
| publication_target | choose venue | ensure venue records | target selected |
| research | (none) | run research steps | phase complete |
| evidence_review | review evidence | compile review | decision |
| manuscript | approve final manuscript | draft/check/revise | FINAL_MANUSCRIPT |
| publication_package | select journal, contact, submit, pay gates | package/exports/report | each gate |

- State lives only in `settings_overrides["directed_flow"]` and `["pipeline"]`.
- The machine may generate and open a gate; it may never approve one.
- A gate inside a phase stops all phase work until decided.
- `MAX_STEPS_PER_ADVANCE=40` bounds one advance call.

---

## 6. Gate inventory and the three invisible gates

### 6.1 Declared gates (7)

A01 FINAL_THESIS, A02 ORIGINALITY_CONCLUSION, A04 FINAL_MANUSCRIPT, A05 JOURNAL_SELECTION, A06 CONTACT_EDITOR, A07 SUBMIT_PAPER, A08 MAKE_PAYMENT.

### 6.2 Conditional gates (3)

| Source | Gate | Condition |
|---|---|---|
| A03-disputes | `DISPUTED_INTERPRETATION_SETTLED` | conflicts or disputed readings found |
| S22-methodology | `HUMAN_SUBJECTS` | chosen method needs human subjects |
| S30-privacy | `EXTERNAL_MODEL_UPLOAD` | external model would receive confidential text |

These three are not returned by `gates_in_workflow` and are not in the "7 gates" assertion. They are real, enforced, and should be reported as conditional gates rather than hidden.

### 6.3 DAG decoupling

`gates_in_workflow` returns dependencies, but A01, A02 and A08 have no dependants. A05's downstream S36 depends on S35 and A04, not on A05. Venue choice therefore reaches the package through a settings side effect (`directed.choose_target`, `directed.py:818-820`), not through the dependency graph. This is a latent inconsistency: the UI can show a gate as blocking while the DAG would allow work to proceed.

---

## 7. Status honesty

| Step | Payload | Row | Problem |
|---|---|---|---|
| S20-foreign-instruments | `{"status":"SKIPPED"}` | `COMPLETED` | misleading run report |
| S34-journal-verify | `{"status":"SKIPPED"}` | `COMPLETED` | misleading run report |
| S10-dedup-review | completed, merged 0 | `COMPLETED` | accurate but the name implies merging |
| A04-final-manuscript | may raise `StepHalt(SKIPPED)` | `SKIPPED` | correct |
| A06/A07/A08 | records human action | `COMPLETED` | correct |

Real `SKIPPED` transitions occur only through `StepHalt(..., TaskStatus.SKIPPED)` (S29, A04, S36, A06).

---

## 8. Trace: what actually happens on "Start research"

1. Dashboard posts project creation, then `flow/start`.
2. `FlowRun` row is created or reused in the single active slot.
3. A daemon thread calls `_loop`.
4. Each iteration calls `directed.advance`, which selects a phase subset and runs one engine chunk.
5. The engine plans ready tasks, executes until the chunk budget or a blocking condition.
6. A human gate parks the run at `WAITING_HUMAN`; the UI polls every 4 s while live.
7. A decision resumes the phase; the next advance continues.
8. At the publication phase, A06/A07/A08 can only record that a person acted.
9. Closing the app kills the thread; the row remains `RUNNING` until next startup recovery marks it `PAUSED`.

**Net:** the human-in-the-loop path is coherent. The unattended path is not durable. Any "autonomous paper factory" plan must first make the worker durable and the claim atomic; otherwise autonomy multiplies duplicate work.

---

## 9. Test evidence for this trace

- `tests/test_workflow.py:144-688` — planning, dependency gating, per-step commit visibility, checkpoint versioning/pruning, backoff, retry exhaustion, budget halt, gate parking/dedup/refusal, write-lock probe.
- `tests/test_directed_flow.py:282-358` — offline walk of all seven phases with human approvals; S31/S32 run before A04; A06/A07/A08 never complete.
- `tests/test_flow_runner.py:112-240` — one run per project, duplicate start, auto-resume on topic decision, cancel preserving rows, gate non-approval; restart recovery uses a fabricated `RUNNING` row.
- `tests/test_scheduler.py:377-535` — switch-gated timer, run-due signature, unattended pipeline leaving gates `PENDING`.
- `tests/test_api_areas.py:429-466` — 47 steps, 7 gates, offline run status only.

**Not covered:** two-process concurrency, process kill during a handler, per-step timeout, live provider data, real model output.

The Value Maximisation Engine in [13_VALUE_MAXIMISATION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/13_VALUE_MAXIMISATION_ENGINE.md)
is deliberately **outside** this 47-step DAG. It reads project, manuscript, journal, CFP and cost
rows and writes opportunity/portfolio records; it does not add workflow steps, execute providers
of its own, or transmit anything. If a future design turns opportunity discovery into a workflow
step, that step must go through the same gate inventory, queue and audit rules.

Scholarly acquisition in [45_SCHOLARLY_ACQUISITION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/45_SCHOLARLY_ACQUISITION_ENGINE.md)
is likewise **outside** the 47 steps. A crawl is a `run_queue` work kind executed by the same
worker and audit trail; it must not introduce a second scheduler or a parallel DAG. Discovery,
resolution and capture results feed the existing S08/S09/S10/evidence path as data. Any future
workflow step that consumes the library must be declared in the step table and pass the same
gates.

The definitive-vision items in [46_DEFINITIVE_VISION_TRACEABILITY.md](file:///C:/Users/mohit/Desktop/agent_r/planning/46_DEFINITIVE_VISION_TRACEABILITY.md)
add **no** steps to this DAG. One-button start (`VIS-01`) enqueues the existing S01; monitoring
(`VIS-02`) runs as a scheduler job outside the DAG; point-in-time lookup (`VIS-04`), commentary
weighting (`VIS-05`), citator edges (`VIS-06`), the contrary-authority report (`VIS-07`) and
readiness (`VIS-09`) extend existing handlers and gates (S14/S15, S13, S18, S27, S31/S32, A04).
If a future change does add a step, it must appear in the 47-step table, the gate inventory and
the engine tests before it ships.
