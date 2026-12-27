"""Agent least privilege and tool authorization (`LRAI-SEC-005`, REQ-055, REQ-057).

The guardrail is one sentence -- do not expose arbitrary shell execution or unrestricted filesystem
and network tools to agents -- and the acceptance test is another: every agent call is constrained
to its declared scope, a prohibited action is refused at runtime, and a successful model reply
cannot widen either. The tests here attack that in three layers:

* **Inventory** -- an AST scan of every module in `legalresearch.llm.agents` proves no shell,
  subprocess, filesystem, socket or HTTP client import or bare `open`/`exec`/`eval` exists, the
  external tool registry is never imported, and no model call is handed a `tools`/`functions`
  argument.
* **Runtime allowlist** -- `privilege.guard` refuses undeclared tables, cross-project rows, deletes
  and protected human-only fields before a statement reaches the database; `run_agent` rolls the
  attempt back and writes an `agent.scope_denied` audit row; the HTTP API answers 403.
* **Bounds** -- cancellation is a cooperative checkpoint between agents and is never swallowed as
  an agent error.
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.cancellation import RequestCancelled, install, remove
from legalresearch.config import PROJECT_ROOT, Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalGate, ApprovalState, VerificationStatus
from legalresearch.llm import agents
from legalresearch.llm.agents.privilege import AgentScopeViolation, guard
from legalresearch.services.projects import create_project

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
AGENT_DIR = PROJECT_ROOT / "src" / "legalresearch" / "llm" / "agents"

#: Everything an agent module may import from outside this package. A shell, filesystem or network
#: client added here would fail the inventory test even before the static gate ran.
ALLOWED_IMPORT_ROOTS = {
    "__future__", "contextlib", "contextvars", "dataclasses", "datetime", "json", "logging", "re",
    "statistics", "typing", "sqlalchemy",
}

#: Bare builtins no agent module may call.
FORBIDDEN_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "breakpoint"}

#: Keyword arguments that would hand a model a callable tool surface.
TOOL_KEYWORDS = {"tools", "functions", "tool_choice"}


def _agent_modules() -> list[Path]:
    return sorted(AGENT_DIR.glob("*.py"))


def _declared_tool_registry(root: Path) -> object:
    spec = importlib.util.spec_from_file_location(
        "check_prompt_isolation", PROJECT_ROOT / "scripts" / "check_prompt_isolation.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------- fixtures


@pytest.fixture
def settings(tmp_path):
    """An offline, unpaid configuration with its own temporary database."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'privilege.db').as_posix()}")
    init_schema(engine, with_fts=False)
    cfg = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "privilege.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        api_require_key=False,
    )
    cfg.ensure_dirs()
    try:
        yield cfg
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def projects(settings):  # noqa: ARG001 - the fixture owns the engine
    with session_scope() as db:
        first = create_project(db, title="Agent Privilege One", code="PRIV-1")
        second = create_project(db, title="Agent Privilege Two", code="PRIV-2")
        db.commit()
        return first.id, second.id


@pytest.fixture
def client(settings):
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    with TestClient(app) as test_client:
        test_client.headers.update({"X-Actor": "Meera Krishnan"})
        yield test_client


# --------------------------------------------------------------------- inventory


def test_agent_package_imports_no_shell_network_or_filesystem_module():
    findings: list[str] = []
    for path in _agent_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                root = name.split(".")[0]
                if root == "legalresearch":
                    if name.startswith("legalresearch.research_tools") or "external_tool" in name:
                        findings.append(f"{path.name}: imports {name}")
                elif root not in ALLOWED_IMPORT_ROOTS:
                    findings.append(f"{path.name}: imports {name}")
    assert findings == [], "agent modules must not import shell, network or filesystem modules"


