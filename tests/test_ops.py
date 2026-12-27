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

import json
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


def test_import_regenerates_the_globally_unique_flow_run_code(env):
    """A bundle must import beside the project it came from.

    ``flow_runs.code`` is unique across the whole database rather than within a project, so an
    importer that keeps the exported code cannot restore into the same installation — and the
    durable queue, its checkpoints and its run state are exactly the rows a restore exists for.
    """
    client, settings = env
    code = _project(client, "OPS-FLOW")
    with session_scope() as session:
        project = session.scalar(select(models.ResearchProject)
                                 .where(models.ResearchProject.code == code))
        session.add(models.FlowRun(project_id=project.id, code="FLOW-AAAAAAAAAA",
                                   status="WAITING_HUMAN", current_phase="topics",
                                   next_action="choose_topic", stop_reason="approve one topic"))
        session.flush()
        exported = bundle_ops.export_project(session, project, settings)
        session.commit()
    assert exported["status"] == "exported"

    with session_scope() as session:
        imported = bundle_ops.import_project(
            session, settings.export_dir / exported["name"], settings,
            actor="Meera Krishnan", confirm="IMPORT")
        session.commit()
        new_project = session.scalar(select(models.ResearchProject)
                                     .where(models.ResearchProject.code == imported["code"]))
        runs = session.scalars(select(models.FlowRun)
                               .where(models.FlowRun.project_id == new_project.id)).all()
    assert len(runs) == 1, "the imported copy carries its run so the journey can resume"
    assert runs[0].code != "FLOW-AAAAAAAAAA"
    assert (runs[0].status, runs[0].current_phase, runs[0].next_action) == (
        "WAITING_HUMAN", "topics", "choose_topic")

    with session_scope() as session:
        originals = session.scalars(select(models.FlowRun)
                                    .where(models.FlowRun.code == "FLOW-AAAAAAAAAA")).all()
    assert len(originals) == 1, "the exported project keeps its own run untouched"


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


def test_diagnostics_redacts_seeded_secrets_and_research_payload(env):
    client, settings = env
    _project(client)
    secret_settings = settings.model_copy(update={
        "openai_compatible_api_key": "sk-ops002-seeded-0123456789abcdef",
        "courtlistener_api_token": "courtlistener-ops002-seeded-token",
    })
    manuscript = "MANUSCRIPT_SENTINEL_DO_NOT_EXPORT_9f2a"
    source_body = "CONFIDENTIAL_SOURCE_SENTINEL_DO_NOT_EXPORT_7c1b"
    home = str(Path.home())
    error = (f"failed {home}\\vault api_key=sk-ops002-seeded-0123456789abcdef "
             f"https://alice:s3cr3t-pass@example.test/q?token=QUERYSECRET123456 "
             f"Bearer BEARERTOKEN123456789 mail=reviewer@example.test")
    with session_scope() as session:
        project = session.scalar(select(models.ResearchProject)
                                 .where(models.ResearchProject.code == "OPS-TEST"))
        project.abstract = f"{manuscript} {source_body}"
        task = models.ResearchTask(project_id=project.id, code="T-OPS002",
                                   name="sensitive task", description=manuscript,
                                   input_payload={"body": manuscript},
                                   output_payload={"draft": manuscript})
        source = models.ResearchSource(
            project_id=project.id, code="S-OPS002", dedupe_key="ops002-dedupe",
            kind=SourceKind.PRIMARY_LEGAL_AUTHORITY, title="Source metadata title",
            abstract=source_body, notes=source_body)
        run = models.WorkflowRun(project_id=project.id, name="leaky",
                                 status=TaskStatus.FAILED, error=error,
                                 state={"draft": manuscript},
                                 summary={"source": source_body})
        queued = models.RunQueue(project_id=project.id, step_code="S07-discovery",
                                 state="FAILED",
                                 payload_json={"manuscript": manuscript,
                                               "api_key": "QUEUEKEY123456"},
                                 last_error=error)
        session.add_all([task, source, run, queued])
        session.commit()
        preview = diag_ops.preview_report(session, secret_settings)
        diag_dir = Path(secret_settings.log_dir) / "diagnostics"
        assert preview["writes_file"] is False
        assert not diag_dir.exists() or not list(diag_dir.glob("*.json"))
        exported = diag_ops.export_report(
            session, secret_settings, preview_sha256=preview["preview_sha256"],
            require_preview=True)
        report = diag_ops.collect(session, secret_settings)
    preview_text = json.dumps(preview, default=str)
    export_text = Path(exported["path"]).read_text(encoding="utf-8")
    report_text = json.dumps(report, default=str)
    forbidden = [manuscript, source_body, "sk-ops002-seeded-0123456789abcdef",
                 "courtlistener-ops002-seeded-token", "s3cr3t-pass", "QUERYSECRET123456",
                 "BEARERTOKEN123456789", "reviewer@example.test", "QUEUEKEY123456"]
    home_escaped = json.dumps(home)[1:-1]
    for blob in (preview_text, export_text, report_text):
        for value in forbidden:
            assert value not in blob
        assert home.lower() not in blob.lower()
        assert home_escaped.lower() not in blob.lower()
    assert report["evidence"]["labels"] == list(diag_ops.EVIDENCE_TYPES)
    assert report["evidence"]["applied"]["model"] == "local_model"
    assert report["evidence"]["applied"]["approvals"] == "human_reviewed"
    assert report["evidence"]["applied"]["runs"] == "fixture"
    assert report["model"]["evidence_type"] == "local_model"
    assert report["queue"]["failed"] >= 1
    assert report["queue"]["recent"]
    assert "payload_json" not in report["queue"]["recent"][0]
    assert report["exceptions"]["redacted"] is True
    exception_sources = {row["source"] for row in report["exceptions"]["summaries"]}
    assert {"workflow_run", "run_queue"} <= exception_sources
    assert report["versions"]["report_format"] == "lexresearch.diagnostic/1"
    assert report["versions"]["schema_current"] == report["schema"]["current_version"]
    assert report["versions"]["schema_head"] == report["schema"]["head_version"]
    assert report["versions"]["schema_up_to_date"] == report["schema"]["up_to_date"]
    assert report["health"]["database_reachable"] is True
    assert report["health"]["queue_failed"] >= 1
    assert report["health"]["status"] != "ok"
    assert report["integrity"]["algorithm"] == "sha256"


