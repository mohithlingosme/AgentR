"""A project's address must not be a way to reach another project's rows.

Every route of the form ``/projects/{ident}/<thing>/<child>`` is asked to do two resolvable things:
find the project, then find the child *inside it*. If any of them resolved the child by id alone, a
researcher working on thesis A could record a legitimacy verdict, a gap review, or a new protocol
version against project B by guessing a number — and the audit row would name A while the change
landed in B. That failure is cheap to introduce and invisible when it happens: the lookup succeeds,
the write succeeds, nothing errors.

The refusals are not uniform in *status*, and these tests record that rather than smooth it over.
Children addressed by numeric id answer ``404 not_found`` (the route looked for it in this project
and it is not here); children addressed by a code that the service resolves through a scoped getter
answer ``400 invalid_value`` — a shape ``tests/test_planning_api.py:568`` pins deliberately for the
protocol editor, so it is a contract here and not an accident. What all of them must share is the
error envelope, the scope, and the absence of a write. ``docs/API_CONVENTIONS.md`` carries the split
as known drift.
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

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}

#: The tables a cross-project write would leave a mark in.
CHILD_TABLES = {
    "journal": models.Journal,
    "gap": models.ResearchGap,
    "cfp": models.CFPOpportunity,
    "protocol": models.ResearchProtocol,
    "authority": models.LegalAuthority,
    "topic": models.TopicCandidate,
}


@pytest.fixture
def client(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'scope.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "scope.db",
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


def _project_id(code: str) -> int:
    with session_scope(commit=False) as db:
        return int(db.query(models.ResearchProject).filter_by(code=code).one().id)


def _snapshot() -> dict:
    """How many rows each project owns in each child table, plus each child's mutable fields.

    Counted rather than eyeballed: the interesting failure is a route that writes a *new* row into
    project A (a forked protocol version) or edits B's row while answering for A.
    """
    ids = {"a": _project_id("SCOPE-A"), "b": _project_id("SCOPE-B")}
    with session_scope(commit=False) as db:
        counts = {name: {who: int(db.query(model).filter_by(project_id=pid).count())
                         for who, pid in ids.items()}
                  for name, model in CHILD_TABLES.items()}
        owned = {}
        for name, model in CHILD_TABLES.items():
            for row in db.query(model).filter_by(project_id=ids["b"]):
                owned[f"{name}:{row.id}"] = {
                    "project_id": int(row.project_id),
                    "notes": str(getattr(row, "notes", "") or ""),
                    "status": str(getattr(row, "status", "") or ""),
                }
        return {"counts": counts, "owned": owned}


@pytest.fixture
def world(client):
    """Two projects; the child rows belong to B, and every request in this file is addressed to A."""
    for code in ("SCOPE-A", "SCOPE-B"):
        r = client.post(f"{API_PREFIX}/projects", json={
            "title": f"Scope fixture {code}",
            "research_problem": "May this request touch that row?",
            "jurisdiction": "India",
            "code": code,
        }, headers=HUMAN)
        assert r.status_code == 201, r.text

    with session_scope() as db:
        b = int(db.query(models.ResearchProject).filter_by(code="SCOPE-B").one().id)
        source = models.ResearchSource(project_id=b, code="SRC-B1", dedupe_key="scope-b-source",
                                       kind="case_law", title="Authority source for the fixture")
        db.add(source)
        db.flush()
        rows = {
            "journal": models.Journal(project_id=b, code="JR-B1", title="Journal of B", notes=""),
            "gap": models.ResearchGap(project_id=b, code="GAP-B1", title="Gap in B",
                                      notes="found by the pipeline"),
            "cfp": models.CFPOpportunity(project_id=b, code="CFP-B1", title="CFP for B",
                                         venue="B Conference", fingerprint="scope-fixture-b"),
            "protocol": models.ResearchProtocol(project_id=b, code="PRO-B1", version=1,
                                                title="Protocol of B", fields={}),
            "authority": models.LegalAuthority(project_id=b, source_id=int(source.id),
                                               code="AUTH-B1", notes=""),
            "topic": models.TopicCandidate(project_id=b, code="TOP-B1", status="PROPOSED",
                                           working_title="Topic of B"),
        }
        for row in rows.values():
            db.add(row)
        db.flush()
        child = {name: int(row.id) for name, row in rows.items()}
        child_codes = {name: str(row.code) for name, row in rows.items()}

    return {"client": client, "a": "SCOPE-A", "b": "SCOPE-B",
            "child": child, "code": child_codes, "before": _snapshot()}


def _refused(response, code: str, label: str, world) -> None:
    """Every cross-project answer must be a refusal, in the envelope, that wrote nothing."""
    assert response.status_code in (400, 404), f"{label}: {response.status_code} {response.text}"
    error = response.json()["error"]
    assert error["code"] == code, f"{label}: {error}"
    assert error["request_id"], f"{label}: a refusal a client cannot trace is not a refusal"
    assert "SCOPE-B" not in str(error["message"]), (
        f"{label}: the answer leaks which project actually owns the row")
    after = _snapshot()
    assert after["counts"] == world["before"]["counts"], (
        f"{label}: a refused request changed row counts {world['before']['counts']} -> "
        f"{after['counts']}")
    assert after["owned"] == world["before"]["owned"], (
        f"{label}: a refused request edited the row it was refused access to")


# ------------------------------------------------------- addressed by numeric child id


def test_a_journal_from_another_project_cannot_be_read_or_given_a_verdict(world):
    client, child = world["client"], world["child"]

    read = client.get(f"{API_PREFIX}/projects/{world['a']}/journals/"
                      f"{child['journal']}/requirements")
    _refused(read, "journal_not_in_project", "requirements read", world)

    verdict = client.patch(f"{API_PREFIX}/projects/{world['a']}/journals/"
                           f"{child['journal']}/verdict", json={
                               "verdict": "VERIFIED_LEGITIMATE",
                               "note": "checked the publisher site and two indexing lists",
                               "actor": "Meera Krishnan"}, headers=HUMAN)
    _refused(verdict, "journal_not_in_project", "legitimacy verdict", world)

    # The same verdict on the owning project is accepted, so the refusal above is about scope.
    mine = client.patch(f"{API_PREFIX}/projects/{world['b']}/journals/"
                        f"{child['journal']}/verdict", json={
                            "verdict": "QUESTIONABLE",
                            "note": "publisher page does not list an editorial board",
                            "actor": "Meera Krishnan"}, headers=HUMAN)
    assert mine.status_code == 200, mine.text


def test_a_gap_from_another_project_cannot_be_reviewed(world):
    client, child = world["client"], world["child"]

    foreign = client.post(f"{API_PREFIX}/projects/{world['a']}/gaps/{child['gap']}/review",
                          json={"note": "not my project", "actor": "Meera Krishnan"},
                          headers=HUMAN)
    _refused(foreign, "not_found", "gap review", world)

    mine = client.post(f"{API_PREFIX}/projects/{world['b']}/gaps/{child['gap']}/review",
                       json={"note": "this gap is the reason for the next chapter",
                             "actor": "Meera Krishnan"}, headers=HUMAN)
    assert mine.status_code == 200, mine.text
    assert _snapshot()["owned"][f"gap:{child['gap']}"]["notes"] != "found by the pipeline", (
        "the owning project's review landed, which is what makes the refusal above meaningful")


def test_an_authority_from_another_project_cannot_be_annotated(world):
    client = world["client"]
    r = client.post(f"{API_PREFIX}/projects/{world['a']}/legal/authorities/"
                    f"{world['code']['authority']}/note",
                    json={"legal_status": "IN_FORCE", "note": "confirmed against the gazette",
                          "actor": "Meera Krishnan"}, headers=HUMAN)
    _refused(r, "not_found", "authority annotation", world)


def test_a_cfp_from_another_project_is_not_rescored_and_not_copied(world):
    client = world["client"]
    r = client.post(f"{API_PREFIX}/projects/{world['a']}/cfp/{world['code']['cfp']}/score")
    _refused(r, "not_found", "cfp rescore", world)


# -------------------------------------------------------- addressed by child code


def test_a_protocol_code_from_another_project_does_not_create_a_version_here(world):
    """The leak this route is most likely to cause: a *new* version row in the wrong project.

    ``protocol.edit`` forks the row it finds into a new version, so a lookup that ignored
    ``project_id`` would leave project A holding a protocol derived from B's method — with A's
    project id on it and no trace of where the text came from.
    """
    client = world["client"]
    r = client.patch(f"{API_PREFIX}/projects/{world['a']}/protocol/{world['code']['protocol']}",
                     json={"fields": {"methodology": "doctrinal"}, "actor": "Meera Krishnan"},
                     headers=HUMAN)
    _refused(r, "invalid_value", "protocol edit", world)
    assert world["before"]["counts"]["protocol"]["a"] == 0


def test_a_topic_from_another_project_cannot_be_approved_or_rejected(world):
    """Approving a topic also settles a gate, so a scope slip here would be a decision, not a typo."""
    client = world["client"]
    r = client.post(f"{API_PREFIX}/projects/{world['a']}/topics/"
                    f"{world['code']['topic']}/decision",
                    json={"approve": True, "actor": "Meera Krishnan"}, headers=HUMAN)
    _refused(r, "invalid_value", "topic decision", world)
    with session_scope(commit=False) as db:
        gate = db.query(models.ApprovalRecord).filter_by(gate="TOPIC_SELECTION").count()
    assert gate == 0, "a refused topic decision must not open or settle a gate anywhere"


# ------------------------------------------------------------------ the project itself


def test_an_unknown_project_refuses_before_any_child_is_looked_up(world):
    """A typo in ``{ident}`` is a 404 on the project, not an accidental global search for the child."""
    client = world["client"]
    r = client.get(f"{API_PREFIX}/projects/SCOPE-C/journals/{world['child']['journal']}"
                   "/requirements")
    assert r.status_code == 404, r.text
    error = r.json()["error"]
    assert error["code"] == "not_found"
    assert "SCOPE-C" in error["message"]
    _refused(r, "not_found", "unknown project", world)


def test_the_same_child_id_means_different_rows_under_the_owning_project(world):
    """Scope is what changes the answer, not the number.

    A row id that is outside project A is inside project B, and the route must say so by succeeding
    there — otherwise a passing scope test could be a route that simply never finds anything.
    """
    client, child = world["client"], world["child"]
    as_owner = client.get(f"{API_PREFIX}/projects/{world['b']}/journals/"
                          f"{child['journal']}/requirements")
    as_stranger = client.get(f"{API_PREFIX}/projects/{world['a']}/journals/"
                             f"{child['journal']}/requirements")
    assert as_owner.status_code == 200, as_owner.text
    assert as_owner.json()["journal"]["id"] == child["journal"]
    assert as_owner.json()["project"] == world["b"]
    assert as_stranger.status_code == 404, as_stranger.text
    assert as_stranger.json()["error"]["code"] == "journal_not_in_project"
