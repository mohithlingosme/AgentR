"""A novelty claim needs a search that the literature actually answered (LRAI-PRD-007).

The charter's whole reason for this goal is one sentence: *a missing search result is not a research
gap.* The engine already wrote honest limitations prose about coverage, and after DISC-022 a failed
provider even leaves a `SearchQueryLog` row behind. Neither of those stopped the classification:
`originality/engine.py` picked the finding from the size of the stored corpus and the top lexical
overlap, and read the search log only to describe it. So a project whose library was assembled by
pasting references — or whose providers were down all week — was reported as
``STRONGLY_DIFFERENTIATED``, which is a novelty claim resting on nothing being known. Absence of
search was being read as distance from the literature.

These tests pin the coverage precondition in front of the finding: an attempted-but-unanswered
search (ERROR, BLOCKED, HTTP failure) is not coverage, while a search that answered "nothing found"
is, because there the provider spoke. That distinction is the difference between an outage and an
empty corpus, and only one of the two may become a contribution claim.

The second half covers TASK-04's vocabulary. `OriginalityFinding` is a proximity grade, so it can
say "the corpus looks far away" without saying whether the researcher's *gap* survives — which is
why the engine now also emits `NoveltyClass` (supported / probable / uncertain / pre-empted /
no-gap), derived from the five ingredients the charter says a gap needs. These tests hold that the
strongest word needs all five, and that nothing ever reaches it on an unanswered search.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import (
    NoveltyClass, OriginalityFinding, SourceKind, VerificationStatus,
)
from legalresearch.legal import asof
from legalresearch.originality import engine


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    bound = set_engine_for_url(f"sqlite:///{(tmp_path / 'novelty.db').as_posix()}")
    init_schema(bound, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _library(session, *, papers: int = 14) -> models.ResearchProject:
    """A project with enough *records* to be classified and nothing about its searches.

    The papers are deliberately unrelated to the thesis so that the overlap score is what would
    otherwise produce a strong differentiation finding — the record threshold is met on purpose, so a
    failing assertion below can only be about coverage.
    """
    project = models.ResearchProject(
        code="PRJ-NOV", title="Liability for Autonomous Lending Agents", jurisdiction="India",
        status="ACTIVE", budget_max_inr=200.0, currency="INR",
        research_problem="Who answers for an autonomous lending agent's wrongful refusal?",
        thesis_statement="Liability settles on the deploying entity, not the model vendor.",
    )
    session.add(project)
    session.flush()
    session.add(models.ResearchQuestion(
        project_id=project.id, code="Q1", priority=1, status="OPEN",
        question="Which party bears liability when an autonomous lending agent refuses credit wrongly?",
    ))
    for n in range(papers):
        source = models.ResearchSource(
            project_id=project.id, code=f"SRC-{n:04d}", dedupe_key=f"fixture:SRC-{n:04d}",
            kind=SourceKind.SCHOLARLY_PUBLICATION, source_type="ACADEMIC_ARTICLE",
            title=f"Crop Rotation Outcomes in Arid Districts {n}",
            normalised_title=f"crop rotation outcomes in arid districts {n}",
            year=2016 + (n % 8), venue="Journal of Unrelated Scholarship", jurisdiction="India",
            abstract=f"Soil rotation cycle {n} changed reported yields in district {n}.",
            verification_status=VerificationStatus.NOT_VERIFIED,
        )
        session.add(source)
        session.flush()
        session.add(models.AcademicPaper(
            source_id=source.id, project_id=project.id, screening_decision="INCLUDE",
            methodology="empirical",
            findings=f"Rotation cycle {n} altered yield variance.",
            contribution_summary=f"Adds district-level agronomic evidence {n}.",
        ))
    session.flush()
    return project


def _search(session, project, *, provider="openalex", status="OK", results=0):
    row = models.SearchQueryLog(
        project_id=project.id, query_code="Q1", label="prior art", provider=provider,
        database_label=provider, query_text="autonomous lending liability India",
        results_returned=results, status=status,
        error="" if status == "OK" else "the provider did not answer",
    )
    session.add(row)
    session.flush()
    return row


def test_a_library_that_was_never_searched_is_not_a_novelty_claim(session):
    project = _library(session)
    report = engine.assess(session, project.id, persist=False)
    assert report["records_compared"] >= engine.MIN_EVIDENCE_RECORDS, (
        "the corpus must be big enough that coverage is the only thing missing")
    assert report["finding"] == OriginalityFinding.INSUFFICIENT_EVIDENCE.value
    assert report["confidence"] == "low"
    assert any("no recorded searches" in line for line in report["search_limitations"])


@pytest.mark.parametrize("status", ["ERROR", "BLOCKED", "HTTP_503"])
def test_a_search_that_never_answered_is_an_attempt_not_coverage(session, status):
    """DISC-022 made failed searches visible; this makes them useless as a basis for novelty."""
    project = _library(session)
    _search(session, project, status=status)
    report = engine.assess(session, project.id, persist=False)
    assert report["providers_searched"] == ["openalex"], "the attempt is still reported"
    assert report["finding"] == OriginalityFinding.INSUFFICIENT_EVIDENCE.value
    assert any("no usable results" in line for line in report["search_limitations"])


def test_a_search_that_answered_with_nothing_does_count_as_coverage(session):
    """An empty answer from a live provider is evidence of absence; silence is not."""
    project = _library(session)
    _search(session, project, status="OK", results=0)
    report = engine.assess(session, project.id, persist=False)
    assert report["finding"] != OriginalityFinding.INSUFFICIENT_EVIDENCE.value
    assert any("returning nothing" in line for line in report["search_limitations"])
    # counted as coverage now, and this fixture files no gap, so the honest word is "nothing claimed"
    assert report["novelty_class"] == NoveltyClass.NO_GAP.value


def test_one_answering_provider_out_of_two_is_enough_to_classify(session):
    """Coverage is per provider, so an outage narrows the claim rather than voiding the report."""
    project = _library(session)
    _search(session, project, provider="openalex", status="OK", results=4)
    _search(session, project, provider="crossref", status="ERROR")
    report = engine.assess(session, project.id, persist=False)
    assert report["finding"] != OriginalityFinding.INSUFFICIENT_EVIDENCE.value
    assert report["providers_searched"] == ["crossref", "openalex"]
    assert any("crossref" in line for line in report["search_limitations"])


# ------------------------------------------------------------------ TASK-04: the outcome words


def _gap(session, project, *, code="GAP-1", competing=(), unresolved=True, status="OPEN"):
    """A gap the researcher actually claims, optionally with the closest study named against it."""
    row = models.ResearchGap(
        project_id=project.id, code=code,
        title="No Indian study tests the deploying-entity rule against the 2023 amendment",
        description="Searched the two providers on record; nothing addresses the amendment.",
        gap_type="doctrinal", evidence_basis=["SRC-0001"], competing_work=list(competing),
        unresolved=unresolved, status=status, created_by="m. researcher",
    )
    session.add(row)
    session.flush()
    return row


def _contrary(session, project):
    """One recorded contrary-authority report, through the same service the API calls."""
    asof.create_contrary_report(session, project.id, {
        "proposition": "Liability settles on the deploying entity, not the model vendor.",
        "authorities": [{"citation": "NCLAT v. Lending Tech (2024) 4 Comp LR 112",
                         "stance": "CONTRARY", "treatment": "NOT_FOLLOWED"}],
        "limitations": "two reporters searched, not four",
    }, actor="m. researcher")


def _expansion(session, project):
    """A citation edge, i.e. the reference list of a collected work was actually followed."""
    paper = session.scalars(select(models.AcademicPaper)
                            .where(models.AcademicPaper.project_id == project.id)).first()
    edge = models.Citation(
        project_id=project.id, citing_paper_id=paper.id,
        cited_raw="Earlier account of vendor liability (2019)",
        cited_title="Earlier account of vendor liability", citation_type="reference", resolved=False,
    )
    session.add(edge)
    session.flush()
    return edge


def _duplicate(session, project):
    """A collected record that restates the project's own question and thesis.

    Every scored field echoes the project, which is what the SUBSTANTIALLY_DUPLICATED branch is
    for: the corpus contains the claim, so there is nothing left to contribute.
    """
    question = session.scalars(select(models.ResearchQuestion)
                               .where(models.ResearchQuestion.project_id == project.id)).first()
    title = project.title
    source = models.ResearchSource(
        project_id=project.id, code="SRC-DUP", dedupe_key="fixture:SRC-DUP",
        kind=SourceKind.SCHOLARLY_PUBLICATION, source_type="ACADEMIC_ARTICLE",
        title=title, normalised_title=title.lower(), year=2024, venue="Journal of Prior Claims",
        jurisdiction="India",
        abstract=f"{project.research_problem} {project.thesis_statement}",
        verification_status=VerificationStatus.NOT_VERIFIED,
    )
    session.add(source)
    session.flush()
    session.add(models.AcademicPaper(
        source_id=source.id, project_id=project.id, screening_decision="INCLUDE",
        methodology="empirical", research_question=question.question,
        findings=project.thesis_statement, contribution_summary=project.thesis_statement,
        research_gap_stated=project.research_problem,
    ))
    session.flush()
    return source


def _supported(session, project, *, gap=True, competing=True, contrary=True, expansion=True):
    """Two answered searches, then whichever gap ingredients the test wants absent."""
    _search(session, project, provider="openalex", status="OK", results=20)
    _search(session, project, provider="crossref", status="CACHE_HIT", results=11)
    if gap:
        _gap(session, project,
             competing=["Healey 2023 — vendor liability only"] if competing else [])
    if contrary:
        _contrary(session, project)
    if expansion:
        _expansion(session, project)


def test_an_unanswered_library_cannot_be_a_supported_gap(session):
    """The outcome word must fail for the same reason the finding does, not by a different rule."""
    project = _library(session)
    report = engine.assess(session, project.id, persist=False)
    assert report["novelty_class"] == NoveltyClass.UNCERTAIN.value
    legs = report["novelty_basis"]["legs"]
    assert legs["documented_search_coverage"] is False
    assert report["providers_answered"] == []


def test_a_full_set_of_gap_ingredients_is_the_only_way_to_get_supported(session):
    project = _library(session)
    _supported(session, project)
    report = engine.assess(session, project.id, persist=False)
    assert report["novelty_basis"]["missing_legs"] == []
    assert report["novelty_class"] == NoveltyClass.SUPPORTED.value, report["novelty_basis"]["reason"]
    # Even the strongest word is provisional: TASK-05 keeps the verdict with a person.
    assert "ORIGINALITY_CONCLUSION" in report["novelty_basis"]["provisional_until"]


def test_a_missing_leg_caps_the_claim_at_probable_and_says_which(session):
    """Citation expansion never happened, so the gap is probable — and the reason is a limitation."""
    project = _library(session)
    _supported(session, project, expansion=False)
    report = engine.assess(session, project.id, persist=False)
    assert report["novelty_class"] == NoveltyClass.PROBABLE.value
    assert report["novelty_basis"]["missing_legs"] == ["citation_expansion"]
    assert any("citation edges" in line for line in report["search_limitations"]), (
        "a thin ingredient must surface as a limitation, not only as a lower word")


@pytest.mark.parametrize("absent,caps", [
    ("competing", "closest_work_comparison"),
    ("contrary", "contrary_literature"),
    ("expansion", "citation_expansion"),
])
def test_each_ingredient_is_load_bearing(session, absent, caps):
    """No single ingredient is decorative: dropping any one of them drops the strongest word."""
    project = _library(session)
    _supported(session, project, **{absent: False})
    report = engine.assess(session, project.id, persist=False)
    assert report["novelty_basis"]["missing_legs"] == [caps]
    assert report["novelty_class"] == NoveltyClass.PROBABLE.value


def test_one_answering_provider_is_narrow_coverage_not_a_supported_claim(session):
    """TASK-04's acceptance line: narrow coverage is a limitation, even with every other leg met."""
    project = _library(session)
    _search(session, project, provider="openalex", status="OK", results=30)
    _gap(session, project, competing=["Healey 2023 — vendor liability only"])
    _contrary(session, project)
    _expansion(session, project)
    report = engine.assess(session, project.id, persist=False)
    assert report["finding"] != OriginalityFinding.INSUFFICIENT_EVIDENCE.value, (
        "the corpus alone would otherwise support a differentiation claim")
    assert report["novelty_class"] == NoveltyClass.UNCERTAIN.value
    assert "narrow coverage" in report["novelty_basis"]["reason"]