def test_no_agent_module_calls_shell_exec_or_dynamic_import_builtins():
    findings: list[str] = []
    for path in _agent_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                findings.append(f"{path.name}:{node.lineno}: calls {node.func.id}()")
            for keyword in node.keywords or []:
                if keyword.arg in TOOL_KEYWORDS:
                    findings.append(f"{path.name}:{node.lineno}: passes {keyword.arg}=")
    assert findings == [], "agent modules must not expose shell, file or tool-call surfaces"


def test_no_agent_module_reaches_the_external_tool_registry():
    offenders = [path.name for path in _agent_modules()
                 if "research_tools" in path.read_text(encoding="utf-8")]
    assert offenders == [], "agents must not import or reach the human-invoked tool registry"


def test_every_agent_declares_a_scope_and_none_can_write_a_gate():
    gate = _declared_tool_registry(PROJECT_ROOT)
    assert set(agents.AGENT_CLASSES) <= set(agents.AGENT_SCOPE)
    assert set(agents.AGENT_SCOPE) <= set(agents.AGENT_CLASSES)
    for name in agents.AGENT_CLASSES:
        entry = agents.AGENT_SCOPE[name]
        assert isinstance(entry.get("reads"), tuple), name
        assert isinstance(entry.get("writes"), tuple), name
        forbidden = set(entry["writes"]) & gate.FORBIDDEN_WRITES
        assert forbidden == set(), f"{name} declares forbidden writes {sorted(forbidden)}"


# --------------------------------------------------------------------- runtime allowlist


def test_guard_refuses_a_table_outside_the_declared_scope(projects):
    first, _second = projects
    with session_scope() as db:
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "research_director", first):
                db.add(models.CostEntry(project_id=first, entry_code="COST-PWN", item="x"))
                db.flush()
        assert exc.value.table == "CostEntry"
        assert exc.value.operation == "CREATE"
        db.rollback()
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(models.CostEntry)) == 0


def test_guard_refuses_a_write_into_another_project(projects):
    first, second = projects
    with session_scope() as db:
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "research_director", first):
                db.add(models.ResearchQuestion(
                    project_id=second, code="Q-CROSS", question="written into the wrong project"))
                db.flush()
        assert exc.value.table == "ResearchQuestion"
        assert str(second) in exc.value.detail
        db.rollback()
    with session_scope() as db:
        row = db.scalars(select(models.ResearchQuestion).where(
            models.ResearchQuestion.code == "Q-CROSS")).first()
        assert row is None


def test_guard_refuses_updating_a_row_belonging_to_another_project(projects):
    first, second = projects
    with session_scope() as db:
        row = models.ResearchQuestion(project_id=second, code="Q-OTHER", question="original")
        db.add(row)
        db.flush()
        row_id = row.id
        db.commit()
    with session_scope() as db:
        row = db.get(models.ResearchQuestion, row_id)
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "research_director", first):
                row.question = "changed by another project's agent"
                db.flush()
        assert exc.value.operation == "WRITE"
        db.rollback()
    with session_scope() as db:
        assert db.get(models.ResearchQuestion, row_id).question == "original"


def test_guard_refuses_a_section_whose_manuscript_is_in_another_project(projects):
    first, second = projects
    with session_scope() as db:
        version = models.ManuscriptVersion(project_id=second, version=1)
        db.add(version)
        db.flush()
        version_id = version.id
        db.commit()
    with session_scope() as db:
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "scholarly_writing", first):
                db.add(models.ManuscriptSection(manuscript_id=version_id, ordinal=1,
                                                heading="Cross-project draft"))
                db.flush()
        assert exc.value.table == "ManuscriptSection"
        db.rollback()
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(models.ManuscriptSection)) == 0


def test_guard_refuses_every_delete_from_an_agent_run(projects):
    first, _second = projects
    with session_scope() as db:
        row = models.ResearchQuestion(project_id=first, code="Q-DELETE", question="keep me")
        db.add(row)
        db.flush()
        row_id = row.id
        db.commit()
    with session_scope() as db:
        row = db.get(models.ResearchQuestion, row_id)
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "research_director", first):
                db.delete(row)
                db.flush()
        assert exc.value.operation == "DELETE"
        db.rollback()
    with session_scope() as db:
        assert db.get(models.ResearchQuestion, row_id) is not None


