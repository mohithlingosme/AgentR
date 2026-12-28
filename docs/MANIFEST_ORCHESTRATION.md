# Manifest orchestration: the requirement-to-code traceability matrix

`tasks.json` (`lexresearch.task-manifest/v1`, workflow `WF-RESEARCH-TO-PUBLICATION`, TASK-001 →
TASK-008) describes a declarative workflow the platform is expected to *execute*. This document is
the reconciliation of that document against the source as it exists, performed before any code was
written. It exists so that nobody — including a later session with less context than this one —
rebuilds a queue, a lease, an approval gate or an agent registry that the repository already has.

**The rule this matrix applies.** A capability is `implemented` only when code enforces it, with a
file and line to prove it. "A planning document says it is missing" is not evidence, and "an enum
member names it" is not enforcement. Where a manifest requirement conflicts with the architecture as
built, the conflict is stated here rather than resolved silently in favour of the document.

## The manifest as received

Verified counts, read out of the delivered JSON rather than from prose about it:

| Declared | Count | Notes |
| --- | --- | --- |
| Workflows | 1 | `WF-RESEARCH-TO-PUBLICATION`, entry TASK-001, terminal TASK-008 |
| Tasks | 8 | TASK-001 … TASK-008 |
| `execution.mode` values | 7 | `single_agent` ×2, `parallel_by_source`, `parallel_by_jurisdiction_and_source`, `parallel_by_document_then_merge`, `independent_parallel_review_then_consolidate`, `parallel_sections_then_editorial_integration`, `parallel_venue_research_then_consolidate` |
| `worker_pool` values | 6 | research, connectors, legal_research, analysis, writing, publication |
| `max_parallel_instances` | 1–6 | 1, 4, 4, 6, 3, 1, 5, 3 by task |
| `permitted_tools` names | 33 | union across tasks; see the capability map below |
| `prohibited_actions` names | 29 | union across tasks |
| `quality_checks` names | 34 | union across tasks |
| `acceptance_criteria` | 40 | 5 per task, 6 on TASK-007 |
| `human_gate.required` | 5 | TASK-003, 005, 006, 007, 008 — all `pause_until_approved` |
| Runtime states | 12 | `pending … skipped`, `storage: "database"` |
| Emitted events | 16 | `task.created … task.cancelled` |
| Required audit fields | 11 | `event_id … policy_decision` |

Gate names as declared, and what they map onto:

| Manifest `approval_type` | Task | Existing `ApprovalGate` | Verdict |
| --- | --- | --- | --- |
| `primary_authority_review` | TASK-003 | — | **missing** → `PRIMARY_AUTHORITY_REVIEW` |
| `research_gap_and_contribution_approval` | TASK-005 | — | **missing** → `RESEARCH_GAP_AND_CONTRIBUTION` |
| `thesis_and_outline_approval` | TASK-006 | `FINAL_THESIS` | implemented |
| `full_manuscript_review` | TASK-007 | `FINAL_MANUSCRIPT` | implemented |
| `final_venue_and_submission_package_approval` | TASK-008 | `JOURNAL_SELECTION` (+ `SUBMIT_PAPER` for the act of submitting) | implemented |

