"""A human decision must not be quietly replaced by a human who read an older screen.

Two reviewers open the same claim. One marks it PARTIALLY_VERIFIED after reading the pinpoint; the
other, on a tab loaded an hour earlier, marks it VERIFIED. Without a precondition the second write
wins and the first sign-off disappears from the row — while the audit trail, correctly, shows both.
Nothing errors, so nobody notices. That is the failure this file tests against, on the three writes
where the overwritten value is a *person's judgement*: claim verification, source verification and
the journal legitimacy verdict.

Each is tested through the five shapes the charter names for a contract (TC-LRAI-ENG-002-02/03):
success, an invalid precondition, an unauthorised signer, a stale precondition, and a retry of a
write that already landed. The stale and retry cases assert on the row and on the audit table, not
only on the status code — a 409 that also wrote is worse than a 200, because it looks like safety.

The precondition is optional everywhere. A caller that names nothing gets the old behaviour, which
is what keeps the existing clients working while the versioned spelling is adopted (the rule
``docs/API_CONVENTIONS.md`` §3.3 records).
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
from legalresearch.domain.enums import VerificationStatus

FIRST = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
SECOND = {"X-Actor": "Rohan Iyer", "X-Actor-Kind": "USER"}
#: A bot name insisting it is a person: deps must keep it AGENT and refuse it first.
BOT = {"X-Actor": "agent-7", "X-Actor-Kind": "USER"}

#: Actions whose absence after a refusal is the proof that nothing was written.
AUDIT_ACTIONS = {
    "claim": "claim.verification_changed",
    "source": "source.verification_changed",
    "journal": "api.journal_verdict_recorded",
}


@pytest.fixture
def client(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'precond.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "precond.db",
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
            made.headers.update(FIRST)
            yield made
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _snapshot() -> dict:
    """The mutable state of every row these routes can touch, plus the audit rows they would add."""
    with session_scope(commit=False) as db:
        claim = db.query(models.ExtractedClaim).filter_by(code="C-PRE-1").one()
        source = db.query(models.ResearchSource).filter_by(code="SRC-PRE-1").one()
        journal = db.query(models.Journal).filter_by(code="JR-PRE-1").one()
        actions = {name: int(db.query(models.AuditLog).filter_by(action=action).count())
                   for name, action in AUDIT_ACTIONS.items()}
        return {
            "claim": str(claim.verification_status),
            "claim_reviewer": str(claim.reviewer_status),
            "source": str(source.verification_status),
            "journal": str(journal.legitimacy_state),
            "journal_verification": str(journal.verification_status),
            "audit": actions,
        }


@pytest.fixture
def world(client):
    """One project with the three rows whose human judgement a stale write could overwrite."""
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Precondition fixture",
        "research_problem": "Who overwrites whom?",
        "jurisdiction": "India",
        "code": "PRECOND",
    }, headers=FIRST)
    assert r.status_code == 201, r.text

    with session_scope() as db:
        pid = int(db.query(models.ResearchProject).filter_by(code="PRECOND").one().id)
        claim = models.ExtractedClaim(project_id=pid, code="C-PRE-1",
                                     claim_text="Strict liability attaches to the publisher.")
        source = models.ResearchSource(project_id=pid, code="SRC-PRE-1",
                                       dedupe_key="precond-source", kind="case_law",
                                       title="Reported decision for the fixture")
        journal = models.Journal(project_id=pid, code="JR-PRE-1",
                                 title="Journal of Precondition Studies", notes="")
        db.add_all([claim, source, journal])
        db.flush()
        ids = {"claim": int(claim.id), "source": int(source.id), "journal": int(journal.id)}

    return {"client": client, "project": "PRECOND", "id": ids, "before": _snapshot()}


def _refused(response, world, label: str, *, code: str = "stale_version") -> dict:
    """Assert the envelope is a refusal and that the database is exactly as it was."""
    error = response.json()["error"]
    assert error["code"] == code, f"{label}: {response.status_code} {error}"
    assert error["request_id"], f"{label}: a refusal a client cannot trace is not a refusal"
    after = _snapshot()
    assert after == world["before"], (
        f"{label}: a refused write changed the world {world['before']} -> {after}")
    return error


# ------------------------------------------------------------------ claim verification

CLAIM_ROUTE = f"{API_PREFIX}/claims/{{}}/verification"


def _verify_claim(world, *, expected: str = "", headers: dict | None = None,
                  status: str = "PARTIALLY_VERIFIED", via: str = "body"):
    url = CLAIM_ROUTE.format(world["id"]["claim"])
    body = {"actor": (headers or FIRST)["X-Actor"], "note": "read the pinpoint", "status": status}
    if via == "body" and expected:
        body["expected_status"] = expected
    head = dict(headers or FIRST)
    if via == "header" and expected:
        head["If-Match"] = expected
    return world["client"].post(url, json=body, headers=head)


def test_a_stale_claim_signing_is_refused_and_proves_nothing_was_written(world):
    r = _verify_claim(world, expected="VERIFIED")
    error = _refused(r, world, "stale claim verification", )
    assert r.status_code == 409, r.text
    assert error["expected_state"] == "VERIFIED", error
    assert error["current_state"] == str(VerificationStatus.NOT_VERIFIED.value), error
    assert error["resource"] == "claim" and error["identity"] == "C-PRE-1", error


def test_a_satisfied_precondition_records_the_human_and_the_version_they_read(world):
    r = _verify_claim(world, expected=str(VerificationStatus.NOT_VERIFIED.value))
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["expected_status"] == "NOT_VERIFIED", payload
    assert payload["verification_status"] == "PARTIALLY_VERIFIED", payload
    assert payload["signed_by"] == "Meera Krishnan", payload
    after = _snapshot()
    assert after["claim"] == "PARTIALLY_VERIFIED", after
    assert after["audit"]["claim"] == world["before"]["audit"]["claim"] + 1, (
        "the durable record of who signed is the audit row, not the response body")


def test_the_claim_row_carries_the_version_a_client_needs_before_it_writes(world):
    """A precondition the client cannot read is a precondition it cannot send."""
    r = world["client"].get(f"{API_PREFIX}/claims/{world['id']['claim']}")
    assert r.status_code == 200, r.text
    claim = r.json()["claim"]
    assert claim["verification_version"] == str(claim["verification_status"]), claim
    assert claim["etag"] == f'"{claim["verification_status"]}"', claim


def test_a_retry_of_a_landed_write_cannot_reapply_the_version_it_read(world):
    """The timeout case: the client does not know the first attempt committed.

    Replaying with the version it read must refuse rather than sign twice, and the row must stay
    where the first attempt left it. This is the whole point of naming what you read.
    """
    first = _verify_claim(world, expected=str(VerificationStatus.NOT_VERIFIED.value))
    assert first.status_code == 200, first.text
    replay = _verify_claim(world, expected=str(VerificationStatus.NOT_VERIFIED.value),
                           headers=SECOND)
    assert replay.status_code == 409, replay.text
    error = replay.json()["error"]
    assert error["code"] == "stale_version", error
    assert error["current_state"] == "PARTIALLY_VERIFIED", error
    assert _snapshot()["claim"] == "PARTIALLY_VERIFIED", "the replay moved the row"


def test_a_header_precondition_means_the_same_as_the_body_field(world):
    stale = _verify_claim(world, expected='"NOT_VERIFIED"', via="header")
    assert stale.status_code == 200, stale.text          # the ETag quotes are the header's syntax
    fresh = _verify_claim(world, expected='"INACCESSIBLE"', via="header", status="CONTRADICTED")
    assert fresh.status_code == 409, fresh.text
    assert fresh.json()["error"]["current_state"] == "PARTIALLY_VERIFIED", fresh.text
    wildcard = _verify_claim(world, expected="*", via="header", status="NOT_VERIFIED")
    assert wildcard.status_code == 200, wildcard.text     # "*" is "I did not read a version"


def test_a_misspelled_precondition_is_a_400_that_lists_the_vocabulary(world):
    """Never a 409: a value that could not match any row is a typo, not a lost race."""
    r = _verify_claim(world, expected="NOT_VERIFED")
    assert r.status_code == 400, r.text
    error = _refused(r, world, "misspelled precondition", code="invalid_value")
    assert error["kind"] == "validation", error
    field = (error.get("fields") or [{}])[0]
    assert field["field"] == "expected_status", error
    assert set(VerificationStatus.values()) <= set(field["allowed"]), error


def test_a_machine_signer_is_refused_before_the_version_is_answered(world):
    """Even a correct guess must not be confirmed to a bot.

    The order is the security property: 403 with no ``current_state`` tells an automated caller
    nothing about the ledger, whereas a 409 would confirm its precondition and hand it the state.
    """
    r = _verify_claim(world, expected=str(VerificationStatus.NOT_VERIFIED.value), headers=BOT)
    assert r.status_code == 403, r.text
    error = _refused(r, world, "machine claim signing", code="human_actor_required")
    assert "current_state" not in error, error
    assert "PARTIALLY_VERIFIED" not in str(error["message"]), error


# ------------------------------------------------------------------ source verification


def _verify_source(world, *, expected: str = "", headers: dict | None = None) -> object:
    body = {"actor": (headers or FIRST)["X-Actor"], "status": "PARTIALLY_VERIFIED",
            "note": "metadata checked against the official record"}
    if expected:
        body["expected_status"] = expected
    return world["client"].post(f"{API_PREFIX}/sources/{world['id']['source']}/verification",
                                json=body, headers=headers or FIRST)


def test_a_stale_source_signing_is_refused_without_touching_the_row(world):
    r = _verify_source(world, expected="VERIFIED")
    error = _refused(r, world, "stale source verification")
    assert r.status_code == 409, r.text
    assert error["resource"] == "library source" and error["identity"] == "SRC-PRE-1", error


def test_a_satisfied_source_precondition_lands_and_reports_the_new_version(world):
    r = _verify_source(world, expected=str(VerificationStatus.NOT_VERIFIED.value))
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["verification_status"] == "PARTIALLY_VERIFIED", payload
    assert payload["verification_version"] == "PARTIALLY_VERIFIED", payload
    assert payload["etag"] == '"PARTIALLY_VERIFIED"', payload
    assert _snapshot()["source"] == "PARTIALLY_VERIFIED"


# -------------------------------------------------------------------- journal verdict


def _verdict(world, *, expected: str = "", headers: dict | None = None,
             verdict: str = "PARTIALLY_VERIFIED") -> object:
    body = {"actor": (headers or FIRST)["X-Actor"], "verdict": verdict,
            "note": "opened DOAJ and the publisher's own editorial board page"}
    if expected:
        body["expected_verdict"] = expected
    head = dict(headers or FIRST)
    if expected.startswith('"'):
        head["If-Match"] = body.pop("expected_verdict")
    return world["client"].patch(
        f"{API_PREFIX}/projects/{world['project']}/journals/{world['id']['journal']}/verdict",
        json=body, headers=head)


def test_the_legitimacy_row_publishes_the_version_a_verdict_needs(world):
    r = world["client"].get(
        f"{API_PREFIX}/projects/{world['project']}/journals/{world['id']['journal']}/legitimacy")
    assert r.status_code == 200, r.text
    journal = r.json()["journal"]
    assert journal["state_version"] == str(journal["legitimacy_state"]), journal
    assert journal["etag"] == f'"{journal["legitimacy_state"]}"', journal


def test_a_stale_verdict_is_refused_and_the_earlier_finding_stands(world):
    r = _verdict(world, expected="VERIFIED_LEGITIMATE")
    assert r.status_code == 409, r.text
    error = _refused(r, world, "stale verdict")
    assert error["resource"] == "journal" and error["identity"] == "JR-PRE-1", error
    assert error["current_state"] == world["before"]["journal"], error


def test_a_satisfied_verdict_precondition_records_the_human_finding(world):
    current = world["before"]["journal"]
    from legalresearch.api.routes.journals import VERDICT_STATES

    # A journal starts outside the verdict vocabulary, so "the state I read" has to be sayable even
    # though nobody could record it. Pinning that here keeps the precondition usable from the first
    # screen a researcher ever sees.
    assert current not in VERDICT_STATES, current
    r = _verdict(world, expected=current)
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["expected_verdict"] == current, payload
    assert payload["verdict"]["recorded_by"] == "Meera Krishnan", payload
    after = _snapshot()
    assert after["journal"] == "PARTIALLY_VERIFIED", after
    assert after["audit"]["journal"] == world["before"]["audit"]["journal"] + 1, after


def test_a_replaced_verdict_cannot_be_overwritten_by_a_second_tab(world):
    """Two humans, one row: the second must say what it read or lose the write knowingly."""
    first = _verdict(world, expected=world["before"]["journal"])
    assert first.status_code == 200, first.text
    second = _verdict(world, expected=world["before"]["journal"], headers=SECOND,
                      verdict="QUESTIONABLE")
    assert second.status_code == 409, second.text
    error = second.json()["error"]
    assert error["current_state"] == "PARTIALLY_VERIFIED", error
    assert _snapshot()["journal"] == "PARTIALLY_VERIFIED", "the second tab won anyway"


def test_a_verdict_precondition_outside_the_vocabulary_is_a_400(world):
    r = _verdict(world, expected="DEFINITELY_LEGIT")
    assert r.status_code == 400, r.text
    error = _refused(r, world, "misspelled verdict precondition", code="invalid_value")
    field = (error.get("fields") or [{}])[0]
    assert field["field"] == "expected_verdict", error
    from legalresearch.api.routes.journals import VERDICT_STATES

    assert set(VERDICT_STATES) <= set(field["allowed"]), error


def test_a_verdict_may_still_be_written_without_naming_a_version(world):
    """The precondition is optional: an older client keeps working, and the response still says
    nothing was assumed about it (``expected_verdict`` is empty, not omitted)."""
    r = _verdict(world)
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["expected_verdict"] == "", payload
    assert _snapshot()["journal"] == "PARTIALLY_VERIFIED"


def test_a_machine_verdict_is_refused_before_the_version_is_answered(world):
    r = _verdict(world, expected=world["before"]["journal"], headers=BOT)
    assert r.status_code == 403, r.text
    error = _refused(r, world, "machine verdict", code="human_actor_required")
    assert "current_state" not in error, error
