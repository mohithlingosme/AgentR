"""The roster of twelve (brief §4) and the two agents that report on the ledger.

§4 asks for a research director plus eleven specialised agents, and the two newest — the evidence
auditor and the originality agent — are the ones with the most room to lie. Both wrap code that
already measures something (``evidence.harvest`` counts locators, ``originality.engine`` scores
overlap against the *stored* fields of the collected records), so the tests here are not about
whether an agent produced prose. They are about the four guarantees that make the prose usable:

* an agent run never raises a claim to ``VERIFIED`` and never decides a gate;
* an agent with nothing to read says ``NO_DATA`` rather than inventing a summary;
* the originality finding is the engine's, copied unchanged, and absolute novelty wording coming
  out of a model is rewritten *and* the rewrite is recorded;
* every prompt the roster advertises exists, carries the non-negotiable rules, and declares each
  placeholder it renders — otherwise a template edit would fail inside a running pipeline.

Everything runs offline with no model configured, which is the state a fresh install ships in:
the deterministic floor is what a researcher actually sees.
"""
from __future__ import annotations

import hashlib

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import (
    ApprovalState, ProvenanceKind, SourceKind, StageId, VerificationStatus,
)
from legalresearch.llm import agents
from legalresearch.llm.agents.originality import OriginalityPosition
from legalresearch.orchestration import flow_runner
from legalresearch.llm.prompts.library import COMMON_RULES, PROMPTS

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}

#: The vocabulary agents are allowed to report. Anything else means a new agent invented a state
#: that the dashboard and ``run-all`` do not know how to display.
KNOWN_STATUSES = {"OK", "DETERMINISTIC", "LLM_ENRICHED", "PROPOSED", "NO_DATA",
                  "DRAFT", "DRAFT_UNREVIEWED", "ERROR"}


