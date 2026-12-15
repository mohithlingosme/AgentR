"""Operations: online backups, retention, restore, export/import, diagnostics and boundaries.

These tests exercise the hardening layer rather than research behaviour. The assertions that
matter most are the refusals and the non-destruction guarantees:

* a backup is written through SQLite's online backup API, never by copying a live file, and a second
  backup never overwrites the first;
* pruning only removes this platform's own bundles and can never remove the newest one;
* restore and import require a literal confirmation and a named human at the API;
* cache cleanup cannot reach uploads, evidence, manuscripts or backups;
* reconciling a stale run changes the run row, not its checkpoints;
* importing a project creates a new code, resets paid-API approval and leaves jobs disabled.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import JobKind, SourceKind, StageId, TaskStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.ops import backup as backup_ops
from legalresearch.ops import diagnostics as diag_ops
from legalresearch.ops import export_project as bundle_ops
from legalresearch.ops import recovery as recovery_ops
from legalresearch.ops import storage as storage_ops
from legalresearch.scheduler import runner

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}


@pytest.fixture
def env(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'ops.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "ops.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        backup_dir=tmp_path / "data" / "backups",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        enable_scheduler=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        backup_retention=5,
        cache_cleanup_days=30,
    )
    settings.ensure_dirs()
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as client:
            client.headers.update(HUMAN)
            yield client, settings
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _project(client, code: str = "OPS-TEST") -> str:
    response = client.post(f"{API_PREFIX}/projects", json={
        "title": "Operations fixture project",
        "research_problem": "A project that exists so its backup can be tested.",
        "jurisdiction": "India",
        "code": code,
    })
    assert response.status_code == 201, response.text
    return response.json()["project"]["code"]


def _standalone_settings(tmp_path: Path) -> tuple[Settings, Path]:
    database = tmp_path / "standalone.db"
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE note (id INTEGER PRIMARY KEY, body TEXT)")
        connection.execute("INSERT INTO note (body) VALUES ('original')")
        connection.commit()
    finally:
        connection.close()
    settings = Settings(
        data_dir=tmp_path / "sdata",
        database_path=database,
        upload_dir=tmp_path / "sdata" / "uploads",
        cache_dir=tmp_path / "sdata" / "cache",
        output_dir=tmp_path / "sdata" / "out",
        export_dir=tmp_path / "sdata" / "exports",
        backup_dir=tmp_path / "sdata" / "backups",
        log_dir=tmp_path / "sdata" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        backup_retention=2,
    )
    settings.ensure_dirs()
    return settings, database


# --------------------------------------------------------------------------- backups


def test_backup_is_verified_and_never_overwrites(env):
    _, settings = env
    _project(env[0])
    first = backup_ops.create_backup(settings, label="one")
    second = backup_ops.create_backup(settings, label="two")
    assert first["backup"]["name"] != second["backup"]["name"]
    assert Path(first["backup"]["path"]).is_dir(), "a second backup must not replace the first"
    verified = backup_ops.verify_backup(first["backup"]["name"], settings)
    assert verified["ok"] is True, verified
    assert backup_ops.backup_status(settings)["count"] == 2


def test_pruning_keeps_newest_and_only_own_bundles(env, tmp_path):
    _, settings = env
    for index in range(3):
        backup_ops.create_backup(settings, label=f"keep-{index}")
    foreign = Path(settings.backup_dir) / "someone-elses-folder"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("not ours", encoding="utf-8")
    removed = backup_ops.prune_backups(settings, keep=1)
    assert len(removed) == 2
    assert foreign.is_dir(), "pruning must not touch directories this platform did not write"
    remaining = backup_ops.list_backups(settings)
    assert len(remaining) == 1, "only one own bundle may survive; the foreign directory is ignored"


def test_restore_requires_confirmation_and_takes_a_safety_backup(tmp_path):
    settings, database = _standalone_settings(tmp_path)
    created = backup_ops.create_backup(settings, label="before")
    name = created["backup"]["name"]
    with pytest.raises(PermissionError):
        backup_ops.restore_backup(name, settings, confirm="")
    connection = sqlite3.connect(database)
    try:
        connection.execute("UPDATE note SET body = 'changed'")
        connection.commit()
    finally:
        connection.close()
    result = backup_ops.restore_backup(name, settings, confirm="RESTORE")
    assert result["integrity"]["ok"] is True
    assert result["safety_backup"] and result["safety_backup"] != name
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT body FROM note").fetchone()[0] == "original"
    finally:
        connection.close()


# ------------------------------------------------------------------ export and import


def test_project_export_and_import_preserve_records_but_reset_paid_approval(env):
    client, settings = env
    code = _project(client)
    with session_scope() as session:
        project = session.scalar(select(models.ResearchProject)
                                 .where(models.ResearchProject.code == code))
        project.paid_api_approved = True
        session.add(models.ResearchQuestion(project_id=project.id, code="Q1",
                                            question="What is answerable?"))
        source = models.ResearchSource(
            project_id=project.id, code="S1", dedupe_key="s1",
            kind=SourceKind.SCHOLARLY_PUBLICATION, title="A source with a required child")
        session.add(source)
        session.flush()
        session.add(models.AcademicPaper(source_id=source.id, project_id=project.id))
        session.flush()
        exported = bundle_ops.export_project(session, project, settings)
        session.commit()
    assert exported["status"] == "exported"
    verified = bundle_ops.verify_bundle(settings.export_dir / exported["name"], settings)
    assert verified["ok"] is True, verified
    with session_scope() as session:
        imported = bundle_ops.import_project(
            session, settings.export_dir / exported["name"], settings,
            actor="Meera Krishnan", confirm="IMPORT")
        session.commit()
    assert imported["code"].endswith("-IMP")
    with session_scope() as session:
        new_project = session.scalar(select(models.ResearchProject)
                                     .where(models.ResearchProject.code == imported["code"]))
        assert new_project.paid_api_approved is False
        questions = session.scalars(select(models.ResearchQuestion)
                                    .where(models.ResearchQuestion.project_id == new_project.id)).all()
        assert len(questions) == 1
        imported_sources = session.scalars(select(models.ResearchSource)
                                           .where(models.ResearchSource.project_id
                                                  == new_project.id)).all()
        imported_papers = session.scalars(select(models.AcademicPaper)
                                          .where(models.AcademicPaper.project_id
                                                 == new_project.id)).all()
        assert len(imported_sources) == 1
        assert len(imported_papers) == 1
        assert imported_papers[0].source_id == imported_sources[0].id
        imported_jobs = session.scalars(select(models.ScheduledJob)
                                        .where(models.ScheduledJob.project_id == new_project.id)).all()
        assert imported_jobs == [] or all(not job.enabled for job in imported_jobs)


# ----------------------------------------------------------- storage and diagnostics


def test_cache_cleanup_cannot_reach_uploads(env):
    _, settings = env
    cache_file = Path(settings.cache_dir) / "old-cache.bin"
    upload_file = Path(settings.upload_dir) / "source.pdf"
    cache_file.write_bytes(b"cache")
    upload_file.write_bytes(b"source")
    old = (utc_now() - timedelta(days=90)).timestamp()
    os.utime(cache_file, (old, old))
    preview = storage_ops.cleanup_caches(settings, dry_run=True, older_than_days=30)
    assert preview["candidates"] == 1
    assert cache_file.exists()
    with pytest.raises(PermissionError):
        storage_ops.cleanup_caches(settings, dry_run=False, confirm="")
    applied = storage_ops.cleanup_caches(settings, dry_run=False, confirm="CLEAN CACHE",
                                         older_than_days=30)
    assert applied["removed"] == 1
    assert not cache_file.exists()
    assert upload_file.exists(), "uploads are outside the cleanup operation"
    checked = storage_ops.integrity_check(settings)
    assert checked["ok"] is True


def test_diagnostics_report_is_secret_free_and_exported(env):
    _, settings = env
    with session_scope() as session:
        report = diag_ops.collect(session, settings)
        exported = diag_ops.export_report(session, settings)
    assert report["format"] == "lexresearch.diagnostic/1"
    assert "database" in report and "model" in report and "scheduler" in report
    assert "status" in report["model"] and "configured_model" in report["model"]
    assert Path(exported["path"]).is_file()
    text = Path(exported["path"]).read_text(encoding="utf-8")
    assert "api_key" not in text.lower() or "redacted" in text.lower() or "***" in text


# ---------------------------------------------------------------- recovery, schedule


def test_reconcile_marks_stale_run_failed_and_keeps_checkpoints(env):
    _, settings = env
    with session_scope() as session:
        project = session.scalar(select(models.ResearchProject)
                                 .where(models.ResearchProject.code == "OPS-TEST"))
        if project is None:
            project = models.ResearchProject(code="OPS-TEST", title="Recovery fixture")
            session.add(project)
            session.flush()
        run = models.WorkflowRun(project_id=project.id, name="interrupted",
                                 status=TaskStatus.RUNNING,
                                 current_stage=StageId.LITERATURE_DISCOVERY,
                                 started_at=utc_now() - timedelta(hours=4))
        session.add(run)
        checkpoint = models.CheckpointRecord(project_id=project.id, scope="search",
                                             key="batch-1", payload={"page": 2})
        session.add(checkpoint)
        session.commit()
        picture = recovery_ops.report(session, settings, stale_minutes=30)
        assert len(picture["runs"]["possibly_interrupted"]) == 1
        assert picture["runs"]["running"][0]["project"] == "OPS-TEST"
        preview = recovery_ops.reconcile_stale_runs(session, settings, dry_run=True,
                                                    stale_minutes=30)
        session.commit()
        assert preview["count"] == 1
        assert run.status == TaskStatus.RUNNING, "a dry run changes nothing"
        applied = recovery_ops.reconcile_stale_runs(session, settings, dry_run=False,
                                                    confirm="RECONCILE", stale_minutes=30)
        session.commit()
        assert applied["count"] == 1
        assert run.status == TaskStatus.FAILED
        assert session.get(models.CheckpointRecord, checkpoint.id) is not None


def test_scheduled_maintenance_job_runs_as_scheduler(env):
    _, settings = env
    _project(env[0])
    with session_scope() as session:
        job = models.ScheduledJob(
            project_id=None, code="job-maint", name="Nightly backup",
            kind=JobKind.BACKUP.value, schedule_type="interval", interval_minutes=1440,
            enabled=False, payload={"label": "scheduled-test"})
        session.add(job)
        session.commit()
        before = backup_ops.backup_status(settings)["count"]
        outcome = runner.run_job(session, job, settings=settings)
        session.commit()
        assert outcome["status"] == "COMPLETED", outcome
        assert outcome["actor_kind"] == "SCHEDULER"
        assert job.last_status == "COMPLETED"
        assert backup_ops.backup_status(settings)["count"] == before + 1


# ------------------------------------------------------------------------ API refusals


def test_ops_api_requires_human_and_literal_confirmation(env):
    client, settings = env
    _project(client)
    created = client.post(f"{API_PREFIX}/ops/backups", json={"label": "api", "actor": "Meera"})
    assert created.status_code == 201, created.text
    name = created.json()["backup"]["name"]
    assert client.post(f"{API_PREFIX}/ops/backups/{name}/verify").status_code == 200
    for outside in ("..%5C..%5Coutside", "C%3A%5CWindows"):
        escaped = client.post(f"{API_PREFIX}/ops/backups/{outside}/verify")
        assert escaped.status_code in (404, 409), escaped.text
        assert escaped.json()["error"]["code"] in {"not_found", "ops_refused"}

    machine = client.post(f"{API_PREFIX}/ops/backups/restore",
                          json={"name": name, "actor": "agent-7", "confirm": "RESTORE"},
                          headers=MACHINE)
    assert machine.status_code == 403
    assert machine.json()["error"]["code"] == "human_actor_required"

    short = client.post(f"{API_PREFIX}/ops/backups/restore",
                        json={"name": name, "actor": "Meera", "confirm": ""})
    assert short.status_code == 409

    cleanup = client.post(f"{API_PREFIX}/ops/cache-cleanup",
                          json={"dry_run": False, "confirm": "CLEAN CACHE", "actor": "agent"},
                          headers=MACHINE)
    assert cleanup.status_code == 403

    reconcile = client.post(f"{API_PREFIX}/ops/recovery/reconcile",
                            json={"dry_run": False, "confirm": "RECONCILE", "actor": "agent"},
                            headers=MACHINE)
    assert reconcile.status_code == 403


def test_ops_diagnostics_and_version_are_readable(env):
    client, _ = env
    diagnostics = client.get(f"{API_PREFIX}/ops/diagnostics")
    assert diagnostics.status_code == 200
    body = diagnostics.json()
    assert body["database"]["reachable"] is True
    assert body["app"]["version"]
    version = client.get(f"{API_PREFIX}/ops/version")
    assert version.status_code == 200
    assert version.json()["backup_format"] == "lexresearch.backup/1"


def test_request_audit_is_committed_with_the_request(env):
    client, _ = env
    _project(client)
    with session_scope() as session:
        rows = session.scalars(
            select(models.AuditLog)
            .where(models.AuditLog.entity_type == "api_request")
            .order_by(models.AuditLog.id.desc())).all()
    assert any(row.action == "http.post" and row.entity_id.startswith("POST ")
               for row in rows)