Two of five gates are genuinely new. The other three exist as enum members *and* as enforced checks —
which is the distinction [Section G](#g-declared-versus-enforced-gates) keeps explicit.

## A. Manifest loading, schema and validation

| Requirement | Verdict | Evidence and what it actually proves |
| --- | --- | --- |
| Strict schema, unknown keys rejected | `missing` | No manifest module exists. The convention to follow is the API's: request bodies use `ConfigDict(extra="forbid")` (`api/routes/*`), and pydantic v2 is already a dependency (`requirements.txt`). |
| Manifest file located in the repo | `missing` | `config/` holds `ci_suites.yaml`, `ci_regressions.yaml`, `official_high_courts.yaml`, `release_gates.json`. No `config/tasks.json`. Phase 1 adds it. |
| Schema-version identity pinned | `partial` | The repo pins contract identity elsewhere the same way — `scripts/check_ci_suites.py` refuses a suite config that drifts, and `tests/test_truthful_claims.py` pins documentation strings to code. Nothing pins a *manifest* version. |
| Version compatibility (1.x accepted, 2.x refused, not degraded) | `missing` | `db/migrations.py` has a real version ledger (`head_version` 16) but that is schema, not task templates. |
| Rejection codes, one per defect class | `partial` | The error envelope exists and is uniform — `{"error": {code, message, kind, request_id}}` via `api/deps.py:174 refuse()` — but no manifest-specific codes. |
| Reject unknown `task_type` | `missing` | `TaskKind` (`domain/enums.py:270`) has 4 members and is a *step-kind*, not a manifest task type; nothing maps the 8 declared `task_type` values. |
| Reject unregistered handler | `implemented` (mechanism) | `orchestration/engine.py:44 HANDLERS` + `handler_for():81` is the registry, and 47 keys exist (`S01-scope` … `A08-payment`). The validator must consult it; the registry itself needs no change. |
| Reject undeclared tool | `partial` | `providers/registry.py:60 all_adapters()` / `:70 get_adapter()` and `research_tools/registry.py:76 _specs()` are the two authoritative catalogs. No function answers "is this tool name backed?" — Phase 1 adds the resolver. |
| Reject invalid or circular dependencies | `missing` | `ResearchTask.depends_on` (`models_core.py:202`) is a free-form JSON list; `Orchestrator.ready()` (`engine.py:389`) reads dependencies but no cycle detector exists. |
| Reject unsafe permission requests | `partial` | Platform prohibitions are hard-coded, not declarative, so a manifest *cannot* relax them today: `evidence/ledger.py:394-405`, `journals/shortlist.py:63-72`, `services/projects.py:336-348`. What is missing is refusing the request *at validation time* with a code, instead of failing later at execution. |
| Never fabricate a capability for a missing one | `implemented` (mechanism) | `research_tools/registry.py:76-159` is the precedent: 16 tools recorded with `default_status` `UNAVAILABLE_NOT_VERIFIED` / `PLAN_REQUIRED` / `USER_ACTION_REQUIRED` and `supports=frozenset()` where nothing is automatable. `manifest_state: declared_unimplemented` reuses that honesty pattern rather than inventing it. |

## B. Task persistence — models, not new tables

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Runtime task instances persisted in the database | `implemented` | `research_tasks` (`models_core.py:176-225`) is the instance table: `project_id`, `code`, `kind`, `agent_name`, `provider`, `cost_class`, `status`, `depends_on`, `input_payload`, `output_payload`, `checkpoint`, `attempts`, `max_attempts`, `last_error`, `error_log`, `requires_approval`, `approval_gate`, `approval_id`, `estimated_cost_inr`, `actual_cost_inr`, `started_at`, `finished_at`, `resumable`, `notes`. |
| Idempotent task creation | `implemented` | `UniqueConstraint("project_id","code")` (`models_core.py:222`, named `uq_task_project_code`) plus `idempotency_key(String(128))` at `:201`. |
| Duplicate enqueue prevention | `implemented` | `ux_run_queue_active_idem` — a *partial unique index* on active states (`models_queue.py:73`, `_ACTIVE_SQL` at `:36`) — and the `IntegrityError` race path in `services/queue.py:140-147`. |
| Project isolation as a schema property | `implemented` | Every task, queue, event, approval, artifact and checkpoint row carries `project_id` with `ondelete="CASCADE"` (e.g. `models_core.py:148-149`, `models_queue.py:47`, `models_output.py:311`). |
| Mutable state never lives in the manifest | `implemented` | `runtime_fields_not_to_edit_in_manifest` has no counterpart in code because no manifest object exists to edit; the compiled `Step.payload` (`engine.py:86-106`) carries template data and the mutable fields live on the row. |
| Manifest state vocabulary (12) | `partial` | `TaskStatus` has 8 members and `QUEUE_STATES` has 8 (`models_queue.py:34`). Neither will be widened: `manifest_state` is an added `String(24)` column so the existing UI and every existing assertion keeps reading `TaskStatus`. |
| New tables | `not needed` | `ResearchTask` + `RunQueue` + `RunEvent` + `FlowRun` + `ExportArtifact` + `CheckpointRecord` + `ApprovalRecord` + `AuditLog` cover the contract. The plan's zero-new-tables decision stands after this audit. |
| Additive columns need no migration step | `implemented` | `_add_column_ddl()` emits `ALTER TABLE … ADD COLUMN` for nullable or literally-defaulted columns (`db/migrations.py:140-149`), `sync_additions()` also creates missing indexes (`:179-187`), and `migrate()` ends in `repair()` → `create_all(checkfirst=True)` + `sync_additions()` (`:520-564`). `head_version` stays 16, which `tests/test_migrations.py:126` pins. |

## C. Scheduling and dependency enforcement

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Dependency graph compiled before execution | `missing` | `build_workflow` (`orchestration/workflow.py:51`) yields 47 hand-written `_step()` calls; `Step.depends_on` (`engine.py:92`) is a tuple of codes. Nothing compiles a graph from a declarative source. |
| Ready-task selection | `implemented` | `Orchestrator.ready()` (`engine.py:389`) selects runnable steps and honours `retry_at` (`:397-400`). |
| Dependency-aware selection (validated output required) | `partial` | Readiness checks dependency *status*; it cannot check that the dependency's artifact passed contract validation, because no contract result is stored. `contract_ok` is a Phase 3 column. |
| Sequential execution | `implemented` | `Orchestrator.run()` (`engine.py:693`) advances one step at a time under `project_lock`. |
| Independent tasks run concurrently | `missing` | The 47-step workflow is a sequence. Parallelism today is *within* a handler (per-provider fan-out, `LRP_DISCOVERY_WORKERS`, `providers/registry.py:78-83`), never across queue rows. |
| Bounded parallel instances per task | `missing` | No cap is read from anywhere at claim time. |
| Per-project concurrency limit | `missing` | Nothing in `services/queue.py` counts active rows per project; `claim()` takes any `QUEUED` row ordered by `priority DESC, id ASC` (`queue.py:168-170`). The nearest existing guards are `FlowRun.active_slot` (`models_flow.py:33`, `UniqueConstraint` at `:50`) which serialises *runs*, and `project_lock` (`engine.py:50`). |
| Worker pool membership | `missing` | No `worker_pool` term exists anywhere in `src/legalresearch`. Additive `run_queue.worker_pool` column is the extension. |

## D. Worker runtime, leases and recovery

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Durable queue with leases | `implemented` | `services/queue.py:159 claim()` opens `BEGIN IMMEDIATE` at `:167`, bumps `attempt` and `fencing_token` (`:176-180`), and rolls back when `rowcount != 1`. Proven across real processes by `tests/test_run_queue.py::test_two_os_processes_claim_a_row_once`. |
| Lease expiry and reclaim | `implemented` | `reclaim_expired()` (`queue.py:441`) plus the `RECLAIMED` `RunEvent`; pinned by `tests/test_run_queue.py:194`, `test_queue_reclaim.py`. |
| Heartbeat | `implemented` | `heartbeat()` (`queue.py:200`) guards with `WHERE id=? AND owner=? AND state IN (active)`, optional fencing token; `holds_lease():224`, `LeaseKeeper:238` (thread `:267`, stop `:272`). |
| Timeout | `implemented` | `Step.timeout_seconds` (`engine.py:102`) → `deadline.begin()` (`orchestration/deadline.py:19`), checked at `engine.py:583` and post-handler `:589-591`. |
| Bounded retry | `implemented` | `fail()` (`queue.py:322`) with backoff `min(2**attempt, 60)` (`:351`), `max_attempts` on both `ResearchTask:204` and `RunQueue`, retry scheduling with jitter at `engine.py:651-664`. |
| Cooperative cancellation | `implemented` | `cancellation.py:17 RequestCancelled` / `:29 checkpoint`, and `_cancellation_watch()` (`flow_runner.py:318`) which polls `FlowRun.cancel_requested` at ≤2 reads/second through its own session and also reports lease loss. `queue.cancel():416`; `flow_runner.cancel():210` sets the flag and audits `flow.run.cancel_requested` at `:223`. |
| Graceful shutdown | `implemented` | `start_worker` (`flow_runner.py:598`) starts one daemon thread named `queue-worker` (`:605-608`); `stop_worker():614` signals an event and joins with a 5 s timeout; `api/app.py:338-354` wires both to the FastAPI lifespan through `LRP_RUN_WORKER_IN_PROCESS` (`config.py:202`). |
| Recovery after restart | `partial` | `recover_stale()` (`flow_runner.py:269`, called from `api/app.py:336`) marks runs left `RUNNING` by a dead process as `PAUSED` with stop reason *"interrupted by a process restart; resume to continue"* — deliberately **not** auto-resumed, because a restart is not a human decision. `queue.reclaim_expired()` is called by the worker loop itself (`flow_runner.py:560`). **Conflict, stated:** the manifest asks for policy-driven resumption; the product's existing rule is that no machine may decide to continue a person's run. Smallest safe extension: recovery rebuilds the *ready set* and reclaims leases mechanically (no new decision), while *starting* work stays behind the existing resume action. |
| Multiple workers | `missing` | One thread today. Phase 2 raises this to a bounded pool that drives the same `claim()` path, so SQLite still sees one writer. **(Phase 2, landed:** `start_worker` runs `settings.task_worker_threads` threads, capped at `MAX_WORKER_THREADS = 8`, all sharing one ceiling map — see the Phase log.)** |

## D2. What Phase 2 moved in sections C and D

The tables above are the Phase-0 baseline and are left standing so the delta stays measurable. These are
the rows whose verdict has changed, with the code that changed it.

| Requirement | Now | Proof |
| --- | --- | --- |
| Dependency graph compiled before execution | `implemented` | `orchestration/manifest.py compile_graph()` → `services/tasks.py load_graph()` (`tasks.py:96`), planned by `plan_run()` (`tasks.py:335`) |
| Dependency-aware selection | `partial`, closer | `dependency_ready()` (`tasks.py:237`) is injected into the engine through `Orchestrator(dependency_check=…)` (`engine.py:255`, consulted at `:410`); the `contract_ok` clause is still Phase 3 |
| Independent tasks run concurrently | `implemented` | `start_worker()` (`flow_runner.py:698`) runs `settings.task_worker_threads` loops, each taking its own lease through the existing `claim()` |
| Bounded parallel instances per task | `implemented` | `_capacity_open()` (`queue.py:161`) counts `CLAIMED`/`RUNNING` rows per `(project_id, step_code)` against `payload["max_parallel_instances"]`, inside the same `BEGIN IMMEDIATE` as the lease |
| Per-project concurrency limit | `implemented` at the claim layer | the same function counts `worker_pool` active rows against `pool_caps` (`queue.py:171-178`); `FlowRun.active_slot` still bounds one manifest run per project |
| Worker pool membership | `implemented` | additive `run_queue.worker_pool` (`models_queue.py:59`) + `ix_run_queue_pool_state` (`:77`), written by `enqueue_task()` (`tasks.py:476`) |
| Independent manifest state vocabulary on the row | `implemented` | additive `research_tasks.manifest_state` (`models_core.py:202`), written only through `advance()` (`tasks.py:189`), which walks `domain/task_states` |
| Cooperative cancellation reaching a manifest step | `implemented` | `cancellation_checkpoint()` at the step boundary (`engine.py:576`) plus `cancel_run()` (`tasks.py:962`); no thread is cut off mid-handler |
| Recovery after restart, for manifest rows | `implemented`, mechanical | `recover()` (`tasks.py:1042`) → `reclaim_expired()`, rebuild from persisted rows, and `abandon_attempt()` (`tasks.py:1019`) when no lease covers a `claimed`/`running` row; **starting** a stopped run remains a human action |
| Graceful shutdown | `implemented` | thread names are now `queue-worker-1…N` (`flow_runner.py:722`); `stop_worker()` signals one shared event and joins each with the same 5 s timeout |

## E. Capability and authority

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Registered agents | `implemented` | `llm/agents/__init__.py:24 AGENT_CLASSES` — 12 agents (research_director, topic_discovery, academic_literature, evidence_auditor, originality_position, indian_legal_research, case_law_analyst, comparative_research, critical_review, scholarly_writing, peer_review, journal_discovery), with `ORDER:39`, `AGENT_STAGES:42`, `make():132`, `run_agent():139`, `roster():213`, `run_all():237`. |
| Role → agent resolution for the manifest's 6 primary + 19 eligible roles | `partial` | No mapping exists; `agent_name(String(64))` on the task row is free text. Phase 1 adds `orchestration/manifest_authority.py`. |
| `agent_version` provenance | `missing` | No version field exists on an agent. `LlmCall` records the model, not the role version. The plan's content digest (`sha256(prompt_name + title + package version)[:40 → 12]`) is labelled as a digest, because no semantic version exists — that is a limitation, not a claim. |
| Permitted-tool enforcement | `partial` | `AGENT_SCOPE` (`llm/agents/__init__.py:68`), a read/write allowlist enforced at flush time by `llm/agents/privilege.py`, plus `tests/test_agent_privilege.py:46-55` which forbids agents from importing `legalresearch.research_tools` at all. `tests/test_task_authority.py` proves the guard on real rows: a decided gate, a promoted claim, another project's row, a delete and a leaked plumbing exemption are each refused at flush time, and every agent a manifest role can resolve to is held to a non-empty scope that claims no platform-owned table. The service doors — rights, submission, vendor scrape, paid call, manuscript upload, gate signature — are then attempted from inside a live compiled step. What stays `partial` is the width, not the enforcement: `permitted_tools` is read by the compiler and by the capability roster, and nothing at call time narrows an agent's tools to the list its own task declared — the roster-wide scope, the registry's `supports` allowlist and the rights table are what refuse. |
| Tools cannot be acquired by declaring them | `implemented` | The `privilege.py` guard and the layer test are the enforcement; `api/deps.py:389 human_signature()` is the human-only guard. |
| Backend executes tools, not agents | `implemented` | `providers/http.py:541 CallCounter` and the ceiling at `:635-639` (`settings.max_requests_per_run`, `config.py:132`), `providers/base.py:152 is_enabled()` / `:173 supports()`, plus the outbound URL guard in `llm/gateway.py`. |
| No unrestricted DB / filesystem / shell / network | `implemented` | Architecture guard `scripts/check_architecture.py` (`FORBIDDEN_EDGES`, `EDGE_CEILINGS:76-81`, transport and infra bans, 9 frozen mutual pairs) measured at 241 modules in the Phase-0 audit and 251 now that the manifest modules have landed, no violations either time; `tests/test_ssrf_guard.py`; `config.py:321 LOOPBACK_HOSTS` with `BindRefused` at `:325`. |
| Explicit traceable refusal for unsupported capability | `partial` | `refuse()` (`api/deps.py:174`) produces the envelope; `research_tools/registry.py:43 ToolMethodUnsupported` raises with a reason. Missing: a manifest-level `declared_unavailable` row in the plan output. |

## F. Human gates

*(Phase-0 baseline; §H2 records the rows Phase 3 moved.)*

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Approval records as durable rows | `implemented` | `ApprovalRecord` (`models_core.py:249-283`) with `scope_json` (`:276`) and `consumed_at` (`:277`) — the scope column is exactly the "approval covers this run/step" field the manifest needs. |
| Machine cannot approve | `implemented` | `services/projects.py:307 decide_approval()` requires `actor_kind == "USER"` (`:336-339`) and a named human (`:345-348`), with a stale-precondition check (`:350`). Pinned by `tests/test_gate_adversarial.py` and `tests/test_gate_transactions.py`. |
| Gate parking | `implemented` | `queue.park()` → `WAITING_APPROVAL` (`queue.py:380`), `ApprovalRequired` halt (`engine.py:234`, raised at `handlers.py:844`, `:1115`, `:1405`), and `flow_runner.resume_after_decision` (`flow_runner.py:240`) as the re-entry point. **Audit finding:** `queue.wake()` (`queue.py:390`) has **zero production call sites** — only `tests/test_run_queue.py:173` and `tests/test_growth_spine.py:1818` — so the re-entry path is `resume_after_decision`, not `wake`. Manifest resumption must reuse it. |
| Continue-with-flags | `partial` | `continue_with_flags` has no counterpart; `ReadinessTab`/`services/readiness.py` records flags, but nothing threads them onto an artifact contract report. |
| Two new gates | `missing` | `PRIMARY_AUTHORITY_REVIEW`, `RESEARCH_GAP_AND_CONTRIBUTION` — added with effect rows (`domain/gates.py:20 GATE_EFFECTS`, `effect_of():79`) **and** an enforcement point, because an enum member alone is not a gate. |

## G. Declared versus enforced gates

`ApprovalGate` declares 16 members (`domain/enums.py:311 ApprovalGate`); the last two came with this work
and are listed below. The workflow declares gates on 7 of 47 steps, the manifest declares them on 5 of its
8 tasks, and only some members have a check that actually stops execution. Quoting one number for
"how many gates are enforced" has been wrong before, so this document separates the sets:

| Set | Count | Source of truth |
| --- | --- | --- |
| Declared | 16 | `ApprovalGate` members; pinned at runtime by `services/evaluation.py:364 _task_gate_vocabulary_frozen` |
| Declared on a workflow step | 7 | `build_workflow` + `gates_in_workflow()` (`workflow.py:343`) |
| Declared on a manifest task | 5 | `orchestration/manifest.py:124 APPROVAL_TYPES` (TASK-003/005/006/007/008) |
| Enforced at execution | 4 mechanisms | `engine.py:484-505` (`is_approved` / `request_approval`), `engine.py:613-620`; `handlers.py:844/:1115/:1388/:1405`; `journals/publication.py:43/:211/:453`; `services/readiness.py:252/:334/:518`; `api/deps.py:389 human_signature()` via route guards |
| Enforced for a manifest task | 2 sites, one gate read | `services/tasks.py:299` (a `human_approved` dependency stays blocked) and `:1028` (the release path), both through `services/projects.py:569 is_approved` — the same function the pipeline uses, so a manifest cannot define a looser meaning of "approved" |
| Declared, not enforced | 1 | `SHARE_CONFIDENTIAL` has no runtime check |

Phase 3 added `PRIMARY_AUTHORITY_REVIEW` and `RESEARCH_GAP_AND_CONTRIBUTION` (`enums.py:324-325`) with
`GATE_EFFECTS` rows (`domain/gates.py:45-54`) and the two enforcement sites above, so the "not enforced"
count did not grow when the declared count did: a member with no check is how a review step becomes
decorative, which is the failure `tests/test_task_gates.py` and `tests/test_gate_adversarial.py` refuse.

## H. Artifacts, provenance and audit

*(Phase-0 baseline; §H2 records the rows Phase 3 moved.)*

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Content-addressed artifact row | `implemented` (unused) | `ExportArtifact` (`models_output.py:309-331`): `project_id`, `manuscript_id`, `kind(String16)`, `path`, `sha256`, `bytes`, `verification` JSON, `generated_by`, `UniqueConstraint("manuscript_id","kind","sha256")`. **Audit finding: application code never inserts one** — the only reads are `services/readiness.py:317-324`, the only construction in the tree is `tests/test_intelligence.py:176`. Manifest artifacts become the first real writer. |
| Versioned intermediate JSON | `implemented` | `CheckpointRecord` (`models_core.py:308-326`) with `scope`, `key`, `version`, `is_current` and the `(project_id, scope, key, version)` unique constraint — free history for `task:<code>` payloads. |
| Output contract validation | `missing` | `llm/agents/base.py:133-158` has the `BAD_SCHEMA` discipline for a *model reply*, not for a declared artifact contract. |
| Quality checks as pass/fail | `partial` | `services/readiness.py` has check ids that overlap the manifest's 34 (`citation_integrity`, `claims_have_evidence`, `authorities_confirmed`, `journal_legitimacy`); the rest have no implementation and must be recorded as `declared_unimplemented`, never as a pass. |
| Append-only event stream | `implemented` | `RunEvent` (`models_queue.py:78-96`) documented "Application code inserts; nothing updates or deletes these rows", written by `_event()` (`queue.py:98-104`, called at `:186`, `:305`, `:365`, `:409`, `:434`, `:470`). |
| 16 event names | `missing` | Queue event kinds exist (`CLAIMED`, `RECLAIMED`, …) but not the `task.*` vocabulary; `run_events.kind` is `String(48)` so the names fit without a schema change. |
| 11 audit fields as fields | `partial` | `AuditLog` (`models_core.py:329-349`) has actor/actor_kind/action/entity/before/after/note/request_id, written by `services/projects.py:163 audit()`; `CostController.audit` (`cost/ledger.py:605`). Missing: `task_instance_id`, `agent_role`, `agent_version`, `input/output_artifact_ids`, `policy_decision` as columns. |
| Provenance: model output vs code output | `implemented` | Every agent run carries `origin: AI_INFERENCE` into roster, model log and audit (`tests/test_local_ai.py` proves the path; `record_llm` at `engine.py:169`). |

## H2. What Phase 3 moved in sections C, F, G and H

Like §D2, this table leaves the Phase-0 baseline above standing so the delta stays measurable. Each row
is a verdict that changed, with the code that changed it.

| Requirement | Now | Proof |
| --- | --- | --- |
| Two new gates (§F) | `implemented`, with enforcement | `enums.py:324-325` + `domain/gates.py:45-53` effect rows + the gate read at `services/tasks.py:299/:1028`; refused for a machine signer in `tests/test_gate_adversarial.py` and parked/resumed in `tests/test_task_gates.py` |
| Continue-with-flags (§F) | `implemented` | `contract.py:232-239` is the one place the flag behaviour is honoured: a `continue_with_flags` task (TASK-004 only) may finish with its shortfall recorded on the contract report instead of being failed or silently passed |
| Dependency-aware selection (§C) | `implemented` | `dependency_ready()` (`tasks.py:246`) now consults the *persisted* verdict (`task.checkpoint["contract"]`) and blocks on `pass_to_dependents: false` (`tasks.py:287-292`), so an output that exists but does not hold what its contract named cannot propagate — and a dependent planned in a later process sees the same answer |
| Output contract validation (§H) | `implemented` | `orchestration/contract.py` `validate_contract()` answers two separate questions (`:157`): did the artifact hold what the document lists (`ok`, `:244`) and may dependents start (`pass_to_dependents`, `:245`), with the reasons that decided it (`blocking_reasons`, `:254`) |
| Content-addressed artifact row (§H) | `implemented`, and now written | `services/task_artifacts.py:822` is the first application construction of an `ExportArtifact` in the tree; `services/readiness.py:321-331` counts only file-backed rows, so an internal JSON body can no longer certify a delivered export |
| 16 event names (§H) | `implemented` for the 14 this build can earn | `domain/task_events.py:28 TASK_EVENTS` is the document's list verbatim; `WRITTEN_EVENTS` is what has a writer, and the two tool events stay unwritten with the reason attached — `manifest.py:1100-1105` publishes `event_not_written` rather than letting an unimplemented name read as covered, and `services/task_events.py:97` refuses to fabricate one |
| 11 audit fields as fields (§H) | `implemented` | eight additive `run_events` columns (`models_queue.py:114-134`) plus the existing `id`/`project_id`/`kind`/`created_at`; `domain/task_events.py:46 AUDIT_FIELD_COLUMNS` maps every manifest name onto its column, and `tests/test_task_events.py` resolves each one through `PRAGMA table_info(run_events)` rather than trusting the mapping |
| Append-only event stream (§H) | `implemented`, two writers, one meaning | the queue's own lease log and the manifest's event stream share `run_events`; every manifest row hangs on a real `run_queue_id` (`services/task_events.py:48 queue_row_id`), so `PRAGMA foreign_keys=ON` makes an orphan event impossible, and an event with no attempt is recorded in the access ledger alone |

## I. Budgets and external actions

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| Per-project budget envelope | `implemented` | `research_projects.budget_max_inr`, `paid_api_budget_inr`, `paid_api_approved`, `allow_network` (`models_core.py:78-82`), `budget_spent_inr` / `budget_remaining_inr` properties (`:132-138`). |
| Estimate → commit → spend | `implemented` | `cost/ledger.py:96 CostController`, `precheck():270` (offline `:294`, `remaining_inr <= 0` `:306`, paid budget `:349`, per-call ceiling `:371`), `record_estimate():424`, `record_spend():435`, `_cap_block():237` (per-run `:252-255`, global `:262-265`), `assert_budget_allows():700`. |
| Per-task budget counters | `implemented` | Four additive columns on the task row (`models_core.py:227-230`), written only by the door that let the call through: `llm/gateway.py:451 count_model_call`, `providers/http.py:599 count_external_request`, `cost/ledger.py:500 count_cost`. Increments are `SET col = col + n` guarded on `(id, project_id)` (`cost/task_budget.py:338 _add`), so two workers counting the same row both land; a session-less gateway buffers on the attempt (`cost/task_budget.py:365 flush_pending`) and the step owner persists it once. |
| Per-call cost attribution to a task | `implemented` | `llm_calls.task_instance_id` (`models_cost.py:140`) is filled from the installed context at `gateway.py:810`, and `CostEntry.task_id` — a column the ledger has always had and never wrote — is stamped by `cost/ledger.py:447 _task_row_id`, which confirms the row belongs to *this* project before naming it. Nothing outside a declared task borrows one: the context is installed for the duration of one step at `services/tasks.py:686` and cleared at `:697`. |
| Token/ceiling breach stops the task | `implemented` | The two doors ask before they act (`gateway.py:329`/`:436`, `providers/http.py:647`) and the ledger adds the money ceiling as a third check (`ledger.py:272`, inside `_cap_block():241`, reached only after the offline, network, paid-switch, single-call and project-budget tests). What they refused rides on the attempt; `services/tasks.py:742 _budget_block` reads it at the step boundary, stamps `checkpoint["budget"]` with the ceiling, its number and how to clear it, and turns a would-be `completed` row into `BUDGET_HALTED`, non-retryable, whose dependents stay blocked. `dependency_ready():247` reports the spent budget as a blocker, so neither a scheduling pass that lifts dependency blocks nor a reclaimed lease revives the task. Proven by `tests/test_task_budgets.py` (20 tests). |
| Paid spend needs consent | `implemented` | `LRP_ALLOW_PAID_APIS` + `PAID_API_SPEND` gate + `require_approval_for_any_paid_call`; `max_single_paid_call_inr=0` in the shipped configuration; `paid_providers_enabled()` returns `[]` by design (`config.py:314-317`). |
| External-model upload needs consent | `implemented` | `allow_manuscript_text_to_external_llm` + `EXTERNAL_MODEL_UPLOAD` gate, enforced at `handlers.py:1388` and via `_open_upload_approval()` (`gateway.py:556`). |
| No submission, editorial contact, payment | `implemented` | `journals/shortlist.py:63-72`, 409 `submission_not_automated` (`api/routes/*`), `publication.py:43/:211/:453`, and the `A06-contact-editor` / `A07-submit` / `A08-payment` steps carrying their own gates. Mail and payment are additionally enforced by *absence*: `tests/test_task_authority.py` scans every module under `src/legalresearch` for the ten sender and checkout names it lists and fails if one appears, so a transport cannot be added without that claim being re-argued. |

## J. Isolation, refusal and honesty

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| One project cannot read another | `implemented` | `api/deps.py:295 get_project()` (404 at `:290-292`), `:311 row_or_404()`; proven by `tests/test_project_scope.py:169-241`, `tests/test_agent_privilege.py:201-238`, `tests/test_budget_scope.py:115`, and — for a write rather than a read — `tests/test_task_authority.py`, where the guard refuses a neighbouring project's row on a field the agent does own. |
| Legal propositions are human-only verdicts | `implemented` | `evidence/ledger.py:394-405` refuses machine verification of a claim, and `llm/agents/privilege.py` refuses the same promotion written straight to the row (`SAFE_VALUES` allows only `NOT_VERIFIED`); `tests/test_task_authority.py` pins both doors and that the row is unchanged afterwards. |
| Offline mode is a real switch, not a label | `implemented` | `providers/base.py:152-157 is_enabled()` = `enabled and not offline_mode`; `gateway.py:146 _unavailable_reason()` short-circuit, `:164 _ping_ollama()` bail, `:217 installed_models()`; `tests/test_offline_guard.py` fails the build if the default path ever makes an outbound call. |
| Documentation states numbers that match code | `implemented` | `tests/test_truthful_claims.py:81` (operations/paths), `:86-92` (charter set-equality with `docs/charter/api-operations.json`), `:97` (tabs), `:99` (tables), `:102-107` (every README `.md` link resolves). |

## K. Interface and UI

| Requirement | Verdict | Evidence |
| --- | --- | --- |
| REST surface, versioned prefix | `implemented` | `api/app.py:59 API_PREFIX = "/api/v1"`, mounted at `:552`, index at `:562`; `api/routes/__init__.py:39 ALL_ROUTERS` with 30 routers (`:40-70`, `tasks_router` imported at `:37`). |
| Task/manifest endpoints | `implemented` | `api/routes/tasks.py:45` (`APIRouter(tags=["tasks"])`) carries 14 operations: eight reads — manifest `:163`, graph `:177`, board `:229`, workers `:256`, blocked `:284`, artifacts `:307`, events `:327`, detail `:414` — and six commands — validate `:197`, run `:351`, resume `:385`, retry `:440`, cancel `:468`, release `:496`. `_signed:133` is the only actor gate, and it is on the three human-only commands. **Still no approve route** — decisions stay on `api/routes/approvals.py:202`, and `tests/test_task_api.py` asserts the task surface exposes no verb that settles a gate. |
| Worker activity visibility | `implemented` | `GET …/tasks/workers` (`api/routes/tasks.py:256`) → `services/tasks.py pool_view()` returns each declared pool with its `pool_caps` ceiling, active count and the queue rows holding a lease (`owner`, `lease_until`, `heartbeat_at`, `attempt`). Rendered by the "What each manifest task spent" panel at `frontend/src/tabs/AgentsTab.tsx:400`, with the expired-lease and "asked for / enforced" distinctions shown as pills at `:519` and `:549`. |
| Per-task spend attribution | `implemented` | `llm_calls.task_instance_id` (`db/models_cost.py:134`) is stamped by `llm/gateway.py` on every call and surfaced by `llm/gateway.py:922 _call_row()` as `task`; `AgentsTab.tsx:240 usageByTask` groups the existing call log by it and `:617` prints the code per row. A call no task owns is listed as unattributed (`:434`) rather than dropped or folded into a task's total. |
| Dependency graph visibility | `implemented` | `GET …/tasks/graph` (`api/routes/tasks.py:177`) serialises `depends_on` plus each edge's readiness verdict; `frontend/src/tabs/OverviewTab.tsx:411 TaskGraph` renders it under "What depends on what" (`:988`). Blocked work has its own read — `…/tasks/blocked` `:284`, rendered at `:1008` — so a stalled task is shown with the reason, not as an absent row. |
| No duplicate dashboard, no duplicate agent monitor | `constraint` | The workbench is still 18 tabs (`frontend/src/tabs/index.ts:23-42`) and no new one was added. `OverviewTab.tsx` sections: "Run the workflow" `:106`, "Workflow steps" `:191`, "Working thesis" `:231`, "Runs" `:243`, "Gates opened by this workflow" `:266`, "Platform guarantees on record" `:271`, plus the new "Manifest execution" `:808` and its sub-panels. `AgentsTab.tsx`: "What the roster can honestly claim" `:293`, "Run the roster" `:325`, "What each manifest task spent" `:400`, "Model call log" `:572`. `frontend/src/tabs/TaskMonitor.test.tsx` proves the constraint holds by asserting the board renders zero approve/reject/decide controls and never calls `api.approvals.decide`. Client: `api` object at `api/client.ts:252`, `tasks` namespace at `:396`; `Envelope` at `api/types.ts:183`. |

## L. Capability map: what the 33 requested tools actually rest on

Two authoritative catalogs exist and neither will be widened by a manifest request:

* **21 provider adapters** with declared capabilities — `providers/registry.py:34 _ADAPTER_TYPES`,
  measured 2026-12-27: openalex (`author_search, citation_discovery, doi_lookup, keyword_search,
  related_papers, title_search`), crossref, doaj, semantic_scholar, arxiv, internet_archive, ssrn,
  india_code (`statute_lookup, section_headings, official_fulltext_link, …`), e_gazette, rbi, sebi,
  ibbi, mca, meity, mas, supreme_court, high_court, eur_lex (`celex_lookup, comparator_research`),
  sso_legislation, courtlistener, zotero (`library_import`).
* **16 vendor tools** in `research_tools/registry.py:76-159`, recorded with `auth_mode`,
  `default_status` and a `supports` set: the five institutional legal databases (manupatra,
  scc_online, westlaw, lexisnexis, heinonline) carry `supports=frozenset()` — *no method is
  automatable*; `sider_scholar`, `consensus`, `elicit` are `advisory_only=True`; `researchrabbit`,
  `inciteful`, `connected_papers`, `mendeley`, `endnote` are export/import only.

Per-tool resolution therefore has exactly three honest answers: `available` (backed by an adapter
capability or a local service), `gated` (exists behind consent, budget or a human), `unavailable`
(returned with a traceable refusal — no synthetic result, ever).

The 33 requested tools, resolved against that code (measured 2026-12-27). Three have **no backing at
all** and must return a refusal; six are *adapter-only*, meaning the capability is a network call and
therefore disappears under `LRP_OFFLINE_MODE` or an unconfigured key; seven are backed but **gated** —
four because a consequential verdict or merge belongs to a named human, three because they are the
fan-outs that can spend money or assemble a package. This corrects the earlier working estimate of
seven unbacked tools, which was a guess made before the registry was read, and the earlier omission of
`venue_risk_assessment`, which the manifest requests in TASK-008 and which §L did not list.

| Tool | Class | Backing implementation |
| --- | --- | --- |
| `academic_search` | service | `services/discovery.py:181 run_discovery` — fan-out over enabled free adapters, ingests hits |
| `academic_search_preview` | service | `orchestration/handlers.py:422 _pilot_search` — two queries, `commit=False`, reports new/duplicate counts |
| `authorised_legal_database_search` | **no backing** | `research_tools/registry.py:137-159` records manupatra, scc_online, westlaw, lexisnexis, heinonline as `USER_ACTION_REQUIRED` with `supports=frozenset()` — "never automated"; only the researcher's own export or upload is accepted |
| `authority_status_lookup` | service | `legal/asof.py:52 derive_in_force_state`, writers `:106 create_snapshot` / `:183 add_text_version`, read `api/routes/legal.py:222` |
| `citation_graph_search` | service | `graph/citations.py:50 build_network`, `:92 analyse`; edges from `services/discovery.py:562 harvest_citations` |
| `citation_resolve` | service | `citation/verify.py:120 verify_citation` — DOI/title agreement verdicts |
| `claim_map_read` | service | `api/routes/evidence.py:211 claims` / `:290 claim_detail`; `orchestration/handlers.py:1261 _argument_map` |
| `crossref_search` | adapter only | `providers/crossref.py:107 CrossrefAdapter.search` |
| `deduplicate_by_identifier` | service, human-gated merge | `services/ingest.py:72 find_existing_source`; candidates `literature/screening.py:249 possible_duplicates`; the merge at `:275` is human-confirmed via `api/routes/library.py:766` |
| `doaj_lookup` | adapter only | `providers/doaj.py:100 DoajAdapter` (`doi_lookup` capability at `:107`) |
| `document_extract` | service | `services/documents.py:106 ingest_file`, `:222 reextract` |
| `document_read` | service | `services/documents.py:403 get_text`, `:460 export_document_text`, `:520 search_in_documents` |
| `evidence_ledger_read` | service | `evidence/ledger.py:462 ledger_rows` |
| `evidence_ledger_write_draft` | service, human-only verdict | `evidence/ledger.py:65 create_claim`, `:172 attach_evidence`; verification raises `VerificationDenied(PermissionError)` at `:31` |
| `gap_assessment_write` | service, human-gated status | `db/models_evidence.py:148 ResearchGap`; sole writer `ui/tab_gaps.py:284` requires a named human; `api/routes/questions.py:279-288` returns 403 `human_actor_required` when `actor_kind != "USER"` |
| `journal_fit_assessment` | service | `journals/discovery.py:713 score_journal`, `:799 match_to_manuscript`, archived `:908 record_assessment` |
| `journal_metadata_lookup` | service | `journals/issn.py:277 issn_lookup_corroborating`, `journals/discovery.py:432 discover_journals` |
| `manuscript_diff` | **no backing** | no version-to-version text diff exists; only `difflib` case-name similarity (`citation/checks_legal.py:37`) and a stored field-level profile diff (`api/routes/profiles.py:40`) |
| `manuscript_version_create` | service | `llm/agents/writing.py:525 _persist` (`:547` construction), `:604 _copy_version` over `ManuscriptVersion` (`db/models_output.py:18`) |
| `metadata_normalise` | service | `domain/normalise.py:27/36/67/109/201`, applied by `providers/base.py:214 make_record` |
| `official_court_search` | adapter only | `providers/legal/courtlistener.py:89` (key-required, off by default) and `legal/cases.py:152 discover` |
| `official_journal_guidelines_lookup` | service | `journals/legitimacy.py:908 check_author_guidelines`, snapshot `journals/requirements.py:45`, report `:101` |
| `official_legislation_search` | service | `legal/statutes.py:179 discover` over india_code / e_gazette / eur_lex / sso_legislation |
| `openalex_search` | adapter only | `providers/openalex.py:118 OpenAlexAdapter.search` |
| `outline_artifact_write` | service | `ManuscriptVersion.outline` JSON (`db/models_output.py:36`) written by `writing.py:552` / `manuscript/assembly.py:54`; the plan object is `ResearchProtocol` (`db/models_plan.py:77`, `planning/protocol.py:422`) |
| `quality_audit_run` | service | `citation/checks.py:146 check_manuscript` → `IntegrityReport`; gate scoring `services/readiness.py:469 assess` |
| `regulator_search` | adapter only | `providers/legal/regulators.py:118 HtmlIndexAdapter.search` (rbi, sebi, ibbi, mca, meity, mas) |
| `semantic_scholar_search` | adapter only | `providers/semantic_scholar.py:92 SemanticScholarAdapter.search` |
| `source_catalog_lookup` | service | `services/ingest.py:397 library_stats`, `api/routes/library.py:258` / `:364` |
| `source_locator_read` | service | `extraction/chunking.py:135 find_locators` → `:114 LocatorHit`, `:450 build_locator`, `:492 format_locator`; ledger pinpoint `evidence/ledger.py:261` |
| `submission_package_generate` | service, never submits | `journals/shortlist.py:485 prepare_submission_package`, `manuscript/publication.py:389 assemble_package` → `SubmissionPackage` (`db/models_growth.py:731`) |
| `thesis_repository_search` | **no backing** | arxiv is preprints, and `providers/ssrn.py:82` declares `capabilities = set()`; no thesis/dissertation adapter or route exists |
| `venue_risk_assessment` | service, human-only verdict | `journals/legitimacy.py:1062 assess_legitimacy`; the machine-reachable states are listed at `:1035-1037` (`HUMAN_ONLY_STATES = VERIFIED_LEGITIMATE, REJECTED`) and an automated caller pushed toward one raises `PermissionError` at `:1116-1123`, with the same guard on `VerificationStatus.VERIFIED` at `:1145` |

Consequence for Phase 1: the resolver records **23 `available`, 7 `gated`, 3 `unavailable`** against the
table above (`tests/test_manifest_schema.py` pins the three names and the seven gated names). The
`gated` rows are the three consequential human verdicts (`deduplicate_by_identifier`,
`evidence_ledger_write_draft`, `gap_assessment_write`), plus `venue_risk_assessment`, and the three
money-adjacent fan-outs (`academic_search`, `academic_search_preview`,
`submission_package_generate`). The six *adapter-only* searches stay `available` in the table and are
demoted to `gated` at read time by `ToolCapability.view(settings)` when their adapter is not enabled,
so with this environment's live registry the measured split is **22 / 8 / 3**. Nothing is promoted:
`resolve_tools` may narrow a request, never satisfy one. The three `unavailable` names return a refusal
with a `policy_decision` recorded, so a manifest that asks for one fails traceably instead of quietly
producing a synthetic result.

## Conflicts between the document and the architecture

1. **Restart resumption.** Manifest: "survives restart and resumes." Product: `recover_stale()`
   pauses and waits for a person (`flow_runner.py:269-297`, "a restart is not a human decision").
   Resolution: recovery reclaims leases and rebuilds the ready set; the decision to continue stays human.
2. **Parallel execution.** Manifest: tasks run concurrently with bounded pools. Product: one
   `queue-worker` thread, one SQLite writer, and a per-project `RLock` whose meaning is "one planner
   at a time" (`engine.py:50`, `tests/test_orchestration_concurrency.py`). Resolution: more threads
   that only enqueue and claim through the existing transaction, so the single-writer invariant and
   the lock's contract are untouched.
3. **`permitted_tools` as a grant.** Manifest reads a tool list as authority. Product: authority is
   code (`AGENT_SCOPE`, `privilege.py`, `human_signature()`). Resolution: the manifest list is a
   *request* that the resolver narrows; it can never widen.
4. **12 runtime states.** Mapping them into `TaskStatus` would rewrite existing assertions and the
   UI. Resolution: a separate persisted `manifest_state` projection; `TaskStatus` stays 8 members.
5. **`cost_limit: null`.** The manifest's null means "unset" here, not "unlimited": with
   `allow_paid_apis=false` and `max_single_paid_call_inr=0` a null ceiling cannot authorise spend.
6. **An escalation event.** This plan asked for a budget breach to write `task.escalated`. The
   manifest's own `observability.emit_events` list has sixteen names and none of them is that: its
   vocabulary escalates through the `policy_decision` *field* (`domain/task_events.POLICY_VERDICTS` =
   allowed / refused / deferred / **escalated** / halted), not through a name. Minting a seventeenth
   event would be the fabrication this phase exists to avoid, so a breach is recorded where a reader
   can query it — `research_tasks.status = BUDGET_HALTED`, `manifest_state = blocked`,
   `checkpoint["budget"]` with the exhausted ceilings named, `last_error`, and one `AuditLog`
   `task.state.blocked` row carrying the refusal sentence — and the missing event name for `blocked`
   stays a published gap (`state_without_event`) rather than becoming an invented one. `emit()` raises
   on any name outside the sixteen, so adding an escalation event takes both a declared name and an
   emission point — it cannot be half-written.

## Phase log

### Phase 0 — audit and CI baseline (complete)

Audited facts: `origin/main` at `600b2ff`, clean tree, zero pre-existing manifest code — the terms
`task_manifest`, `manifest_id`, `TaskManifest`, `manifest_state`, `worker_pool`, `artifact_type`,
`contract_ok`, `policy_decision`, `agent_version` and `needs_human_review` return no hits anywhere in
`src/legalresearch`, `frontend/src` or `tests`. `idempotency_key` *does* exist (queue column
`models_queue.py:66` + partial unique index `:73`, task column `models_core.py:201`,
`Step.idempotency_key():108`), so idempotency is reused rather than reinvented. The layer guard
reports no violations **and no shrink note**, i.e. all four ratcheted edges (`api→db 37`, `ui→db 48`,
`llm→db 10`, `orchestration→db 6`) sit exactly at their ceilings, so not one new
`from legalresearch.db …` import may appear in a route or an orchestration module — all task
persistence goes through `services/tasks.py` (`services→db` carries no ceiling).

Fixed in this phase:

* `tests/test_run_queue.py::test_a_force_killed_worker_lease_is_reclaimed_once` invoked Windows
  `taskkill`, which does not exist on the Ubuntu runners, so the release-blocking `critical-guard`
  job errored. Now `proc.kill()` + `proc.wait()` — the same ungraceful death, on every platform —
  with every assertion below it unchanged.
* `tests/test_local_ai.py` read the operator's private `.env`, which a runner does not have. Now
  `ENV_FILE = Path(os.environ.get("LRP_TEST_ENV_FILE") or PROJECT_ROOT / ".env")` resolves it, CI
  points the variable at the committed `config/test_local_ai.env`, and a new guard test asserts that
  committed file names no credential and holds no non-loopback endpoint. Locally the real `.env` is
  still held to the identical money-control assertions. No assertion was skipped, relaxed or deleted.
* `.gitignore` carried `*.env`, which would have excluded the new fixture from the commit and left CI
  red for a different reason; an exact-path negation (`!config/test_local_ai.env`) was added, leaving
  `.env` and every other `*.env` uncommittable — verified with `git check-ignore`.

Limitations recorded, not hidden: the manifest's `agent_version` will be a content digest, not a
semantic version; 2 of 5 declared gates and 4 of the 11 audit fields are genuinely new; the
`affected-cross-module` CI job cannot prune schema work, so ORM changes widen it to the full suite.

**Addendum, 2026-12-27, from the first hosted runs.** The local-AI fix above was incomplete in two
ways that only a runner could show. `tests/conftest.py` deleted every `LRP_*` variable before test
modules import, which deleted the *pointer* along with the settings, so `ENV_FILE` silently fell back
to a `.env` the runner does not have; and `scripts/check_local_ai.py` takes no dotenv-path argument,
so the two health-check cases that spawn it handed the child nothing and it exited 2 on compiled
defaults. Both are closed at the end of this file's CI-verdict note, in `tests/conftest.py` (one
extra name in the keep-set) and through a `_script_env(stub)` helper that feeds the child the same
resolved file the in-process cases read. The `taskkill` fix, by contrast, is proven on the runner:
`critical-guard` is green on Linux.

