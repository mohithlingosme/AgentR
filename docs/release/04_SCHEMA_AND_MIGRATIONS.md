# Schema and migration report

Source of truth: `src/legalresearch/db/models*.py`, `src/legalresearch/db/migrations.py`.
Verified by running `python -m legalresearch.cli init` against a fresh temporary SQLite file on
2026-12-17 (`lrpx-ui-GgTysb/data/verify.sqlite3`) and re-verified on 2026-12-18 after schema step 16;
re-run the same way on 2026-12-24 after the two archive tables shipped: 102 physical tables,
`schema version: 16 of 16`, FTS5 available.

## Counts

| Measure | Value | Evidence |
|---|---|---|
| Declared ORM tables (`Base.metadata.tables`) | **87** | pinned in README and `tests/test_truthful_claims.py` |
| Physical tables after `init` on a fresh DB (incl. FTS5 mirrors/shadows) | 102 | `init` output on temp DB, 2026-12-24 |
| FTS5 available | True | `init` output |
| Latest schema version | 16 of 16 | `schema_migrations` |
| Journal mode / FK | WAL, foreign keys on | `db/base.py` |

## Migration steps (all additive)

| # | Name | Adds |
|---|---|---|
| 1 | `baseline_schema` | core project, sources, manuscript, approvals, cost, audit tables |
| 2 | `planning_tables` | research protocol/questions/gaps/reviews, checkpoints |
| 3 | `fulltext_indexes` | FTS5 mirrors `fts_chunks`, `fts_claims`, `fts_sources` |
| 4 | `column_and_index_sync` | reconciles columns/indexes against `Base.metadata` |
| 5 | `queue_and_events` | `run_queue`, `run_events`, queue columns |
| 6 | `verification_and_scope` | approval scope columns, consumed_at, api_usage/llm_calls links |
| 7 | `queue_fencing` | fencing token columns for queue reclaim |
| 8 | `profile_versioning` | `research_profile_versions` |
| 9 | `opportunity_registry` | `opportunities`, `opportunity_sources`, `opportunity_dedup_keys`, `opportunity_pipeline_events`, `research_candidates`, `discovery_runs`, `intake_records` |
| 10 | `source_access_rights` | `source_access_cases`, `source_rights_profiles`, `access_attempts` |
| 11 | `qualification_roqe` | `qualification_assessments`, `qualification_criterion_scores`, `qualification_evidence`, `qualification_decisions` |
| 12 | `research_control` | `research_charter_versions`, `research_iterations`, `research_change_requests`, `stale_output_marks`, `research_tool_connections`, `external_tool_runs`, `provider_capability_snapshots` |
| 13 | `legal_snapshots` | `legal_snapshots`, `authoritative_text_versions`, `contrary_authority_reports` |
| 14 | `manuscript_publication` | `manuscript_adaptations`, `footnote_maps`, `submission_packages`, `readiness_assessments`, `publication_submissions` |
| 15 | `portfolio_value` | `portfolios`, `portfolio_items`, `value_estimates` |
| 16 | `novelty_classification` | `originality_reports.novelty_class`, `originality_reports.novelty_basis` (columns only, no new table) |

Exact table lists per migration are in `migrations.py` (`STEPS`, each a `Migration(version,
name, summary, apply, checksum)`); the 102 created on the temp DB include the 87 declared tables
plus FTS5 mirror/shadow tables (`fts_*_config`, `_data`, `_docsize`, `_idx`, and `sqlite_*`).

The head is still 16. Two tables have no step of their own: `cfp_capture_snapshots` (added 2026-12-22
for LRAI-OPP-011) and `venue_assessments` (added 2026-12-24 for LRAI-JRN-003). Both are append-only
archives with no existing rows to backfill, and `migrate()` ends with `repair()`, which runs
`Base.metadata.create_all(checkfirst=True)` — so an existing database gains them on the next init
without a new ledger entry. `tests/test_migrations.py` asserts that path rather than trusting it, and
`test_a_table_added_by_a_release_needs_no_new_ledger_step` covers both tables as the precedent to follow
for the next archive of that shape.

## Safety properties

- **Additive only**: `assert_additive(sql)` rejects destructive statements in migration SQL;
  `migrations.py` never drops/renames columns.
- **Idempotent plan/repair**: `plan()` reports missing tables/columns/indexes; `migrate()` applies
  only missing steps; `sync_additions()` reconciles metadata additions.
- **Ledger**: every applied step is recorded with name and checksum; `missing_tables()` /
  `missing_columns()` / `missing_indexes()` detect drift.
- **Live data**: no live database was migrated during this release pass. The only migration run
  was on a fresh temp file.

## Notable constraints and indexes

- Uniqueness/dedupe keys: opportunity dedupe keys are identifier-based; external item identifiers
  are required (no title-only matching).
- `schema_migrations` holds 16 rows after init; `test_migrations.py` covers fresh creation, additive
  checks, ledger state and replaying step 16 onto a database that predates it.
- Step 16 backfills nothing: rows written before it keep the column default `UNCERTAIN` with an empty
  basis, and `originality.engine.report_markdown` says so on the face of the report rather than
  presenting a stored default as a derivation.
- SQLite is single-writer; the queue uses row fencing (migration 7) so a reclaimed chunk cannot
  double-apply side effects.