def test_diagnostic_export_requires_matching_preview_and_verifies_integrity(env, tmp_path):
    _, settings = env
    diag_dir = Path(settings.log_dir) / "diagnostics"
    with session_scope() as session:
        first = diag_ops.preview_report(session, settings)
        second = diag_ops.preview_report(session, settings)
        assert first["preview_sha256"] == second["preview_sha256"]
        assert first["preview_sha256"] == diag_ops.preview_fingerprint()
        assert first["writes_file"] is False and first["bytes"] > 0
        assert not diag_dir.exists() or not list(diag_dir.glob("diagnostic-*.json"))
        with pytest.raises(ValueError):
            diag_ops.export_report(session, settings, require_preview=True)
        with pytest.raises(ValueError):
            diag_ops.export_report(session, settings, preview_sha256="0" * 64,
                                   require_preview=True)
        assert not diag_dir.exists() or not list(diag_dir.glob("diagnostic-*.json"))
        written = diag_ops.export_report(
            session, settings, preview_sha256=first["preview_sha256"], require_preview=True)
    path = Path(written["path"])
    assert path.is_file()
    assert written["preview_sha256"] == first["preview_sha256"]
    verified = diag_ops.verify_report(path)
    assert verified["ok"] is True
    assert verified["expected_sha256"] == verified["computed_sha256"]
    assert verified["file_sha256"] == written["sha256"]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["report"]["excludes"] == list(diag_ops.EXCLUDES)
    assert data["report"]["preview_sha256"] == first["preview_sha256"]
    tampered = tmp_path / "tampered.json"
    data["host"]["machine"] = "another-machine"
    tampered.write_text(json.dumps(data), encoding="utf-8")
    assert diag_ops.verify_report(tampered)["ok"] is False


def test_ops_diagnostics_export_requires_preview_via_api(env):
    client, settings = env
    _project(client)
    preview = client.get(f"{API_PREFIX}/ops/diagnostics/preview")
    assert preview.status_code == 200, preview.text
    pbody = preview.json()
    assert pbody["writes_file"] is False
    token = pbody["preview_sha256"]
    diag_dir = Path(settings.log_dir) / "diagnostics"
    assert not diag_dir.exists() or not list(diag_dir.glob("diagnostic-*.json"))
    refused = client.post(f"{API_PREFIX}/ops/diagnostics/export", json={"actor": "Meera"})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "preview_required"
    assert refused.json()["error"]["preview_sha256"] == token
    mismatch = client.post(f"{API_PREFIX}/ops/diagnostics/export",
                           json={"actor": "Meera", "preview_sha256": "f" * 64})
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "preview_mismatch"
    assert not diag_dir.exists() or not list(diag_dir.glob("diagnostic-*.json"))
    ok = client.post(f"{API_PREFIX}/ops/diagnostics/export",
                     json={"actor": "Meera", "preview_sha256": token})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "written"
    assert body["preview_sha256"] == token
    assert Path(body["path"]).is_file()
    assert body["integrity"]["payload_sha256"]
    with session_scope() as session:
        audit = session.scalar(
            select(models.AuditLog)
            .where(models.AuditLog.action == "ops.diagnostic_exported")
            .order_by(models.AuditLog.id.desc()))
        assert audit is not None


def test_cli_diagnose_requires_preview_confirmation_before_export(env, monkeypatch, capsys):
    from legalresearch import cli
    from legalresearch.ops import logsetup

    _, settings = env
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(logsetup, "configure_logging", lambda *a, **k: {})
    parser = cli.build_parser()
    assert cli.cmd_ops(parser.parse_args(["ops", "diagnose", "--export"])) == 2
    refusal = capsys.readouterr().out
    assert "export refused" in refusal
    assert diag_ops.preview_fingerprint() in refusal
    assert cli.cmd_ops(parser.parse_args(["ops", "diagnose", "--preview", "--json"])) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["writes_file"] is False
    assert cli.cmd_ops(parser.parse_args([
        "ops", "diagnose", "--export", "--confirm-sha256", preview["preview_sha256"],
    ])) == 0
    written = capsys.readouterr().out
    assert "report:" in written
    diag_dir = Path(settings.log_dir) / "diagnostics"
    assert len(list(diag_dir.glob("diagnostic-*.json"))) == 1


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