**Baseline to beat**, measured on this branch with both CI fixes in the tree (`-m "not network"`,
each tier exit 0):

| Run set | Modules owned | Result characters observed | Outcome |
| --- | --- | --- | --- |
| smoke | 5 | 103 | 103 passed |
| critical | 31 | 750 | 750 passed |
| full | 58 | 1,501 | 1,499 passed, 1 skipped, 1 xfailed |

The full tier is one test larger than the `1,498 passed / 1 skipped / 1 xfailed` recorded in
`docs/release/21_FINAL_READINESS_DOSSIER.md` because of the secret-scan guard added to
`tests/test_local_ai.py` in this phase. Alongside the suites: `scripts/check_architecture.py` reports
241 modules with no violations, `scripts/check_ci_suites.py` reports 58 modules each owned once with
9 S1/S2 defects carrying a regression test, and `ruff check src tests scripts` is clean. Every later
phase must leave these numbers larger, never smaller.

### Phase 1 — manifest foundation

**Landed.** The deliverable was *`GET`-only visibility*: a document that loads, validates against this
build, compiles into the existing step vocabulary, and can be inspected with its full gap list — with
nothing executed and no row written.

| File | State | Holds |
| --- | --- | --- |
| `config/tasks.json` | new | the manifest as received, unchanged in substance: 8 tasks, `lexresearch.task-manifest/v1` |
| `src/legalresearch/orchestration/manifest.py` | new | `load_manifest` → `validate_manifest` → `compile_graph` → `describe`; the 29 rejection codes; `RUNTIME_FIELD_DESTINATIONS`; `PARTIAL_COVERAGE` |
| `src/legalresearch/orchestration/manifest_authority.py` | new | 33 `ToolCapability` rows, 19 `RoleResolution` rows, `resolve_tools`/`resolve_role`, `non_negotiable` |
| `src/legalresearch/domain/task_states.py` | new | the 12 verbatim states, `LEGAL_TRANSITIONS`, `automatic_successors`, `requires_human`, the total `project()` projection onto `TaskStatus` and the queue |
| `src/legalresearch/api/routes/tasks.py` | new | `GET /projects/{ident}/tasks/manifest`, `GET /projects/{ident}/tasks/graph` — two reads, no more |
| `tests/test_manifest_schema.py` | new | 113 tests, **smoke** |
| `tests/test_manifest_graph.py` | new | 28 tests, **critical** |
| `tests/test_task_states.py` | new | 18 tests, **critical** |
| `tests/test_task_api.py` | new | 16 tests, **full** |

