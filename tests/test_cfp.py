"""CFP extraction, monitoring, matching and API — without a network call.

A fake page is returned by patching ``cfp.service._fetch``; the extraction, de-duplication,
deadline-extension and scoring logic under test is the real code. This is deliberately not a
live-feed test: passing here proves parsing and persistence, not that an external site is up.
"""
from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.cfp import extract, feeds, service
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.scheduler import runner as scheduler

PAGE = """<html><head><title>Call for Papers: Agentic AI and Financial Law | CTLS</title>
<meta name="keywords" content="agentic AI, financial regulation, accountability"></head><body>
<h1>Call for Papers: Agentic AI and Financial Law</h1>
<p>Organised by the Centre for Law and Technology.</p>
<p>Submissions are due {deadline} (IST).</p>
<h2>Topics</h2><ul><li>Liability for autonomous agents</li>
<li>Model governance in lending</li><li>Auditability and evidence</li></ul>
<p>Manuscripts should be between 6,000 and 9,000 words and follow OSCOLA.</p>
<p>No registration fee. Submit via EasyChair.</p>
<p>We welcome comparative work on India and Singapore.</p>
<p>The call is open to academics and practitioners. Papers must be original and unpublished.
Generative AI use must be disclosed.</p></body></html>"""


def _settings(tmp_path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data", database_path=tmp_path / "cfp.db",
        upload_dir=tmp_path / "data" / "uploads", cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out", export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs", offline_mode=False, allow_paid_apis=False,
        default_project_budget_inr=200.0, default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0, enable_scheduler=False, llm_backend="none",
    )


