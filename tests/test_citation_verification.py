"""Citation lookups leave a dated, machine-scoped row — never a human verification (DATA-02).

Crossref/OpenAlex are stubbed here: the point is the verdict and the persisted record, not the
transport (that is covered in ``test_costs``/``test_offline_guard``). The one real-gateway test
runs offline and asserts that a blocked lookup records ``BLOCKED`` while no socket is opened.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from legalresearch.citation import checks as citation_checks
from legalresearch.citation import verify as verify_mod
from legalresearch.citation.verify import verify_citation
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_citation import BLOCKED, INCONCLUSIVE, MATCH, NO_MATCH
from legalresearch.domain.enums import SourceKind, VerificationStatus
from legalresearch.manuscript.export import manuscript_document, posture
from legalresearch.providers import http as http_mod
from legalresearch.services import projects

DOI = "10.1234/example.2024.17"
TITLE = "Accountability in algorithmic administration"


class StubGateway:
    """Replaces HttpGateway; records only that a lookup was attempted."""

    payload: object = None
    error: Exception | None = None
    calls: list[str] = []

    def __init__(self, session=None, project_id=None, settings=None, **kw):
        pass

    def get_json(self, url, **kw):
        type(self).calls.append(str(url))
        if type(self).error is not None:
            raise type(self).error
        return type(self).payload


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'verify.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def cited(session):
    project = projects.create_project(session, title="Citation verification")
    source = models.ResearchSource(
        project_id=project.id, code="SRC-001", dedupe_key="src-001",
        kind=SourceKind.SCHOLARLY_PUBLICATION, title=TITLE, doi=DOI,
        verification_status=VerificationStatus.VERIFIED, verified_by="Prof. Rao",
    )
    session.add(source)
    session.flush()
    paper = models.AcademicPaper(source_id=source.id, project_id=project.id)
    session.add(paper)
    session.flush()
    citation = models.Citation(
        project_id=project.id, citing_paper_id=paper.id, cited_raw=TITLE,
        cited_doi=DOI, cited_title=TITLE, cited_year=2024,
    )
    session.add(citation)
    session.flush()
    return project, source, citation


@pytest.fixture(autouse=True)
def stub_gateway(monkeypatch):
    StubGateway.payload = None
    StubGateway.error = None
    StubGateway.calls = []
    monkeypatch.setattr(verify_mod, "HttpGateway", StubGateway)
    return StubGateway


def crossref(doi: str, title: str) -> dict:
    return {"message": {"DOI": doi, "title": [title], "URL": f"https://doi.org/{doi}"}}


def test_a_matching_identifier_is_recorded_as_a_machine_match(session, cited, stub_gateway):
    project, _source, citation = cited
    stub_gateway.payload = crossref(DOI, TITLE)
    row = verify_citation(session, citation, project_id=project.id)
    assert row.result == MATCH
    assert row.provider == "crossref" and row.query == DOI
    assert row.record_id == DOI and row.canonical_url.endswith(DOI)
    assert row.checked_at is not None and row.detail
    assert len(stub_gateway.calls) == 1


def test_an_identifier_that_resolves_to_another_work_is_no_match(session, cited, stub_gateway):
    project, _source, citation = cited
    stub_gateway.payload = crossref("10.9999/some-other-work", "A different article")
    row = verify_citation(session, citation, project_id=project.id)
    assert row.result == NO_MATCH


def test_an_identifier_pointing_at_a_different_title_is_no_match(session, cited, stub_gateway):
    project, _source, citation = cited
    stub_gateway.payload = crossref(DOI, "Unrelated remarks on tort law")
    row = verify_citation(session, citation, project_id=project.id)
    assert row.result == NO_MATCH


def test_no_explicit_identifier_is_inconclusive_and_never_a_lookup(session, cited, stub_gateway):
    project, _source, citation = cited
    citation.cited_doi = ""
    citation.cited_raw = "an essay with no identifier"
    session.flush()
    row = verify_citation(session, citation, project_id=project.id)
    assert row.result == INCONCLUSIVE
    assert row.provider == ""
    assert stub_gateway.calls == [], "a title alone must not trigger a lookup"


def test_an_offline_lookup_is_blocked_before_any_socket(session, cited, monkeypatch, tmp_path):
    project, _source, citation = cited
    offline = SimpleNamespace(cache_dir=tmp_path / "cache", offline_mode=True,
                              spend_warning_threshold=0.8, allow_paid_apis=False,
                              max_single_paid_call_inr=0.0)
    monkeypatch.setattr(http_mod, "get_settings", lambda: offline)
    monkeypatch.setattr("legalresearch.cost.ledger.get_settings", lambda: offline)
    seen: list[str] = []

    def recorder(url, *args, **kwargs):
        seen.append(str(url))
        raise AssertionError("an offline citation lookup opened a socket")

    monkeypatch.setattr(http_mod.requests, "get", recorder)
    monkeypatch.setattr(verify_mod, "HttpGateway", http_mod.HttpGateway)
    row = verify_citation(session, citation, project_id=project.id)
    assert row.result == BLOCKED
    assert "offline" in row.detail.lower()
    assert seen == []
    assert (Path(tmp_path) / "cache").exists()


def test_a_lookup_never_overwrites_the_human_verification_state(session, cited, stub_gateway):
    project, source, citation = cited
    stub_gateway.payload = crossref(DOI, TITLE)
    verify_citation(session, citation, project_id=project.id)
    session.refresh(source)
    assert source.verification_status == VerificationStatus.VERIFIED
    assert source.verified_by == "Prof. Rao"


def test_a_machine_no_match_never_downgrades_human_verification(session, cited, stub_gateway):
    project, source, citation = cited
    before = (source.verification_status, source.verified_by, source.verified_at)
    stub_gateway.payload = crossref("10.9999/some-other-work", "A different article")
    row = verify_citation(session, citation, project_id=project.id)
    assert row.result == NO_MATCH
    session.refresh(source)
    assert (source.verification_status, source.verified_by, source.verified_at) == before


def test_structural_checks_create_no_verification_rows(session, cited):
    project, _source, _citation = cited
    citation_checks.check_manuscript(session, project.id, "A sentence with no markers.")
    assert session.query(models.CitationVerification).count() == 0


def test_external_checks_persist_one_row_per_citation(session, cited, stub_gateway):
    project, _source, citation = cited
    stub_gateway.payload = crossref(DOI, TITLE)
    report = citation_checks.check_manuscript(
        session, project.id, "A sentence with no markers.", external_verification=True)
    rows = session.query(models.CitationVerification).all()
    assert len(rows) == 1 and rows[0].citation_id == citation.id
    assert rows[0].result == MATCH
    assert report.external_lookups == 1
    assert report.checked["citation_lookups"] == 1


def test_the_export_names_the_check_date_and_counts_verdicts(session, cited, stub_gateway):
    project, _source, citation = cited
    stub_gateway.payload = crossref(DOI, TITLE)
    row = verify_citation(session, citation, project_id=project.id)
    state = posture(session, project.id)
    assert state["citation_verdicts"] == {MATCH: 1}
    assert state["citation_checked_at"].startswith(row.checked_at.date().isoformat())

    manuscript = models.ManuscriptVersion(
        project_id=project.id, version=1, title="Draft", body_markdown="Body text.")
    session.add(manuscript)
    session.flush()
    body, _plan, _stat = manuscript_document(session, project.id, manuscript)
    assert "Citation lookups:" in body
    assert row.checked_at.date().isoformat() in body
    assert "machine match is not human verification" in body
    assert posture(session, project.id)["citation_lookups"] == 1


def test_an_export_without_lookups_never_calls_a_citation_verified(session, cited):
    project, _source, _citation = cited
    manuscript = models.ManuscriptVersion(
        project_id=project.id, version=1, title="Draft", body_markdown="Body text.")
    session.add(manuscript)
    session.flush()
    body, _plan, _state = manuscript_document(session, project.id, manuscript)
    assert "none recorded" in body
    assert "shows unchecked" not in body.split("**Citation lookups:**")[1].split("\n")[0]
    assert "never as verified" in body.split("**Citation lookups:**")[1].split("\n")[0]