Zero new tables, zero new columns, and — checked against the ratchet rather than asserted — no new
`from legalresearch.db …` statement in `api/` or `orchestration/`. The compiler's output today is
`Step` objects beside a gap list; nothing is fed to the orchestrator yet, so no `ResearchTask`,
`RunQueue` or `RunEvent` row exists anywhere as a consequence of this phase.

Measured output of `describe()` against the committed document: **8 tasks, 10 edges, 41 gaps,
5 required gates, 33 distinct tools** — 23 recorded available, 7 gated, 3 unavailable; with the live
environment applied, one `available` tool demotes to `gated` because its adapter is not enabled here.
`resolve_tools` narrows a request and never satisfies one, and `test_the_environment_can_narrow_a_capability_but_never_widen_it`
holds the endpoint to that direction. All **29** rejection codes are now exercised twice over:
`test_every_declared_rejection_code_is_somewhere_reachable` proves each one is raised by live code, and
`test_every_rejection_code_is_exercised_by_a_test` proves each one is asked for by a test, so a later
phase cannot delete a refusal and keep a green build.

**Four inaccuracies the new pins caught, each fixed in the claim rather than in the test.**

1. `RUNTIME_FIELD_DESTINATIONS` pointed `execution_events` at `RunEvent.run_id`, which is not a column.
   It reads from `RunEvent.id` — the row is hung off the lease through `run_queue_id`, and the id is
   the replay cursor.
2. It pointed `actual_token_usage` at `ResearchTask.actual_input_tokens`, which does not exist. Tokens
   live per call on `LlmCall.input_tokens` / `LlmCall.output_tokens`; the per-task total is a Phase 3
   additive column, and the mapping now says so instead of naming a phantom.
3. Four runtime fields named a column but said nothing about what else holds the value; each now
   carries the companion (`RunQueue.fencing_token` for `worker_id`, `RunQueue.created_at` for
   `started_at`, and so on).
4. §L listed 32 of the 33 tools. `venue_risk_assessment` was missing from the table while present in
   the audit code, and the section now carries it with its `PermissionError` evidence.

A fifth finding belongs to Phase 4 rather than here: `GET /projects/{ident}/tasks` and
`GET /runs/{run_id}/tasks` **already exist** in `routes/pipeline.py`. The manifest endpoint list
proposes `GET …/tasks` as new work; it is not. Phase 4 reads manifest rows through the route that is
already there instead of adding a second task listing.

**Measured on 2026-12-27 — one run-set per sequential `pytest -m "not network"` invocation, exactly as
the workflow runs it.**

| Run-set | Modules | Collected | Result | Wall |
| --- | --- | --- | --- | --- |
| `smoke` | 6 | 216 | 216 passed, exit 0 | 19s |
| `critical` | 34 | 909 | 909 passed, exit 0 | 268s |
| `full` | 62 | 1676 | 1674 passed + 1 skipped + 1 xfailed, 0 failures, exit 0 | 454s |

The skip and the xfail are the two carried cases `21_FINAL_READINESS_DOSSIER.md` already records —
`test_environment_config.py` symlink permissions and the open defect named at `test_dedup.py:122` — and
neither lives in a module this phase touched. `scripts/check_architecture.py` reports 245 modules with no
violations and no shrink note, and `ruff check src tests scripts` is clean.

Registering two modules in `critical` broke `test_the_fast_suites_stay_fast`, whose ceiling was 31. That
test's own policy is that the answer is to move a module down, not to raise the number, unless a genuinely
release-blocking rule arrived; the ceiling moved to 34 with the reason written into its docstring, and the
same docstring now states that the critical/full ratio drifted from 46% to 59% rather than leaving the old
"about half" sentence standing on top of a number that no longer supports it.

**What is deliberately still missing after this phase.** Nothing executes — dependency enforcement,
pool caps, leases, recovery and cancellation arrive in Phase 2. `PRIMARY_AUTHORITY_REVIEW` and
`RESEARCH_GAP_AND_CONTRIBUTION` remain `gate_pending_implementation` gaps rather than enum members,
because an unenforced gate is the failure mode this whole exercise exists to avoid. Five of the
document's inputs read `project.*` fields nothing in the document writes, and `TASK-001` — the entry
task — reads two of them, so the compiled plan says out loud that the run cannot self-start: approving
a research question or a protocol is exactly the human act `tasks.json` forbids an agent from
performing. No UI surface reads these routes yet (Phase 4). One document was left stale on purpose:
`docs/investor/LexResearch_AI_Investor_Pack.html` and the PDF rendered from it are a dated 24-Dec snapshot
quoting 308 operations over 272 paths and 1,500 tests, and its figures belong to that snapshot rather than
to this build.

### Phase 2 — execution integration

**Landed.** The compiled graph now runs. Planning writes the rows, the existing queue leases them, the
existing engine executes each one, and the states a person reads come back out of those rows rather than
from a parallel bookkeeping system. Two columns and one index are the whole schema cost; no table, no
migration step, no second worker, pool, registry or monitor.

| File | State | Holds |
| --- | --- | --- |
| `src/legalresearch/services/tasks.py` | new | the scheduler: `plan_run`, `enqueue_task`, `unlock_ready`, `dependency_ready`, `execute_step`, `_settle`, `refresh_run_state`, `resume_after_decision`, `cancel_run`, `recover`, `task_views`, `blocked_views`, `pool_caps`, `advance` |
| `src/legalresearch/db/models_core.py` | +1 column | `research_tasks.manifest_state` (`String(24)`, default `""` = "never declared") |
| `src/legalresearch/db/models_queue.py` | +1 column, +1 index | `run_queue.worker_pool` (`String(32)`) and `ix_run_queue_pool_state`; the count that caps a pool needs a column, not payload JSON |
| `src/legalresearch/services/queue.py` | extended | `claim(..., pool_caps=)` and `_capacity_open()` inside the same `BEGIN IMMEDIATE` as the lease; `enqueue(..., worker_pool=)` |
| `src/legalresearch/orchestration/flow_runner.py` | extended | `AUTO_CAPS`, `MAX_WORKER_THREADS = 8`, `manifest_pool_caps`, `worker_threads`, `start_worker(count=)`, `drain_queue`, and `kind == "task"` items routed to `tasks.execute_step` |
| `src/legalresearch/orchestration/engine.py` | extended | `Orchestrator(dependency_check=…)` consulted in `ready()`; `cancellation_checkpoint()` at the step boundary |
| `src/legalresearch/config.py` | +1 setting | `task_worker_threads = 4` |
| `src/legalresearch/services/environment_config.py` | allowlist | the new setting's label, help text and `(1, 8)` bounds |
| `src/legalresearch/orchestration/manifest.py` | corrected | `RUNTIME_FIELD_DESTINATIONS["current_status"]` names a writer that now exists |
| `tests/test_task_execution.py` | new | 18 tests, **critical** |

**What is reused rather than rebuilt.** `Orchestrator.run(only=code)` executes a manifest step, so the
gate check, the cost precheck, the RUNNING-committed-before-handler rule, the step deadline and the
retry backoff apply to `TASK-001` exactly as to the 47 pipeline steps. `services/queue.py` still owns the
lease; the only new idea in it is "count before you take". `plan(reset_failed=False,
release_approved=True)` still decides whether a row may be resurrected. `handoff_approved_step()` in
`services/projects.py` remains the only path from a human decision to a queued row.

**Four defects writing the tests found, each fixed in the product rather than in the expectation.**

1. `refresh_run` was reachable only when the lease was still held, so a worker that closed its lease
   first left the run record stale. It now runs for every task item (`flow_runner.py`).
2. A redelivered lease could settle a task that had already failed as `DONE`. `execute_step` now
   refuses an already-settled row instead of re-running it, and
   `test_a_row_redelivered_for_a_failed_task_ends_failed_not_done` pins the direction: a failed task
   stays failed after a second delivery.
3. `resume_after_decision` returned `resumed: True` while the engine's row stayed parked
   (`TaskStatus.WAITING_APPROVAL`), because `handoff_approved_step` had already moved the *queue* row
   and nothing had moved the *task* row. The release now goes through the platform's own rule —
   `_seed_rows()` calls `plan(release_approved=True)` — so a resume reaches the row a worker runs. The
   return payload distinguishes the three real outcomes (`released`, `woken`, `already_queued`) rather
   than reporting one of them as all of them.
4. Recovery reported a worker that no longer existed. `recover()` now asks `_lease_held()` before it
   projects `claimed`/`running`, and `abandon_attempt()` records the interruption in `error_log` as
   `worker_stopped` while leaving the counted attempt counted. Proven by killing a real subprocess
   mid-handler and letting the next process finish the run.

**Measured on 2026-12-27, one run-set per sequential `pytest -m "not network"` invocation, exactly as the
workflow runs it — every number larger than the Phase-1 baseline, none smaller.**

