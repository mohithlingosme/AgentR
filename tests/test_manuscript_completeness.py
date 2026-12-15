"""Complete-manuscript properties: every section, an abstract, and immutable versions.

The writing agent used to stop after three sections, so the article the rest of the pipeline
checked and exported was a fragment. These tests pin the replacement:

* a draft covers the whole outline, including one scaffold per section the ledger cannot
  carry, and records an abstract and keywords with no new factual claim in them;
* re-running the draft creates version n+1 rather than appending to the reviewed version;
* a single-section redraft copies the other sections forward and keeps the plan order;
* a revision pass rewrites prose only when a model returns usable text, fences a claim code
  that is not in the ledger, and leaves the prior version untouched;
* when no section can be rewritten, no ``REVISED`` version is invented.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _citation_fixture as fx  # noqa: E402

from legalresearch.config import Settings  # noqa: E402
from legalresearch.db import base as db_base  # noqa: E402
from legalresearch.db import models  # noqa: E402
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url  # noqa: E402
from legalresearch.llm.agents import run_agent  # noqa: E402
from legalresearch.llm.agents.writing import ScholarlyWriting  # noqa: E402
from legalresearch.llm.gateway import LLMResult  # noqa: E402


@pytest.fixture
def env(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'writing.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data", database_path=tmp_path / "writing.db",
        upload_dir=tmp_path / "data" / "uploads", cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out", export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs", offline_mode=True, llm_backend="none",
        allow_paid_apis=False, default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0, max_single_paid_call_inr=0.0,
    )
    settings.ensure_dirs()
    try:
        with session_scope() as db:
            built = fx.build_clean_project(db, code="PROJ-WRITE")
            pid = built["project_id"]
            project = db.get(models.ResearchProject, pid)
            project.research_problem = (
                "Who is accountable when software executes a lending decision?")
            project.thesis_statement = "Agency doctrine stretches but does not break."
            project.keywords = ["data protection", "consent"]
            for row in db.query(models.ManuscriptVersion).filter(
                    models.ManuscriptVersion.project_id == pid).all():
                db.delete(row)
            db.add(models.ResearchQuestion(
                project_id=pid, code="RQ1", question="Which statutory duties bind the deployer?",
                question_type="doctrinal", priority=1))
            db.add(models.ResearchQuestion(
                project_id=pid, code="RQ2", question="How do courts allocate the burden?",
                question_type="doctrinal", priority=2))
            db.flush()
            yield db, pid, settings
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _draft(db, pid, settings, payload=None):
    return run_agent("scholarly_writing", db, pid, payload or {}, settings=settings,
                     commit=False)


def _versions(db, pid):
    return db.query(models.ManuscriptVersion).filter(
        models.ManuscriptVersion.project_id == pid).order_by(
        models.ManuscriptVersion.version).all()


def test_a_draft_covers_the_whole_outline_with_an_abstract_and_keywords(env):
    db, pid, settings = env
    out = _draft(db, pid, settings)
    assert out.status == "DETERMINISTIC", out.model
    assert len(out.data["sections_scaffolded"]) == 8, out.data.get("sections_scaffolded")
    assert out.data["abstract"], "the draft must carry an abstract"
    assert "CLM-" not in out.data["abstract"], "an abstract is not a citation marker dump"
    assert out.data["keywords"], "the draft must carry keywords"
    assert out.data["word_allocation"], "the allocation must be visible"

    version = db.get(models.ManuscriptVersion, out.data["manuscript_id"])
    assert version.version == 1
    assert version.abstract == out.data["abstract"]
    assert version.keywords == out.data["keywords"]
    assert version.status == "DRAFT"
    assert len(version.sections) == 8
    analysis = next(s for s in version.sections if s.heading == "Analysis")
    assert "RQ1" in analysis.purpose and "RQ2" in analysis.purpose
    assert [s.ordinal for s in version.sections] == list(range(1, 9))


def test_redrafting_creates_a_new_version_instead_of_appending(env):
    db, pid, settings = env
    first = _draft(db, pid, settings)
    second = _draft(db, pid, settings)
    versions = _versions(db, pid)
    assert [v.version for v in versions] == [1, 2]
    assert second.data["manuscript_id"] != first.data["manuscript_id"]
    assert len(versions[0].sections) == 8
    assert len(versions[1].sections) == 8


def test_a_single_section_redraft_copies_the_rest_forward_in_plan_order(env):
    db, pid, settings = env
    _draft(db, pid, settings)
    out = _draft(db, pid, settings, {"section": "Analysis"})
    versions = _versions(db, pid)
    assert [v.version for v in versions] == [1, 2]
    new = db.get(models.ManuscriptVersion, out.data["manuscript_id"])
    assert len(new.sections) == 8
    assert [s.heading for s in new.sections][0] == "Introduction"
    assert [s.heading for s in new.sections][-1] == "Conclusion"
    assert [s.ordinal for s in new.sections] == list(range(1, 9))
    assert any(s.heading == "Analysis" for s in new.sections)


def test_revision_rewrites_only_when_a_model_returns_prose_and_fences_invented_codes(
        env, monkeypatch):
    db, pid, settings = env
    _draft(db, pid, settings)
    version = _versions(db, pid)[0]
    for section in version.sections:
        if section.heading in ("Introduction", "Analysis"):
            section.content_markdown = f"Original {section.heading.lower()} prose. [[CLM-0001]]"
            section.word_count = len(section.content_markdown.split())
    db.flush()

    def fake_ask(self, values, **_kwargs):
        prose = f"Revised {values['section_title']}: the duty binds. [[CLM-0001]] [[CLM-9999]]"
        return LLMResult(text='{"prose": "revised"}', data={"prose": prose},
                         backend="fake", model="fake-model", status="OK")

    monkeypatch.setattr(ScholarlyWriting, "ask", fake_ask)
    out = _draft(db, pid, settings, {
        "mode": "revise",
        "revision_items": [{"item": "Strengthen the introduction", "where": "Introduction",
                            "severity": "high"}]})
    assert out.data["revised"] is True, out.data
    assert out.data["sections_revised"] == 1
    versions = _versions(db, pid)
    assert [v.version for v in versions] == [1, 2]
    revised = versions[1]
    assert revised.status == "REVISED"
    assert revised.abstract
    prior = next(s for s in versions[0].sections if s.heading == "Introduction")
    now = next(s for s in revised.sections if s.heading == "Introduction")
    assert prior.content_markdown.startswith("Original introduction")
    assert now.content_markdown.startswith("Revised Introduction")
    assert "[[CLM-0001]]" in now.content_markdown
    assert "[[CLM-9999]]" not in now.content_markdown
    assert "AUTHOR INPUT NEEDED" in now.content_markdown


def test_a_revision_that_cannot_be_written_does_not_create_a_revised_version(env, monkeypatch):
    db, pid, settings = env
    _draft(db, pid, settings)
    version = _versions(db, pid)[0]
    version.sections[0].content_markdown = "Original prose. [[CLM-0001]]"
    db.flush()

    def failed_ask(self, values, **_kwargs):
        return LLMResult(status="TIMEOUT", fallback_used=True,
                         fallback_reason="model did not answer")

    monkeypatch.setattr(ScholarlyWriting, "ask", failed_ask)
    out = _draft(db, pid, settings, {
        "mode": "revise",
        "revision_items": [{"item": "Rewrite everything", "severity": "blocking"}]})
    assert out.data["revised"] is False
    assert len(_versions(db, pid)) == 1
    assert any("no new manuscript version" in note for note in out.limitations)
