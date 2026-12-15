"""The peer-review agent's deterministic floor.

No LLM runs here: the recommendation the platform produces without a model is the one that
matters most, because it is what a draft is judged by when no backend is configured. The
`_recommendation` function used to be unreachable past its early returns (it referred to a
`minor` name that did not exist in scope), so the first reviewer run with a verified claim in
the ledger would have raised `NameError` instead of returning a verdict.
"""
from __future__ import annotations

import pytest

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.llm.agents.review import PeerReview


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'review.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project(session):
    row = models.ResearchProject(
        code="PRJ-REV", title="Peer review project", jurisdiction="India",
        status="ACTIVE", budget_max_inr=200.0, currency="INR",
    )
    session.add(row)
    session.flush()
    return row


def floor(stats, major=(), critical=()):
    agent = PeerReview.__new__(PeerReview)   # the function reads no instance state
    return agent._recommendation(dict(stats), list(major), list(critical))


def test_an_unverified_ledger_forces_major_revisions():
    assert floor({"verified_claims": 0}) == "major_revisions"


def test_a_blocking_critical_objection_forces_major_revisions():
    assert floor({"verified_claims": 3}, critical=[{"severity": "blocking"}]) == "major_revisions"


def test_a_major_revision_item_forces_major_revisions():
    assert floor({"verified_claims": 3}, major=["every section lacks a ledger row"]) == \
        "major_revisions"


def test_a_clean_verified_draft_gets_the_minor_revisions_floor():
    # `accept` is never the machine's verdict: a human still has to read the draft.
    assert floor({"verified_claims": 3}) == "minor_revisions"


def test_reviewing_a_project_without_a_draft_says_so_instead_of_guessing(session, project):
    agent = PeerReview(session, project.id)
    out = agent.run({})
    assert out.status == "NO_DATA"
    assert out.data["recommendation"] == "NOT_APPLICABLE"
    assert out.data["insufficient_evidence"] is True
    assert any("no manuscript sections exist" in x for x in out.limitations)