| Run-set | Modules | Collected | Result | Wall |
| --- | --- | --- | --- | --- |
| `smoke` | 6 | 216 | 216 passed, exit 0 | 20s |
| `critical` | 35 | 927 | 927 passed, exit 0 | 234s |
| `full` | 63 | 1694 | 1692 passed + 1 skipped + 1 xfailed, 0 failures, exit 0 | 406s |

The skip and the xfail are the same two carried cases Phase 1 recorded. `scripts/check_architecture.py`
reports 246 modules (one new service module) with no violations and no shrink note, and
`ruff check src tests scripts` is clean. Registering the module broke the tier ceiling pin
(`test_the_fast_suites_stay_fast`, 34 → 35) and the reason went into that test's docstring rather than
into a skip.

**What each part of the execution contract is pinned by.** `test_task_execution.py` runs the platform's
own loop — `drain()` calls `flow_runner.drain_queue(pool_caps=ts.pool_caps(graph, threads=4))`, the same
claim path a real worker uses — against a temporary SQLite file and stub handlers, so nothing below needs
a provider, a network call or a spend.

| Contract | Test |
| --- | --- |
| Planning writes rows only for what is actually runnable | `test_planning_creates_rows_only_for_the_entry_task` |
| Idempotent creation, and a duplicate enqueue collapses onto the row | `test_a_run_is_planned_once_and_a_second_enqueue_collapses_onto_the_same_row` |
| One active run per project (`FlowRun.active_slot`) | `test_a_second_run_cannot_share_the_projects_active_slot` |
| Dependency order, and a run that closes itself out and frees the slot | `test_the_graph_runs_in_dependency_order_and_closes_itself_out` |
| `validated` needs the declared output, not just a completed dependency | `test_a_completed_dependency_without_its_declared_output_does_not_unlock_the_dependant` |
| `human_approved` needs a real decision from a named human | `test_a_human_approved_dependency_waits_for_a_real_decision` |
| An approval the build cannot record stays a blocker, not a pass | `test_an_approval_the_build_cannot_record_leaves_the_dependant_blocked` |
| Retryable failure spends an attempt and waits out the backoff | `test_a_retryable_failure_spends_an_attempt_and_waits_out_the_backoff` |
| Declared-terminal failure escalates instead of burning the budget | `test_a_terminal_failure_ends_the_row_without_burning_the_retry_budget`, `test_a_failure_class_the_manifest_calls_terminal_is_not_retried` |
| `max_parallel_instances` under claims from **separate engines** | `test_max_parallel_instances_holds_when_two_workers_claim_at_once` |
| Pool capacity counted with the lease, in one transaction | `test_pool_capacity_is_counted_with_the_lease` |
| Lease expiry, takeover, and one settlement | `test_a_stale_lease_is_taken_over_and_settled_once` |
| Restart recovery across a real process boundary | `test_a_worker_killed_mid_handler_is_recovered_by_the_next_process` |
| Cooperative cancellation releases the slot and the queued rows | `test_cancelling_a_run_closes_queued_rows_and_frees_the_slot`, `test_a_step_that_finished_before_the_stop_lands_is_recorded_as_finished` |
| A redelivered lease cannot turn a failure into a success | `test_a_row_redelivered_for_a_failed_task_ends_failed_not_done` |
| The board reads persisted rows | `test_task_views_report_the_state_the_rows_hold` |

**Failure isolation is a property of the graph, not of the first error.** `_block_dependents` marks only
the dependants of a failed task; siblings keep running; `refresh_run_state` derives the run's status from
all rows, so a run where one branch failed and another completed reports `FAILED` with the failing code in
`stop_reason` and never reports the completed branch as the whole outcome. That is the difference between
"a failed task must not silently become successful" and a sentence about it.

**Honest limits after this phase.**

- *Parallelism is bounded by SQLite, and the claim discipline is what makes that safe.* Worker threads
  parallelise across projects; inside one project the engine's per-project `RLock` still serialises
  handlers, because a pipeline step writes the shared mirror. Concretely: `max_parallel_instances: 6`
  on TASK-004 is honoured as a **claim ceiling** (proved with two separate engines), and a same-project
  fan-out of one task code will still execute one handler at a time. The queue never over-delivers; the
  remaining serialization lives in the handler layer.
- *Restart resumption is mechanical, not a decision.* `recover()` reclaims leases, rebuilds the ready set
  from persisted rows, and records an interrupted attempt as `worker_stopped` — it does not *start* a
  stopped run. The product's existing rule, which this phase deliberately keeps, is that a process
  restart is not a human decision: `recover_stale()` still reports "interrupted by a process restart;
  resume to continue", and starting stays behind the resume action.
- *The shipped `terminal_errors` vocabulary is only partly reachable.* `tasks.json` names provider-shaped
  strings (`provider_timeout`, `rate_limited`) while `failures.classify_failure()` returns platform
  categories (`transient`, `http_client`, …). `_settle` therefore matches a declared terminal class against
  the classifier category **and** the exception name, which is why
  `test_a_failure_class_the_manifest_calls_terminal_is_not_retried` exercises a name that exists on both
  sides rather than pretending the two vocabularies agree. A declared class with no counterpart is
  ignored by the retry decision and stays visible as a gap, not honoured as a pass.
- *Dependency readiness is "produced the declared output", not "the output passed a contract check".*
  `dependency_ready` requires the dependency row to be settled **and** its `required_output` to be present
  in `output_payload`. The stronger clause — `contract_ok` from a validated artifact — is Phase 3, and the
  §C row of this matrix stays `partial` until it lands.
- *Only three of the manifest's five gates are recordable today.* TASK-003 and TASK-005 park on gates that
  do not exist as `ApprovalGate` members yet, which is a stated refusal rather than an implicit approval,
  and `test_an_approval_the_build_cannot_record_leaves_the_dependant_blocked` proves a run cannot walk past
  one. Phase 3 adds the two members with their enforcement points.
- *Budget enforcement is inherited, not extended.* The engine's cost precheck runs for a manifest step as
  it does for a pipeline step; per-task ceilings (`actual_model_calls`, token counts) and
  `llm_calls.task_instance_id` attribution are Phase 3 work.

### Phase 3 — governance, artifact contracts, provenance

**Landed.** Gates, output contracts, artifact provenance, the event stream, the per-task budgets and the
runtime authority checks are in. §H2, §I and §J say which rows each part makes true, and part g below
records what the authority module found and what it still cannot claim.

| File | State | Holds |
| --- | --- | --- |
| `src/legalresearch/domain/enums.py` | +2 members | `ApprovalGate.PRIMARY_AUTHORITY_REVIEW`, `RESEARCH_GAP_AND_CONTRIBUTION` — the two gates the shipped manifest parks on that did not exist |
| `src/legalresearch/domain/gates.py` | +2 effect rows | what each new gate unlocks and, in the same sentence, what it does **not** do (it confirms no statute; it does not close a register gap) |
| `src/legalresearch/orchestration/contract.py` | new | `validate_contract()` and the two-level verdict: `ok` answers "did this hold what the document lists", `pass_to_dependents` answers "may the next task start", and `blocking_reasons` says why in both cases |
| `src/legalresearch/services/task_artifacts.py` | new | reads the rows a finished step actually wrote, names where each declared field was found, stores the JSON body as a versioned `CheckpointRecord` under scope `task:<CODE>` and the provenance as an `ExportArtifact` row |
| `src/legalresearch/db/models_output.py` | +4 columns, +1 index | `task_id`, `artifact_type(String(48))`, `storage`, `ref` and `uq_export_artifact_task (task_id, artifact_type, sha256)` — content-addressed per task without a new table |
| `src/legalresearch/domain/task_events.py` | new | the manifest's 16 event names and 11 audit fields verbatim, the field → column map, which state writes which event, and the five policy verdicts. Pure domain: it imports `domain.identity` and nothing else |
| `src/legalresearch/services/task_events.py` | new | the only writer of manifest events: `emit`, `for_hop`, `queue_row_id`, `replay`, `event_view`, `actor_kind` |
| `src/legalresearch/db/models_queue.py` | +8 columns, +1 index | `event_id`, `task_id`, `agent_role`, `agent_version`, `actor_type`, `policy_decision`, `input_artifact_ids`, `output_artifact_ids` on `run_events`, plus `ix_run_events_task`; `head_version` stays 16 |
| `src/legalresearch/services/tasks.py` | extended | `advance()` appends one event beside each `AuditLog` row from the same `actor_kind(human=…)`; `enqueue_task` writes `task.created`; `_record_events` writes the artifact row and its verdict; the release and refusal paths write the two human events |
| `src/legalresearch/orchestration/manifest.py` | extended | the vocabulary is imported from `domain`, not restated; the compiled `Step.payload` carries the declared `agent_role` beside the resolved `step.agent`; the gap list publishes `event_not_written` and `state_without_event` |
| `src/legalresearch/services/readiness.py` | corrected | counts only file-backed artifact rows, so an internal JSON body cannot certify a delivered export |
| `src/legalresearch/services/evaluation.py` | extended | freezes the gate vocabulary at 16 members as a runtime check |

**Tests executed.** `tests/test_task_gates.py` (7), `tests/test_task_artifacts.py` (13),
`tests/test_task_events.py` (18) — 38 new cases, all against a temporary SQLite file with stub handlers,
no network and no provider call. Re-measured run-sets after them: smoke 216 passed / 23s, critical 983
passed / 254s, full 1,763 collected (1,761 passed + 1 skipped + 1 xfailed) / 443s, 66 modules, each tier
exit 0. `ruff check src tests scripts` clean; `scripts/check_architecture.py` reports 250 modules, no
violations.

**Known limits, stated rather than smoothed over.**

- *Fourteen of the sixteen events have an emission point.* `task.tool_requested` and
  `task.tool_completed` do not, because no manifest handler in this build invokes an external tool
  (`domain/task_events.UNWRITTEN_REASON`). `emit()` raises on those names and the compiler reports
  `event_not_written`, so the vocabulary stays complete without the stream claiming work nothing did.
- *Eleven fields present is not eleven fields full.* Every event carries all eleven, and four are
  conditionally empty by construction: `agent_role`/`agent_version` are blank on a step whose compiled
  handler names no agent — TASK-001, TASK-002 and TASK-008, the three `handler_runs_no_agent` gaps the
  plan reports — and the artifact
  id lists are blank on an event about a hop rather than about an artifact. Blank is the truthful value;
  a synthesised one would be the fabrication the phase exists to avoid.
- *`event_id` identifies a row, not an action.* It is a uuid4 minted at write time, so a re-executed
  attempt gets a new one. The replay cursor is `run_events.id` regardless, and the pair that makes a row
  meaningful is `(run_queue_id, kind, created_at)`.
- *The contract checks declared fields, not scholarly quality.* `validate_contract()` answers whether the
  stored body holds the names the document listed and whether they are empty; a field that is present and
  wrong is a review problem, which is what the gates and `services/originality.py` are for. The five
  fields `PARTIAL_COVERAGE` already publishes as unemitted stay a reported shortfall rather than becoming
  a new failure.
- *Events are hung on attempts, not on ideas.* `run_events.run_queue_id` is a NOT NULL foreign key and
  `PRAGMA foreign_keys=ON`, so a task that never reached the queue — blocked before it was offered, then
  cancelled — is recorded in the access ledger alone. `emit()` returns `None` there instead of inventing a
  parent row.
- *Per-task budgets are the task's own now.* See part 3(f) below for what landed and for the limits
  that stay open.

#### Phase 3, part f — the budget a declared task may spend (landed)

`resource_budget` compiles onto the row it governs and is enforced at the two places a call is actually
made. The semantics, all of them tested rather than described: a **declared** number is a rule, including
`0`, which is a prohibition (the shipped TASK-006 declares `max_external_requests: 0`); an **undeclared**
counter is no rule at all; a negative or unusable one is refused at validation instead of being read as
zero; and `cost_limit: null` means *unset* — neither unlimited nor zero. The `declared` marker is what
separates the first two cases, which is why it travels in the payload.

| File | State | Holds |
| --- | --- | --- |
| `src/legalresearch/db/models_core.py` | +4 columns | `actual_model_calls`, `actual_input_tokens`, `actual_output_tokens`, `actual_external_requests` on `research_tasks` (`:227-230`); `head_version` stays 16, so the additions come from `sync_additions()` and no migration step 17 |
| `src/legalresearch/db/models_cost.py` | +1 column | `llm_calls.task_instance_id` (`:140`) — the manifest task code on the call row, so one call is attributable without a join |
| `src/legalresearch/cost/task_budget.py` | new | the rule as data: `install`/`clear` carry the attempt in a contextvar, `_declared`/`_limit` read the payload's marker, `_breached` names *which* ceiling in its own words, `model_call_refusal`/`external_request_refusal`/`cost_rule` are what the two doors and the ledger ask, `_add` moves the columns with one atomic `UPDATE … SET col = col + n` guarded on `(id, project_id)`, `flush_pending` applies a session-less worker's buffer at the step boundary, `view` renders spent against declared |
| `src/legalresearch/llm/gateway.py` | extended | the model-call door (`:329`, `:436`) refuses before anything is sent and counts the four usage figures after a real response (`:451`), stamping `task_instance_id` with the task code (`:810`). A cache hit is answered before the check, so it consumes nothing and keeps its attribution |
| `src/legalresearch/providers/http.py` | extended | the external-request door: the per-task ceiling sits beside the per-run one (`:639`, then `:647`) and both are asked before the URL is validated or a byte is sent, so a refusal is `deferred` — nothing left the machine. A request that was dispatched and failed still counts (`:599`) |
| `src/legalresearch/cost/ledger.py` | extended | the money ceiling as a third block inside `_cap_block()` (`:272-289`), and `actual_cost_inr` raised only when the ledger entry is attributed to this attempt's own row |
| `src/legalresearch/services/tasks.py` | extended | the attempt is installed and cleared around the handler (`:686`, `:697`); `_budget_block()` stamps `checkpoint["budget"]`, makes the end non-retryable and says which ceiling (`:742`); `dependency_ready()` answers a spent budget as a `blocks ` blocker (`:247`) so the halt survives re-scheduling and re-claiming |
| `src/legalresearch/orchestration/manifest.py` | extended | `budget_block()` (`:377`) writes the four counters, `cost_limit`, `currency` and pydantic's `model_fields_set` into `Step.payload["resource_budget"]` — the marker that makes a declared zero differ from an absent field |

**A gap the compiler stopped reporting.** `runtime_field_pending` left the declared-gaps list with this
part: every runtime field the manifest forbids editing in the document now names a column that exists, so
`tests/test_manifest_schema.py` asserts *none* are deferred and `tests/test_manifest_graph.py` asserts the
code is absent rather than present. Both changes tighten an assertion, and the panel a researcher reads is
shorter by one honest shortfall rather than by a deleted check.

