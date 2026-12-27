"""The migration ledger, tested against a database that already holds research.

The brief asks for migrations and forbids destructive database operations. Those two meet in only one
design: steps that add, a ledger that records them, and a repair path for the case a ledger cannot
express — a step that ran months ago whose table has since gone. These tests hold that line, because a
migration that silently rewrote a column would destroy the record this whole application exists to keep.
"""
from __future__ import annotations

import pytest
from sqlalchemy import inspect, text

from legalresearch.db import base as db_base
from legalresearch.db import migrations as mig


@pytest.fixture
def bare(tmp_path):
    """An empty database with the global engine pointed at it.

    Every test here mutates schema, so each one gets its own file and the process-wide engine is
    restored afterwards; nothing in this module may touch the real research database.
    """
    saved = (db_base._engine, db_base._SessionFactory)
    eng = db_base.set_engine_for_url(f"sqlite:///{(tmp_path / 'ledger.sqlite3').as_posix()}")
    try:
        yield eng
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def engine(bare):
    """The same database after the ledger has built it once, which is the state a repair starts from."""
    mig.migrate(bare)
    return bare


# ------------------------------------------------------------ the statement guard

def test_only_creation_and_addition_pass_the_guard():
    for sql in (
        'CREATE TABLE IF NOT EXISTS "notes" (id INTEGER PRIMARY KEY)',
        "CREATE INDEX ix_notes_code ON notes (code)",
        'ALTER TABLE "documents" ADD COLUMN "text_quality" VARCHAR(24)',
    ):
        mig.assert_additive(sql)  # must not raise


@pytest.mark.parametrize("sql", [
    "DROP TABLE documents",
    "ALTER TABLE documents DROP COLUMN text_quality",
    "ALTER TABLE documents RENAME TO documents_old",
    "TRUNCATE TABLE documents",
    "DELETE FROM documents WHERE 1=1",
    "UPDATE documents SET text_quality = 'X'",
    "CREATE TABLE documents AS SELECT * FROM sources",
    "",
    "   ",
])
def test_the_guard_refuses_every_destructive_shape(sql):
    with pytest.raises((PermissionError, ValueError)):
        mig.assert_additive(sql)


def test_a_ctas_that_would_replace_a_table_is_refused():
    """SQLite answers CREATE TABLE … AS SELECT by rebuilding the table, so the prefix alone lies."""
    with pytest.raises(PermissionError):
        mig.assert_additive("CREATE TABLE documents AS SELECT * FROM research_sources")


def test_run_sql_refuses_before_touching_the_database(engine):
    with pytest.raises(PermissionError):
        mig.run_sql(engine, ['CREATE TABLE fine (id INTEGER)', "DROP TABLE fine"])
    assert "fine" not in inspect(engine).get_table_names()


# ------------------------------------------------------------------ the ledger

def test_migrate_records_each_step_once(bare):
    out = mig.migrate(bare)
    expected = list(range(1, 17))
    assert [s["version"] for s in out["applied_steps"]] == expected
    rows = mig.applied(bare)
    assert {int(r["version"]) for r in rows} == set(expected)
    assert all(r["checksum"] for r in rows)
    assert out["after"]["up_to_date"] is True


def test_migrate_is_idempotent(bare):
    mig.migrate(bare)
    again = mig.migrate(bare)
    assert again["applied_steps"] == [], "a recorded step must never run a second time"
    assert again["after"]["version"] == 16
    assert again["repair"]["tables_missing"] == []
    assert again["missing_columns"] == {}


def test_dry_run_plans_without_changing_anything(bare):
    def tables():
        # The ledger table itself is created even by a plan; no research table may appear.
        return set(inspect(bare).get_table_names()) - {mig.SCHEMA_VERSION_TABLE}

    before = tables()
    out = mig.migrate(bare, apply=False)
    assert out["dry_run"] is True
    assert {s["result"] for s in out["applied_steps"]} == {"would run"}
    assert tables() == before
    assert mig.applied(bare) == []


def test_an_edited_step_is_reported_not_rerun(bare):
    mig.migrate(bare)
    with bare.begin() as conn:
        conn.execute(text(
            f"UPDATE {mig.SCHEMA_VERSION_TABLE} SET checksum = 'changed' WHERE version = 2"))
    plan = mig.plan(bare)
    assert plan["modified_steps"] == ["planning_tables"]
    assert mig.migrate(bare)["applied_steps"] == [], (
        "a step whose description changed is surfaced, not silently replayed")


