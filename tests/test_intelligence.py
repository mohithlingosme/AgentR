"""Research Intelligence, gate packets, readiness, evaluation and governance through HTTP.

Pinned here are the human boundaries and the honesty rules, not just the happy paths:

* feedback is an explicit statement and never edits a score or the profile by itself;
* preference learning needs repeated signals and a named human before the profile changes, and
  changes it only through the versioned profile write path;
* the evaluation harness is offline and deterministic, and a governed change needs a completed
  zero-failure evaluation run plus a named human decision — and never mutates scoring at runtime;
* readiness has four states, every check names its evidence, the machine may not set
  SUBMISSION_READY, and a human may approve it only when every mandatory check passes and
  FINAL_MANUSCRIPT is APPROVED;
* the unified gate packet carries evidence, unknowns and history but is never an approval;
* an evidence review is human-only and goes stale when the ledger changes;
* the new tables are created additively without a seventh migration ledger step.
"""
from __future__ import annotations

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import migrations as mig
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.domain.timeutils import utc_now
from legalresearch.journals import discovery as journal_discovery

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}
HUMAN_ACTOR = "Meera Krishnan"

NEW_TABLES = (
    "feedback_events", "preference_changes", "evidence_reviews",
    "readiness_assessments", "evaluation_runs", "change_proposals",
)