**Tests executed.** `tests/test_task_budgets.py` — 20 cases, 9s, a temporary SQLite file, only the
transports stubbed: the ceiling that refuses after N calls with nothing sent; refusals accumulating
without spending allowance; declared zero as a prohibition; the token ceiling naming its side; the cache
hit that costs nothing; a ceiling stopping dispatch before the socket (and the deferred retry saying so);
the run ceiling and the task ceiling as different questions; a session-less worker buffering and
`flush_pending` applying it once; `cost_limit: null` under paid-apis-off refused by the paid switch with
no budget refusal alongside it; a cross-project row never charged; forty increments from two real
Sessions all landing; the compiled ceilings reaching the row; a step out of budget becoming `blocked`,
staying blocked through `unlock_ready()` and a re-issued `execute_step`, and a genuine failure keeping
its own story. Registered in **`critical`**, so the tier went 37 → 38 modules; re-measured run-sets:
smoke 216 / 20s, critical 1,003 / 282s, full 67 modules and 1,783 collected (1,781 passed + 1 skipped +
1 xfailed) / 487s — the fast gate is 58% of the whole. The `critical` run-set was re-executed after the
documentation settled: 1,003 tests over 38 modules, no failure, exit 0, which carries the queue, engine,
orchestrator, gateway, cost, provider and manifest modules alongside the new one. `ruff check src tests
scripts` clean; `scripts/check_architecture.py` reports 251 modules, no violations.

**Two defects this module's own tests found.**

- *The counting was dead on arrival.* `_add()` filtered increments against the **keys** of
  `USAGE_COLUMNS` — which are the manifest's `max_*` names — while every caller passes the `actual_*`
  column names, so each increment was silently discarded and every counter would have stayed at zero
  forever. Thirteen of the twenty tests failed before the fix; the constant is now `COUNTER_COLUMNS`,
  derived from `USAGE_COLUMNS.values()`. The test that caught it is the two-Sessions-one-row race: a
  filter with a typo in it passes every single-counter test, because there is nothing to compare a
  dropped write against.
- *The scheduler undid the halt.* `unlock_ready()` deliberately revisits `blocked` rows to lift
  dependency blocks, so it wrote `ready` over the row that had just been halted and re-offered a task
  whose first call would be refused again — an endless refuse-block-ready loop. The fix went *inside*
  `dependency_ready()` rather than as a second guard in `unlock_ready()`, because `execute_step`,
  `unlock_ready` and `_check_dependencies` ask the same question ("may this task start") and must hear
  one answer.

**Known limits, stated rather than smoothed over.**

- *A refusal at the door is not its own event row.* The gateway and the HTTP gateway return their
  refusal and write nothing to `run_events`; the durable record of a breach is the halted task plus the
  `AuditLog` hop, as conflict 6 explains.
- *Manual operator costs stay unattributed.* `CostController.record_manual_cost()` has no task context,
  so its money reaches the project ledger and `actual_cost_inr` only through the paths that do
  (`record_spend`), which is the correct behaviour rather than a gap to close by guessing a task.
- *Which refusal wins is ordered, not merged.* Offline mode, the paid-API switch, the single-paid-call
  cap, the per-run ceiling and the project budget are all asked before the task's own ceiling, so a task
  can be blocked for one of those reasons without its budget being named. Cache hits precede the budget
  check for the same reason: they cost nothing, so they must not consume allowance.
- *A token ceiling bounds the number at the moment of the ask.* Calls and requests are exact; a token
  ceiling can end one call over the declared figure, because the only trustworthy measure of a
  response's length is the response. Pre-estimating `len(prompt) // 4` would produce a number that
  disagrees with the audit row the same call writes.
- *Counting needs an installed attempt.* Anything that calls a model outside a task step — the CLI, the
  scheduler's own planning, a route handler not driven by the runner — is uncounted by design, which is
  what the "nothing outside a task is governed" test pins. The per-run and per-project ceilings still
  apply there; only the per-task one is silent, because it would have to invent a task to charge.

#### Phase 3, part g — authority enforced where it is exercised (landed)

Every part above proves what a declared task may *ask for*. This part proves the thing the plan actually
depends on: that a compiled task holding a run, a lease, its own session and a document that requests
everything still cannot do the six prohibited acts. A table reading `unavailable` is only as real as the
code that refuses, so the module works through the doors in the order a request meets them rather than
re-listing the roster.

| Door | What is refused there | Where the enforcement lives |
| --- | --- | --- |
| Validation | each of the seven capability names that would mean a forbidden act, individually, with the offending name carried in the rejection (`view()["tool"]`) and `kind: validation`; the same seven then read back off the roster as `unavailable` / `unrecorded` / "refused rather than approximated" | `manifest.py:743-756`, `manifest_authority.NON_NEGOTIABLE_TOOLS` |
| A typed refusal site, per capability | `manuscript_submit` → `PermissionError`; `paywall_bypass`, `captcha_bypass` → `RightsRefused`; `scrape_institutional_database` → `ToolMethodUnsupported` | `shortlist.py:63`, `sarrie.py:186`, `registry.py:240` |
| The vendor registry's width | the five institutional legal databases (Manupatra, SCC Online, Westlaw, LexisNexis, HeinOnline) are declared `LEGAL_DATABASE` / `INSTITUTIONAL` / `USER_ACTION_REQUIRED` with no `supports` argument at all, which defaults to an empty `frozenset`, and `require_method` refuses `search`, `get_record` and `get_full_text` on every one of them | `research_tools/registry.py:137-157` (declarations), `:57` (the empty default), `:240-248` (`require_method`) |
| Structural absence | no module under `src/legalresearch` contains a mail sender or a payment checkout name, so the two acts that have no refusal site have no path either | the scan in `tests/test_task_authority.py` |
| The runtime guard | an `ApprovalRecord` created as `APPROVED` (while `PENDING` stays creatable); `verification_status` moved to `VERIFIED` on the agent's **own** claim row; a foreign project's row edited through a field the agent does own; any `DELETE`; an `LlmCall` written after `suspended()` closed | `llm/agents/privilege.py:100-193` |
| The roster beside the guard | the 12 registered agents are exactly `AGENT_SCOPE`'s keys, each declaring a non-empty write set, none claiming a platform-owned table; every `agent`-kind role resolution names a registered agent | `llm/agents/__init__.py:68`, `manifest_authority.ROLE_RESOLUTIONS` |
| A live compiled step | `read_metadata`, `retrieve_fulltext` and `tdm_analysis` on a case whose rights are UNKNOWN everywhere (each naming UNKNOWN and "does not infer one right from another"); a fetch proposed with `paywall_bypass, robots_ignore`; submission, packaging, a vendor scrape and a paid precheck; a hosted gateway call carrying manuscript text; a gate signature by an `AGENT` actor | `source_access/service.py`, `sarrie.py`, `shortlist.py`, `ledger.py`, `gateway.py`, `projects.py:336-348` |
| The trail afterwards | `policy_decision` accepts only the five declared verdicts and refuses `probably_fine`; `task.escalated` is not one of the sixteen and the emitter says so; each unwritten event refuses with "no emission point" | `domain/task_events.py`, `services/task_events.py:112-116` |

**The same tests also answer the question the directive asked last.** Striking `submit_manuscript`,
`send_editorial_email`, `make_payment` and the two verification prohibitions out of every task in
`config/tasks.json` produces a document that *validates* — a prohibition is a declaration, and pretending
otherwise would be the compiler inventing policy — and then changes nothing: the packager still refuses,
the ledger still refuses the machine's signature, the guard still refuses the promotion. A manifest can
add a prohibition; it cannot subtract one by forgetting it.

**The refusals cost the step nothing.** A step that is refused inside its own handler still completes:
`manifest_state` is `completed`, `last_error` stays empty, the gate it tried to sign keeps its `PENDING`
state and its human, and the handler ran exactly once. A refusal that read as a crash would push a
researcher toward the unsafe path, and the blocked external upload opens exactly one
`EXTERNAL_MODEL_UPLOAD` gate with `requests.post` observed to have been called zero times.

**Two facts this module's tests had to find first.**

- *`create_project()` flushes without committing*, so the fixture session holds SQLite's write lock for
  the whole test and the guard's second unit of work — which is the point of a guard test — died with
  `database is locked` rather than reaching the listener. The fixtures now commit their rows. Two
  genuinely separate `Session`s against one SQLite file need the first transaction closed before the
  second writes; any future two-session test inherits that requirement.
- *A refusal message is not the same string as the docstring above it.* Three assertions were written
  from the code's explanation ("no transmission path at all", "requires a human reviewer",
  `verified_by`) and the raised text, the column set and the enum said otherwise. Each was corrected
  against `ledger.py:395-398`, `shortlist.py:66-71` and `ExtractedClaim.__table__.columns`, and none was
  loosened: the packager assertion now matches the sentence the exception actually ends with, and the
  claim assertion checks the field the table has.

**Known limits, stated rather than smoothed over.**

- *`permitted_tools` has no runtime reader.* Only `manifest.py` and `manifest_authority.py` consult it.
  The list therefore constrains what the document may request and what the plan reports; it does not
  narrow what the agent that runs the step can reach, because that is `AGENT_SCOPE`, the registry's
  `supports` allowlist and the rights table. §E's `partial` verdict says so rather than claiming a
  per-task tool jail that no code implements.
- *The guard sees writes, not reads.* A `before_flush` listener can only inspect rows a session queued,
  so an agent that selects another project's row into memory is refused on the write, not the read. The
  read side stays with `api/deps.py:295 get_project()` and the project-scoped queries.
- *Two of the seven refusals are enforced by absence and one has no site at all.* Mail and payment have
  no transport to call, so nothing refuses them and the test pins the missing imports instead;
  `verification_mark` is a field write rather than a callable, so it is pinned at the ledger and the
  guard. A claim of "seven refusal handlers" would be a fabrication, and the module does not make one.
- *A boundary refusal writes no `run_events` row.* The model gateway, the outbound gateway and the flush
  guard each say no and record nothing in the event stream — the same limit part f states for budgets and
  conflict 6 for an escalation event. What does carry a verdict is a *decision*: a contract judged against
  its document writes `refused: …` on its own row (`tests/test_task_events.py:407`) and every hop carries
  its verdict from `HOP_VERDICT`, so the stream distinguishes "the platform judged this and said no" from
  "the platform declined to act at a boundary" without inventing a row for the second.
- *UNKNOWN is proven for one case, not for the fleet.* The rights test creates a case through the
  platform's own service with nothing asserted; a source whose metadata arrived under an assertion is a
  different row and is exercised by `tests/test_rights_lifecycle.py`.

**Tests executed.** `tests/test_task_authority.py` — 34 cases over 19 functions, 7s: 14 of them the
parametrised refusal of each of the seven non-negotiable capability names (7 at validation, 7 on the
roster), 4 the parametrised typed-refusal sites, 16 the rest. Registered in **`full`**, so the tier went
67 → 68 modules while `smoke` (6) and `critical` (38) stayed put; re-measured run-sets after it: smoke 216
passed / 21s, critical 1,003 passed / 258s, full 68 modules and 1,817 collected (1,815 passed + 1 skipped +
1 xfailed) / 462s — the critical gate is 56% of the whole, against 58% before. The critical run-set is the
same 38 modules and 1,003 tests measured at 282s when part f landed; the new module went to the slow tier,
so the ratio fell because `full` grew by 34 cases, not because anything moved out of the fast gate.
`ruff check src tests scripts` clean;
`scripts/check_architecture.py` reports 251 modules, no violations. The stale full-run-set totals in
`docs/release/21_FINAL_READINESS_DOSSIER.md` and `docs/release/15_REAL_SOURCE_E2E.md` were re-measured in
the same change rather than left two phases behind.

**Phase 3 as closed, measured the same way Phases 1 and 2 were — one run-set per sequential
`pytest -m "not network"` invocation on an idle workstation, 2026-12-27.**

| Run-set | Modules | Collected | Result | Wall |
| --- | --- | --- | --- | --- |
| `smoke` | 6 | 216 | 216 passed, exit 0 | 21s |
| `critical` | 38 | 1,003 | 1,003 passed, exit 0 | 258s |
| `full` | 68 | 1,817 | 1,815 passed + 1 skipped + 1 xfailed, 0 failures, exit 0 | 462s |

Every figure is larger than the Phase-2 close it follows (6/216/20s, 35/927/234s, 63/1,694/406s) except
the two wall times for the unchanged run-set contents, which moved with workstation load rather than with
the suite. The skip and the xfail are still the same two carried cases.

### Phase 4 — API and workbench

**Landed.** Twelve operations joined the two Phase-1 reads, so `api/routes/tasks.py` now carries the whole
manifest surface: one validation command, two run commands, six reads over persisted rows, one read of a
single task, and three human-only commands. The workbench renders them — a "Manifest execution" section in
the existing Overview tab and a per-task drill-down in the existing agent monitor. No new tab, no second
dashboard, no second agent monitor, and **no approve route**: §K says which file proves each of those.

| File | State | Holds |
| --- | --- | --- |
| `src/legalresearch/api/routes/tasks.py` | 2 ops → 14 | validate `:197`, run `:351`, resume `:385`, board `:229`, workers `:256`, blocked `:284`, artifacts `:307`, events `:327`, `{code}` `:414`, retry `:440`, cancel `:468`, release `:496`. `_refused:118` is the single place a service refusal becomes an HTTP status, `_signed:133` the single human gate, and `task_detail` is deliberately declared after every literal sibling because FastAPI matches in route order (`:426`). |
| `src/legalresearch/services/tasks.py` | extended | the shapes the routes answer with — `task_views:1325`, `blocked_views:1380`, `pool_view:1418`, `detail_view:1493` — and the commands behind the writes: `start_run:1557`, `resume_run:1587`, `retry_task:1616`, `cancel_task:1703`, `release_task:1774`. No handler imports a model, so a route cannot invent a state the scheduler would have to obey. |
| `src/legalresearch/api/routes/pipeline.py` | extended, not duplicated | `task_row()` now also emits `manifest_state` (the stored column when set, else `project()` of the existing `TaskStatus`) and the four `actual_*` counters. One row, both vocabularies: the 47-step monitor keeps reading `status`. |
| `src/legalresearch/llm/gateway.py` | +1 field | `_call_row:922` publishes `task` from `llm_calls.task_instance_id`, which turns the existing call log into a per-task spend report with no new table and no new join. |
| `frontend/src/api/client.ts` | +42 lines | `api.tasks` (`:396`) as a namespace on the one `api` object (`:252`) — fourteen helpers over the same fetch, error and actor-signing path. |
| `frontend/src/api/types.ts` | +401 lines | the manifest block: `ManifestTaskRow`, `TaskBudgetView` / `TaskBudgetCeilings`, the board, workers, blocked, detail, artifact and event shapes, each extending `Envelope` (`:183`). |
| `frontend/src/tabs/OverviewTab.tsx` | +841 lines | "Manifest execution" `:808` with `StateStrip:358`, `Refusal:388`, `TaskGraph:411`, `BudgetBars:565`, `ArtifactTable:591`, `TaskDetail:648` and the exported `ManifestExecution:781`; the declared-gaps panel `:1064` stays visible with no run at all. |
| `frontend/src/tabs/AgentsTab.tsx` | +252 lines | "What each manifest task spent" `:400` — pool ceilings against leases held, and the call log grouped by `task` (`usageByTask:240`, the column at `:617`). |
| `frontend/src/tabs/TaskMonitor.test.tsx` | new | 10 cases, including the one that proves the no-duplicate-monitor constraint by asserting the board renders no approve/reject/decide control and never calls `api.approvals.decide`. |
| `tests/test_task_api.py` | 11 new functions (28 collected) | the four self-guarantees: a read reads, a refusal is a refusal, visibility is not authority, a command stops at the row. |
| docs pins | re-measured | `README.md:107` → **322 operations over 286 paths**; `docs/charter/api-operations.json` regenerated (`git diff` shows exactly the 12 added routes, none removed); `docs/release/05_API_OPENAPI_REPORT.md` headline, README-pin chain and the `projects` segment count 130 → 142; `docs/API_CONVENTIONS.md` §3 `response_model` totals and the 404-rule drift note now cites the task routes. |

