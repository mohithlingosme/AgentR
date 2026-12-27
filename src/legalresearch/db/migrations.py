"""Ordered, additive schema steps recorded in ``schema_migrations``.

The brief asks for migrations; it also forbids destructive database operations, and those two
requirements only meet in one design: a version ledger that can *add* and never remove. So:

* every step is idempotent and additive — ``CREATE TABLE``, ``CREATE INDEX``,
  ``ALTER TABLE … ADD COLUMN``;
* nothing here drops, renames, truncates or re-types anything. A column that disappears from the
  models stays in the database, and the report says it was left alone;
* ``create_all(checkfirst=True)`` covers a fresh install. This module exists for the install that
  already holds research, where a new column has to be added in place;
* applied steps are recorded with a checksum of their own description, so an edited step is
  reported as ``modified_steps`` rather than silently re-run or quietly ignored.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable, Sequence

from sqlalchemy import Engine, inspect, text

from legalresearch.db.base import get_engine

SCHEMA_VERSION_TABLE = "schema_migrations"

#: The only statement shapes a migration may issue. Anything else is refused before it runs.
ALLOWED_PREFIXES = ("create table", "create index", "create unique index", "alter table")

#: Words that make a statement destructive even if it starts with a permitted keyword.
#: "CREATE TABLE x AS SELECT …" is the one that looks safe by prefix alone: SQLite answers it by
#: dropping the existing table and rebuilding it from the query, which would erase research records.
DENIED_WORDS = (" drop ", "truncate", "delete from", "update ", "rename to", "replace into",
                " attach", " detach", " as select ", " main.attach")

ADD_COLUMN_RE = " add column"


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    summary: str
    apply: Callable[[Engine], str]

    def checksum(self) -> str:
        return hashlib.sha1(f"{self.name}|{self.summary}".encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def assert_additive(sql: str) -> None:
    """Guard every statement a step runs. Raises rather than executing something destructive."""
    lowered = " ".join((sql or "").lower().split()).strip()
    if not lowered:
        raise ValueError("migration step produced an empty statement")
    if not lowered.startswith(ALLOWED_PREFIXES):
        raise PermissionError(
            f"a migration may only create or add, and this statement starts elsewhere: {sql[:120]}")
    padded = f" {lowered} "
    for bad in DENIED_WORDS:
        if bad in padded:
            raise PermissionError(
                f"refusing to run a non-additive statement in a migration: {sql[:120]}")
    if lowered.startswith("alter table") and ADD_COLUMN_RE not in lowered:
        raise PermissionError(
            "ALTER TABLE is only allowed for ADD COLUMN; a rename, retype or constraint change "
            f"would rewrite data: {sql[:120]}")


def run_sql(engine: Engine, statements: Sequence[str]) -> None:
    for stmt in statements:
        assert_additive(stmt)
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


# --------------------------------------------------------------------- drift detection


def _metadata_tables():
    from legalresearch.db import models  # noqa: F401  (registers every table on Base)
    from legalresearch.db.base import Base

    return {t.name: t for t in Base.metadata.tables.values()}


def missing_tables(engine: Engine | None = None) -> list[str]:
    """Tables the models declare that this database has lost or never had."""
    engine = engine or get_engine()
    present = set(inspect(engine).get_table_names())
    return sorted(name for name in _metadata_tables() if name not in present)


def missing_columns(engine: Engine | None = None) -> dict[str, list[str]]:
    """Model columns an existing database does not have yet, per table."""
    engine = engine or get_engine()
    insp = inspect(engine)
    present = set(insp.get_table_names())
    out: dict[str, list[str]] = {}
    for name, table in _metadata_tables().items():
        if name not in present:
            continue  # create_all handles whole new tables; this is about columns in old ones
        have = {c["name"] for c in insp.get_columns(name)}
        gap = [c.name for c in table.columns if c.name not in have]
        if gap:
            out[name] = gap
    return out


def missing_indexes(engine: Engine | None = None) -> dict[str, list[str]]:
    """Named indexes declared on a model that the database does not have."""
    engine = engine or get_engine()
    insp = inspect(engine)
    present = set(insp.get_table_names())
    out: dict[str, list[str]] = {}
    for name, table in _metadata_tables().items():
        if name not in present:
            continue
        have = {ix["name"] for ix in (insp.get_indexes(name) or [])}
        gap = [ix.name for ix in table.indexes if ix.name and ix.name not in have]
        if gap:
            out[name] = gap
    return out


def _literal_default(column) -> str | None:
    arg = column.server_default.arg if column.server_default is not None else None
    if arg is None:
        arg = (column.default.arg if (column.default is not None
                                      and not column.default.is_callable) else None)
    if isinstance(arg, bool):
        return "1" if arg else "0"
    if isinstance(arg, (int, float)):
        return repr(arg)
    if isinstance(arg, str):
        return "'" + arg.replace("'", "''") + "'"
    return None


def _add_column_ddl(table_name: str, column) -> str | None:
    """The ALTER for one missing column, or None when it cannot be added safely."""
    ddl_type = column.type.compile(dialect=_sqlite_dialect())
    clause = f'ALTER TABLE "{table_name}" ADD COLUMN "{column.name}" {ddl_type}'
    if column.nullable:
        return clause
    default = _literal_default(column)
    if default is None:
        return None  # NOT NULL with no default cannot be added to a table that has rows
    return f"{clause} NOT NULL DEFAULT {default}"


def _sqlite_dialect():
    from sqlalchemy.dialects import sqlite

    return sqlite.dialect()


def sync_additions(engine: Engine | None = None, *, apply: bool = True) -> dict:
    """Add missing columns and indexes in place. Never rewrites an existing one."""
    engine = engine or get_engine()
    tables = _metadata_tables()
    wanted = missing_columns(engine)
    added: dict[str, list[str]] = {}
    blocked: dict[str, list[str]] = {}
    statements: list[str] = []
    for table_name, names in wanted.items():
        for col_name in names:
            column = tables[table_name].columns[col_name]
            ddl = _add_column_ddl(table_name, column)
            if ddl is None:
                blocked.setdefault(table_name, []).append(
                    f"{col_name}: NOT NULL with no default — needs a backfill step, not a silent add")
                continue
            statements.append(ddl)
            added.setdefault(table_name, []).append(col_name)
    if statements and apply:
        run_sql(engine, statements)

    indexes = missing_indexes(engine)
    if indexes and apply:
        for table_name, names in indexes.items():
            table = tables[table_name]
            for index in table.indexes:
                if index.name in names:
                    # Bound to the engine, not the table: `Index.create` takes a connectable, and a
                    # Table has no DDL runner of its own.
                    index.create(engine, checkfirst=True)
    return {
        "columns_added": added if apply else {},
        "columns_detected": wanted,
        "indexes_detected": indexes,
        "blocked": blocked,
        "note": "additive only: no column was dropped, renamed or re-typed",
    }


# --------------------------------------------------------------------- the ledger


def ensure_ledger(engine: Engine | None = None) -> None:
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            f'CREATE TABLE IF NOT EXISTS "{SCHEMA_VERSION_TABLE}" ('
            "version INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, "
            "applied_at DATETIME NOT NULL, summary TEXT NOT NULL, checksum VARCHAR(64) NOT NULL)"))


def applied(engine: Engine | None = None) -> list[dict]:
    engine = engine or get_engine()
    ensure_ledger(engine)
    if not inspect(engine).has_table(SCHEMA_VERSION_TABLE):  # pragma: no cover - ensure_ledger made it
        return []
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT version, name, applied_at, summary, checksum FROM \"{SCHEMA_VERSION_TABLE}\" "  # nosec B608 - SCHEMA_VERSION_TABLE is a module constant
            "ORDER BY version")).mappings().all()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------- the steps


def _baseline(engine: Engine) -> str:
    from legalresearch.db.base import init_schema

    report = init_schema(engine)
    return (f"{report['table_count']} tables, {len(report['tables_created'])} created, "
            f"fts={'yes' if report['fts_enabled'] else 'fallback'}")


def _planning_tables(engine: Engine) -> str:
    """The tables a 1.0 database does not have: topics, protocol, scheduled jobs."""
    from legalresearch.db import models

    created = []
    for model in (models.TopicCandidate, models.ResearchProtocol, models.ScheduledJob):
        table = model.__table__
        if not inspect(engine).has_table(table.name):
            table.create(bind=engine)
            created.append(table.name)
    return ", ".join(created) or "already present"


def _fulltext_mirrors(engine: Engine) -> str:
    from legalresearch.db.fts import apply_fts, has_fts

    if not has_fts(engine):
        return "FTS5 unavailable: the LIKE fallback stays in force"
    return "created or refreshed" if apply_fts(engine) else "unchanged"


def _column_sync(engine: Engine) -> str:
    out = sync_additions(engine, apply=True)
    cols = sum(len(v) for v in out["columns_detected"].values())
    idx = sum(len(v) for v in out["indexes_detected"].values())
    blocked = sum(len(v) for v in out["blocked"].values())
    return f"{cols} column(s) and {idx} index(es) checked, {blocked} blocked"


_QUEUE_DDL = [
    """
    CREATE TABLE IF NOT EXISTS run_queue (
        id INTEGER NOT NULL PRIMARY KEY,
        project_id INTEGER NOT NULL,
        flow_run_id INTEGER,
        workflow_run_id INTEGER,
        step_code VARCHAR(64) NOT NULL DEFAULT '',
        state VARCHAR(24) NOT NULL DEFAULT 'QUEUED',
        outcome VARCHAR(32) NOT NULL DEFAULT '',
        priority INTEGER NOT NULL DEFAULT 100,
        available_at DATETIME NOT NULL,
        owner VARCHAR(128) NOT NULL DEFAULT '',
        lease_until DATETIME,
        heartbeat_at DATETIME,
        attempt INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        idempotency_key VARCHAR(200),
        payload_json JSON NOT NULL DEFAULT '{}',
        last_error TEXT NOT NULL DEFAULT '',
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS run_events (
        id INTEGER NOT NULL PRIMARY KEY,
        run_queue_id INTEGER NOT NULL,
        project_id INTEGER NOT NULL,
        kind VARCHAR(48) NOT NULL,
        detail_json JSON NOT NULL DEFAULT '{}',
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS export_artifacts (
        id INTEGER NOT NULL PRIMARY KEY,
        project_id INTEGER NOT NULL,
        manuscript_id INTEGER,
        kind VARCHAR(16) NOT NULL,
        path TEXT NOT NULL DEFAULT '',
        sha256 VARCHAR(64) NOT NULL DEFAULT '',
        bytes INTEGER NOT NULL DEFAULT 0,
        verification JSON NOT NULL DEFAULT '{}',
        generated_by VARCHAR(64) NOT NULL DEFAULT '',
        created_at DATETIME NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_run_queue_active_idem ON run_queue "
    "(idempotency_key) WHERE state IN ('QUEUED','CLAIMED','RUNNING','WAITING_APPROVAL')",
    "CREATE INDEX IF NOT EXISTS ix_run_queue_claim ON run_queue "
    "(state, available_at, priority, id)",
    "CREATE INDEX IF NOT EXISTS ix_run_queue_project_state ON run_queue (project_id, state)",
    "CREATE INDEX IF NOT EXISTS ix_run_events_run ON run_events (run_queue_id, id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_export_artifact ON export_artifacts "
    "(manuscript_id, kind, sha256)",
]


def _queue_and_events(engine: Engine) -> str:
    run_sql(engine, _QUEUE_DDL)
    return "run_queue, run_events and export_artifacts ensured (additive)"


_VERIFICATION_DDL = (
    """
    CREATE TABLE IF NOT EXISTS citation_verifications (
        id INTEGER NOT NULL PRIMARY KEY,
        project_id INTEGER NOT NULL,
        citation_id INTEGER NOT NULL,
        provider VARCHAR(48) NOT NULL DEFAULT '',
        query TEXT NOT NULL DEFAULT '',
        result VARCHAR(16) NOT NULL,
        record_id VARCHAR(128) NOT NULL DEFAULT '',
        canonical_url TEXT NOT NULL DEFAULT '',
        checked_at DATETIME NOT NULL,
        detail TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_citation_verification ON citation_verifications "
    "(citation_id, checked_at)",
)

_V6_COLUMNS = (
    ("approval_records", "scope_json", "JSON"),
    ("approval_records", "consumed_at", "DATETIME"),
    ("api_usage", "run_queue_id", "INTEGER"),
    ("llm_calls", "output_sha256", "VARCHAR(64) NOT NULL DEFAULT ''"),
)


def _verification_and_scope(engine: Engine) -> str:
    statements = list(_VERIFICATION_DDL)
    insp = inspect(engine)
    added = 0
    for table, column, ddl_type in _V6_COLUMNS:
        if not insp.has_table(table):
            continue
        have = {c["name"] for c in insp.get_columns(table)}
        if column in have:
            continue
        statements.append(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {ddl_type}')
        added += 1
    run_sql(engine, statements)
    return f"citation_verifications ensured, {added} column(s) added"


def _queue_fencing(engine: Engine) -> str:
    insp = inspect(engine)
    if not insp.has_table("run_queue"):
        return "run_queue absent; baseline will create it with fencing_token"
    have = {c["name"] for c in insp.get_columns("run_queue")}
    if "fencing_token" in have:
        return "fencing_token already present"
    run_sql(engine, [
        'ALTER TABLE "run_queue" ADD COLUMN "fencing_token" INTEGER NOT NULL DEFAULT 0',
    ])
    return "added fencing_token to run_queue"


def _novelty_classification(engine: Engine) -> str:
    """Add the charter's outcome columns to stored originality reports (LRAI-PRD-007 TASK-04).

    Rows written before this step stay `UNCERTAIN` with an empty basis: an older report claimed
    nothing about the five outcome words, so inventing one for it after the fact would put a
    judgement in a researcher's file that nobody made at the time.
    """
    insp = inspect(engine)
    if not insp.has_table("originality_reports"):
        return "originality_reports absent; baseline will create it with the novelty columns"
    have = {c["name"] for c in insp.get_columns("originality_reports")}
    statements = []
    if "novelty_class" not in have:
        statements.append('ALTER TABLE "originality_reports" ADD COLUMN "novelty_class" '
                          "VARCHAR(64) NOT NULL DEFAULT 'UNCERTAIN'")
    if "novelty_basis" not in have:
        statements.append('ALTER TABLE "originality_reports" ADD COLUMN "novelty_basis" '
                          "JSON NOT NULL DEFAULT '{}'")
    if not statements:
        return "already present"
    run_sql(engine, statements)
    return f"{len(statements)} column(s) added"


def _growth_tables(*names: str):
    """Create named tables from ``models_growth`` when absent. Additive, never touches rows."""

    def _apply(engine: Engine) -> str:
        # Importing the model modules is what puts their tables in Base.metadata.
        from legalresearch.db import models  # noqa: F401
        from legalresearch.db.base import Base

        created = []
        for name in names:
            table = Base.metadata.tables[name]
            if not inspect(engine).has_table(table.name):
                table.create(bind=engine)
                created.append(table.name)
        return ", ".join(created) or "already present"

    return _apply


STEPS: list[Migration] = [
    Migration(1, "baseline_schema",
              "create every table the models declare, plus the FTS mirrors", _baseline),
    Migration(2, "planning_tables",
              "add topic_candidates, research_protocols and scheduled_jobs to an existing database",
              _planning_tables),
    Migration(3, "fulltext_indexes",
              "create or refresh the FTS5 mirrors when this SQLite build supports them",
              _fulltext_mirrors),
    Migration(4, "column_and_index_sync",
              "add columns and indexes that a later release introduced on an existing table",
              _column_sync),
    Migration(5, "queue_and_events",
              "add the durable work queue, its append-only event log and export artifacts",
              _queue_and_events),
    Migration(6, "verification_and_scope",
              "add citation verification rows and nullable scope/consumption columns",
              _verification_and_scope),
    Migration(7, "queue_fencing",
              "add a monotonic fencing token to each queue row so stale workers cannot settle it",
              _queue_fencing),
    Migration(8, "profile_versioning",
              "add immutable research_profile_versions snapshots",
              _growth_tables("research_profile_versions")),
    Migration(9, "opportunity_registry",
              "add the Opportunity Register, candidates, intake records and discovery runs",
              _growth_tables(
                  "discovery_runs", "opportunities", "opportunity_sources",
                  "opportunity_dedup_keys", "research_candidates", "intake_records",
                  "opportunity_pipeline_events")),
    Migration(10, "source_access_rights",
              "add SARRE source access cases, six-dimension rights profiles and access attempts",
              _growth_tables(
                  "source_access_cases", "source_rights_profiles", "access_attempts",
                  "search_runs", "provider_capability_snapshots")),
    Migration(11, "qualification_roqe",
              "add ROQE assessments, criterion scores, gate evidence and human decisions",
              _growth_tables(
                  "qualification_assessments", "qualification_criterion_scores",
                  "qualification_evidence", "qualification_decisions")),
    Migration(12, "research_control",
              "add tool connections, external tool runs, charters, iterations and change requests",
              _growth_tables(
                  "research_tool_connections", "external_tool_runs", "research_charter_versions",
                  "research_iterations", "research_change_requests", "stale_output_marks")),
    Migration(13, "legal_snapshots",
              "add legal as-of snapshots, authoritative text versions and contrary-authority reports",
              _growth_tables(
                  "legal_snapshots", "authoritative_text_versions",
                  "contrary_authority_reports")),
    Migration(14, "manuscript_publication",
              "add manuscript adaptations, reviewer responses, footnote maps and packages",
              _growth_tables(
                  "manuscript_adaptations", "reviewer_responses", "footnote_maps",
                  "submission_packages")),
    Migration(15, "portfolio_value",
              "add verified portfolios, portfolio items and typed value estimates",
              _growth_tables("portfolios", "portfolio_items", "value_estimates")),
    Migration(16, "novelty_classification",
              "add the novelty outcome columns to originality reports so a gap claim is graded "
              "separately from corpus proximity",
              _novelty_classification),
]


def plan(engine: Engine | None = None) -> dict:
    """What ``migrate`` would do. Read-only; the CLI and the API both show this."""
    engine = engine or get_engine()
    done = applied(engine)
    done_versions = {int(r["version"]) for r in done}
    by_version = {s.version: s for s in STEPS}
    modified = [r["name"] for r in done
                if r["version"] in by_version and by_version[r["version"]].checksum() != r["checksum"]]
    gap_tables = missing_tables(engine)
    gap_columns = missing_columns(engine)
    gap_indexes = missing_indexes(engine)
    return {
        "current_version": max(done_versions) if done_versions else 0,
        "head_version": max(by_version),
        "applied": [{**r, "applied_at": str(r["applied_at"])} for r in done],
        "pending": [{"version": s.version, "name": s.name, "summary": s.summary}
                    for s in STEPS if s.version not in done_versions],
        "modified_steps": modified,
        "missing_columns": gap_columns,
        "missing_indexes": gap_indexes,
        "drift": {
            "missing_tables": gap_tables,
            "missing_columns": gap_columns,
            "missing_indexes": gap_indexes,
            "note": ("the ledger says these steps ran but the objects are gone; migrate() recreates "
                     "them empty and never touches the rows that remain" if (
                         gap_tables or gap_columns or gap_indexes) else "nothing to repair"),
        },
        "up_to_date": not [s for s in STEPS if s.version not in done_versions] and not (
            gap_tables or gap_columns or gap_indexes),
        "policy": "additive only — this module will not drop, rename or truncate anything",
    }


def repair(engine: Engine | None = None, *, apply: bool = True) -> dict:
    """Re-create objects a versioned step already claims to have built. Additive, and repeatable.

    This is the half of migration that a version ledger cannot express: the step ran on this
    machine months ago, then something removed a table or the release added a column to an old
    table. Recording it again would lie about when it happened, so it is reported as repair.
    """
    engine = engine or get_engine()
    from legalresearch.db.base import Base

    gone = missing_tables(engine)
    recreated: list[str] = []
    if gone and apply:
        Base.metadata.create_all(engine, checkfirst=True)
        recreated = [t for t in gone if t not in missing_tables(engine)]
    additions = sync_additions(engine, apply=apply)
    return {
        "tables_missing": gone,
        "tables_recreated": recreated,
        "columns": additions,
        "would_change": bool(gone or additions["columns_detected"] or additions["indexes_detected"]),
        "applied": apply,
        "note": "recreated tables are empty; no existing row, column or index was removed",
    }


def migrate(engine: Engine | None = None, *, apply: bool = True) -> dict:
    """Run the pending steps in order, then repair drift. Each step commits on its own."""
    from legalresearch.domain.timeutils import utc_now

    engine = engine or get_engine()
    ensure_ledger(engine)
    before = plan(engine)
    ran: list[dict] = []
    for step in STEPS:
        if step.version in {int(a["version"]) for a in before["applied"]}:
            continue
        if not apply:
            ran.append({"version": step.version, "name": step.name, "result": "would run"})
            continue
        result = step.apply(engine)
        with engine.begin() as conn:
            conn.execute(text(
                f'INSERT INTO "{SCHEMA_VERSION_TABLE}" (version, name, applied_at, summary, '  # nosec B608 - SCHEMA_VERSION_TABLE is a module constant
                "checksum) VALUES (:v, :n, :at, :s, :c)"),
                {"v": step.version, "n": step.name, "at": utc_now(),
                 "s": f"{step.summary} — {result}"[:1000], "c": step.checksum()})
        ran.append({"version": step.version, "name": step.name, "result": result})
    fixed = repair(engine, apply=apply)
    after = plan(engine)
    return {
        "applied_steps": ran,
        "repair": fixed,
        "dry_run": not apply,
        "before": {"version": before["current_version"], "pending": len(before["pending"])},
        "after": {"version": after["current_version"], "pending": len(after["pending"]),
                  "up_to_date": after["up_to_date"]},
        "missing_columns": after["missing_columns"],
        "modified_steps": after["modified_steps"],
        "policy": "additive only; nothing was dropped, renamed or truncated",
    }