@pytest.fixture
def env(tmp_path):
    """A throwaway database behind an offline, paid-API-disabled app."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'intelligence.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "intelligence.db",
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
            yield client, settings
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def client(env):
    return env[0]


def _new_project(client, code: str) -> str:
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Attribution for Agentic AI in Indian Digital Lending",
        "research_problem": "Who is answerable when an AI agent executes a step in a lending chain?",
        "jurisdiction": "India",
        "comparators": ["Singapore", "European Union"],
        "keywords": ["agentic AI", "digital lending", "accountability", "RBI guidelines"],
        "code": code,
    })
    assert r.status_code == 201, r.text
    created = r.json()["project"]["code"]
    thesis = client.patch(f"{API_PREFIX}/projects/{created}", json={
        "thesis_statement": "Agency doctrine stretches but does not break when the actor is a model.",
        "actor": HUMAN_ACTOR}, headers=HUMAN)
    assert thesis.status_code == 200, thesis.text
    return created


@pytest.fixture
def project(client):
    return _new_project(client, "INTELLIGENCE-TEST")


def post(client, path, json=None, headers=None):
    return client.post(f"{API_PREFIX}{path}", json=json or {}, headers=headers)


def err_code(response) -> str:
    body = response.json()
    assert "error" in body, f"expected the error envelope, got {body}"
    return str(body["error"]["code"])


def _seed_project_artifacts(code: str, *, peer_review: bool = True,
                            venue_requirement: bool = True, final_approval: bool = True,
                            submission_package: bool = True) -> None:
    """Write the rows the readiness checks read, so the machine has something real to inspect."""
    with session_scope() as db:
        proj = db.query(models.ResearchProject).filter_by(code=code).one()
        pid = proj.id
        manuscript = models.ManuscriptVersion(
            project_id=pid, version=1, title="Attribution for agentic lending",
            body_markdown="## Introduction\n\nAgency doctrine stretches but does not break.",
            word_count=9, status="FINAL",
            integrity_report={
                "checked_at": "2026-12-15T00:00:00",
                "counts": {"total": 0, "blocking": 0},
                "issues": [],
            },
        )
        db.add(manuscript)
        db.flush()
        db.add(models.ManuscriptSection(
            manuscript_id=manuscript.id, ordinal=1, heading="Introduction",
            content_markdown="Agency doctrine stretches but does not break."))
        source = models.ResearchSource(
            project_id=pid, code="SRC-0001", dedupe_key="src-1",
            kind="PRIMARY_LEGAL_AUTHORITY", title="Indian Contract Act 1872")
        db.add(source)
        db.flush()
        claim = models.ExtractedClaim(
            project_id=pid, code="CLM-0001",
            claim_text="An agent's acts bind the principal.",
            verification_status="VERIFIED")
        db.add(claim)
        db.flush()
        db.add(models.ClaimEvidence(claim_id=claim.id, source_id=source.id, relation="SUPPORTS"))
        if peer_review:
            db.add(models.ResearchReview(project_id=pid, code="REV-0001",
                                         manuscript_id=manuscript.id))
        journal = models.Journal(
            project_id=pid, code="JRN-0001", title="Indian Journal of Law and Technology",
            legitimacy_state="VERIFIED_LEGITIMATE", last_checked_at=utc_now(),
            indexing_checks=[{
                "index": "DOAJ", "status": "LISTED", "basis": "DOAJ journal page",
                "checked_at": "2026-12-15", "evidence_url": "https://doaj.org/toc/1234-5678",
            }],
            selected_for_submission=True)
        db.add(journal)
        db.flush()
        if venue_requirement:
            db.add(models.JournalRequirement(
                project_id=pid, journal_id=journal.id, version=1, requirements={},
                captured_from="MANUAL", content_hash="abc123"))
        if submission_package:
            db.add(models.PublicationSubmission(
                project_id=pid, journal_id=journal.id, manuscript_id=manuscript.id,
                code="SUB-0001", package_path="/tmp/not-transmitted", status="PREPARED"))
        db.add(models.ExportArtifact(project_id=pid, manuscript_id=manuscript.id,
                                     kind="DOCX", path="/tmp/paper.docx"))
        db.add(models.ApprovalRecord(
            project_id=pid, gate=ApprovalGate.JOURNAL_SELECTION.value,
            state=ApprovalState.APPROVED.value, decided_at=utc_now(),
            payload={"decided_by_name": HUMAN_ACTOR, "decided_by_kind": "USER"}))
        if final_approval:
            db.add(models.ApprovalRecord(
                project_id=pid, gate=ApprovalGate.FINAL_MANUSCRIPT.value,
                state=ApprovalState.APPROVED.value, decided_at=utc_now(),
                payload={"decided_by_name": HUMAN_ACTOR, "decided_by_kind": "USER"}))


# ------------------------------------------------------------------ feedback and preference learning

def test_feedback_is_explicit_and_never_changes_profile_or_scores(client, project):
    before = client.get(f"{API_PREFIX}/profile").json()["profile"]
    bad = post(client, f"/projects/{project}/feedback",
               {"signal": "MAYBE", "target_type": "topic_candidate"})
    assert bad.status_code == 400
    assert err_code(bad) == "feedback_rejected"

    recorded = post(client, f"/projects/{project}/feedback", {
        "signal": "prefer", "target_type": "topic_candidate", "target_id": "TOP-1",
        "target_label": "Agentic AI accountability", "reason_code": "fits_scope",
        "note": "close to my thesis", "area_key": "ai_technology", "actor": HUMAN_ACTOR,
    }, headers=HUMAN)
    assert recorded.status_code == 201, recorded.text
    body = recorded.json()
    assert body["feedback"]["signal"] == "PREFER"
    assert body["feedback"]["actor"] == HUMAN_ACTOR
    assert body["signer"] == {"actor": HUMAN_ACTOR, "kind": "USER"}
    assert "never changes a score" in body["note"]

    listing = client.get(f"{API_PREFIX}/projects/{project}/feedback")
    assert listing.status_code == 200, listing.text
    listing = listing.json()
    assert listing["count"] == 1, listing
    assert "PREFER" in listing["signals_allowed"]
    assert listing["feedback"][0]["target_label"] == "Agentic AI accountability"

    after = client.get(f"{API_PREFIX}/profile").json()["profile"]
    assert after["version"] == before["version"]
    assert after["research_areas"] == before["research_areas"]
    assert client.get(f"{API_PREFIX}/governance/policy").json()["policy_version"].startswith("frozen-")


def test_preference_learning_needs_samples_and_a_named_human(client, project):
    base = client.get(f"{API_PREFIX}/profile").json()["profile"]
    base_weights = {a["key"]: a["weight"] for a in base["research_areas"]}
    assert base_weights["ai_technology"] == 9.0
    assert base_weights["corporate_commercial"] == 8.0

    def feedback(signal, area_key, label, note=""):
        r = post(client, f"/projects/{project}/feedback", {
            "signal": signal, "target_type": "topic_candidate", "target_label": label,
            "area_key": area_key, "note": note, "actor": HUMAN_ACTOR}, headers=HUMAN)
        assert r.status_code == 201, r.text
        return r

    # Two signals are below the minimum sample size: no proposal yet.
    feedback("PREFER", "ai_technology", "Agentic AI accountability", "fits my thesis")
    feedback("PREFER", "ai_technology", "Algorithmic liability", "same field")
    derived = post(client, "/profile/suggestions/derive", {"project": project})
    assert derived.status_code == 200, derived.text
    assert derived.json()["count"] == 0
    assert derived.json()["min_samples"] == 3

    feedback("PREFER", "ai_technology", "AI governance", "third time")
    derived = post(client, "/profile/suggestions/derive", {"project": project})
    suggestions = derived.json()["suggestions"]
    assert derived.json()["count"] == 1
    suggestion = suggestions[0]
    assert suggestion["kind"] == "adjust_area_weight"
    assert suggestion["area_key"] == "ai_technology"
    assert suggestion["status"] == "PROPOSED"
    assert suggestion["sample_size"] == 3
    assert suggestion["proposed_value"]["weight"] == 9.5

    # A proposal alone never changes the profile.
    still = client.get(f"{API_PREFIX}/profile").json()["profile"]
    assert still["version"] == base["version"]
    assert {a["key"]: a["weight"] for a in still["research_areas"]}["ai_technology"] == 9.0

    fingerprint = suggestion["fingerprint"]
    machine = post(client, f"/profile/suggestions/{fingerprint}/decision",
                   {"approve": True, "actor": "agent-7"}, headers=MACHINE)
    assert machine.status_code == 403
    assert err_code(machine) == "human_actor_required"
    assert client.get(f"{API_PREFIX}/profile").json()["version"] == base["version"]

    applied = post(client, f"/profile/suggestions/{fingerprint}/decision",
                   {"approve": True, "actor": HUMAN_ACTOR, "note": "agreed"}, headers=HUMAN)
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"
    assert applied.json()["suggestion"]["status"] == "APPLIED"
    assert applied.json()["suggestion"]["applied_profile_version"] == base["version"] + 1

    updated = client.get(f"{API_PREFIX}/profile").json()
    assert updated["version"] == base["version"] + 1
    assert {a["key"]: a["weight"] for a in updated["profile"]["research_areas"]}["ai_technology"] == 9.5
    assert any("approved preference proposal" in (e.get("note") or "")
               for e in updated["history"])

    # The frozen rubric did not move; only the researcher's stated weight did.
    policy = client.get(f"{API_PREFIX}/governance/policy").json()
    assert policy["snapshot"]["topic_rubric"]["profile_fit"] == 0.20

    # Three AVOID signals on another area propose a lower weight; a human may dismiss it.
    for label in ("Corporate formality", "Company law", "Commercial contracts"):
        feedback("AVOID", "corporate_commercial", label)
    derived = post(client, "/profile/suggestions/derive", {"project": project}).json()
    corp = next(s for s in derived["suggestions"]
                if s["kind"] == "adjust_area_weight" and s["area_key"] == "corporate_commercial")
    assert corp["proposed_value"]["weight"] == 7.5

    dismissed = post(client, f"/profile/suggestions/{corp['fingerprint']}/decision",
                     {"approve": False, "actor": HUMAN_ACTOR, "note": "keep it high"}, headers=HUMAN)
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["status"] == "dismissed"
    assert dismissed.json()["suggestion"]["status"] == "DISMISSED"
    final = client.get(f"{API_PREFIX}/profile").json()
    assert {a["key"]: a["weight"] for a in final["profile"]["research_areas"]}["corporate_commercial"] == 8.0
    assert final["version"] == base["version"] + 1, "dismissal must not write a profile version"


def test_profile_history_and_revert_are_versioned(client):
    v1 = client.put(f"{API_PREFIX}/profile", json={
        "display_name": HUMAN_ACTOR, "affiliation": "National Law School of India University",
        "orcid": "0000-0002-1825-0097", "interests": ["agentic AI"],
        "jurisdictions": ["India"], "methodologies": ["doctrinal analysis"],
        "technology_interests": ["agentic AI"], "financial_interests": ["digital lending"],
        "weekly_hours": 15, "budget_inr": 500, "actor": HUMAN_ACTOR}, headers=HUMAN)
    assert v1.status_code == 200, v1.text
    assert v1.json()["version"] == 1
    assert v1.json()["profile"]["budget_inr"] == 500.0
    assert len(v1.json()["profile"]["research_areas"]) == 4, "defaults stay until replaced"

    v2 = client.put(f"{API_PREFIX}/profile", json={"budget_inr": 250, "actor": HUMAN_ACTOR},
                    headers=HUMAN)
    assert v2.status_code == 200, v2.text
    assert v2.json()["version"] == 2
    assert v2.json()["profile"]["budget_inr"] == 250.0
    assert v2.json()["profile"]["weekly_hours"] == 15.0, "absent scalars are kept"

    history = client.get(f"{API_PREFIX}/profile/history").json()
    assert history["version"] == 2
    assert {e["version"] for e in history["history"]} == {1, 2}

    reverted = post(client, "/profile/revert", {"version": 1, "actor": HUMAN_ACTOR}, headers=HUMAN)
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["version"] == 3, "a revert is a new version"
    assert reverted.json()["profile"]["budget_inr"] == 500.0
    assert reverted.json()["status"] == "reverted"
    history2 = client.get(f"{API_PREFIX}/profile/history").json()
    assert {e["version"] for e in history2["history"]} == {1, 2, 3}, "no history row is deleted"

    missing = post(client, "/profile/revert", {"version": 99, "actor": HUMAN_ACTOR}, headers=HUMAN)
    assert missing.status_code == 404
    assert err_code(missing) == "profile_version_not_found"


# ------------------------------------------------------------------ analytics and evaluation

def test_analytics_and_otel_export_are_local_and_sanitised(client, project):
    secret_note = "PRIVATE RESEARCHER NOTE 9182"
    recorded = post(client, f"/projects/{project}/feedback", {
        "signal": "PREFER", "target_type": "claim", "note": secret_note,
        "actor": HUMAN_ACTOR}, headers=HUMAN)
    assert recorded.status_code == 201, recorded.text

    global_overview = client.get(f"{API_PREFIX}/analytics/overview")
    assert global_overview.status_code == 200, global_overview.text
    body = global_overview.json()
    assert body["scope"]["local_only"] is True
    assert body["scope"]["telemetry_sent"] is False
    for section in ("tasks", "provider_calls", "model_calls", "costs",
                    "approval_gates", "flows", "research_intelligence"):
        assert section in body["sections"], section
    intel = body["sections"]["research_intelligence"]
    assert intel["feedback_events"] == 1
    assert intel["preference_proposals"]["auto_applied"] == 0
    assert intel["change_proposals"]["applied_at_runtime"] == 0
    assert intel["policy_version"].startswith("frozen-")
    assert "human_wait_seconds" in body["label_legend"]
    assert secret_note not in global_overview.text

    scoped = client.get(f"{API_PREFIX}/analytics/overview?project={project}")
    assert scoped.status_code == 200
    assert scoped.json()["scope"]["project_id"] is not None
    assert "approval_gates" in scoped.json()["sections"]
    assert secret_note not in scoped.text

    otel = client.get(f"{API_PREFIX}/analytics/otel?project={project}")
    assert otel.status_code == 200, otel.text
    data = otel.json()
    assert "resourceSpans" in data
    assert secret_note not in otel.text


def test_offline_evaluation_suite_persists_and_passes(client):
    bad = post(client, "/evaluation/runs", {"suite": "not-a-suite"}, headers=MACHINE)
    assert bad.status_code == 400
    assert err_code(bad) == "unknown_suite"

    ran = post(client, "/evaluation/runs", {"suite": "core", "actor": "agent-7"}, headers=MACHINE)
    assert ran.status_code == 201, ran.text
    out = ran.json()
    summary = out["summary"]
    assert summary["total"] == 19
    assert summary["passed"] == 19
    assert summary["failed"] == 0
    assert summary["score"] == 1.0
    assert summary["suite"] == "core"
    assert summary["code"].startswith("EVAL-")
    assert summary["policy_version"].startswith("frozen-")
    assert out["status"] == "completed"
    assert len(out["results"]) == 19
    assert all(r["passed"] for r in out["results"])

    listing = client.get(f"{API_PREFIX}/evaluation/runs").json()
    assert listing["count"] == 1
    assert listing["runs"][0]["code"] == summary["code"]

    detail = client.get(f"{API_PREFIX}/evaluation/runs/{summary['code']}").json()
    run = detail["run"]
    assert run["status"] == "COMPLETED"
    assert run["total"] == 19
    assert run["failed"] == 0
    assert len(run["results"]) == 19
    assert run["environment"]["offline"] is True
    assert run["environment"]["network_used"] is False
    assert run["environment"]["model_called"] is False
    assert run["environment"]["spend_inr"] == 0.0

    missing = client.get(f"{API_PREFIX}/evaluation/runs/EVAL-9999")
    assert missing.status_code == 404


# ------------------------------------------------------------------ governed continuous improvement

def test_governance_needs_evaluation_evidence_and_a_human_decision(client):
    policy = client.get(f"{API_PREFIX}/governance/policy").json()
    version = policy["policy_version"]
    assert version.startswith("frozen-")
    snapshot = policy["snapshot"]
    assert snapshot["topic_rubric"]["profile_fit"] == 0.20
    assert len(snapshot["venue_weights"]) == 8
    assert snapshot["readiness_states"] == [
        "NOT_READY", "MAJOR_REVISIONS", "MINOR_REVISIONS", "SUBMISSION_READY"]
    assert "rubric_weight" in policy["evaluation_required_kinds"]

    proposal_body = {
        "kind": "rubric_weight", "title": "Raise profile_fit weight",
        "rationale": "proposed after reviewing the benchmark",
        "current_version": version, "proposed_version": "rubric-2",
        "diff": {"topic_rubric": {"profile_fit": 0.25}}, "proposed_by": "agent-7",
    }
    refused = post(client, "/governance/proposals", proposal_body, headers=MACHINE)
    assert refused.status_code == 400
    assert err_code(refused) == "change_proposal_rejected", (
        "a scoring change without evaluation evidence must be refused")

    bogus = post(client, "/governance/proposals", {**proposal_body, "evaluation_run_id": 99999},
                 headers=MACHINE)
    assert bogus.status_code == 400

    evaluated = post(client, "/evaluation/runs", {"suite": "core"}, headers=MACHINE).json()
    run_id = evaluated["summary"]["id"]
    run_code = evaluated["summary"]["code"]

    proposed = post(client, "/governance/proposals", {**proposal_body, "evaluation_run_id": run_id},
                    headers=MACHINE)
    assert proposed.status_code == 201, proposed.text
    body = proposed.json()
    assert body["applied_at_runtime"] is False
    proposal = body["proposal"]
    assert proposal["status"] == "PROPOSED"
    assert proposal["code"].startswith("CHG-")
    comparison = proposal["evaluation_comparison"]
    assert comparison["candidate_run"] == run_code
    assert comparison["candidate_score"] == 1.0
    assert comparison["candidate_failed"] == 0

    code = proposal["code"]
    machine = post(client, f"/governance/proposals/{code}/decision",
                   {"approve": True, "actor": "agent-7"}, headers=MACHINE)
    assert machine.status_code == 403
    assert err_code(machine) == "human_actor_required"

    decided = post(client, f"/governance/proposals/{code}/decision",
                   {"approve": True, "actor": HUMAN_ACTOR, "note": "reviewed, not applied"},
                   headers=HUMAN)
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    assert decided.json()["proposal"]["status"] == "APPROVED"
    assert decided.json()["proposal"]["approved_by"] == HUMAN_ACTOR
    assert decided.json()["applied_at_runtime"] is False

    listing = client.get(f"{API_PREFIX}/governance/proposals").json()
    assert listing["count"] == 1
    assert listing["proposals"][0]["applied_at_runtime"] is False

    # Approval records a decision; the frozen policy is unchanged at runtime.
    after = client.get(f"{API_PREFIX}/governance/policy").json()
    assert after["policy_version"] == version
    assert after["snapshot"]["topic_rubric"]["profile_fit"] == 0.20
    rubric = after["snapshot"]["topic_rubric"]
    assert abs(sum(rubric.values()) - 1.0) < 1e-9


# ------------------------------------------------------------------ gate packet and evidence review

def test_gate_packet_unifies_evidence_and_is_never_an_approval(client, project):
    generated = post(client, f"/projects/{project}/protocol/generate",
                     {"actor": "agent-7"}, headers=MACHINE)
    assert generated.status_code == 200, generated.text

    r = client.get(f"{API_PREFIX}/projects/{project}/approvals/packet?gate=RESEARCH_PROTOCOL")
    assert r.status_code == 200, r.text
    packet = r.json()["packet"]
    assert packet["packet_version"] == "gate-packet-1"
    assert packet["gate"]["gate"] == "RESEARCH_PROTOCOL"
    assert packet["gate"]["is_human_gate"] is True
    assert "named human" in packet["gate"]["decidable_by"]
    assert packet["gate"]["does_not_do"]
    assert packet["is_approval"] is False
    assert packet["performs_action"] is False
    assert packet["provisional"] is True
    assert packet["evidence"]["claims"] == 0
    assert len(packet["evidence"]["ledger_hash"]) == 64
    assert packet["unknowns"], "missing claims, journal and manuscript must be listed as unknowns"
    assert packet["artifact_versions"]["protocol"] is not None
    assert packet["artifact_versions"]["topics"]["count"] == 0
    assert packet["history"] is not None

    approvals = client.get(f"{API_PREFIX}/projects/{project}/approvals").json()["approvals"]
    gate = next(a for a in approvals if a["gate"] == "RESEARCH_PROTOCOL")
    by_id = client.get(f"{API_PREFIX}/approvals/{gate['id']}/packet")
    assert by_id.status_code == 200, by_id.text
    assert by_id.json()["packet"]["gate"]["gate"] == "RESEARCH_PROTOCOL"
    assert by_id.json()["packet"]["gate"]["approval"] is not None
    assert by_id.json()["packet"]["is_approval"] is False

    missing = client.get(f"{API_PREFIX}/approvals/99999/packet")
    assert missing.status_code == 404


def test_evidence_review_is_human_only_and_goes_stale_when_the_ledger_changes(client, project):
    refused = post(client, f"/projects/{project}/evidence-review",
                   {"actor": "agent-7", "note": "machine claiming to be a human"}, headers=MACHINE)
    assert refused.status_code == 403
    assert err_code(refused) == "human_actor_required"

    empty = client.get(f"{API_PREFIX}/projects/{project}/evidence-review").json()["review"]
    assert empty["recorded"] is False

    recorded = post(client, f"/projects/{project}/evidence-review",
                    {"actor": HUMAN_ACTOR, "note": "read the ledger"}, headers=HUMAN)
    assert recorded.status_code == 200, recorded.text
    review = recorded.json()["review"]
    assert review["recorded"] is True
    assert review["latest"]["actor"] == HUMAN_ACTOR
    assert review["stale"] is False
    assert len(review["latest"]["ledger_hash"]) == 64
    assert "verifies no claim" in recorded.json()["note"]

    with session_scope() as db:
        proj = db.query(models.ResearchProject).filter_by(code=project).one()
        db.add(models.ExtractedClaim(project_id=proj.id, code="CLM-0001",
                                     claim_text="A new claim enters the ledger."))
    latest = client.get(f"{API_PREFIX}/projects/{project}/evidence-review").json()["review"]
    assert latest["recorded"] is True
    assert latest["stale"] is True
    assert latest["latest"]["ledger_hash"] != latest["current_ledger_hash"]


# ------------------------------------------------------------------ publication readiness

def test_readiness_is_four_states_evidence_backed_and_human_approved(client, project):
    read = client.get(f"{API_PREFIX}/projects/{project}/readiness")
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["states"] == ["NOT_READY", "MAJOR_REVISIONS", "MINOR_REVISIONS", "SUBMISSION_READY"]
    assert body["is_acceptance_prediction"] is False
    assert any("acceptance" in item for item in body["never_claimed"])
    assert body["current"] is None

    fresh = body["evaluation"]
    assert fresh["state"] == "NOT_READY"
    assert fresh["is_acceptance_prediction"] is False
    assert fresh["machine_max_state"] == "MINOR_REVISIONS"
    assert fresh["all_mandatory_pass"] is False
    checks = {c["id"]: c for c in fresh["checks"]}
    assert checks["manuscript_present"]["status"] == "FAIL"
    assert checks["claims_have_evidence"]["status"] == "FAIL"
    assert checks["final_manuscript_gate"]["status"] == "NOT_RUN"
    assert all(c["status"] in ("PASS", "FAIL", "UNKNOWN", "NOT_RUN") for c in fresh["checks"])
    assert all(c["evidence"] for c in fresh["checks"]), "every check states the evidence it read"

    assessed = post(client, f"/projects/{project}/readiness/assess",
                    {"persist": True, "actor": "agent-7"}, headers=MACHINE)
    assert assessed.status_code == 200, assessed.text
    assert assessed.json()["status"] == "NOT_READY"
    assert assessed.json()["machine_max_state"] == "MINOR_REVISIONS"
    assert assessed.json()["readiness"]["state"] != "SUBMISSION_READY"

    machine = post(client, f"/projects/{project}/readiness/approve",
                   {"actor": "agent-7"}, headers=MACHINE)
    assert machine.status_code == 403
    assert err_code(machine) == "human_actor_required"

    early = post(client, f"/projects/{project}/readiness/approve",
                 {"actor": HUMAN_ACTOR, "note": "looks fine"}, headers=HUMAN)
    assert early.status_code == 409
    assert err_code(early) == "readiness_not_approvable"

    _seed_project_artifacts(project)
    ready = client.get(f"{API_PREFIX}/projects/{project}/readiness?fresh=true").json()["evaluation"]
    assert ready["all_mandatory_pass"] is True, ready["blockers"]
    assert ready["state"] == "MINOR_REVISIONS", "the machine may never set SUBMISSION_READY"
    assert ready["final_manuscript_approved"] is True

    machine = post(client, f"/projects/{project}/readiness/approve",
                   {"actor": "agent-7"}, headers=MACHINE)
    assert machine.status_code == 403

    approved = post(client, f"/projects/{project}/readiness/approve",
                    {"actor": HUMAN_ACTOR, "note": "checks read and final approved"}, headers=HUMAN)
    assert approved.status_code == 200, approved.text
    out = approved.json()["readiness"]
    assert out["state"] == "SUBMISSION_READY"
    assert out["human_approved"] is True
    assert out["approved_by"] == HUMAN_ACTOR
    assert out["is_acceptance_prediction"] is False
    assert out["performed_action"] is False
    assert out["final_manuscript_approval_id"]

    current = client.get(f"{API_PREFIX}/projects/{project}/readiness").json()["current"]
    assert current["state"] == "SUBMISSION_READY"
    assert current["human_approved"] is True

    history = client.get(f"{API_PREFIX}/projects/{project}/readiness/history").json()
    assert history["count"] >= 2
    assert history["assessments"][0]["state"] == "SUBMISSION_READY"
    assert any(a["state"] == "NOT_READY" for a in history["assessments"])


def test_readiness_distinguishes_major_from_minor_revisions(client):
    major_code = _new_project(client, "READINESS-MAJOR")
    _seed_project_artifacts(major_code, peer_review=False, final_approval=False)
    major = client.get(f"{API_PREFIX}/projects/{major_code}/readiness?fresh=true").json()["evaluation"]
    assert major["state"] == "MAJOR_REVISIONS"
    blocker_ids = {b["id"] for b in major["blockers"]}
    assert {"peer_review_on_file", "final_manuscript_gate"} <= blocker_ids

    minor_code = _new_project(client, "READINESS-MINOR")
    _seed_project_artifacts(minor_code, venue_requirement=False)
    minor = client.get(f"{API_PREFIX}/projects/{minor_code}/readiness?fresh=true").json()["evaluation"]
    assert minor["state"] == "MINOR_REVISIONS"
    assert {b["id"] for b in minor["blockers"]} == {"venue_requirements"}
    assert minor["all_mandatory_pass"] is False

    # A human cannot approve SUBMISSION_READY over a failing mandatory check.
    refused = post(client, f"/projects/{minor_code}/readiness/approve",
                   {"actor": HUMAN_ACTOR, "note": "close enough"}, headers=HUMAN)
    assert refused.status_code == 409
    assert err_code(refused) == "readiness_not_approvable"


def test_readiness_severity_findings_limitations_and_unverified_sources_are_explicit(client):
    code = _new_project(client, "READINESS-HONEST")
    top = client.get(f"{API_PREFIX}/projects/{code}/readiness").json()
    assert top["severities"] == ["CRITICAL", "BLOCKING", "ADVISORY"]
    assert top["limitations"]
    assert any("no network lookup" in item for item in top["limitations"])

    fresh = top["evaluation"]
    checks = {c["id"]: c for c in fresh["checks"]}
    assert all(c["severity"] in top["severities"] for c in fresh["checks"])
    for critical_id in ("manuscript_present", "manuscript_body", "citation_integrity",
                        "claims_have_evidence"):
        assert checks[critical_id]["severity"] == "CRITICAL"
    assert checks["final_manuscript_gate"]["severity"] == "BLOCKING"
    assert checks["feedback_recorded"]["severity"] == "ADVISORY"
    assert all(b["severity"] in ("CRITICAL", "BLOCKING")
               for b in fresh["blockers"])
    blocker_by_id = {b["id"]: b for b in fresh["blockers"]}
    assert blocker_by_id["manuscript_present"]["severity"] == "CRITICAL"
    assert fresh["limitations"]
    assert fresh["never_claimed"]
    assert fresh["is_acceptance_prediction"] is False

    _seed_project_artifacts(code)
    with session_scope() as db:
        proj = db.query(models.ResearchProject).filter_by(code=code).one()
        db.add(models.ExtractedClaim(
            project_id=proj.id, code="CLM-0002",
            claim_text="A second, unresolved claim with no recorded support."))
    blocked = client.get(f"{API_PREFIX}/projects/{code}/readiness?fresh=true").json()["evaluation"]
    assert blocked["state"] == "NOT_READY"
    assert blocked["all_mandatory_pass"] is False
    assert {b["id"]: b["severity"] for b in blocked["blockers"]}["claims_have_evidence"] == "CRITICAL"
    assert any(c["code"] == "CLM-0002" and c["verification_status"] == "NOT_VERIFIED"
               for c in blocked["unresolved_claims"])
    assert all(c["code"] != "CLM-0001" for c in blocked["unresolved_claims"])
    assert [s["code"] for s in blocked["unverified_sources"]] == ["SRC-0001"]
    assert blocked["unverified_sources"][0]["verification_status"] == "NOT_VERIFIED"

    stored = post(client, f"/projects/{code}/readiness/assess",
                  {"persist": True, "actor": "agent-7"}, headers=MACHINE)
    assert stored.status_code == 200, stored.text
    row = stored.json()["readiness"]["assessment"]
    assert row["state"] == "NOT_READY"
    assert row["human_approved"] is False
    assert all(c["severity"] in top["severities"] for c in row["checks"])
    assert all(b["severity"] in ("CRITICAL", "BLOCKING") for b in row["blockers"])
    assert row["limitations"]
    history = client.get(f"{API_PREFIX}/projects/{code}/readiness/history").json()
    assert history["assessments"][0]["checks"] == row["checks"]
    assert history["assessments"][0]["limitations"] == row["limitations"]


# ------------------------------------------------------------------ profile wiring

def test_profile_wiring_reaches_protocol_feasibility_and_venue_budget(client, project):
    saved = client.put(f"{API_PREFIX}/profile", json={
        "display_name": HUMAN_ACTOR,
        "affiliation": "National Law School of India University",
        "orcid": "0000-0002-1825-0097",
        "interests": ["agentic AI accountability"],
        "disciplines": ["law"],
        "legal_subjects": ["contract law", "banking regulation"],
        "jurisdictions": ["India", "Singapore"],
        "technology_interests": ["agentic AI", "digital lending platforms"],
        "financial_interests": ["digital lending", "payments regulation"],
        "methodologies": ["doctrinal analysis", "comparative law"],
        "research_areas": [
            {"key": "ai_technology", "name": "Artificial intelligence and technology law",
             "weight": 9.0,
             "sub_interests": ["AI governance and accountability", "fintech and digital lending"]},
            {"key": "financial_regulatory", "name": "Financial law and regulatory frameworks",
             "weight": 7.0, "sub_interests": ["digital lending"]},
        ],
        "avoid_areas": ["criminal law"],
        "publication_preferences": {"open_access": True, "max_apc_inr": 500},
        "weekly_hours": 12, "budget_inr": 500, "actor": HUMAN_ACTOR,
    }, headers=HUMAN)
    assert saved.status_code == 200, saved.text
    profile = saved.json()["profile"]
    assert profile["display_name"] == HUMAN_ACTOR
    assert profile["affiliation"].startswith("National Law School")
    assert profile["orcid"] == "0000-0002-1825-0097"
    assert profile["weekly_hours"] == 12.0
    assert profile["budget_inr"] == 500.0
    assert profile["avoid_areas"] == ["criminal law"]
    assert profile["publication_preferences"]["open_access"] is True

    generated = post(client, f"/projects/{project}/topics/generate", {"persist": True},
                     headers=MACHINE)
    assert generated.status_code == 200, generated.text
    assert client.get(f"{API_PREFIX}/projects/{project}/topics").json()["topics"]

    proto = post(client, f"/projects/{project}/protocol/generate",
                 {"actor": "agent-7"}, headers=MACHINE)
    assert proto.status_code == 200, proto.text
    fields = proto.json()["protocol"]["fields"]

    juris = fields["jurisdictions_and_comparators"]
    assert "Researcher profile jurisdictions" in juris["value"]
    assert "profile:jurisdictions" in juris["basis"]
    assert "Researcher profile jurisdictions on record" in fields["scope_and_exclusions"]["value"]

    methodology = fields["methodology"]
    assert "doctrinal analysis" in methodology["value"]
    assert "agentic AI" in methodology["value"]
    assert "digital lending" in methodology["value"]

    timeline = fields["timeline_and_stages"]
    assert "12" in timeline["value"] and "hours/week" in timeline["value"]
    assert "INR 500" in timeline["value"]
    assert "profile:weekly_hours" in timeline["basis"]
    assert "profile:budget_inr" in timeline["basis"]

    # Venue matching treats the lower of project budget and profile ceiling as the effective cap.
    with session_scope() as db:
        proj = db.query(models.ResearchProject).filter_by(code=project).one()
        proj.budget_max_inr = 30000.0
        db.add(models.Journal(
            project_id=proj.id, code="JRN-9001", title="Journal of Law and Technology",
            APC_amount="20 USD", subjects=["law", "technology"], legitimacy_state="DISCOVERED"))
        matches = journal_discovery.match_to_manuscript(
            db, proj.id, "agentic AI and digital lending accountability",
            subjects=["agentic AI", "digital lending"], persist=False)
    assert matches, "the venue was scored"
    apc = matches[0]["components"]["apc_affordability"]
    assert apc["flag"] == "APC_EXCEEDS_REMAINING_BUDGET"
    assert apc["amount_inr"] is not None
    assert "INR 500" in apc["note"], (
        "the profile budget ceiling (INR 500) must cap the larger project budget (INR 30,000)")


# ------------------------------------------------------------------ additive tables

def test_intelligence_tables_are_additive_without_a_new_migration_step(tmp_path):
    """These six tables arrived through the metadata sync path, so no step may claim them.

    The ledger is pinned to whatever the code head is rather than to the head of the day they were
    introduced, because a step added afterwards proves nothing about them. What does carry the claim
    is that no step names one: if a future step started creating them, this recovery path would stop
    being the truth.
    """
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'legacy.sqlite3').as_posix()}")
    try:
        mig.migrate(engine)
        before = [int(r["version"]) for r in mig.applied(engine)]
        assert before == list(range(1, len(mig.STEPS) + 1)), (
            "a fresh database must reach the code head with no gap in the ledger")
        claimed = [f"{table} (step {step.version})" for step in mig.STEPS for table in NEW_TABLES
                   if table in f"{step.name} {step.summary}"]
        assert not claimed, (
            f"the intelligence tables were added without a migration step, but one claims them: {claimed}")
        assert set(NEW_TABLES) <= set(inspect(engine).get_table_names())

        # Simulate a database created before the intelligence tables existed.
        with engine.begin() as conn:
            for table in NEW_TABLES:
                conn.execute(text(f'DROP TABLE "{table}"'))
        assert not (set(NEW_TABLES) & set(inspect(engine).get_table_names()))

        out = init_schema(engine, with_fts=False)
        assert set(NEW_TABLES) <= set(out["tables_created"])
        assert set(NEW_TABLES) <= set(inspect(engine).get_table_names())
        assert [int(r["version"]) for r in mig.applied(engine)] == before, (
            "adding tables must not add or rewrite a migration ledger step")
        again = init_schema(engine, with_fts=False)
        assert again["tables_created"] == []
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved
