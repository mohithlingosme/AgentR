"""Where a project sits in the workflow, and what the API is allowed to say about it.

``current_stage`` is the line a workbench header shows and the answer a researcher gives when
someone asks how far the work has got. Two failures are worth a test file rather than a comment:

* **a silent jump.** Moving from topic discovery to case-law analysis in one click passes over seven
  stages that were never done. That is a legitimate thing for a person to decide — and a misleading
  thing for the platform to record as though nothing happened, so the route now names the stages the
  move skipped and the audit row keeps them;
* **a lost write.** The pipeline parks a project at a stage while a browser tab that was opened
  earlier saves the stage it read. Before ``expected_stage`` existed, the older write simply won.

Direction is deliberately *not* restricted: research returns to earlier phases and a single-step run
against an existing corpus jumps ahead. What the backend owns is the vocabulary (400 with the 16
stages listed), the precondition (409 ``stale_version``), and the description of the move. No screen
decides any of that.
"""
from __future__ import annotations

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain import stages as stage_rules
from legalresearch.domain.enums import StageId
from legalresearch.orchestration.workflow import build_workflow
from legalresearch.services import projects as project_service

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}


@pytest.fixture
def client(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'stages.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "stages.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        enable_scheduler=False,
        llm_backend="none",
    )
    settings.ensure_dirs()
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as made:
            yield made
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _project(client, code: str) -> str:
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": f"Stage fixture {code}",
        "research_problem": "Does the backend own the workflow position?",
        "jurisdiction": "India",
        "code": code,
    }, headers=HUMAN)
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def _move(client, code: str, stage: str, **body) -> "object":
    return client.post(f"{API_PREFIX}/projects/{code}/stage",
                       json={"stage": stage, "actor": "Meera Krishnan", **body}, headers=HUMAN)


def _stage(code: str) -> str:
    with session_scope(commit=False) as db:
        project = project_service.get_project(db, code)
        return str(project.current_stage or "") if project else ""


def _audit_ids(action: str) -> list[int]:
    """Which rows this action has ever written — identity, so a re-read cannot fake equality."""
    with session_scope(commit=False) as db:
        return sorted(int(row.id) for row in db.query(models.AuditLog).filter_by(action=action))


def _last_audit(action: str) -> models.AuditLog:
    with session_scope(commit=False) as db:
        row = (db.query(models.AuditLog).filter_by(action=action)
               .order_by(models.AuditLog.id.desc()).first())
    assert row is not None, f"no {action} audit row was written"
    return row


# ------------------------------------------------------------------ the move is described


def test_a_forward_jump_names_the_stages_it_passed_over(client):
    code = _project(client, "STG-01")
    assert _stage(code) == StageId.TOPIC_DISCOVERY.value

    r = _move(client, code, StageId.CASE_LAW_ANALYSIS.value)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["move"] == stage_rules.SKIP_FORWARD
    assert body["moved"] is True
    assert body["before"] == StageId.TOPIC_DISCOVERY.value
    assert body["skipped_stages"] == [
        StageId.PROBLEM_FORMULATION.value, StageId.ORIGINALITY_ASSESSMENT.value,
        StageId.LITERATURE_DISCOVERY.value, StageId.LITERATURE_SCREENING.value,
        StageId.CITATION_NETWORK.value, StageId.STATUTORY_RESEARCH.value,
    ], "a jump is allowed, but the stages it passed over have to be visible in the same answer"
    assert _stage(code) == StageId.CASE_LAW_ANALYSIS.value

    written = _last_audit("project.stage_set")
    assert written.after["skipped_stages"] == body["skipped_stages"], (
        "the audit row carries the jump, not only the endpoint that answered it")
    assert written.after["move"] == stage_rules.SKIP_FORWARD


