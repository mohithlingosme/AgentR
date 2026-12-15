# System architecture

LexResearch AI is one Python package with a small number of layers that point inward: interfaces call
services, services call the engine and the domain, and only the domain knows what a claim or a
rupee *means*. There is no message queue, no microservice, no external datastore: this is a
research workstation tool, and the design keeps the state in one SQLite file a researcher can
copy, inspect and keep.

```
 install_and_launch.ps1 · scripts/check_local_ai.py
        │
 frontend/ (React, 17 tabs)  api/ (FastAPI, /api/v1, 147 ops)  ui/ (Streamlit, 13 tabs)  cli.py
        └───────────┬───────────────────┬──────────────────────────┘
                    │  deps.py: one session per request, actors, redaction, refusals
        ┌───────────▼───────────────┐   │
        │ orchestration/            │◄──┘
        │  workflow.py  47 steps    │      the plan: stages, kinds, gates, dependencies
        │  engine.py    checkpoints │      the runner: retries, cost precheck, approvals, durability
        │  handlers.py  per-step    │      the effects: what each step actually does
        └───────────┬───────────────┘
     ┌──────────────┼────────────────┬───────────────┬──────────────┐
     ▼              ▼                ▼               ▼              ▼
 services/       providers/        evidence/       manuscript/    journals/
 projects        http gateway      ledger          mdparse/       discovery
 ingest          21 adapters       originality     assemble       legitimacy
 discovery       legal/*           citations       posture        package
 documents       llm/ (gateway     claim_evidence  export         (never submit)
 screening        + 12 agents)
     └──────────────┴────────────────┴───────────────┴──────────────┘
                     domain/ · db/ · cost/ · dedup/ · extraction/ · taxonomy/
                     enums, normalisation, time  |  53 tables + FTS5  |  budget
```

## Modules

| Package | Responsibility | What it must never do |
|---|---|---|
| `domain/` | enums (16 value vocabularies), normalisation, DOI/ISBN validation, time | touch the database or the network |
| `db/` | `Base`, engine/session factories, SQLite pragmas, FTS5 sync, 53 tables across 6 model modules | drop or rewrite a table (`init_schema` is additive) |
| `config.py` | one `LRP_`-prefixed settings object, `.env`, path creation | hold a credential value as a default |
| `providers/` | `base.py` contract + 21 adapters + `http.py` gateway | send a request that can incur a charge |
| `services/` | projects, ingest, discovery rounds, screening, documents/uploads, exports | mark anything verified on a machine's say-so |
| `dedup/` | fingerprints, DOI/title/bibliographic matching, merge preview | auto-merge a near-duplicate without a human |
| `extraction/` | PDF/DOCX/TXT/CSV/RIS/BibTeX parsing, chunks with verbatim offsets | invent a page number DOCX cannot give |
| `legal/` | authorities, provisions, in-force state, case analysis, comparative depth | treat a snippet as verified law |
| `evidence/` | claim↔source mapping, pinpoints, quote verification, gaps | let `VERIFIED` arrive without a person |
| `citation/` | citation parsing, resolution against held records, integrity report | fabricate a reference for an unresolved marker |
| `manuscript/` | assembly from sections, OSCOLA/APA formatting, exports, originality assessment, posture | certify originality |
| `journals/` | venue records, legitimacy checks, shortlist, submission package | submit, email an editor, or pay |
| `cost/` | the budget controller and ledger: estimate → commit → spend | let a paid call proceed unapproved |
| `llm/` | backend gateway (none / ollama / openai_compatible) + the 12-agent roster | receive manuscript text without approval |
| `orchestration/` | the workflow definition, the engine, the handlers | lose a completed step when the process dies |
| `frontend/`, `api/`, `ui/`, `cli.py`, `samples/` | the ways in | differ from each other about what is true |

## The four things the architecture is actually for

### 1. Provenance survives every hop

`ResearchSource` holds one normalised record and its retrieval facts (`retrieved_from`,
`retrieval_access`, `verification_status`). `Document`/`DocumentChunk` hold captured text with
character offsets, and `extraction.verify_verbatim()` proves a chunk really is a slice of the
full text. `ClaimEvidence` joins a claim to a source with a pinpoint (`para 4.2`, `s. 114-A`) and
the quote, and `evidence.verify_quote` re-checks that quote against the stored text. A manuscript
section carries the claim codes it asserts, so an argument can be walked back to the paragraph it
came from — which is what a reviewer asks for.

The status never improves on its own. `verification_status` starts at `NOT_VERIFIED` and only
`USER`-signed calls move it, and a claim cannot become `VERIFIED` unless an evidence row with
captured text exists. Machine-derived text keeps `provenance = AI_EXTRACTION` and is labelled as
such in the UI, the exports and the API.

### 2. Money is a gate, not a report

Every outbound request goes through `providers/http.py`, and every step that can spend goes
through `cost/ledger.CostController.precheck()` *before* the request:

```
ESTIMATE  →  request sent  →  COMMIT/SPEND      (or REFUND / REVERSAL when it fails)
```

The controller refuses when the project ceiling would be crossed, when the paid-API allowance is
zero, when a single call exceeds `LRP_MAX_SINGLE_PAID_CALL_INR`, or when `LRP_ALLOW_PAID_APIS`
is off — which it is by default, alongside a per-project paid allowance of INR 0. A refusal is
still a fact worth keeping: it is written to `api_usage` with `blocked=True` and a reason naming
the control, so "we did not spend because X" is auditable rather than inferred from silence.
Committed (not merely settled) spend counts against the remaining budget, which is what makes
two parallel steps unable to each assume the money is theirs.