def test_a_record_that_answers_the_same_question_pre_empts_the_gap(session):
    project = _library(session)
    _supported(session, project)
    _duplicate(session, project)
    report = engine.assess(session, project.id, persist=False)
    assert report["finding"] == OriginalityFinding.SUBSTANTIALLY_DUPLICATED.value
    assert report["novelty_class"] == NoveltyClass.PRE_EMPTED.value
    assert "composite overlap" in report["novelty_basis"]["reason"]


def test_a_project_with_no_open_gap_has_no_claim_to_support(session):
    """No-gap is about the claim, not the corpus: 20 answered hits prove nothing about a gap nobody filed."""
    project = _library(session)
    _search(session, project, provider="openalex", status="OK", results=40)
    _search(session, project, provider="crossref", status="OK", results=12)
    report = engine.assess(session, project.id, persist=False)
    assert report["finding"] != OriginalityFinding.INSUFFICIENT_EVIDENCE.value
    assert report["novelty_class"] == NoveltyClass.NO_GAP.value
    assert report["gap_evidence"]["open_gaps"] == 0


def test_a_settled_gap_is_reported_as_no_gap(session):
    project = _library(session)
    _supported(session, project)
    _gap(session, project, code="GAP-2", unresolved=False, status="CLOSED")
    # drop the open gap the helper created, leaving only the closed one
    row = session.scalar(select(models.ResearchGap).where(models.ResearchGap.code == "GAP-1"))
    row.unresolved = False
    row.status = "CLOSED"
    session.flush()
    report = engine.assess(session, project.id, persist=False)
    assert report["novelty_class"] == NoveltyClass.NO_GAP.value
    assert report["gap_evidence"]["gaps_recorded"] == 2
    assert report["gap_evidence"]["open_gaps"] == 0