def test_moving_back_is_recorded_and_not_refused(client):
    """Research returns to an earlier phase; the API says so instead of forbidding it."""
    code = _project(client, "STG-02")
    _move(client, code, StageId.LEGAL_ANALYSIS.value)

    r = _move(client, code, StageId.LITERATURE_SCREENING.value)
    assert r.status_code == 200, r.text
    assert r.json()["move"] == stage_rules.REVISIT
    assert r.json()["skipped_stages"] == [], "going back skips nothing"
    assert _stage(code) == StageId.LITERATURE_SCREENING.value


def test_the_same_stage_reports_a_stay_and_says_nothing_moved(client):
    code = _project(client, "STG-03")
    r = _move(client, code, StageId.TOPIC_DISCOVERY.value)
    assert r.status_code == 200, r.text
    assert r.json()["move"] == stage_rules.STAY
    assert r.json()["moved"] is False, "a no-op is reported as a no-op, not as a change"


def test_a_one_step_advance_is_not_reported_as_a_jump(client):
    code = _project(client, "STG-04")
    r = _move(client, code, StageId.PROBLEM_FORMULATION.value)
    assert r.status_code == 200, r.text
    assert r.json()["move"] == stage_rules.ADVANCE
    assert r.json()["skipped_stages"] == []


# ---------------------------------------------------------------------- stale writes


def test_a_precondition_that_no_longer_holds_is_refused_and_writes_nothing(client):
    code = _project(client, "STG-05")
    _move(client, code, StageId.LITERATURE_SCREENING.value)
    before = _audit_ids("project.stage_set")

    stale = _move(client, code, StageId.LEGAL_ANALYSIS.value,
                  expected_stage=StageId.TOPIC_DISCOVERY.value)
    assert stale.status_code == 409, stale.text
    error = stale.json()["error"]
    assert error["code"] == "stale_version"
    assert error["expected_state"] == StageId.TOPIC_DISCOVERY.value
    assert error["current_state"] == StageId.LITERATURE_SCREENING.value
    assert error["request_id"], "a refused write must still be traceable to its audit row"

    assert _stage(code) == StageId.LITERATURE_SCREENING.value, (
        "the loser of a stage race changes nothing, so the header cannot show two things at once")
    assert _audit_ids("project.stage_set") == before, (
        "a write that did not land does not get to claim that it did")


def test_if_match_carries_the_same_precondition_as_the_body_field(client):
    code = _project(client, "STG-06")
    _move(client, code, StageId.CITATION_NETWORK.value)

    header = client.post(
        f"{API_PREFIX}/projects/{code}/stage",
        json={"stage": StageId.STATUTORY_RESEARCH.value, "actor": "Meera Krishnan"},
        headers={**HUMAN, "If-Match": f'"{StageId.TOPIC_DISCOVERY.value}"'})
    assert header.status_code == 409, header.text
    assert header.json()["error"]["code"] == "stale_version"
    assert _stage(code) == StageId.CITATION_NETWORK.value

    wildcard = client.post(
        f"{API_PREFIX}/projects/{code}/stage",
        json={"stage": StageId.STATUTORY_RESEARCH.value, "actor": "Meera Krishnan"},
        headers={**HUMAN, "If-Match": "*"})
    assert wildcard.status_code == 200, wildcard.text
    assert _stage(code) == StageId.STATUTORY_RESEARCH.value, '"*" names no precondition at all'


def test_a_precondition_that_does_hold_lets_the_write_through(client):
    code = _project(client, "STG-07")
    r = _move(client, code, StageId.PROBLEM_FORMULATION.value,
              expected_stage=StageId.TOPIC_DISCOVERY.value)
    assert r.status_code == 200, r.text
    assert r.json()["expected_stage"] == StageId.TOPIC_DISCOVERY.value
    assert _stage(code) == StageId.PROBLEM_FORMULATION.value


def test_the_project_row_carries_the_version_a_stage_write_needs(client):
    code = _project(client, "STG-08")
    row = client.get(f"{API_PREFIX}/projects/{code}").json()["project"]
    assert row["stage_version"] == StageId.TOPIC_DISCOVERY.value
    assert row["etag"] == f'"{StageId.TOPIC_DISCOVERY.value}"', (
        "the token is quoted the way If-Match expects, so a client can send it back unread")

    moved = _move(client, code, StageId.PUBLICATION_PREPARATION.value)
    assert moved.json()["etag"] == f'"{StageId.PUBLICATION_PREPARATION.value}"'
    assert client.get(f"{API_PREFIX}/projects/{code}").json()["project"][
        "stage_version"] == StageId.PUBLICATION_PREPARATION.value