# -------------------------------------------------------------------- the drift

def test_a_table_added_by_a_release_needs_no_new_ledger_step(bare):
    """`cfp_capture_snapshots` and `venue_assessments` ship as models only: repair creates them.

    This is the deliberate route for an append-only table with no existing rows to backfill. Cutting a
    17th step would describe a change the ledger never had to make, and it would collide with the
    checksum guard once released.
    """
    new_tables = ("cfp_capture_snapshots", "venue_assessments")
    mig.migrate(bare)
    assert mig.plan(bare)["head_version"] == 16
    assert set(new_tables) <= set(inspect(bare).get_table_names())

    with bare.begin() as conn:
        for table in new_tables:
            conn.execute(text(f'DROP TABLE "{table}"'))
    assert set(new_tables) <= set(mig.missing_tables(bare))

    out = mig.migrate(bare)
    assert out["applied_steps"] == [], "no pending step should be needed to land a new table"
    assert set(new_tables) <= set(out["repair"]["tables_recreated"])
    assert out["after"]["version"] == 16, "the schema head stayed where the tests pin it"


def test_a_missing_table_is_recreated_and_other_rows_survive(engine):
    from legalresearch.db import models
    from legalresearch.services import projects as project_service

    with db_base.session_scope() as session:
        project = project_service.create_project(session, title="A study that must not be lost")
        kept = project.code
        session.add(models.TopicCandidate(
            project_id=project.id, code="TOPIC-7", working_title="A candidate worth keeping"))

    # Simulate what an errant tool does to a research database: one table gone, the rest intact.
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE documents"))
    assert "documents" in mig.missing_tables(engine)

    out = mig.migrate(engine)
    assert "documents" in out["repair"]["tables_missing"]
    assert "documents" in out["repair"]["tables_recreated"]
    assert "documents" not in mig.missing_tables(engine)

    with engine.connect() as conn:
        codes = [r[0] for r in conn.execute(text("SELECT code FROM research_projects")).all()]
        kept_rows = [r[0] for r in conn.execute(
            text("SELECT code FROM topic_candidates WHERE working_title LIKE 'A candidate%'")).all()]
    assert codes == [kept], "a repair may not disturb the projects already recorded"
    assert kept_rows == ["TOPIC-7"], "a repair may not empty a table it did not touch"


def test_a_column_added_by_a_release_is_repaired_in_place(engine):
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE "topic_candidates" DROP COLUMN "decision_note"'))
    missing = mig.missing_columns(engine)
    assert missing.get("topic_candidates") == ["decision_note"]

    report = mig.plan(engine)
    assert report["drift"]["missing_columns"] == {"topic_candidates": ["decision_note"]}
    assert report["up_to_date"] is False

    out = mig.migrate(engine)
    assert out["missing_columns"] == {}
    assert out["repair"]["columns"]["columns_added"] == {"topic_candidates": ["decision_note"]}
    cols = {c["name"] for c in inspect(engine).get_columns("topic_candidates")}
    assert "decision_note" in cols and "working_title" in cols, "the repair adds; it does not rebuild"


def test_a_non_null_column_with_no_literal_default_is_reported_not_forced(engine):
    """A timestamp column whose only default is a callable has no literal to backfill with."""
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE "topic_candidates" DROP COLUMN "generated_at"'))
    out = mig.sync_additions(engine)
    assert "generated_at" in out["columns_detected"]["topic_candidates"]
    assert out["columns_added"].get("topic_candidates", []) == []
    assert any("generated_at" in reason for reason in out["blocked"]["topic_candidates"])
    assert "generated_at" not in {c["name"] for c in inspect(engine).get_columns("topic_candidates")}


def test_the_new_tables_are_part_of_every_database_made_here(bare):
    mig.migrate(bare)
    present = set(inspect(bare).get_table_names())
    assert {"schema_migrations", "topic_candidates", "research_protocols", "scheduled_jobs"} <= present
    assert len(present) >= 85, "the ledger must not quietly build a smaller schema than the models"
    assert {"research_profile_versions", "opportunities", "research_candidates",
            "source_access_cases", "qualification_assessments", "research_charter_versions",
            "research_iterations", "research_change_requests", "stale_output_marks",
            "legal_snapshots", "contrary_authority_reports", "manuscript_adaptations",
            "readiness_assessments", "submission_packages", "footnote_maps",
            "portfolio_items", "value_estimates"} <= present