def test_guard_refuses_raising_a_claim_to_verified(projects):
    first, _second = projects
    with session_scope() as db:
        claim = models.ExtractedClaim(
            project_id=first, code="CLM-PRIV", claim_text="Machine derived proposition",
            verification_status=VerificationStatus.NOT_VERIFIED)
        db.add(claim)
        db.flush()
        claim_id = claim.id
        db.commit()
    with session_scope() as db:
        claim = db.get(models.ExtractedClaim, claim_id)
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "evidence_auditor", first):
                claim.verification_status = VerificationStatus.VERIFIED
                db.flush()
        assert "verification_status" in str(exc.value)
        db.rollback()
    with session_scope() as db:
        assert db.get(models.ExtractedClaim, claim_id).verification_status == (
            VerificationStatus.NOT_VERIFIED)
    with session_scope() as db:
        with pytest.raises(AgentScopeViolation):
            with guard(db, "evidence_auditor", first):
                db.add(models.ExtractedClaim(
                    project_id=first, code="CLM-SELF", claim_text="Self-verified claim",
                    verification_status=VerificationStatus.VERIFIED))
                db.flush()
        db.rollback()


def test_a_gate_may_only_be_opened_pending_and_never_decided_by_an_agent(projects):
    first, _second = projects
    with session_scope() as db:
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "originality_position", first):
                db.add(models.ApprovalRecord(
                    project_id=first, gate=ApprovalGate.ORIGINALITY_CONCLUSION,
                    state=ApprovalState.APPROVED))
                db.flush()
        assert "PENDING" in str(exc.value)
        db.rollback()
    with session_scope() as db:
        with guard(db, "originality_position", first):
            db.add(models.ApprovalRecord(
                project_id=first, gate=ApprovalGate.ORIGINALITY_CONCLUSION,
                state=ApprovalState.PENDING))
            db.flush()
    with session_scope() as db:
        rows = list(db.scalars(select(models.ApprovalRecord).where(
            models.ApprovalRecord.project_id == first)).all())
        assert [row.state for row in rows] == [ApprovalState.PENDING]


def test_a_manuscript_cannot_be_marked_approved_by_an_agent(projects):
    first, _second = projects
    with session_scope() as db:
        version = models.ManuscriptVersion(
            project_id=first, version=1, approval_state=ApprovalState.PENDING)
        db.add(version)
        db.flush()
        version_id = version.id
        db.commit()
    with session_scope() as db:
        version = db.get(models.ManuscriptVersion, version_id)
        with pytest.raises(AgentScopeViolation) as exc:
            with guard(db, "scholarly_writing", first):
                version.approval_state = ApprovalState.APPROVED
                db.flush()
        assert "approval_state" in str(exc.value)
        db.rollback()
    with session_scope() as db:
        assert db.get(models.ManuscriptVersion, version_id).approval_state == (
            ApprovalState.PENDING)


def test_guard_allows_the_declared_work_of_the_same_project(projects):
    first, _second = projects
    with session_scope() as db:
        with guard(db, "research_director", first):
            db.add(models.ResearchQuestion(
                project_id=first, code="Q-OK", question="Is liability shared across the chain?"))
            db.flush()
    with session_scope() as db:
        count = db.scalar(select(func.count()).select_from(models.ResearchQuestion).where(
            models.ResearchQuestion.project_id == first,
            models.ResearchQuestion.code == "Q-OK"))
        assert count == 1


# --------------------------------------------------------------------- run_agent / API / bounds


def _attempt_undeclared_write(self, payload=None):  # noqa: ARG001
    self.session.add(models.CostEntry(
        project_id=self.project_id, entry_code="COST-EVIL", item="agent spend"))
    self.session.flush()
    raise AssertionError("the guard must raise before this line")