def test_the_outcome_is_stored_beside_the_finding(session):
    """A class that only lives in the response is a display trick; the register must be inspectable."""
    project = _library(session)
    _supported(session, project)
    report = engine.assess(session, project.id, persist=True)
    row = session.scalars(select(models.OriginalityReport)
                          .where(models.OriginalityReport.project_id == project.id)).one()
    assert str(row.novelty_class) == report["novelty_class"]
    assert row.novelty_basis["legs"]["citation_expansion"] is True
    gate = session.scalar(select(models.ApprovalRecord).where(
        models.ApprovalRecord.subject_type == "originality_report",
        models.ApprovalRecord.subject_id == str(row.id)))
    assert gate is not None and report["novelty_class"] in gate.title, (
        "the reviewer is asked to sign off on the claim, not only on the overlap grade")


def test_an_older_report_is_not_promoted_to_a_claim_in_retrospect(session):
    """Rows written before step 16 hold the enum default, and the markdown has to say so."""
    project = _library(session)
    row = models.OriginalityReport(
        project_id=project.id, code="ORG-OLD", version=1,
        finding=OriginalityFinding.STRONGLY_DIFFERENTIATED,
    )
    session.add(row)
    session.flush()
    assert str(row.novelty_class) == NoveltyClass.UNCERTAIN.value
    markdown = engine.report_markdown(row)
    assert "before the gap-outcome vocabulary existed" in markdown