def test_indexes_are_added_without_rebuilding_a_table(engine):
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX ix_topic_candidates_origin"))
    assert mig.missing_indexes(engine).get("topic_candidates") == ["ix_topic_candidates_origin"]
    out = mig.migrate(engine)
    assert out["missing_columns"] == {}
    names = {ix["name"] for ix in inspect(engine).get_indexes("topic_candidates")}
    assert "ix_topic_candidates_origin" in names and "ix_topic_candidates_status" in names


def test_a_fresh_install_has_the_queue_and_verification_objects(bare):
    mig.migrate(bare)
    insp = inspect(bare)
    tables = set(insp.get_table_names())
    assert {"run_queue", "run_events", "export_artifacts", "citation_verifications"} <= tables
    approval_columns = {c["name"] for c in insp.get_columns("approval_records")}
    assert {"scope_json", "consumed_at"} <= approval_columns
    assert "run_queue_id" in {c["name"] for c in insp.get_columns("api_usage")}
    assert "output_sha256" in {c["name"] for c in insp.get_columns("llm_calls")}
    index_names = {ix["name"] for ix in insp.get_indexes("run_queue")}
    assert "ux_run_queue_active_idem" in index_names


def test_a_v4_database_upgrades_to_v6_and_keeps_its_rows(bare):
    from legalresearch.db import models
    from legalresearch.services import projects as project_service

    mig.migrate(bare)
    with db_base.session_scope() as session:
        kept = project_service.create_project(session, title="A v4 project that must survive").code

    # Put the database back in the shape a v4 release left behind: the ledger forgets 5 and 6,
    # and the objects those steps created are gone. The research rows stay exactly as they are.
    with bare.begin() as conn:
        conn.execute(text(f"DELETE FROM {mig.SCHEMA_VERSION_TABLE} WHERE version >= 5"))
        for table in ("run_events", "export_artifacts", "citation_verifications", "run_queue"):
            conn.execute(text(f"DROP TABLE IF EXISTS {table}"))

    out = mig.migrate(bare)
    assert [s["version"] for s in out["applied_steps"]] == list(range(5, 17))
    assert out["after"]["version"] == 16
    with bare.connect() as conn:
        codes = [r[0] for r in conn.execute(text("SELECT code FROM research_projects")).all()]
    assert codes == [kept], "an upgrade may add objects, never lose a research row"
    assert models.RunQueue.__tablename__ in set(inspect(bare).get_table_names())


def test_the_novelty_outcome_columns_arrive_in_place(bare):
    """Step 16 has to work on the install that already holds reports, not only on a fresh file.

    A new database builds both columns from the models, which proves nothing about the operator's
    live file. So this rewinds exactly what step 16 owns — its ledger row and its two columns — and
    checks the upgrade restores them while leaving the stored finding alone, and that a report which
    predates the vocabulary reads as unclassified rather than being quietly promoted to a claim.
    """
    from legalresearch.db import models
    from legalresearch.services import projects as project_service

    mig.migrate(bare)
    with db_base.session_scope() as session:
        project = project_service.create_project(session, title="A report from before the vocabulary")
        row = models.OriginalityReport(
            project_id=project.id, code="ORG-OLD", version=1,
            finding="STRONGLY_DIFFERENTIATED",
            existing_landscape="written while the schema head was 15",
        )
        session.add(row)
        session.flush()
        stored_id = row.id

    with bare.begin() as conn:
        conn.execute(text(f"DELETE FROM {mig.SCHEMA_VERSION_TABLE} WHERE version = 16"))
        for column in ("novelty_class", "novelty_basis"):
            conn.execute(text(f'ALTER TABLE originality_reports DROP COLUMN "{column}"'))
    assert {"novelty_class", "novelty_basis"} & {
        c["name"] for c in inspect(bare).get_columns("originality_reports")} == set()

    out = mig.migrate(bare)
    assert [s["version"] for s in out["applied_steps"]] == [16]
    assert out["after"]["version"] == 16
    assert {"novelty_class", "novelty_basis"} <= {
        c["name"] for c in inspect(bare).get_columns("originality_reports")}

    with db_base.session_scope() as session:
        again = session.get(models.OriginalityReport, stored_id)
        assert again.existing_landscape == "written while the schema head was 15"
        assert str(again.novelty_class) == "UNCERTAIN", (
            "a report nobody classified at the time must not gain a novelty claim in retrospect")
        assert dict(again.novelty_basis or {}) == {}

    assert mig.migrate(bare)["applied_steps"] == [], "step 16 must be idempotent like every other"