### 3. The workflow is resumable because steps are transactions

`orchestration/engine.py` materialises the 47 `Step` definitions into `research_tasks` rows, each
with a status, attempt count, idempotency key, input/output payload and error history. A step is
the durability unit: on completion, failure, park-at-gate or cost-block the engine calls
`_settle(task)`, which mirrors the outcome into the project's pipeline snapshot and **commits**.
So:

- a crash after S07 resumes at S08, not at S01 (verified: `cli resume`, `POST /pipeline/resume`);
- a step that fails 3 times records three attempts with distinct error entries and lands `FAILED`;
- a step waiting on a gate is parked, not skipped, and the reason names the gate;
- long fetches (discovery rounds) checkpoint their progress *inside* the step, so a half-finished
  round continues with the queries it had not tried.

`run_pipeline(...)` returns a summary with per-step rows, and `recorded_states()` merges the task
rows (the authority on status) with the handler mirrors (the authority on what a step found) so no
interface has to guess.

### 4. Refusals are part of the design, not error handling

`StepHalt`/`ApprovalRequired`/`VerificationDenied`/`BudgetExceeded` and their API equivalents are
first-class outcomes: a refusal writes an audit row, returns a machine-readable code, and leaves
the data unchanged. That is why the guarantees in `api/deps.py` are assertable:

| Guard | Mechanism | Where it is enforced |
|---|---|---|
| Human only verifies | `actor_kind == "USER"` required, machine names pattern-matched away | `evidence/ledger.py`, `legal/statutes.py`, `api/deps.py` |
| No submission | the submit routes return 409 `submission_not_automated`; no client exists for any journal portal | `api/routes/journals.py`, `journals/` |
| No payment | no payment import anywhere; `MAKE_PAYMENT` gate is a decision record only | `cost/ledger.py`, workflow A08 |
| Paid calls off | three switches must agree: global, project allowance, per-project approval | `cost/ledger.py`, `api/routes/costs.py` |
| No invented citations | resolution only against stored records; unresolved stays reported | `citation/integrity.py` |
| No originality certificate | the report type has no certificate field; the sentence is generated | `manuscript/originality.py` |
| No silent claim change | status transitions are explicit calls, never a side effect of an edit | `services/ingest.py`, `evidence/ledger.py` |
| Destructive ops avoided | `init_schema` additive; one DELETE endpoint; confirmation string required | `db/base.py`, `api/routes/projects.py` |
| Secrets stay secret | env-only, redaction in responses and audit, URL masking before logging | `config.py`, `api/deps.py`, `providers/http.py` |

## Data model, in the way you actually walk it

`research_projects` is the root; every table has `project_id` or hangs off something that does.
Around it: `research_questions` → `extracted_claims` → `claim_evidence` → `research_sources`
→ `academic_papers` / `legal_authorities` → `statutory_provisions`, `cases`,
`comparative_analyses`; `manuscript_versions` → `manuscript_sections` (carrying claim codes);
`literature_themes` with a self-parent for sub-themes; `citation_graph` edges that may or may not
be resolved; `journals` → `publication_submissions`; `workflow_runs` → `research_tasks` →
`checkpoint_records`; `cost_ledger` → `api_usage` → `llm_calls`; `approval_records`,
`project_decisions`, `writing_samples`, `audit_logs`.

Four constraints earn their keep because they encode the brief rather than normalising data:
`uq_document_chunk_ordinal` (a chunk position means something), one `academic_paper` and one
`legal_authority` per source, `claim_evidence` unique per (claim, source, pinpoint), and cost
`entry_code` unique per project. `audit_logs` is deliberately **not** cascade-deleted, so the
trail outlives the rows it described. Foreign keys are enabled per connection (`PRAGMA
foreign_keys=ON`), which is why delete-order bugs are caught by tests instead of by readers.

## Concurrency, and what is honestly not solved

- SQLite in WAL mode: many readers, one writer. The engine commits at step boundaries; the API
  audit writer retries briefly when the route's own transaction is still closing.
- `check_same_thread=False` plus per-request sessions lets Streamlit's threads and Uvicorn share
  the engine. A second *writing* process will see `database is locked`: this platform is
  single-workstation by design, not a multi-tenant service.
- No background worker: a long discovery round runs inside the request or CLI call that started
  it, which is why it checkpoints rather than needing a queue.
- No authentication beyond an optional `X-API-Key` (`LRP_API_REQUIRE_KEY`), because there is no
  identity provider on a laptop. Actor names are self-declared and *recorded as declared* — which
  is what makes the human-only guards meaningful rather than decorative: the audit trail says who
  claimed to be human.

## Extensions, and the seam they should use

| Want | Add | Touch |
|---|---|---|
| Another literature source | a `ProviderAdapter` subclass in `providers/` | `providers/registry.py` (and its paid flag must stay false) |
| Another official legal source | a module under `providers/legal/` following `_common.py`'s documented-adapter contract | `registry.py`, `test_providers_legal_2.py` |
| A different model provider | `llm/backends.py` | the gateway's approval check stays in front of it |
| A new workflow step | `workflow.py` `_step(...)` + a handler in `handlers.py` | `build_workflow()` only; the engine needs no change |
| A new export format | `manuscript/export.py` | `services/exports.py` and the Publication tab |
| Another UI surface | a `tab_*.py` | `ui/workspace.py`'s ordered tab list — and keep machine-derived text labelled |

The rule for every one of them: a new capability states its limits. An adapter that cannot reach
a site returns `BLOCKED`/`METADATA_ONLY` with the reason, a step that needs a model records that
it was skipped, and a gate that a person has not decided stays open.