**Three places the plan and the code disagreed, and the smallest safe extension.**

1. **`GET …/tasks` was already someone else's path.** The plan named the board `GET …/tasks`; that route has
   served the agent monitor's task list from `api/routes/pipeline.py` for a long time. Moving it would break
   live callers, and shadowing it would put two answers behind one URL. So the board is
   `GET …/tasks/board` — the reason is written into `_BOARD_NOTE` at `api/routes/tasks.py:54-58` — and the
   pipeline rows were extended with the manifest fields instead of being reimplemented. One queue, one row
   per task, two questions asked of it.
2. **One active run per project is a schema constraint, not a preference.** `flow_run` carries the unique
   `(project_id, active_slot)` guard, so a manifest run and a directed-flow run cannot both hold the slot.
   `POST …/tasks/run` answers 409 `flow_run_active` (`services/tasks.py:411`, said in the route docstring at
   `routes/tasks.py:365`) rather than taking the slot from a run already
   in progress. Nothing about the guard was relaxed to make the manifest runnable.
3. **`resume` with no manifest run answers 404, not 200 `rejected`.** Reads may answer 200 with a rejection,
   because the refusal is the answer; `resume` is a write that names a run, and §3's rule is that *not found
   in this project* is a scope answer. `_NOT_FOUND` (`routes/tasks.py:48`) is the one list that decides which
   refusals mean "not here" (`gate_missing`, `no_manifest_run`, `task_not_in_manifest`, `task_not_planned`);
   everything else stays a 409 or 400 about state. The workbench treats the 404 as "nothing to resume yet"
   and shows the validate-and-plan panel instead.

**Two frontend defects the new tests found, both fixed in the product.**

- **Two exported `TaskRow` interfaces in one file.** TypeScript declaration merging silently unions
  same-named exported interfaces into a type requiring *both* sets of fields, so neither route's rows
  satisfied it and nothing complained until a fixture was rendered. The manifest's row is
  `ManifestTaskRow` now (`api/types.ts:2984`); the older name keeps meaning the 47-step runner's row, which
  shares only its English name with it. A scan of the whole file for duplicated exported names afterwards
  found none.
- **The money ceiling always read as undeclared.** `BudgetBars` gated every bar on
  `ceilings.declared.has(name)`, but `orchestration/manifest.py:373 BUDGET_COUNTERS` lists only the four
  counters precisely because their default of `0` cannot distinguish "fetches nothing" from "nobody said" —
  `cost_limit: null` already carries that distinction, so it is never in `declared`. A document that set a
  money limit was shown as having set none. The bar now keys off `typeof ceilings.cost_limit === "number"`
  (`OverviewTab.tsx:571`).

**Known limits, stated rather than smoothed over.**

- **The board reports a plan; it cannot make one.** With nothing planned yet, `board` renders an empty strip
  with the note that says so and `detail`/`blocked` answer `no_manifest_run`. Only `run` creates rows, and it
  refuses to re-plan while a worker holds a lease (`task_already_active`) so the board cannot describe one
  plan while a worker executes another.
- **Asked-for parallelism and enforced parallelism are both shown, and they differ.** `pool_view` returns the
  document's number and the platform's (the smaller), and the run command reports
  `worker_threads_live` for *this process* (`routes/tasks.py:374`), with a blunt note appended when it is
  zero — a queue nobody is driving looks exactly like a queue that is idle on purpose.
- **Per-task spend is only as complete as the gateway's stamp.** A call made without going through
  `llm/gateway.py` carries no `task_instance_id` and is listed as unattributed (`AgentsTab.tsx:434`) rather
  than dropped or folded into a task's total.
- **`release` hands work back; it cannot open a gate.** `release_task` refuses with `gate_undecided` (`:1806`)
  while the mapped approval is unsettled, and `retry_task` refuses a spent budget (`task_budget_exhausted`,
  `:1664`) because reopening a budget is a policy decision, not a retry. The UI mirrors that: the parked row
  says *needs a person* and offers no decision control.

**Tests executed.** `tests/test_task_api.py` — 28 cases over 25 functions (three parametrised pairs), the 11
new ones covering planning, the lease guard, the single-active-run refusal, resume's waiting report, a signed
command that still cannot walk an illegal edge (`retry` → `retry_not_allowed`, `release` → `task_not_parked`),
cancel taking its dependents with it while leaving an in-flight lease alone, the unknown-code 404, and the
detail/board/manifest agreement. Every read in the module is followed by
a re-count of every table, and nothing runs with `LRP_OFFLINE_MODE`: no provider is contacted. Frontend:
`npx vitest run` → **14 files / 54 tests** (was 13 / 44), `npx tsc -b` clean, `npm run build` clean.
`ruff check src tests scripts` clean; `scripts/check_architecture.py` reports 251 modules with no violations
— the `api→db` edge is still at its ceiling of 37, which is the point: the new router adds 12 operations and
zero storage imports.

**Phase 4 as closed, measured the same way Phases 1–3 were — one run-set per sequential
`pytest -m "not network"` invocation on an idle workstation, 2026-12-27.**

| Run-set | Modules | Collected | Result | Wall |
| --- | --- | --- | --- | --- |
| `smoke` | 6 | 216 | 216 passed, exit 0 | 23s |
| `critical` | 38 | 1,003 | 1,003 passed, exit 0 | 297s |
| `full` | 68 | 1,829 | 1,827 passed + 1 skipped + 1 xfailed, 0 failures, exit 0 | 530s |

Nothing moved tier: Phase 4 extended an existing module (`test_task_api.py`, declared in `full`) instead of
adding a backend module, so the module counts held at 6/38/68 while the collected total went 1,817 → 1,829 —
the twelve new API cases. The critical run-set is the same 38 modules and 1,003 tests Phase 3 closed with; its
wall time (258s → 297s) and smoke's (21s → 23s) moved with workstation load rather than contents. The fast
gate now covers 1,003 of 1,829 collected cases (55%) and 297s of 530s on the clock (56%), both unchanged from
the Phase-3 close: the fast tier did not grow, the slow one gained twelve cases. The same two carried cases are
still the skip and the xfail.

### Phase 5 — quality assurance (complete)

Phase 5 was the last phase that could discover anything, because it is the only one that runs the whole
graph at once. Phases 1–4 each substituted a layer: the scheduler's bookkeeping was watched with fake
handlers, the contracts were fed by hand, the authority rules were interrogated through the resolver, the
routes were driven over `TestClient` with the engine never started. Nothing had yet planned the shipped
document and *executed* it. So this phase added that module, and it found three real defects — all in the
product, none in the test's expectations.

**Landed files.**

- `tests/test_task_workflow_e2e.py` — new, 12 cases, declared in `full`. It plans
  `WF-RESEARCH-TO-PUBLICATION`, drains the compiled graph through `orchestration/engine.py` and
  `orchestration/flow_runner.py` on the platform's own eight handlers, decides the gate it parks on through
  `services/projects.decide_approval` as a named USER, releases it through `ts.release_task`, and reads the
  outcome back off stored rows. The substitution boundary is `providers/registry.py`'s adapter list only:
  three deterministic, free, keyless adapters. Offline mode is deliberately left **off** — it disables every
  adapter, so the fan-out, ingest and dedupe code would never have run and the proof would have been about
  nothing. `HttpGateway.get` and `requests.get`/`post` are tripwires that record and raise.
- `frontend/src/tabs/AgentTaskAttribution.test.tsx` — new, 5 cases over the existing agent monitor's
  "What each manifest task spent" panel: an unowned call stays listed as unattributed instead of vanishing,
  the groups' counts sum to the rows the endpoint returned, and "show calls" filters the call log the tab
  already has rather than opening a second surface.
- `src/legalresearch/services/task_artifacts.py` — defect 1 below.
- `src/legalresearch/services/tasks.py` — defects 2 and 3 below.
- `config/ci_suites.yaml` — the new module registered in exactly one tier, and every figure in its header
  re-measured rather than copied forward.

**Three defects the walkthrough found, all fixed in the product.**

1. **The artifact collector read a protocol key the protocol never writes.**
   `services/task_artifacts.py:_field_text` took `field["text"]`, but `planning/protocol.py:_field` writes
   `{"label", "value", "basis", "state", "why_empty"}`. Every protocol-derived field therefore arrived empty,
   so TASK-001's contract reported a `search_strategy` missing screening criteria the project actually had.
   The same helper also collapsed newlines, which fused a bullet list of screening criteria into one
   unparseable line; the contract wants a list. It now reads `value` (with `text` kept as a secondary key for
   hand-written rows) and preserves line structure.
2. **A completed step could never release its dependants.** `services/tasks.py:dependency_ready` required the
   dependency's `required_output` to be a key of its `output_payload`. No shipped handler emits its artifact
   type as a payload key — the eight in `orchestration/handlers.py` return their own summary keys, and
   `orchestration/contract.py:artifact_body` exists precisely because the whole payload *is* the body. So the
   scheduler asked for a shape that only a synthetic test produced, and a step with a satisfied contract still
   blocked its dependant forever. Fixed with `_produced()`: the output is held if the payload names it **or** if
   the completion settlement wrote a byte-bearing `export_artifacts` row for it (`byte_count > 0`, because a
   zero-byte artifact is a placeholder, not a document). The distinction the existing test
   `test_a_completed_dependency_without_its_declared_output_does_not_unlock_the_dependant` pins had to survive
   the fix, and it is the reason the empty-payload case is refused *before* the artifact lookup: a handler that
   returned nothing never made the output, whereas a handler that returned a document whose fields do not hold
   up made it and is judged by `validate_contract` instead.
3. **The audit trail disagreed with the scheduler.** `_record_events` emitted `task.validation_failed` with
   `policy_decision = "refused: …"` whenever `ok` was false — including the case where the manifest had
   *declared* the shortfall in advance and `pass_to_dependents` was true, so the graph had continued. Worse,
   that path's `blocking_reasons` is empty, so the line read `refused: no reason recorded` about work the
   platform carried forward. `domain/task_events.POLICY_VERDICTS` already had the right verdict for it —
   `deferred`, until this fix reachable only through `HOP_VERDICT["retry_wait"]`, so a declared gap was the one
   case the vocabulary could describe and nothing emitted — and the contract report already carried the sentence
   in its `note`. The emission is three-way now: `allowed` for a body that holds everything declared, `deferred`
   for a declared gap carried on, `refused` for one that stops the graph. Nothing outside the existing vocabulary
   was minted.

None of the three was reachable by reading the code: each is a disagreement between two components that are
individually self-consistent, which is what an end-to-end module is for. No assertion was weakened, skipped or
deleted anywhere in the phase, and no existing test file was edited to accommodate the fixes — the three rules
those files already pin (dependency readiness in `test_task_execution.py`, the event vocabulary in
`test_task_events.py`, artifact collection in `test_task_artifacts.py`) stayed green while the product moved to
meet them, which is the check that the fixes corrected the behaviour rather than redefined it.

**Tests executed.** `tests/test_task_workflow_e2e.py` — 12 cases, exit 0 in 4s on its own (a module-scoped
fixture walks the graph once and freezes the outcome, so the twelve assertions cost one execution between
them). What they hold: eight task rows and one ready task at plan time; only the provider layer replaced
(enabled adapters are the three stubs, none of them paid, every handler's `__module__` still
`legalresearch.orchestration.handlers`); TASK-001/002 completed on the handlers' own payloads with real source
rows ingested and four queue items processed in total; one `export_artifacts` row per completed step with a
64-hex digest, `storage = "checkpoint"` and provenance pointing at the owning task; TASK-002's clean contract
(`ok` and `pass_to_dependents` both true) against TASK-001's declared shortfall (`ok` false, one missing field,
excused by the manifest's own not-emitted list); the gate parking TASK-003, one decision by a named person
recorded as `decided_by_kind = "USER"`, and the same queue row claimed a second time after release; the empty
register refused with all seven of its fields blocking and none excused; TASK-004 never handed a queue row and
the run ending `FAILED` naming it; TASK-005..008 still waiting on their *own* declared gates, with only two
approval records ever raised; zero gateway calls, zero wire calls, zero `llm_calls`, zero `api_usage`, zero
cost rows and ₹0 spent; the deferred/refused verdicts on their right tasks with non-empty reasons; and every
task-bearing event carrying `event_id`, an `actor_type` from the domain's set, a verdict from
`POLICY_VERDICTS`, the declared role in `detail_json["manifest_role"]`, and an `agent_role` that is filled
**only** where a registered agent actually ran — TASK-003's is `indian_legal_research` with a 12-hex content
digest, TASK-001's is empty because no agent ran there.

The suites covering the same ground, re-run after the three fixes, unchanged and green: `test_task_events`,
`test_task_artifacts`, `test_task_execution`, `test_task_gates` — 56 cases, exit 0. Frontend:
`npm run typecheck` clean, `npx vitest run` → **15 files / 59 tests** (was 14 / 54), `npm run build` clean.
`ruff check src tests scripts` clean; `scripts/check_architecture.py` reports 251 modules with no violations —
this phase added no import on any ratcheted edge, since the new module is a test and the fixes are two
existing functions in `services/`.

**Phase 5 as closed, measured the same way Phases 1–4 were — one run-set per sequential
`pytest -m "not network"` invocation on an idle workstation, 2026-12-27.**

| Run-set | Modules | Collected | Result | Wall |
| --- | --- | --- | --- | --- |
| `smoke` | 6 | 216 | 216 passed, exit 0 | 17s |
| `critical` | 38 | 1,003 | 1,003 passed, exit 0 | 223s |
| `full` | 69 | 1,841 | 1,839 passed + 1 skipped + 1 xfailed, 0 failures, exit 0 | 402s |

One module moved tier in the whole phase, into `full`: `test_task_workflow_e2e.py`. So `smoke` (6) and
`critical` (38) hold their contents exactly — the same 216 and 1,003 cases Phase 4 closed with — and the
release-blocking gate did not have to carry a whole-graph walk. The fast tier covers 1,003 of 1,841 collected
cases (54%) and 223s of 402s on the clock (55%, continuing the chain 46 → 59 → 58 → 57 → 58 → 56 → 56 → 55).

**A measurement caveat that belongs in the record.** The identical three run-sets timed 23s / 312s / 410s
when a frontend test run shared the machine with them and 17s / 223s / 402s when nothing else did, and the
ratio is the thing that moves: 76% under load versus 55% idle. Every wall time quoted in this repository and
in `config/ci_suites.yaml` is an idle-workstation figure for exactly that reason, and the registry now says so
in its header instead of presenting a number without its conditions.

**Known limits after Phase 5, stated rather than smoothed over.**

- **The walkthrough stops, and that is the finding.** TASK-001, TASK-002 and TASK-003 complete; TASK-004
  through TASK-008 stay `blocked`, and the run ends `FAILED` naming TASK-004. The cause is upstream and
  honest: TASK-003's legal-authority register is empty because no legal-publisher adapter is configured, and
  its contract refuses to pass an empty register on. Seeding sample authorities would have converted a true
  stop into a fabricated pass, which the directive forbids, so the module asserts the stop instead of the
  finish. The graph reaches a human gate, is released by a named person, and then refuses; it does not
  produce a manuscript.