def test_run_agent_rolls_back_audits_and_reraises_an_undeclared_write(
        monkeypatch, settings, projects):
    first, _second = projects
    monkeypatch.setattr(agents.AGENT_CLASSES["research_director"], "run",
                        _attempt_undeclared_write)
    with session_scope() as db:
        with pytest.raises(AgentScopeViolation):
            agents.run_agent("research_director", db, first, settings=settings)
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(models.CostEntry)) == 0
        rows = list(db.scalars(select(models.AuditLog).where(
            models.AuditLog.project_id == first,
            models.AuditLog.action == "agent.scope_denied")).all())
        assert len(rows) == 1
        assert rows[0].actor == "research_director"
        assert rows[0].after.get("table") == "CostEntry"
        assert rows[0].after.get("operation") == "CREATE"


def test_run_all_reports_a_scope_violation_and_keeps_its_audit(
        monkeypatch, settings, projects):
    first, _second = projects
    monkeypatch.setattr(agents.AGENT_CLASSES["research_director"], "run",
                        _attempt_undeclared_write)
    with session_scope() as db:
        results = agents.run_all(db, first, names=["research_director"], settings=settings)
    assert results["research_director"]["status"] == "ERROR"
    assert "AgentScopeViolation" in results["research_director"]["error"]
    with session_scope() as db:
        count = db.scalar(select(func.count()).select_from(models.AuditLog).where(
            models.AuditLog.project_id == first,
            models.AuditLog.action == "agent.scope_denied"))
        assert count == 1


def test_the_api_refuses_an_agent_scope_violation_with_403(monkeypatch, client):
    created = client.post(f"{API_PREFIX}/projects", json={
        "title": "Privilege API Project", "code": "PRIV-API", "jurisdiction": "India"})
    assert created.status_code == 201, created.text
    monkeypatch.setattr(agents.AGENT_CLASSES["research_director"], "run",
                        _attempt_undeclared_write)
    response = client.post(
        f"{API_PREFIX}/projects/PRIV-API/agents/research_director/run",
        json={"actor": "Meera Krishnan", "payload": {}}, headers=HUMAN)
    assert response.status_code == 403, response.text
    error = response.json()["error"]
    assert error["code"] == "agent_scope_denied"
    assert error["agent"] == "research_director"
    assert error["table"] == "CostEntry"


def test_run_all_refuses_to_start_when_cancellation_is_requested(settings, projects):
    first, _second = projects
    token = install(lambda: "cancelled by the user")
    try:
        with session_scope() as db:
            with pytest.raises(RequestCancelled):
                agents.run_all(db, first, names=["research_director"], settings=settings)
    finally:
        remove(token)
    with session_scope() as db:
        decisions = db.scalar(select(func.count()).select_from(models.ProjectDecision).where(
            models.ProjectDecision.project_id == first))
        assert decisions == 0


def _cancelled_run(self, payload=None):  # noqa: ARG001
    raise RequestCancelled("stop requested")


def test_cancellation_is_not_swallowed_as_an_agent_error(monkeypatch, settings, projects):
    first, _second = projects
    monkeypatch.setattr(agents.AGENT_CLASSES["research_director"], "run", _cancelled_run)
    with session_scope() as db:
        with pytest.raises(RequestCancelled):
            agents.run_all(db, first, names=["research_director"], settings=settings)


def test_an_offline_roster_run_needs_no_privilege_escape(settings, projects):
    first, _second = projects
    with session_scope() as db:
        results = agents.run_all(db, first, settings=settings)
    assert set(results) == set(agents.ORDER)
    errored = {name: row for name, row in results.items() if row.get("status") == "ERROR"}
    assert errored == {}
    with session_scope() as db:
        denied = db.scalar(select(func.count()).select_from(models.AuditLog).where(
            models.AuditLog.project_id == first,
            models.AuditLog.action == "agent.scope_denied"))
        assert denied == 0