@pytest.fixture
def db(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'cfp.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = _settings(tmp_path)
    settings.ensure_dirs()
    with session_scope() as session:
        project = models.ResearchProject(
            code="CFP-TEST", title="Accountability for Agentic AI in Indian Digital Lending",
            research_problem="Who is accountable when an AI agent executes a lending step?",
            jurisdiction="India", comparator_jurisdictions=["Singapore", "European Union"],
            keywords=["agentic AI", "financial regulation", "accountability", "RBI"])
        session.add(project)
        session.flush()
        models.TopicCandidate(
            project_id=project.id, code="TOP-1", status="APPROVED", composite=1.4,
            working_title="Liability for autonomous lending agents",
            problem_statement="Model governance does not settle who is answerable for agentic acts.",
            draft_questions=["Which provision governs an agent's act?"])
        session.commit()
    yield settings
    db_base.dispose_engine()
    db_base._engine, db_base._SessionFactory = saved


def test_extraction_carries_evidence_and_lists_unknowns():
    data = extract.extract(PAGE.format(deadline="15 March 2027"),
                           "https://example.org/cfp/agentic-ai")
    assert data["title"] == "Call for Papers: Agentic AI and Financial Law"
    assert data["organiser"] == "the Centre for Law and Technology"
    assert data["opportunity_type"] == "LAW_JOURNAL"
    assert data["deadline"] == datetime(2027, 3, 15)
    assert data["deadline_timezone"] == "IST"
    assert (data["word_limit_min"], data["word_limit_max"]) == (6000, 9000)
    assert data["citation_style"] == "OSCOLA"
    assert data["fees"] == "No registration fee."
    assert "disclosed" in data["ai_policy"]
    assert "original" in data["originality_policy"]
    assert "academics" in data["eligibility"]
    assert data["status"] == "OPEN"
    assert data["source_evidence"]["deadline"]["quote"].startswith("Submissions are due")
    assert "venue" in data["unknown_fields"]
    assert data["extraction_state"] in ("COMPLETE", "PARTIAL")


def test_extraction_does_not_invent_a_missing_deadline():
    data = extract.extract("<html><body><h1>Symposium on Law and Technology</h1>"
                           "<p>Details will be announced.</p></body></html>",
                           "https://example.org/symposium")
    assert data["deadline"] is None
    assert data["status"] == "UNKNOWN"
    assert "deadline_text" in data["unknown_fields"]


def test_feed_and_index_parsers():
    rss = """<?xml version="1.0"?><rss><channel><item>
      <title>Special issue on AI liability</title>
      <link>https://example.org/call</link><description>Deadline 1 May 2027</description>
    </item></channel></rss>"""
    items = feeds.parse_feed(rss, "https://example.org/feed.xml")
    assert items[0]["link"] == "https://example.org/call"
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>Workshop on evidence</title><link href="/workshop"/></entry></feed>"""
    items = feeds.parse_feed(atom, "https://example.org/feed")
    assert items[0]["link"] == "https://example.org/workshop"
    index = ('<a href="/cfp/one">Call for Papers: one</a>'
             '<a href="/news">department news</a>'
             '<a href="/cfp/two">Special issue: two</a>'
             '<a href="/cfp/three">Abstracts due: three</a>')
    links = feeds.page_links(index, "https://example.org/index")
    assert len(links) >= 3


def test_discovery_dedup_and_deadline_extension(db, monkeypatch):
    db_body = {"html": PAGE.format(deadline="15 March 2027")}
    monkeypatch.setattr(service, "_fetch", lambda gateway, url: db_body["html"])
    with session_scope() as session:
        project = session.query(models.ResearchProject).filter_by(code="CFP-TEST").one()
        first = service.discover(session, project, db, urls=["https://example.org/cfp/ai"])
        session.commit()
        assert first["attempted"] is True
        assert first["created"] == 1
        row = session.query(models.CFPOpportunity).one()
        assert row.legitimacy_state == "UNVERIFIED"
        assert row.deadline == datetime(2027, 3, 15)
        code = row.code

        db_body["html"] = PAGE.format(deadline="30 April 2027")
        second = service.discover(session, project, db, urls=["https://example.org/cfp/ai"])
        session.commit()
        row = session.query(models.CFPOpportunity).one()
        assert row.code == code
        assert second["updated"] == 1
        assert row.deadline == datetime(2027, 4, 30)
        assert row.previous_deadline == datetime(2027, 3, 15)
        assert "extended" in row.change_note
        assert session.query(models.CFPOpportunity).count() == 1


def test_watch_job_updates_and_records_failure(db, monkeypatch):
    monkeypatch.setattr(service, "_fetch", lambda gateway, url: PAGE.format(deadline="1 June 2027"))
    with session_scope() as session:
        project = session.query(models.ResearchProject).filter_by(code="CFP-TEST").one()
        watch = service.add_watch(session, project.id, name="Example CFP",
                                  url="https://example.org/cfp/ai", actor="Meera")
        job = service.schedule_watch(session, watch, interval_minutes=1440, actor="Meera")
        session.commit()
        assert job.enabled is False
        assert job.kind == "CFP_WATCH"

        outcome = scheduler.run_job(session, job, settings=db)
        session.commit()
        assert outcome["status"] == "COMPLETED"
        assert outcome["outcome"]["created"] == 1
        assert session.query(models.CFPOpportunity).count() == 1

        def _boom(gateway, url):
            raise RuntimeError("network down")

        monkeypatch.setattr(service, "_fetch", _boom)
        outcome = scheduler.run_job(session, job, settings=db)
        session.commit()
        assert outcome["status"] == "FAILED"
        row = session.get(models.CFPWatch, watch.id)
        assert row.last_status == "FAILED"
        assert "network down" in row.last_error


def test_a_recheck_archives_the_version_it_replaces(db, monkeypatch):
    """LRAI-OPP-011: a changed page archives the version it replaces instead of losing it."""
    body = {"html": PAGE.format(deadline="15 March 2027")}
    monkeypatch.setattr(service, "_fetch", lambda gateway, url: body["html"])
    with session_scope() as session:
        project = session.query(models.ResearchProject).filter_by(code="CFP-TEST").one()
        service.discover(session, project, db, urls=["https://example.org/cfp/ai"],
                         actor="Meera Krishnan", actor_kind="USER")
        session.commit()
        code = session.query(models.CFPOpportunity).one().code
        assert service.history(session, project.id, code) == [], (
            "a call seen for the first time has nothing superseded yet")

        body["html"] = PAGE.format(deadline="30 April 2027")
        service.discover(session, project, db, urls=["https://example.org/cfp/ai"],
                         actor="scheduler", actor_kind="SCHEDULER")
        session.commit()
        versions = service.history(session, project.id, code)
        assert len(versions) == 1
        assert versions[0]["reason"] == "deadline changed"
        assert versions[0]["snapshot"]["deadline"] == "2027-03-15T00:00:00", (
            "the superseded deadline has to stay readable after the live row moved on")
        assert versions[0]["snapshot"]["code"] == code
        assert versions[0]["snapshot"]["match"], (
            "the archived version keeps the fit that was scored from its own wording")
        assert versions[0]["actor_kind"] == "SCHEDULER", (
            "the archive names the check that superseded the version, not the one that wrote it")
        moved = [c for c in versions[0]["changes"] if c["field"] == "deadline"]
        assert [(c["from"], c["to"]) for c in moved] == [
            ("2027-03-15T00:00:00", "2027-04-30T00:00:00")]
        assert not {c["field"] for c in versions[0]["changes"]} & {
            "last_checked_at", "fetched_at", "change_note"}, (
            "bookkeeping about the check is not a finding about the call")
        row = session.query(models.CFPOpportunity).one()
        assert row.deadline == datetime(2027, 4, 30)
        assert row.previous_deadline == datetime(2027, 3, 15)
        assert session.query(models.CFPOpportunity).count() == 1

        service.discover(session, project, db, urls=["https://example.org/cfp/ai"])
        session.commit()
        assert len(service.history(session, project.id, code)) == 1, (
            "a check that found the same page adds no version")


def test_history_route_shows_superseded_versions_and_the_current_one(db, monkeypatch):
    body = {"html": PAGE.format(deadline="15 March 2027")}
    monkeypatch.setattr(service, "_fetch", lambda gateway, url: body["html"])
    app = create_app(settings=db)

    def _session(request: Request):
        with session_scope() as session:
            request.state.db_session = session
            yield session

    app.dependency_overrides[deps.db_session] = _session
    with session_scope() as session:
        project = session.query(models.ResearchProject).filter_by(code="CFP-TEST").one()
        service.discover(session, project, db, urls=["https://example.org/cfp/ai"])
        session.commit()
        code = session.query(models.CFPOpportunity).one().code
        body["html"] = PAGE.format(deadline="20 June 2027")
        service.discover(session, project, db, urls=["https://example.org/cfp/ai"])
        session.commit()
    with TestClient(app) as client:
        r = client.get(f"{API_PREFIX}/projects/CFP-TEST/cfp/{code}/history")
        assert r.status_code == 200, r.text
        payload = r.json()
        assert payload["current"]["deadline"].startswith("2027-06")
        assert [v["snapshot"]["deadline"][:7] for v in payload["versions"]] == ["2027-03"]
        assert [v["reason"] for v in payload["versions"]] == ["deadline changed"]
        assert client.get(f"{API_PREFIX}/projects/CFP-TEST/cfp/CFP-NOSUCH/history").status_code == 404


def test_fit_score_arithmetic_and_no_legitimacy_boost(db):
    with session_scope() as session:
        project = session.query(models.ResearchProject).filter_by(code="CFP-TEST").one()
        data = extract.extract(PAGE.format(deadline="15 March 2027"),
                               "https://example.org/cfp/ai")
        row, _ = service.upsert(session, project.id, data)
        service.rescore(session, project, [row])
        session.commit()
        match = row.match
        assert match["total"] == round(sum(part["score"] for part in match["components"].values()), 1)
        assert match["max"] == 100
        assert match["components"]["topic_relevance"]["score"] > 0
        assert match["components"]["jurisdiction_fit"]["score"] >= 9
        assert "legitimacy" in match["note"]
        assert row.legitimacy_state == "UNVERIFIED"
        assert session.query(models.ApprovalRecord).count() == 0


def test_cfp_api_lists_evidence_and_never_approves(db):
    app = create_app(settings=db)

    def _session(request: Request):
        with session_scope() as session:
            request.state.db_session = session
            yield session

    app.dependency_overrides[deps.db_session] = _session
    with session_scope() as session:
        project = session.query(models.ResearchProject).filter_by(code="CFP-TEST").one()
        data = extract.extract(PAGE.format(deadline="15 March 2027"),
                               "https://example.org/cfp/ai")
        service.upsert(session, project.id, data)
        session.commit()
    with TestClient(app) as client:
        listing = client.get(f"{API_PREFIX}/projects/CFP-TEST/cfp")
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["opportunities"][0]["source_evidence"]["deadline"]["source_url"].startswith(
            "https://example.org")
        detail = client.get(f"{API_PREFIX}/projects/CFP-TEST/cfp/"
                            f"{body['opportunities'][0]['code']}")
        assert detail.status_code == 200
        ranked = client.get(f"{API_PREFIX}/projects/CFP-TEST/cfp/recommendations")
        assert ranked.status_code == 200
        assert ranked.json()["recommendations"][0]["match"]["total"] > 0
        assert ranked.json()["recommendations"][0]["legitimacy_state"] == "UNVERIFIED"