- **37 declared capability gaps travel with the plan.** `plan_run` reports them (`gaps: 37` measured on the
  fixed code, 2026-12-27) and the board prints them. They are the resolver's arithmetic over §L, which
  resolves the manifest's 33 requested tools as **3 with no backing at all**
  (`authorised_legal_database_search`, `manuscript_diff`, `thesis_repository_search`), **6 adapter-only**
  searches that stay `available` in the table and are demoted to `gated` at read time by
  `ToolCapability.view(settings)` when their adapter is not enabled, **7 gated** behind a consequential human
  verdict or a money-adjacent fan-out, and **23 available** against a local service. With this environment's
  live registry the measured split is 22 / 8 / 3. §L corrected the earlier working estimate of "seven
  unbacked" — that figure was written before `research_tools/registry.py` was read — and the plan's Phase-1
  text still carries it, so §L is the number to quote. Nothing is ever promoted: the resolver may narrow a
  request, never satisfy one. TASK-001's carried-forward `concepts` shortfall is one of the 37, not a defect.
- **Two of the sixteen declared event names have no emission point.** `task.tool_requested` and
  `task.tool_completed` are in the manifest's `observability.emit_events` list and in
  `domain/task_events.TASK_EVENTS`, but nothing in this build makes a tool call the way that pair would
  describe — there is no tool transport. They stay declared-and-unemitted rather than being written from a
  code path that would have to invent their payload.
- **Attribution is only as complete as the gateway's stamp.** A model call that does not pass through
  `llm/gateway.py` carries no `task_instance_id` and lands in the unattributed group. The frontend test proves
  that group is rendered rather than dropped; it cannot prove that every future call site stamps its rows.
- **The walkthrough is one execution of one graph on one project.** It pins behaviour at the default settings
  (`llm_backend = "none"`, paid APIs off). With a model configured, the deterministic agents' outputs change
  and TASK-006..008 would have different contract verdicts; the module would then need its expectations
  revisited, not its assertions relaxed.

**Hosted CI verdict after Phase 5 (2026-12-27).** The directive asked for the two current CI failures to be
fixed, and the first real runner executions are what show whether they are. Five runs on
`ubuntu-latest` / Python 3.11.18, all read from the runner's own job logs and tabulated in
`docs/release/19_CONTINUOUS_INTEGRATION.md` §6.1:

| Run | Ref | Red jobs |
| --- | --- | --- |
| `52090229938` | push `main` @ `600b2ff` | `critical-guard`, `backend-full`, `affected-cross-module`, `evidence` |
| `52156468416` | push this branch @ `9096933` | `backend-full`, `affected-cross-module`, `evidence` |
| `52156516486` | PR #1 @ `9096933` | `backend-full`, `affected-cross-module`, `evidence` |
| `52158573854` | PR #1 @ `beced7e` | none |
| `52158569082` | push this branch @ `beced7e` | none |

`backend-full` on `main` collected **1,500 tests: 1,493 passed, 1 xfailed, 6 failed**, and those six are two
defects: the `taskkill` case in `tests/test_run_queue.py`, and five cases in `tests/test_local_ai.py` that
need a dotenv file a runner does not have. On this branch's head the kill case is gone — **`critical-guard`
is green on Linux**, which is the runner-side proof that Phase 0's `proc.kill()` replacement produces the
same ungraceful death on POSIX that the test was written to require, with none of its assertions altered.

The five that remain are the incomplete half of Phase 0, and they failed for two reasons the local run could
not see: `tests/conftest.py` deleted every `LRP_*` variable before test modules import, so it deleted
`LRP_TEST_ENV_FILE` — a pointer, not a setting — and `ENV_FILE` fell back to `PosixPath(…/.env)`, giving
`where False = exists()`; and `scripts/check_local_ai.py` accepts no dotenv-path argument, so the two cases
that spawn it handed the child process nothing, it printed `settings source: no .env file — defaults` and
`[FAIL] LRP_LLM_BACKEND='none'`, and the test's `assert 2 == 0` fired. The fixes are two lines of intent, no
relaxation: `conftest.py` keeps `LRP_RUN_NETWORK` and `LRP_TEST_ENV_FILE` out of the strip (with the reason
in a comment, because the next reader will ask why one variable is special), and `tests/test_local_ai.py`
gains `_script_env(stub)`, which reads the *resolved* `ENV_FILE` and passes those values to the child through
its environment — the other source every setting is addressed by, and the one pydantic-settings ranks above
the dotenv file. The file a developer points at locally and the file CI points at are now treated identically
in-process and in the spawned checker.

Verified locally before pushing, both ways round: `tests/test_local_ai.py` is **58 cases, exit 0** with
`LRP_TEST_ENV_FILE=config/test_local_ai.env`, and **58 cases, exit 0** without it against the operator's own
`.env`; `ruff check src tests scripts` clean, `scripts/check_architecture.py` 251 modules no violations,
`scripts/check_ci_suites.py` 69 modules each owned once, tiers still smoke 6 / critical 38 / full 69.

The result, `beced7e`, is **green on all eight jobs on both of its runs** (`52158573854` for the pull
request, `52158569082` for the push), with the runner's own counts — smoke 216, critical 1,003, full
1,840 passed + 1 xfailed, frontend 59 tests over 15 files — matching this workstation's collection exactly
apart from the one Windows symlink skip that Linux actually runs. So "full CI green" is now a runner log
rather than a local claim, and the only red CI left in the repository was `main` itself, which stayed red
until a human merged pull request #1 — that merge happened on 2026-12-28 as `73a24f5`, and the run it
triggered is green on all eight jobs (`19_CONTINUOUS_INTEGRATION.md` §6.1). Nothing in this phase skips, marks `xfail`, or narrows an assertion to get
there; the `network` marker stays opt-in and `tests/test_offline_guard.py` stays the real offline proof. The
markdown-only commit that follows it re-runs `tests/test_truthful_claims.py`, `tests/test_ci_suites.py` and
the whole smoke tier locally, all exit 0, because a release document that contradicts the runner is the exact
defect `test_truthful_claims.py` exists to catch.

**What the runs after `beced7e` look like, and why they are not regressions.** `ci.yml:31-33` sets
`concurrency.group: ci-${{ github.ref }}` with `cancel-in-progress: true`, so pushing the next commit aborts
the run still in flight on the same ref. Four runs of 2026-12-27 were stopped that way — `52159566534` and
`52159561489` at `760d62c`, `52159985623` and `52159979098` at `8c06363`, all markdown-only — and in each one
`evidence` printed **failure** while several of its siblings printed *cancelled*. That is the aggregator
behaving as specified: §6 of `docs/release/19_CONTINUOUS_INTEGRATION.md` makes `evidence` fail when a
mandatory job did not pass, and a job that was cancelled did not pass. A reader of the Actions tab will
therefore see red on this branch below `beced7e` that means "superseded", not "broken"; the full per-job
table is in §6.1 of that file. `52160214855` and `52160210547` — the pull-request and push runs of `e29f346`,
markdown-only like the two above it — close the sequence green on all eight jobs, and every test-affecting
line of the branch has been green on the runner since `beced7e`. A commit carrying this paragraph runs after
them and is not described here; if its own run shows the cancelled-then-`evidence`-red pattern above, that is
the concurrency group, not the suite.

## The readiness check, 2026-12-28: the question was asked of the running app, not of the suite

"Is the build ready to use as per requirements" is not answerable from a green Checks tab, so it was put to the
application. Everything below ran against a **scratch database** (`build/ready-check/lrp.db`, gitignored, created
for this); `data/lexresearch.db` was never opened, and no gate, spend, submission or email action was performed.

**A clean install boots and migrates.** `migrate()` took an empty file 0→16 and reported "additive only; nothing
was dropped, renamed or truncated", with all seven additive columns present on a brand-new database — the same
columns an existing one gets through the repair step, which is the proof that no operator has to rebuild anything.
`serve web --host 127.0.0.1 --port 8123 --headless` came up serving the current built client (single origin,
`frontend/dist`), and `/api/v1/health` said `version 1.3.0`, `offline_mode: true`, `allow_paid_apis: false`,
`reason_when_blocked: "LRP_OFFLINE_MODE is set"`.

**The manifest executes on that install, with nothing configured.** Project `READY-CHK` compiled the shipped
document (8 tasks, 5 gates, 12 platform states, 6 pools) and `POST …/tasks/run` reported that **1 of 8 declared
tasks can start now** with `worker_threads_live: 4`. Afterwards the rows say what happened: `TASK-001`
COMPLETED on 1 attempt at cost 0.0 with 0 model calls, five distinct agents resolved onto their task rows,
**1 `export_artifacts` row** (`artifact_type=search_strategy`, sha256 `cdad8732…`, 3,077 bytes,
`storage=checkpoint`, `ref=checkpoints:1:v1`, `generated_by=manifest:TASK-001:S06-search-plan`), 1 `checkpoints`
row, 10 `run_events` each with a UUID `event_id` and a narrated `policy_decision` — including *"refused: no value
for target_sources, inclusion_criteria, exclusion_criteria; declared check(s) failed: schema_validation"* and
*"allowed: task_completed; its artifact failed the output contract … so its dependents stay blocked"* — and
`llm_calls` 0 / `api_usage` 0. The refusal to let a thin artifact propagate is the feature, not a failure: the
platform had no source adapters to ask, so it said so and stopped.

**Governance held at the HTTP boundary.** A machine-signed `release`, `retry` and `cancel` each returned 403
`human_actor_required`; an unknown key in a body returned 422 rather than being ignored.

**The browser is where the defect lived.** `OverviewTab` → *Manifest execution* rendered the 12-state board, the
10-edge dependency graph, the blocked list with the act that would move each task, the five gates marked NEEDS A
PERSON, all 37 declared gaps, and a per-task drill-down whose event stream and three human-only commands came up
disabled with "needs a named human actor" while the header actor was `unnamed human`. One panel was wrong: the
artifact table showed `HTTP 422 invalid_request` instead of the artifact that existed, because
`frontend/src/tabs/OverviewTab.tsx` asked `/tasks/artifacts` for `limit: 120` while the route declares
`le=task_artifacts.ROW_LIMIT` (60). The client was asking for a page the API is written to refuse.

That class of defect is invisible to both suites by construction: the Python tests hold the *route* to its
contract, the vitest tests *mock* the helper, and the two only meet in a browser. So the fix is not only the call
(`api.tasks.artifacts(ident)`, which takes the server's own page) but a guard in `tests/test_task_api.py` that
reads the `maximum` of every `limit` parameter out of the app's published OpenAPI schema, reads every literal
`limit:` the frontend passes to an `api.tasks.*` helper out of the source, and refuses the mismatch. It was
confirmed to catch the bug: with `limit: 120` restored the new case fails with
`OverviewTab.tsx: api.tasks.artifacts asks limit=120, the route accepts at most 60`; with the fix it passes. After
it, the panel reads "1 on record", `search_strategy`, `contract miss`, `blocked downstream`, and the drill-down
shows the same row under "ARTIFACTS THIS TASK PRODUCED". Nothing about the route's contract was widened to
accommodate the client.

**Then a real model call ran, for free.** With the same scratch file and the backend pointed at the operator's
local `ollama` (`LRP_LLM_BACKEND=ollama`, `qwen2.5:7b-instruct`, offline mode off, paid APIs still off),
`GET /api/v1/system/model` answered `status: reachable`, `configured_present: true`, `inference_possible: true`
— from the runtime, not from a settings file. `POST /api/v1/projects/READY-CHK/agents/research_director/run`
returned `LLM_ENRICHED` with `origin: AI_INFERENCE` and no fallback, and `llm_calls` holds both attempts: the
first as `BAD_JSON` ("model reply was not parsable JSON; retrying once"), the second as `OK` — 1,100 tokens in,
373 out, 4,263 prompt chars, 1,692 output chars, 241,682 ms, **`cost_inr` 0.0**. `api_usage` and `cost_ledger`
remained at **zero rows**, because nothing outside the machine was contacted. The agent monitor's new panel
reported them honestly as *unattributed* ("a roster run or a pipeline step spends too") rather than folding them
into a task that did not make them, and the header chip moved from `local AI not tested` to `local AI ready`.

**Re-measured after the change**, one run-set per sequential `pytest -m "not network"` invocation on an
otherwise idle workstation, 2026-12-28: `smoke` 6 modules / **216 passed** / exit 0; `critical` 38 modules /
**1,003 passed** / exit 0 (both tiers untouched — the new case went into a `full`-tier module); `full` 69
modules / **1,842 collected = 1,840 passed + 1 skipped + 1 xfailed** / 0 failures / exit 0 / **416s**. Frontend:
`npm run typecheck` clean, `npx vitest run` → **15 files / 59 tests**, `npm run build` clean; `ruff check src
tests scripts` clean; `check_architecture.py` 251 modules, no violations; `check_ci_suites.py` 69 modules each
owned once. The fast tier now covers 1,003 of 1,842 collected cases (54%) and 223s of 416s (54%).

**The runner repeated it, and one event of it did not.** The head carrying this work, `38f412b`, ran on
`ubuntu-latest` for both of its events. The pull-request run (`52230132945`) is green on all eight jobs with
its own numbers — smoke 216 in 17.0s, critical 1,003 in 165.0s, **1,841 passed + 1 xfailed** in 215.5s,
frontend 59 over 15 files — so the guard added above is a passing case on Linux, and the missing 1,842nd
local case is the Windows symlink skip, as §19 predicts. The push run of the *same commit*
(`52230128272`) failed one vitest case, `EnvironmentConfiguration.test.tsx > validates a candidate value
without writing it`, and `evidence` failed correctly because a mandatory job did not pass. The runner's
received value tells the story: the outgoing call carried `"false"`, the setting's stored value, not the
`"true"` the test had just selected — the click was handled before React committed the edit. Neither the
page nor the test is touched by this branch (both come from `ef4a647` and are identical on `main`), and it
does not reproduce here: 12 runs of the file alone, 5 of the whole suite, 6 more with two full suites
competing for the CPU, 23 green. The component offers no hook to wait on — the card keeps the edit in
`draft` and renders no visible echo of `dirty` — so making the case deterministic needs a product change,
not a longer timeout, and it is recorded as a limitation (`17_KNOWN_LIMITATIONS.md` item 18) instead of
being retried, skipped or narrowed. Both events of the commit that wrote this sentence ran the case green —
which is the shape of an intermittent, and the reason the red row stays in §6.1 rather than being quietly
re-run out of the record. This is the sharpest illustration of the distinction this whole
readiness check rests on: a red job is evidence about a test, and only a red job *about the feature* would
be evidence about the feature.

**What this does not license anyone to claim.** No manuscript was produced: TASK-002 and TASK-003 need source
adapters that this installation has no keys for, TASK-004..008 stay `blocked`, and the 37 declared gaps stay on
the board. `config/release_gates.json` still records all five gates `PENDING` with `reviewer: null`, so the formal
verdict in §21 of the dossier remains `BLOCKED` — that is a human decision this branch is built to refuse to make.
A developer can take the branch head, run `migrate` and `serve web`, enable a local model, and watch a declared
workflow execute with real persisted state and ₹0 spent. They cannot, through anything in this branch, publish
anything.