# ------------------------------------------------------------------- rejected vocabulary


def test_an_unknown_stage_answers_with_the_vocabulary_instead_of_prose(client):
    code = _project(client, "STG-09")
    r = _move(client, code, "WRITE_THE_THESIS")
    assert r.status_code == 400, r.text
    error = r.json()["error"]
    assert error["code"] == "invalid_value"
    assert error["kind"] == "validation"
    field = error["fields"][0]
    assert field["field"] == "stage"
    assert field["value"] == "WRITE_THE_THESIS"
    assert len(field["allowed"]) == len(list(StageId)) == 16, (
        "the rejection lists every stage the platform knows, so the caller can correct itself")
    assert _stage(code) == StageId.TOPIC_DISCOVERY.value


def test_a_stale_precondition_that_is_not_a_stage_is_rejected_before_anything_else(client):
    """A garbage version says "bad version", not "the project moved"."""
    code = _project(client, "STG-10")
    r = _move(client, code, StageId.LEGAL_ANALYSIS.value, expected_stage="LAST_TUESDAY")
    assert r.status_code == 400, r.text
    assert r.json()["error"]["fields"][0]["field"] == "expected_stage"
    assert _stage(code) == StageId.TOPIC_DISCOVERY.value


# ------------------------------------------------------------------ the order is one order


def test_the_domain_order_is_the_order_the_pipeline_actually_runs():
    """One workflow, read two ways.

    ``domain.stages`` orders the stages for the API's move classification;
    ``orchestration.workflow`` orders them for the steps that produce the work. If those drift, the
    workbench starts calling a normal step a "jump" — and nothing else would notice.
    """
    seen: list[str] = []
    for step in build_workflow():
        name = str(step.stage)
        if name not in seen:
            seen.append(name)
    assert seen == list(stage_rules.STAGE_ORDER)


def test_the_rules_are_arithmetic_and_not_a_permission_gate():
    assert stage_rules.stage_rank("literature discovery") == stage_rules.stage_rank(
        StageId.LITERATURE_DISCOVERY)
    assert stage_rules.stage_rank("not-a-stage") == -1
    assert stage_rules.is_stage(StageId.PEER_REVIEW) is True
    assert stage_rules.next_stage(StageId.TOPIC_DISCOVERY) == StageId.PROBLEM_FORMULATION.value
    assert stage_rules.next_stage(StageId.PUBLICATION_PREPARATION) == ""
    assert stage_rules.previous_stage(StageId.TOPIC_DISCOVERY) == ""
    assert stage_rules.stages_between(StageId.LEGAL_ANALYSIS, StageId.TOPIC_DISCOVERY) == [], (
        "moving backwards passes over nothing the project has not already been to")
    assert stage_rules.classify_move("TOPIC_DISCOVERY", "WRONG")["kind"] == stage_rules.SKIP_FORWARD


def test_a_pipeline_step_moves_the_project_without_naming_a_version(client):
    """The engine must keep working: it sets the stage of the step it is running, unbidden.

    Enforcing a precondition on every writer would deadlock the pipeline against its own bookkeeping,
    so the version is something a caller *may* name, not something the service demands.
    """
    code = _project(client, "STG-11")
    with session_scope() as db:
        project = project_service.get_project(db, code)
        move = project_service.set_stage(db, project.id, StageId.PUBLICATION_PREPARATION,
                                        actor="agent-7")
    assert move["kind"] == stage_rules.SKIP_FORWARD
    assert _stage(code) == StageId.PUBLICATION_PREPARATION.value
    last = _last_audit("project.stage_set")
    assert last.actor == "agent-7"
    assert last.after["expected_stage"] == "", "a step writer named no version, and said so"
