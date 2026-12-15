# 22 — Database Migration Plan

**Policy:** additive only. Every statement is `CREATE TABLE`, `CREATE INDEX`, `CREATE UNIQUE INDEX` or `ALTER TABLE … ADD COLUMN`. Nothing is dropped, renamed, retyped or truncated. The guard that enforces this is real, not conventional: [migrations.py:27-66](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/migrations.py#L27-L66).

---

## 1. Current state (verified)

| Item | Evidence | Value |
|---|---|---|
| Engine | `db/base.py` | SQLite, WAL, FTS5 optional |
| Ledger | [migrations.py:261-273](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/migrations.py#L261-L273) | versions 1–4: baseline, planning tables, FTS, column/index sync |
| Apply | [migrations.py:336-370](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/migrations.py#L336-L370) | pending steps, then `repair()`, then re-plan |
| Drift | [migrations.py:276-307](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/migrations.py#L276-L307) | missing tables/columns/indexes reported; repair recreates empty tables |
| Checksums | `Migration.checksum()` SHA-1 of name+summary | edited step → `modified_steps`, never silently re-run |
| Startup | [app.py:326-330](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/app.py#L326-L330) | schema ensure, flow recovery |
| Declared tables | `Base.metadata` | 42 |
| Runtime tables | SQLite incl. FTS shadow tables | ~57 |

Model groups: core (users, projects, questions, tasks, approvals, workflow runs, checkpoints, audit, usage, cost, LLM calls), sources (sources, papers, citations, documents, chunks, search logs, themes), legal (authorities, provisions, cases, comparative), evidence (claims, evidence links, gaps, originality), flow, plan (topics, protocol, scheduled jobs, ledger), output (manuscripts, reviews, journals, submissions, writing samples), CFP.

**Important:** the database holds research records. Any migration design that requires a table rebuild is out of scope for this release. SQLite `ALTER TABLE` supports `ADD COLUMN`; everything else is expressed as a new table.

---

## 2. Additive changes required by the target architecture

### 2.1 Version 5 — durable queue

```sql
CREATE TABLE run_queue (
  id                INTEGER PRIMARY KEY,
  project_id        INTEGER NOT NULL,
  flow_run_id       INTEGER,
  workflow_run_id   INTEGER,
  step_code         TEXT    NOT NULL,
  state             TEXT    NOT NULL DEFAULT 'queued',
  outcome           TEXT    NOT NULL DEFAULT '',
  priority          INTEGER NOT NULL DEFAULT 0,
  available_at      REAL    NOT NULL DEFAULT 0,
  owner             TEXT,
  lease_until       REAL,
  heartbeat_at      REAL,
  attempt           INTEGER NOT NULL DEFAULT 0,
  idempotency_key   TEXT    NOT NULL,
  payload_json      TEXT    NOT NULL DEFAULT '{}',
  last_error        TEXT    NOT NULL DEFAULT '',
  created_at        REAL    NOT NULL,
  updated_at        REAL    NOT NULL
);

CREATE INDEX ix_run_queue_ready ON run_queue(state, available_at, priority);
CREATE INDEX ix_run_queue_project ON run_queue(project_id, state);
CREATE UNIQUE INDEX ux_run_queue_active_idem
  ON run_queue(idempotency_key) WHERE state IN ('queued', 'claimed');
```

Foreign keys are deliberately omitted: `run_queue` may reference a flow or workflow run, and a single nullable pair complicates SQLite FK semantics. The application validates ownership and deletes/archives queue rows with the run. If an FK is preferred, use `ON DELETE CASCADE` for both and accept that queue history dies with the run; either choice must be documented and tested.

`state` values: `queued`, `claimed`, `done`, `failed`, `cancelled`. No other vocabulary.

### 2.2 Version 5 — run event stream

```sql
CREATE TABLE run_events (
  id          INTEGER PRIMARY KEY,
  project_id  INTEGER NOT NULL,
  run_id      INTEGER NOT NULL,
  run_kind    TEXT    NOT NULL DEFAULT 'flow',
  event       TEXT    NOT NULL,
  step_code   TEXT    NOT NULL DEFAULT '',
  detail      TEXT    NOT NULL DEFAULT '',
  actor       TEXT    NOT NULL DEFAULT 'system',
  created_at  REAL    NOT NULL
);

CREATE INDEX ix_run_events_run ON run_events(run_id, id);
CREATE INDEX ix_run_events_project_time ON run_events(project_id, created_at);
```

Append-only. Events: `enqueued`, `claimed`, `heartbeat`, `step_done`, `step_failed`, `parked`, `resumed`, `cancelled`, `completed`. The UI reads this stream; it never infers worker health from a thread object.

### 2.3 Version 5 — export artifact ledger

```sql
CREATE TABLE export_artifacts (
  id             INTEGER PRIMARY KEY,
  project_id     INTEGER NOT NULL,
  manuscript_id  INTEGER,
  kind           TEXT    NOT NULL,          -- docx|pdf|bibtex|ris|csl-json|package
  path           TEXT    NOT NULL,
  sha256         TEXT    NOT NULL,
  bytes          INTEGER NOT NULL DEFAULT 0,
  verification   TEXT    NOT NULL DEFAULT 'UNVERIFIED',
  generated_by   TEXT    NOT NULL DEFAULT 'system',
  created_at     REAL    NOT NULL
);

CREATE INDEX ix_export_project ON export_artifacts(project_id, created_at);
CREATE UNIQUE INDEX ux_export_hash ON export_artifacts(manuscript_id, kind, sha256);
```

Purpose: prove which bytes were produced and prevent a silent regeneration from being mistaken for the approved file. `verification` mirrors the manuscript's citation/verification state at export time; it is never `HUMAN_VERIFIED` unless a human actually verified.

### 2.4 Version 6 — citation verification records

External existence checks must leave a trace; otherwise a "verified" badge has no evidence.

```sql
CREATE TABLE citation_verifications (
  id            INTEGER PRIMARY KEY,
  project_id    INTEGER NOT NULL,
  citation_id   INTEGER NOT NULL,
  provider      TEXT    NOT NULL,
  query         TEXT    NOT NULL,
  result        TEXT    NOT NULL,           -- MATCH|NO_MATCH|INCONCLUSIVE|BLOCKED
  record_id     TEXT    NOT NULL DEFAULT '',
  canonical_url TEXT    NOT NULL DEFAULT '',
  checked_at    REAL    NOT NULL,
  detail        TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX ix_citation_verification ON citation_verifications(citation_id, checked_at);
```

No row is created for purely local/structural checks unless a lookup actually occurred.

### 2.5 Columns (all `ALTER TABLE … ADD COLUMN`)

| Table | Column | Type | Default | Purpose |
|---|---|---|---|---|
| `approval_records` | `scope_json` | TEXT/JSON | `'{}'` | exact scope: subject, estimate, expiry, single-use flag |
| `approval_records` | `consumed_at` | REAL | NULL | single-use paid approval consumption time |
| `api_usage` | `run_queue_id` | INTEGER | NULL | tie a request to the step that caused it |
| `llm_calls` | `output_sha256` | TEXT | `''` | reproducibility of model output without storing text |
| `publication_submissions` | `package_sha256` | TEXT | `''` | identity of the prepared package |
| `manuscript_versions` | `citation_audit_json` | TEXT/JSON | `'{}'` | unresolved markers, footnote mode, style |
| `research_projects` | `autonomy_level` | TEXT | `'A2'` | explicit project autonomy setting (A0–A4) |
| `documents` | `access_basis` | TEXT | `''` | licence/terms basis recorded at retrieval |

Every column is nullable or has a default, so existing rows remain valid. No `NOT NULL` without default is added to a populated table.

### 2.6 Version 7 — value and portfolio

Five new tables plus additive columns. The opportunity register is **not** duplicated:
`cfp_opportunities` remains canonical for calls, grants, fellowships, commissions, awards, book
and policy opportunities; `journals` remains canonical for journal articles.

```sql
ALTER TABLE cfp_opportunities ADD COLUMN value_class TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN payment_basis TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN amount_text TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN amount_inr REAL;
ALTER TABLE cfp_opportunities ADD COLUMN currency TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN direct_expenses_text TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN ip_terms TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN application_url TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN probability REAL;
ALTER TABLE cfp_opportunities ADD COLUMN probability_basis TEXT NOT NULL DEFAULT '';
ALTER TABLE cfp_opportunities ADD COLUMN expected_net_inr REAL;
ALTER TABLE cfp_opportunities ADD COLUMN assessment_state TEXT NOT NULL DEFAULT 'UNASSESSED';

ALTER TABLE research_projects ADD COLUMN portfolio_class TEXT NOT NULL DEFAULT '';
ALTER TABLE research_projects ADD COLUMN portfolio_rationale TEXT NOT NULL DEFAULT '';

CREATE TABLE opportunity_assessments (
  id               INTEGER PRIMARY KEY,
  project_id       INTEGER NOT NULL,
  opportunity_id   INTEGER NOT NULL,
  method_version   TEXT    NOT NULL,
  weights_json     TEXT    NOT NULL DEFAULT '{}',
  criteria_json    TEXT    NOT NULL DEFAULT '{}',
  threshold_state  TEXT    NOT NULL DEFAULT 'UNKNOWN',
  probability      REAL,
  expected_net_inr REAL,
  rationale        TEXT    NOT NULL DEFAULT '',
  assessed_by      TEXT    NOT NULL DEFAULT 'machine',
  created_at       REAL    NOT NULL
);
CREATE INDEX ix_opp_assessment_opp ON opportunity_assessments(opportunity_id, created_at);

CREATE TABLE research_outputs (
  id                INTEGER PRIMARY KEY,
  project_id        INTEGER NOT NULL,
  code              TEXT    NOT NULL,
  kind              TEXT    NOT NULL,
  audience          TEXT    NOT NULL DEFAULT '',
  purpose           TEXT    NOT NULL DEFAULT '',
  contribution      TEXT    NOT NULL DEFAULT '',
  status            TEXT    NOT NULL DEFAULT 'PLANNED',
  distinctness_note TEXT    NOT NULL DEFAULT '',
  overlap_state     TEXT    NOT NULL DEFAULT 'UNCHECKED',
  manuscript_id     INTEGER,
  artifact_id       INTEGER,
  opportunity_id    INTEGER,
  effort_hours      REAL,
  created_at        REAL    NOT NULL,
  updated_at        REAL    NOT NULL
);
CREATE UNIQUE INDEX ux_output_project_code ON research_outputs(project_id, code);

CREATE TABLE output_overlap_checks (
  id                       INTEGER PRIMARY KEY,
  output_id                INTEGER NOT NULL,
  venue_kind               TEXT    NOT NULL DEFAULT '',
  venue_name               TEXT    NOT NULL DEFAULT '',
  journal_id               INTEGER,
  policy_url               TEXT    NOT NULL DEFAULT '',
  prior_publication_terms  TEXT    NOT NULL DEFAULT '',
  licence_terms            TEXT    NOT NULL DEFAULT '',
  disclosure_required      INTEGER NOT NULL DEFAULT 0,
  state                    TEXT    NOT NULL DEFAULT 'UNCHECKED',
  checked_at               REAL,
  evidence_hash            TEXT    NOT NULL DEFAULT '',
  notes                    TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX ix_overlap_output ON output_overlap_checks(output_id, checked_at);

CREATE TABLE portfolio_metrics (
  id            INTEGER PRIMARY KEY,
  project_id    INTEGER,
  metric_code   TEXT    NOT NULL,
  value_num     REAL,
  value_text    TEXT    NOT NULL DEFAULT '',
  unit          TEXT    NOT NULL DEFAULT '',
  period_start  TEXT    NOT NULL DEFAULT '',
  period_end    TEXT    NOT NULL DEFAULT '',
  state         TEXT    NOT NULL DEFAULT 'ESTIMATED',
  source        TEXT    NOT NULL DEFAULT '',
  method        TEXT    NOT NULL DEFAULT '',
  recorded_at   REAL    NOT NULL,
  confirmed_by  TEXT    NOT NULL DEFAULT '',
  note          TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX ix_metric_code_time ON portfolio_metrics(metric_code, recorded_at);

CREATE TABLE profile_entries (
  id                   INTEGER PRIMARY KEY,
  kind                 TEXT    NOT NULL,
  title                TEXT    NOT NULL,
  organisation         TEXT    NOT NULL DEFAULT '',
  year                 INTEGER,
  identifier           TEXT    NOT NULL DEFAULT '',
  source_url           TEXT    NOT NULL DEFAULT '',
  state                TEXT    NOT NULL DEFAULT 'UNVERIFIED',
  linked_project_id    INTEGER,
  linked_manuscript_id INTEGER,
  confirmed_by         TEXT    NOT NULL DEFAULT '',
  confirmed_at         REAL,
  note                 TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX ix_profile_kind_year ON profile_entries(kind, year);
```

`state` vocabularies are fixed: metrics `MEASURED|REPORTED|ESTIMATED|CONFIRMED`; outputs
`PLANNED|DRAFT|READY|PACKAGED|PUBLISHED_CONFIRMED|ABANDONED`; overlap
`UNCHECKED|CHECKED|UNKNOWN|REFUSED|CONFLICT`; profile `UNVERIFIED|EVIDENCED|CONFIRMED`.
No CHECK constraints are added to populated tables in this release; the service and tests
enforce vocabulary, matching the existing project style.

No FK is added to `cfp_opportunities` for the new columns. New tables use application-level
ownership validation, consistent with `run_queue` in §2.1.

**No backfill upgrades a claim.** Existing CFP rows keep `assessment_state='UNASSESSED'`;
existing projects keep an empty `portfolio_class`; no publication is inferred into
`profile_entries`.

### 2.7 Version 8 — scholarly acquisition

Full DDL is in [45_SCHOLARLY_ACQUISITION_ENGINE.md](45_SCHOLARLY_ACQUISITION_ENGINE.md) §5.
This version adds a global canonical layer without renaming, dropping or rewriting the
existing per-project tables. `research_sources`, `academic_papers`, `documents`,
`document_chunks` and `citations` remain the workflow/evidence tables.

**New tables (13):**

| Table | Purpose |
| --- | --- |
| `scholarly_works` | one row per work, unique `canonical_key` |
| `work_identifiers` | DOI/PMID/arXiv/ISBN → work, unique `(scheme, value_norm)` |
| `publication_versions` | PUBLISHED/ACCEPTED/SUBMITTED/PREPRINT/REPOSITORY/CORRECTED and `version_of_id` |
| `source_instances` | every provider record with raw hash, query id and access state |
| `project_work_links` | project membership plus the linked `research_source_id` |
| `work_notices` | retraction, correction, expression of concern, withdrawal |
| `provider_licences` | permitted metadata/abstract/full text/TDM/storage/redistribution, retention days, terms |
| `provider_entitlements` | entitlement reference and validity window; never a secret |
| `retention_schedules` | per-asset retention and deletion state |
| `crawl_runs` | crawl summary linked to `run_queue` |
| `acquisition_failures` | RESTRICTED/FAILED records with reason and retry time |
| `content_access_events` | audit of every retrieval decision and basis |
| `document_extraction_runs` | extractor, version, counts, quality, error |

**Additive columns:**

- `documents`: `work_id`, `version_id`, `access_basis`, `licence_id`, `retention_id`,
  `resolver_state`, `source_url`, `retrieved_at`.
- `citations`: `discovery_method`, `verified_state`, `provider`.
- `academic_papers`: `pmcid`, `abstract_state`.

**Deliberately not added:** a `scholarly_providers` table (the adapter class and its
`capabilities` set are the source of truth), a `crawl_jobs` table (`run_queue` executes,
`crawl_runs` summarises), a second asset table (`documents` is the asset store), a second
citation table, or an author-profile table in this version.

**No backfill creates a work, link or version.** An opt-in `scripts/backfill_works.py` groups
existing sources by `dedupe_key`; only exact DOI/PMID/arXiv equality merges across projects,
and everything else is flagged for human review. No existing `full_text_status` string is
rewritten by the migration; the service translates it in one release while writing the new
fields.

### 2.8 Version 9 (planned) — definitive vision additions

Implements the schema-dependent VIS items in [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md).
Lands only after v5–v8; one additive step at a time; no existing row is rewritten.

**New tables (2):**

| Table | Purpose |
| --- | --- |
| `provision_versions` | dated text of a `statutory_provisions` row: `version_label`, `effective_from`, `effective_to`, `source_url`, `retrieved_at`, `verification_status`, unique `(provision_id, version_label)`; a lookup with an unknown date returns `UNKNOWN`, never the latest text presented as historical |
| `case_treatments` | typed citator edge; unique `(citing_case_id, cited_case_id, treatment_type, paragraph_locator)`; court level and bench strength copied from the citing case at write time; a row without a locator stays `NOT_VERIFIED` (contract file 46 §3.6) |

**Additive columns:**

- `legal_authorities`: `commentary_author`, `commentary_publisher`, `commentary_edition`,
  `commentary_year`, `commentary_pages` (VIS-05). Commentary stays `SECONDARY_COMMENTARY`
  and never acquires `binding_weight`; an unchecked edition or page stays `NOT_VERIFIED`
  (contract file 46 §3.8).
- `topic_candidates`: `origin_url`, `origin_checked_at` (VIS-02). Monitoring writes into a
  designated watchlist project created on opt-in, so `project_id` stays `NOT NULL`; the origin
  row is never a candidate without a source URL and check date.
- v5 export-artifact ledger: `artefact_kind` (`MASTER`/`ADAPTED_ARTICLE`/`PACKAGE`),
  `outlet_journal_id`, `completeness_json`.
- `manuscript_versions`: `readiness_state` (`NOT_READY`/`MAJOR_REVISIONS`/`MINOR_REVISIONS`/
  `SUBMISSION_READY`), `readiness_blockers_json`, `readiness_approved_by` (human only),
  `readiness_approved_at`. `publication_readiness` (float) remains a score and never implies
  a state ([models_core.py:92](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_core.py#L92)).

`VIS-03` needs no v9 column: `topic_candidates` already carries the decision fields, and the
overlap result and revisit evidence are recorded in the append-only audit log and, for a revisit,
a new candidate row (contract file 46 §3.5).

**No backfill invents a version, treatment or readiness state.** Existing provisions keep a
single current row and dated lookups return `UNKNOWN` until a human or a verified source adds a
version. Existing manuscripts start at `NOT_READY` with no approver.

**Date-lookup contract (`VIS-04`).** One read-only function, `provision_at(provision_id, as_on)`:

1. `as_on` is mandatory; a missing or unparseable date returns `UNKNOWN` before any query.
2. Select `provision_versions` rows where `effective_from <= as_on` and (`effective_to IS NULL`
   or `as_on < effective_to`).
3. Exactly one row returns its text, locator, `source_url`, `retrieved_at`, `version_label` and
   `verification_status`.
4. No row returns `UNKNOWN` with reason `NO_VERSION_AT_DATE`. It never falls back to
   `statutory_provisions.text`, to the parent instrument, or to another provision.
5. More than one row returns `UNKNOWN` with reason `OVERLAPPING_VERSIONS` and the conflicting
   labels; the query does not pick one.
6. A date before the earliest `effective_from` returns `UNKNOWN` with reason
   `PREDATES_EARLIEST_VERSION`.
7. A row whose `verification_status` is not `VERIFIED` is returned with that state; the caller
   must not render it as settled law.
8. `statutory_provisions.is_current` remains a UI flag, not an answer to a dated query.

### 2.9 What is intentionally **not** added

- No `redis`, `jobs`, `sessions` or `locks` table; the queue is the lock.
- No duplicate `agent_runs` table; `llm_calls` already records agent, model, backend, tokens and fallback ([models_cost.py:121-165](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_cost.py#L121-L165)). Add columns, not a parallel system.
- No second approval table; extend `approval_records`.
- No duplicate opportunity table; `cfp_opportunities` is extended, and journal articles stay in `journals`.
- No separate income ledger; confirmed money is a `portfolio_metrics` observation with a human confirmer, and a paid submission fee remains on `publication_submissions`.
- No mutable dashboard snapshot; metrics are immutable observations.
- No rewrite of `settings_overrides`; project autonomy is a column for queryability, with the JSON copy remaining the source used by the flow.
- No change to FTS mirrors in this phase; they are rebuilt by `repair()` if missing.

---

## 3. Migration mechanics

### 3.1 Step shape

```python
Migration(5, "durable_queue",
          "run_queue, run_events, export_artifacts for durable execution")
Migration(6, "verification_and_scope",
          "citation_verifications plus approval and provenance columns")
Migration(7, "value_and_portfolio",
          "opportunity value fields, assessments, outputs, overlap, metrics, profile")
Migration(8, "scholarly_acquisition",
          "canonical works, versions, instances, licences, retention, crawl runs, access audit")
```

Each step's `apply` calls `run_sql(engine, [...])`. `assert_additive` runs before execution. Index creation must use `IF NOT EXISTS` or be preceded by an existence check, because `repair()` can recreate objects.

### 3.2 Idempotency

- `CREATE TABLE` uses `IF NOT EXISTS`.
- `CREATE INDEX` uses `IF NOT EXISTS`.
- Column additions check `PRAGMA table_info` and skip existing columns (the existing `_column_sync` pattern).
- Re-running `migrate()` on a current database is a no-op except for drift repair.

### 3.3 Backfill

| Data | Backfill | When |
|---|---|---|
| `research_projects.autonomy_level` | `'A2'` default | column default, no UPDATE |
| `approval_records.scope_json` | `'{}'` | default; old approvals remain valid but unscoped |
| `run_queue` | none | queue rows appear as work is planned |
| `export_artifacts` | none | only future exports are recorded; old files are not retro-labelled |
| `citation_verifications` | none | old citations keep their existing `verification_status`; no invented history |
| `cfp_opportunities` (value columns) | empty strings / NULL | existing opportunities are `UNASSESSED`; no amount inferred |
| `research_projects.portfolio_class` | `''` | no project is auto-classified |
| `research_outputs` / `profile_entries` | none | no output or CV entry is inferred from a manuscript |
| `scholarly_works` / `project_work_links` | none in migration; opt-in `scripts/backfill_works.py` | no work is invented or merged by title |
| `documents.work_id` / `access_basis` | NULL / `''` | resolver or human import fills them; no status upgrade |
| `provider_licences` / `provider_entitlements` | none | operator enters a real entitlement; no default permission |

**No backfill may upgrade a verification status.** Old `NOT_VERIFIED` stays `NOT_VERIFIED`.

### 3.4 Checksums and edited steps

Once version 5 ships, its summary is frozen. A correction creates version 7, never edits version 5. `modified_steps` is treated as a release blocker in CI.

### 3.5 Backup and restore

1. Before migration, take a consistent copy using SQLite backup API (not a raw file copy while WAL is active), or `VACUUM INTO`.
2. Record the copy path and hash in the migration report.
3. On failure, stop startup, keep the original database untouched, and surface the report. Do not auto-restore.
4. Restoring is a manual, documented operator action.

### 3.6 Windows filesystem notes

- Paths in `documents.stored_path` and `export_artifacts.path` may be absolute; keep them opaque and migrate-free.
- Long paths: use `\\?\` handling or a short data root; do not store paths that exceed API limits.
- Antivirus can lock the database briefly; `busy_timeout` and retry are required.

---

## 4. Validation queries

Run after migration in tests and in the diagnostics page:

```sql
PRAGMA integrity_check;
PRAGMA foreign_key_check;
SELECT version, name, checksum FROM schema_migrations ORDER BY version;
SELECT COUNT(*) FROM run_queue WHERE state='claimed' AND lease_until < strftime('%s','now');
SELECT COUNT(*) FROM run_events WHERE run_id NOT IN (SELECT id FROM flow_runs);
SELECT COUNT(*) FROM portfolio_metrics WHERE state='CONFIRMED' AND confirmed_by='';
SELECT COUNT(*) FROM research_outputs WHERE status='READY' AND overlap_state IN ('UNCHECKED','CONFLICT');
SELECT COUNT(*) FROM source_instances WHERE work_id NOT IN (SELECT id FROM scholarly_works);
SELECT COUNT(*) FROM project_work_links WHERE work_id NOT IN (SELECT id FROM scholarly_works);
SELECT COUNT(*) FROM documents WHERE access_basis='LICENSED' AND licence_id IS NULL;
SELECT COUNT(*) FROM provider_entitlements WHERE valid_to != '' AND valid_to < date('now');
```

Expected: `ok`, no rows, versions 1–8 present, zero orphan claims, zero orphan events, zero
machine-confirmed metrics, zero ready outputs with unresolved overlap, zero orphan works or
links, zero licensed assets without a licence, and no silently expired entitlement used by a
run.

---

## 5. Rollback and downgrade

The application has no destructive downgrade. The safe rollback is:

1. stop the app;
2. restore the pre-migration backup to a new path;
3. point the previous release at that copy;
4. leave the migrated database untouched for diagnosis.

The old release ignores the new tables and columns, so even without restore it can run. New columns are nullable/defaulted. This is a **logical** rollback, not a schema reversal.

---

## 6. Migration test matrix

| Test | Asserts |
|---|---|
| fresh install | `create_all` + versions 1–8, integrity ok |
| v4 database with research rows | migration succeeds, row counts unchanged, sample records readable |
| v6 → v7 upgrade | existing CFP rows keep data; new columns default; no amount/assessment invented |
| v7 → v8 upgrade | every existing source, document and citation row is untouched; no work, link or version invented |
| acquisition state guard | a LICENSED asset without a licence, or an instance without a work, is rejected by the service and caught by the validation query |
| value state guard | a machine-confirmed metric or ready output with unchecked overlap is rejected by the service and caught by the validation query |
| migrate twice | second run is a no-op, checksums stable |
| edited step summary | `modified_steps` non-empty; CI fails |
| destructive statement | `assert_additive` raises `PermissionError` for DROP, RENAME, UPDATE, `CREATE TABLE AS SELECT` |
| missing table repair | recreated empty, existing rows untouched |
| missing column sync | column added, values defaulted |
| backup before migration | copy exists, hash matches, restore opens |
| concurrent startup | one migration wins; second sees ledger and proceeds |
| disk full | migration fails cleanly, original intact, error surfaced |
| FTS unavailable build | migration succeeds without FTS; search degrades with an explicit message |
| 100k `research_tasks` | migration completes under a documented time budget |

No test may populate a real user database. Fixtures are synthetic.

---

## 7. Backlog items

| ID | Priority | Current state | Exact change | Depends | Risk | Test | Acceptance | Effort | Migration |
|---|---|---|---|---|---|---|---|---|---|
| D-01 | P0 | versions 1–4 | add version 5 queue/events/export tables | W-01 | medium | migration matrix | fresh + v4 upgrade pass, rows preserved | 3 d | additive |
| D-02 | P0 | no citation lookup trace | add `citation_verifications` (v6) | — | low | schema + service test | every external check has a row | 2 d | additive |
| D-03 | P0 | approval scope loose | add `scope_json`, `consumed_at`; enforce single use | W-05 | medium | budget/approval tests | approval cannot be reused or widened | 2 d | additive |
| D-04 | P1 | no artifact hash | add `export_artifacts`; write on every export | export work | low | export test | bytes match recorded hash | 2 d | additive |
| D-05 | P1 | run linkage missing | add `api_usage.run_queue_id`, `llm_calls.output_sha256` | W-01 | low | audit test | usage attributable to step | 1 d | additive |
| D-06 | P1 | migration report not shown | expose `plan()/migrate()` report in diagnostics UI | D-01 | low | E2E | operator sees before/after | 1 d | none |
| D-07 | P2 | backup not automatic pre-migration | take backup in startup path when pending steps exist | D-01 | low | fixture test | backup exists before apply | 1 d | none |
| D-08 | P1 | no value/portfolio storage | extend CFP + add five v7 tables (file 13) | D-01 | low | migration + state tests | unknown amount stays null; confirmed needs a human | 3 d | additive |
| D-09 | P1 | no canonical work, version, licence or retention storage | add v8 tables/columns (file 45 §5) | D-01, SEC-01 | medium | migration + acquisition state tests | v7→v8 preserves rows; no work/metadata invented; licensed asset needs a licence | 3 d | additive |
| D-10 | P1 | no provision versions, citator edges, commentary/topic-origin fields or readiness state | add v9 tables/columns (§2.8) | D-01, D-04, D-09 | medium | migration + date-lookup/readiness tests | unknown date returns `UNKNOWN`; no treatment without locator; candidate needs URL and date; readiness needs a human | 3 d | additive |

Effort is an estimate for one engineer, excluding review and release hardening.