@pytest.fixture
def env(tmp_path):
    """An offline, paid-API-disabled app: the state in which the deterministic floor is the only path."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'roster.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "roster.db",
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
            client.headers.update({"X-Actor": "Meera Krishnan"})
            yield client, settings
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def client(env):
    return env[0]


@pytest.fixture
def project(client):
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Attribution for Agentic AI in Indian Digital Lending",
        "research_problem": "Who is answerable when an AI agent acts inside a lending chain?",
        "jurisdiction": "India",
        "code": "ROSTER-1",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def claim_status_counts() -> dict[str, int]:
    """Verification states across every claim in the test project — the no-self-verification check."""
    with session_scope() as db:
        rows = db.query(models.ExtractedClaim).all()
        counts: dict[str, int] = {}
        for row in rows:
            counts[str(row.verification_status)] = counts.get(str(row.verification_status), 0) + 1
        return counts


TEXT = (
    "The regulator requires every lender to disclose the model's role to the borrower. "
    "We argue that disclosure alone cannot allocate responsibility inside a multi-agent chain. "
    "This paper finds that liability settles on the entity that deployed the agent. "
    "By contrast, the European Union requires a named human to remain accountable. "
    "Section 84 of the RBI Directions requires grievance reporting within sixty days."
)


@pytest.fixture
def library(client, project):
    """One source with captured full text, so extraction has something honest to find."""
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
        src = models.ResearchSource(
            project_id=pid, code="SRC-9001", dedupe_key="fixture:SRC-9001",
            kind=SourceKind.SCHOLARLY_PUBLICATION, source_type="ACADEMIC_ARTICLE",
            title="Accountability Chains in Automated Lending", year=2024,
            normalised_title="accountability chains in automated lending",
            jurisdiction="India", verification_status=VerificationStatus.NOT_VERIFIED,
        )
        db.add(src)
        db.flush()
        # Extraction reads screened papers, not every row in the library: an unscreened source is
        # deliberately invisible, so the fixture screens it the way the pipeline would.
        paper = models.AcademicPaper(
            source_id=src.id, project_id=pid, screening_decision="INCLUDE",
            methodology="doctrinal",
            findings="Liability in agent lending chains settles on the deploying entity.",
            contribution_summary="A framework for attribution across delegated autonomous steps.",
        )
        db.add(paper)
        db.flush()
        doc = models.Document(
            project_id=pid, source_id=src.id, original_filename="chain.txt",
            stored_path=f"/tmp/{src.code}.txt",
            sha256=hashlib.sha256(src.code.encode()).hexdigest(),
            extraction_status="EXTRACTED",
        )
        db.add(doc)
        db.flush()
        db.add(models.DocumentChunk(document_id=doc.id, source_id=src.id, ordinal=0, page=4,
                                    locator="p. 4", text=TEXT))
        db.flush()
        return {"project_id": pid, "source_id": src.id}


def claim_states() -> dict[str, str]:
    with session_scope() as db:
        return {c.code: str(c.verification_status) for c in db.query(
            models.ExtractedClaim).filter_by(project_id=(
                db.query(models.ResearchProject).filter_by(code="ROSTER-1").first().id)).all()}


# ----------------------------------------------------------------------- roster


def test_the_roster_is_the_director_plus_eleven_specialised_agents(client, project):
    body = client.get(f"{API_PREFIX}/projects/{project}/agents").json()
    assert body["count"] == 12, [a["name"] for a in body["agents"]]
    assert body["order"] == list(agents.AGENT_CLASSES)
    assert {"research_director", "topic_discovery", "academic_literature", "evidence_auditor",
            "originality_position", "indian_legal_research", "case_law_analyst",
            "comparative_research", "critical_review", "scholarly_writing", "peer_review",
            "journal_discovery"} == {a["name"] for a in body["agents"]}
    for row in body["agents"]:
        assert row["duties"], f"{row['name']} advertises no duties"
        assert row["stage"] in set(StageId), f"{row['name']} points at {row['stage']!r}"
        assert row["prompt"] in PROMPTS, f"{row['name']} has no prompt registered"
    assert body["note"], "the roster must state what agents may not do"


def test_every_agent_prompt_declares_the_placeholders_it_renders():
    for name, cls in agents.AGENT_CLASSES.items():
        prompt = PROMPTS[cls.prompt_name]
        assert prompt.name == cls.prompt_name, f"{name} resolves to {prompt.name!r}"
        assert prompt.agent and prompt.purpose, f"{name} has an unlabelled prompt"
        assert prompt.template.startswith(COMMON_RULES), f"{name} runs without the hard rules"
        assert prompt.system, f"{name} has no system message"
        # ``render`` refuses a missing value rather than leaving braces in front of a model, so a
        # template edit that renames a placeholder has to be caught here, not mid-pipeline.
        missing = [v for v in prompt.variables if "{{" + v + "}}" not in prompt.template]
        assert not missing, f"{name} declares variables its template dropped: {missing}"
        if not prompt.variables:   # a prompt with nothing to fill is a prompt nobody can call
            pytest.fail(f"{name}'s prompt declares no variables")
        with pytest.raises(KeyError):
            prompt.render()


def test_an_unknown_agent_names_the_alternatives_instead_of_running_anything(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/agents/grant_verdict/run",
                    json={"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "unknown_agent"
    assert "evidence_auditor" in r.json()["error"]["known"], "the refusal must list what exists"


# ------------------------------------------------------------ evidence auditor


def test_the_evidence_auditor_reports_the_ledger_and_verifies_nothing(client, project, library):
    before = sum(claim_status_counts().values())
    r = client.post(f"{API_PREFIX}/projects/{project}/agents/evidence_auditor/run",
                    json={"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    out = body["output"]
    assert body["status"] in KNOWN_STATUSES, body["status"]
    assert out["machine_generated"] is True and out["requires_human_review"] is True
    data = out["data"]
    assert data["claims_total"] > before, "extraction found none of the captured text"
    assert data["verified_total"] == 0
    assert claim_status_counts() == {VerificationStatus.NOT_VERIFIED.value: data["claims_total"]}
    assert data["quotable_count"] >= 1, "a located sentence should be quotable"
    assert all(c.startswith("CLM") for c in data["without_locator"]), data["without_locator"]
    assert "not a claim that has been checked" in data["what_this_cannot_show"]
    assert data["human_step"], "the reader must be told what only a person can do"
    assert out["provenance"] in {ProvenanceKind.AI_EXTRACTION.value, ProvenanceKind.AI_INFERENCE.value}
    assert out["model"]["backend"] in ("none", "deterministic", ""), out["model"]

    # The run is traceable: the roster shows it, and the ledger gained no approval of any kind.
    roster = client.get(f"{API_PREFIX}/projects/{project}/agents").json()["agents"]
    last = next(a for a in roster if a["name"] == "evidence_auditor")["last_run"]
    assert last["status"] == body["status"]
    assert last["model"] in ("none", "deterministic", "")
    with session_scope() as db:
        assert db.query(models.ApprovalRecord).count() == 0, "an agent run must not open a gate"
        costs = db.query(models.CostEntry).count()
        assert costs == 0, f"an offline agent run spent money: {costs}"


def test_the_evidence_auditor_says_so_when_there_is_nothing_to_read(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/agents/evidence_auditor/run",
                    json={"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "NO_DATA"
    assert body["output"]["data"]["insufficient_evidence"] is True
    assert body["output"]["data"]["claims_total"] == 0
    assert any("no stored text" in x for x in body["output"]["limitations"]), body["output"]
    with session_scope() as db:
        assert db.query(models.ExtractedClaim).count() == 0


# ---------------------------------------------------------- originality agent


def test_the_originality_agent_carries_the_engines_finding_and_keeps_the_gate_open(
        client, project, library):
    from legalresearch.originality import engine as originality_engine

    with session_scope() as db:
        expected = originality_engine.assess(db, library["project_id"], persist=False)
    r = client.post(f"{API_PREFIX}/projects/{project}/agents/originality_position/run",
                    json={"payload": {"persist": False, "top_n": 5},
                          "actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    data = r.json()["output"]["data"]
    assert data["finding"] == expected["finding"], "the agent must not restate the measurement"
    assert data["confidence"] == expected["confidence"]
    assert "originality.engine" in data["finding_owner"]
    assert "no originality certificate" in data["no_certificate"]
    assert data["gate"] == "ORIGINALITY_CONCLUSION"
    assert data["search_limitations"], "a bounded comparison must say what it did not cover"
    with session_scope() as db:
        decided = db.query(models.ApprovalRecord).filter(
            models.ApprovalRecord.state == ApprovalState.APPROVED).count()
        assert decided == 0


@pytest.mark.parametrize("phrase,expect_gone", [
    ("This is the first study of attribution in agent lending.", "first study"),
    ("NO STUDY HAS examined chained liability.", "no study has"),
    ("Our novel account is unprecedented in the literature.", "unprecedented"),
])
def test_absolute_novelty_wording_is_rewritten_not_just_flagged(phrase, expect_gone):
    agent = OriginalityPosition.__new__(OriginalityPosition)
    agent.limitations = []
    # The model's casing is not the trigger's casing: a check that only matched lowercase would
    # report a softening while leaving "First study" in the sentence the researcher reads.
    rewritten, changed = agent._scrub(phrase)
    assert changed is True
    assert expect_gone not in rewritten.lower(), rewritten
    assert any("rewritten" in x for x in agent.limitations)


def test_the_novelty_scrubber_leaves_a_plain_word_alone():
    agent = OriginalityPosition.__new__(OriginalityPosition)
    agent.limitations = []
    text = "The novelty of the dataset is limited to two jurisdictions."
    rewritten, changed = agent._scrub(text)
    # "novel" inside "novelty" is not an absolute claim; rewriting it would mangle the sentence.
    assert changed is False
    assert rewritten == text


# -------------------------------------------------------------------- run-all


def test_the_workflow_steps_name_agents_that_exist(client, project):
    """The pipeline advertises an agent per step; a renamed agent must fail here, not at runtime."""
    steps = {s["code"]: s for s in
             client.get(f"{API_PREFIX}/projects/{project}/pipeline").json()["steps"]}
    assert steps["S05-originality"]["agent"] == "originality_position"
    assert steps["S24-evidence"]["agent"] == "evidence_auditor"
    for code, row in steps.items():
        if row["agent"]:
            assert row["agent"] in agents.AGENT_CLASSES, f"{code} points at {row['agent']!r}"


def test_running_the_pipeline_actually_invokes_those_agents(client, project):
    """0.6 s offline, no provider: the two steps record the agent's own labelled output."""
    r = client.post(f"{API_PREFIX}/projects/{project}/pipeline/run",
                    json={"max_steps": 40, "actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "queued", r.text
    assert flow_runner.drain_queue() >= 1, "a queued run must be executed by the worker loop"
    with session_scope() as db:
        outputs = {t.code: (str(t.status), dict(t.output_payload or {})) for t in
                   db.query(models.ResearchTask).filter(
                       models.ResearchTask.code.in_(["S05-originality", "S24-evidence"])).all()}
    for code in ("S05-originality", "S24-evidence"):
        status, out = outputs[code]
        assert status == "COMPLETED", (code, status, out.get("error"))
        assert out["agent_status"] in KNOWN_STATUSES, (code, out.get("agent_status"))
    assert outputs["S05-originality"][1]["finding"], "the engine's finding must reach the step"
    evidence = outputs["S24-evidence"][1]
    assert "verification remains a human action" in evidence["note"]
    assert claim_status_counts().get(VerificationStatus.VERIFIED.value, 0) == 0
    with session_scope() as db:
        assert db.query(models.ApiUsage).count() == 0, "an offline pipeline run reached a provider"


def test_running_the_roster_reports_a_status_without_calling_one_a_failure(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/agents/run-all",
                    json={"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["results"]) == set(agents.ORDER)
    assert "failed" not in body, "a deterministic run is not a failure"
    assert body["errored"] == [], {k: v for k, v in body["results"].items()
                                   if v.get("status") == "ERROR"}
    for name, out in body["results"].items():
        assert out["status"] in KNOWN_STATUSES, (name, out["status"])
        assert out["requires_human_review"] is True, name
    assert set(body["statuses"]) <= KNOWN_STATUSES
    assert sum(len(v) for v in body["statuses"].values()) == len(agents.ORDER)
    # A roster run still cannot spend, verify or approve.
    with session_scope() as db:
        assert db.query(models.CostEntry).count() == 0
        assert db.query(models.ApprovalRecord).filter(
            models.ApprovalRecord.state == ApprovalState.APPROVED).count() == 0
