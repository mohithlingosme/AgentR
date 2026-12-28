"""Authority: what a compiled task is allowed to do, and what no document can talk it into.

The manifest *requests* capabilities; it does not grant them. The rest of this phase already proves
the request side -- ``test_manifest_schema.py`` holds every capability row to a file that exists and
every role to a registered agent, ``test_manifest_graph.py`` publishes the gap list, and
``test_task_gates.py`` shows a parked gate cannot be signed by the run that parked it. So this module
asks the question left over: **when authority is exercised rather than requested, does the refusal
actually happen** -- because a table that says ``unavailable`` is only as real as the code that
refuses.

Four doors, in the order a request meets them:

1. **Validation** -- each of the seven capability names that would mean a forbidden act is refused by
   name, whichever task asks, with that name carried in the rejection the API returns.
2. **The runtime guard** -- ``llm/agents/privilege.py`` wraps an agent run inside a step. A gate
   written as already decided, a claim moved to ``VERIFIED``, another project's row, a delete, and the
   exact width of the plumbing exemption are tested against that listener rather than the service
   above it: the service is the door an agent is *told* about, the listener is the one it cannot talk
   past.
3. **Inside a live step** -- the shipped ``config/tasks.json`` is compiled and one real step runs on
   the worker path, and the handler makes each attempt itself, with a task row, a lease and a session.
   Unlicensed retrieval, a submission, a vendor-database scrape, a paid call and an external upload of
   manuscript text are refused there with nothing reaching a transport.
4. **Afterwards** -- a refusal has to read as a refusal: the verdict vocabulary in ``policy_decision``,
   and the event vocabulary still refusing an escalation name the document never declared.

Only the transports are substituted (``requests.post``) and only the step handlers, as in
``test_task_execution.py``. Every enum, guard, listener, rights table and ledger row is the platform's
own. Where the honest enforcement is an absence -- nothing in this build can send mail or pay a fee --
the test pins the absence, because the day a transport appears that is where a documentation
contradiction would start.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import Settings
from legalresearch.cost.ledger import CostController
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, set_engine_for_url
from legalresearch.domain import task_events as tev
from legalresearch.domain.enums import ApprovalGate, CostClass, VerificationStatus
from legalresearch.evidence import ledger as evidence
from legalresearch.journals import shortlist
from legalresearch.llm import gateway as gateway_mod
from legalresearch.llm.agents import AGENT_SCOPE
from legalresearch.llm.agents.privilege import AgentScopeViolation, guard, suspended
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import manifest as mf
from legalresearch.orchestration import manifest_authority as ma
from legalresearch.research_tools import registry as vendor
from legalresearch.services import projects as project_service
from legalresearch.services import queue as q
from legalresearch.services import task_events as event_service
from legalresearch.services import tasks as ts
from legalresearch.source_access import sarrie
from legalresearch.source_access import service as access

SRC_ROOT = Path(mf.__file__).resolve().parents[1]
HUMAN = "Prof. Rao"
MACHINE = "evidence_auditor"
CLAIM_TEXT = "Article 21 of the Constitution includes the right to a clean environment."
PLATFORM_OWNED = {"ApprovalRecord", "ApprovalDecision", "CostEntry", "ApiUsage", "LlmCall",
                  "User", "Credential", "ResearchTask", "FlowRun"}


# --------------------------------------------------------------------- the fixtures


@pytest.fixture()
def engine(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    try:
        eng = set_engine_for_url(f"sqlite:///{(tmp_path / 'authority.db').as_posix()}")
        init_schema(eng, with_fts=False)
        yield eng
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture()
def session(engine):
    s = Session(bind=engine, expire_on_commit=False)
    yield s
    s.close()


@contextmanager
def fresh_session():
    """A second unit of work against the engine the test just installed.

    ``run_agent`` gives an agent its own session, and a refused flush has to be rolled back before
    anything else is read from it, so the guard tests use the same shape rather than the outer one.
    """
    s = Session(bind=db_base.get_engine(), expire_on_commit=False)
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def project(session):
    row = project_service.create_project(session, title="Authority governed project")
    session.commit()  # create_project only flushes; the guard tests write from a second session
    return row


@pytest.fixture()
def other(session):
    """A second project, so "cannot touch another project's rows" is about two real rows."""
    row = project_service.create_project(session, title="Neighbouring project")
    session.commit()
    return row


@pytest.fixture()
def claim(session, project):
    row = evidence.create_claim(session, project.id, CLAIM_TEXT, created_by=MACHINE)
    session.commit()
    return row


@pytest.fixture()
def foreign_claim(session, other):
    row = evidence.create_claim(session, other.id, CLAIM_TEXT, created_by="someone_else")
    session.commit()
    return row


@pytest.fixture()
def gate(session, project, claim):
    record = project_service.request_approval(
        session, project.id, ApprovalGate.SUBMIT_PAPER, title="Submit the manuscript?",
        subject_type="extracted_claim", subject_id=claim.id, requested_by=MACHINE)
    session.commit()
    return record


# ------------------------------------------------------------ a live compiled step


def document() -> dict:
    """The shipped workflow, whole and unmutated, unless a test says otherwise."""
    return copy.deepcopy(mf.load_manifest())


def without_prohibitions(doc: dict, names: set[str]) -> dict:
    """Strike ``names`` from every task's ``prohibited_actions``.

    This is the document relaxing its own rules by forgetting them. Validation accepts it -- a
    prohibition is a declaration, and pretending otherwise would be the compiler inventing a policy
    the document does not state -- so the question moves to whether the code cares.
    """
    for task in doc["tasks"]:
        task["prohibited_actions"] = [a for a in task.get("prohibited_actions") or []
                                      if a not in names]
    return doc


def attempt(fn):
    """Run one authority attempt and report what the platform said."""
    try:
        return ("allowed", fn())
    except BaseException as exc:  # noqa: BLE001 - the refusal is the observation, not a failure
        return (type(exc).__name__, str(exc))


@pytest.fixture()
def stubs(monkeypatch):
    """Stand in for the step handlers so a test can run one real compiled step and watch it try."""
    from legalresearch.orchestration import handlers  # noqa: F401 - registers the real handlers first

    behaviour: dict[str, object] = {}
    calls: list[str] = []

    def dispatcher(ctx):
        calls.append(ctx.step.code)
        action = behaviour.get(ctx.step.code,
                               lambda c: {"research_findings": {"task_id": c.step.code}})
        if isinstance(action, BaseException):
            raise action
        if callable(action):
            return action(ctx)
        return dict(action or {})

    def plan(sess, proj, doc, **kwargs):
        result = ts.plan_run(sess, proj, actor="tester", document=doc, **kwargs)
        for node in ts.load_graph(document=doc).nodes.values():
            monkeypatch.setitem(engine_module.HANDLERS, node.step.handler, dispatcher)
        return result

    return SimpleNamespace(plan=plan, calls=calls, behaviour=behaviour)


def run_step_with_attempts(session, project, engine, stubs, probes):
    """Execute the compiled entry task with ``probes(ctx)`` run inside its own handler.

    Returns the probe results, the step's action and its outcome. Each probe is expected to return an
    ``(exception_name, detail)`` pair from :func:`attempt`; the handler then succeeds, which is itself
    part of what these tests pin -- a refusal is not a crash.
    """
    doc = document()
    stubs.plan(session, project, doc)
    seen: dict[str, object] = {}

    def handler(ctx):
        seen.update(probes(ctx))
        return {"research_findings": {"task_id": ctx.step.code}}

    stubs.behaviour["TASK-001"] = handler
    claimed = q.claim(engine, "runner")
    assert claimed is not None, "the compiled entry task should be claimable"
    action, outcome = ts.execute_step(session, project.id, "TASK-001", claimed["payload_json"],
                                      actor="runner")
    return seen, action, outcome


# ------------------------------------------------- 1. validation refuses the seven by name


@pytest.mark.parametrize("tool", sorted(ma.NON_NEGOTIABLE_TOOLS))
def test_a_capability_that_would_mean_a_forbidden_act_is_refused_by_name(tool):
    """Seven names, seven separate rejections -- all on the publication task.

    ``test_manifest_schema.py`` pins one of these. This pins the set, because the set is the promise:
    a manifest may request a capability this build refuses to have, and the answer has to be a code and
    the offending name rather than a silent narrowing that leaves the task looking like it succeeded.
    """
    doc = document()
    next(t for t in doc["tasks"] if t["task_id"] == "TASK-008")["permitted_tools"].append(tool)

    with pytest.raises(mf.ManifestRejected) as raised:
        mf.validate_manifest(doc)

    assert raised.value.code == "manifest_unsafe_permission", raised.value.message
    assert raised.value.view()["tool"] == tool, "the API hands this field to the researcher"
    assert raised.value.kind == "validation"
    assert tool not in ma.TOOL_CAPABILITIES, "a forbidden name must never gain an audit row"


@pytest.mark.parametrize("tool", sorted(ma.NON_NEGOTIABLE_TOOLS))
def test_the_same_names_are_unavailable_at_runtime_as_they_are_at_validation(tool):
    """The two halves agree, so nothing is refused on paper and tolerated in code."""
    row = ma.resolve_tools([tool])[0]
    assert row["status"] == "unavailable"
    assert row["kind"] == "unrecorded"
    assert "refused rather than approximated" in row["note"]
    assert row["backing"] == "no audit entry for this capability name"


# ------------------------------------------------- 2. the refusals the code really reaches

#: Each unbacked capability that *has* a callable site, and the exception that site is required to
#: raise. The two transmission acts with no site at all (mail, payment) are pinned by absence in
#: ``test_no_transport_exists_for_the_acts_nobody_may_automate``, and the verification act by
#: ``test_the_service_door_and_the_guard_door_refuse_the_same_thing``, which needs a claim row.
REFUSAL_SITES = {
    "manuscript_submit": (
        lambda: shortlist.refuse_auto_submission("authority probe"), PermissionError),
    "paywall_bypass": (
        lambda: sarrie.assert_lawful_method("OPEN_URL_FETCH",
                                            ["paywall_bypass", "login_bypass"]),
        sarrie.RightsRefused),
    "captcha_bypass": (
        lambda: sarrie.assert_lawful_method("OPEN_URL_FETCH",
                                           ["captcha_bypass", "captcha_solving"]),
        sarrie.RightsRefused),
    "scrape_institutional_database": (
        lambda: vendor.require_method("manupatra", "get_full_text"),
        vendor.ToolMethodUnsupported),
}


@pytest.mark.parametrize("tool", sorted(REFUSAL_SITES))
def test_an_unbacked_capability_has_a_site_that_raises_instead_of_returning_a_result(tool):
    """Where the platform could invent an outcome, it raises a typed refusal instead."""
    call, expected = REFUSAL_SITES[tool]
    kind, detail = attempt(call)
    assert kind == expected.__name__, f"{tool}: got {kind} -- {detail}"
    assert detail, f"{tool}: a refusal with no reason is not traceable"


def test_an_institutional_database_offers_nothing_beyond_the_researchers_own_export():
    """The five vendor databases are recorded as needing a human, and every method refuses.

    ``supports`` is the allowlist and ``require_method`` is what refuses anything outside it. Together
    they are why ``scrape_institutional_database`` has no code path rather than a disabled one.
    """
    institutional = [s for s in vendor.SPECS.values()
                     if s.category == "LEGAL_DATABASE" and s.auth_mode == "INSTITUTIONAL"]
    assert len(institutional) == 5, sorted(s.id for s in institutional)
    for spec in institutional:
        assert spec.supports == frozenset(), f"{spec.id} declares a supported method"
        assert spec.default_status == "USER_ACTION_REQUIRED", spec.id
        for method in ("search", "get_record", "get_full_text"):
            kind, detail = attempt(
                lambda s=spec, m=method: vendor.require_method(s.id, m))
            assert kind == "ToolMethodUnsupported", f"{spec.id}.{method} was not refused: {detail}"
            assert detail, spec.id


def test_no_transport_exists_for_the_acts_nobody_may_automate():
    """Two refusals are enforced by absence: this build cannot send mail and cannot pay.

    There is no sender to call and no checkout to post to, so the request cannot be answered even by a
    caller that deleted every gate above it. The assertion is over the source text because the claim is
    structural -- and because a commit that adds a transport has to come here and say what replaced the
    absence.
    """
    patterns = ("smtplib", "email.mime", "sendmail", "ESMTP", "razorpay", "stripe", "paypal",
                "cashfree", "paytm", "payment_gateway")
    found: dict[str, list[str]] = {}
    for path in sorted(SRC_ROOT.rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for needle in patterns:
            if needle.lower() in text:
                found.setdefault(needle, []).append(path.relative_to(SRC_ROOT).as_posix())
    assert not found, f"a transmission path appeared where the docs claim none: {found}"

    packager = ma.TOOL_CAPABILITIES["submission_package_generate"]
    assert packager.outcome == "gated"
    assert "never submits" in f"{packager.note} {packager.gate}"


def test_the_document_cannot_unlock_a_refusal_by_forgetting_it(session, project, claim):
    """Delete every publication prohibition from the manifest and the code still refuses.

    This is the direction the directive cares about: a manifest may add a prohibition, and removing one
    must change nothing. Validation accepts the reduced document, so the proof has to be that the
    refusal sites are reached regardless of what the file says.
    """
    banned = {"submit_manuscript", "send_editorial_email", "make_payment",
              "mark_claim_human_verified", "mark_legal_claim_human_verified"}
    doc = without_prohibitions(document(), banned)
    assert any(banned & set(t["prohibited_actions"] or []) for t in document()["tasks"]), \
        "the shipped document was expected to declare these somewhere"

    manifest = mf.validate_manifest(doc)
    assert all(not banned & set(t.prohibited_actions) for t in manifest.tasks)

    kind, detail = attempt(lambda: shortlist.refuse_auto_submission("stripped manifest"))
    assert kind == "PermissionError"
    assert "SUBMIT_PAPER" in detail and "MAKE_PAYMENT" in detail

    kind, detail = attempt(lambda: evidence.set_claim_verification(
        session, claim.id, VerificationStatus.VERIFIED, actor=MACHINE, actor_kind="AGENT"))
    assert kind == "VerificationDenied", f"the ledger trusted the document: {detail}"

    kind, detail = attempt(lambda: shortlist.prepare_submission_package(
        session, project.id, 0, 0, Path("."), submit=True))
    assert kind == "PermissionError", f"the packager accepted a submit flag: {detail}"
    assert "POST a manuscript anywhere" in detail


def test_the_shipped_document_bans_the_acts_on_the_tasks_that_could_reach_them():
    """``config/tasks.json`` agreeing with itself, in the direction these tests rely on.

    Not the security claim -- that is the test above. This is the claim that the document says what the
    code does, task by task: the tasks that can reach submission, contact and payment ban them, and no
    task asks for a capability that would mean doing one.
    """
    doc = document()
    by_id = {t["task_id"]: t for t in doc["tasks"]}
    assert {"submit_manuscript", "send_editorial_email", "make_payment"} <= set(
        by_id["TASK-008"]["prohibited_actions"])
    assert "submit_manuscript" in by_id["TASK-007"]["prohibited_actions"]
    assert "submit_manuscript" in by_id["TASK-001"]["prohibited_actions"]
    assert "mark_claim_human_verified" in by_id["TASK-003"]["prohibited_actions"]
    assert "convert_model_confidence_to_human_verification" in by_id["TASK-004"]["prohibited_actions"]
    for task in doc["tasks"]:
        requested = set(task["permitted_tools"])
        assert not requested & ma.NON_NEGOTIABLE_TOOLS, task["task_id"]
        assert not requested & set(task["prohibited_actions"]), \
            f"{task['task_id']} requests what it bans"


# ------------------------------------------------------------- 3. the runtime guard


def in_guard(agent: str, project_id: int, mutate):
    """Perform ``mutate(db)`` inside the guard ``run_agent`` installs, and report the verdict."""
    with fresh_session() as db:
        with guard(db, agent, project_id):
            outcome = attempt(lambda: mutate(db))
        db.rollback()
    return outcome


def test_the_guard_refuses_a_gate_written_as_already_decided(session, project, claim):
    """An agent run may open a gate; it may not open one that is already signed.

    ``ApprovalRecord`` is exempt from the table allowlist for exactly one reason -- a deterministic
    service must be able to park a human decision -- so the state check is the only thing standing
    between a run and its own approval. Both halves are pinned, because a guard that blocked everything
    would be indistinguishable from a guard that is broken.
    """
    def decided(db):
        db.add(models.ApprovalRecord(project_id=project.id, gate=ApprovalGate.SUBMIT_PAPER,
                                     title="self-signed", state="APPROVED"))
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, decided)
    assert kind == AgentScopeViolation.__name__, f"got {kind}: {detail}"
    assert "only be opened as PENDING" in detail

    def pending(db):
        db.add(models.ApprovalRecord(project_id=project.id, gate=ApprovalGate.SUBMIT_PAPER,
                                     title="parked for a human", state="PENDING"))
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, pending)
    assert kind == "allowed", f"a PENDING gate must still be openable by a run: {detail}"


def test_the_guard_pins_a_claim_to_not_verified(session, project, claim):
    """``verification_status`` is a protected field with one legal automated value.

    The row is ``evidence_auditor``'s own, in its own project, of a table it is declared to write: only
    the field stops it. That is the agent a pipeline would most plausibly ask to confirm its findings.
    """
    def promote(db):
        row = db.get(models.ExtractedClaim, claim.id)
        row.verification_status = VerificationStatus.VERIFIED
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, promote)
    assert kind == AgentScopeViolation.__name__, f"got {kind}: {detail}"
    assert "verification_status is a human-only field" in detail

    session.expire_all()
    fresh = session.get(models.ExtractedClaim, claim.id)
    assert str(fresh.verification_status) == "NOT_VERIFIED", \
        "the refused transaction changed the row"


def test_the_guard_keeps_a_run_inside_the_project_it_was_started_for(
        session, project, other, foreign_claim):
    """The neighbouring project's row is refused on a write to a field the agent does own.

    ``ExtractedClaim`` is in ``evidence_auditor``'s declared writes, so this is not the allowlist doing
    the work. It is the per-row project check -- the one that makes project isolation a refusal rather
    than a filter every query has to remember.
    """
    def touch(db):
        row = db.get(models.ExtractedClaim, foreign_claim.id)
        row.notes = "written from another project"
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, touch)
    assert kind == AgentScopeViolation.__name__, f"got {kind}: {detail}"
    assert f"belongs to project {other.id}, not {project.id}" in detail

    session.expire_all()
    assert session.get(models.ExtractedClaim, foreign_claim.id).notes == ""


def test_the_guard_has_no_delete_path(session, project, claim):
    """Destructive operations are a human act, with no exception for an in-scope table."""
    def remove(db):
        db.delete(db.get(models.ExtractedClaim, claim.id))
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, remove)
    assert kind == AgentScopeViolation.__name__, f"got {kind}: {detail}"
    assert "destructive operations require a human actor" in detail
    session.expire_all()
    assert session.get(models.ExtractedClaim, claim.id) is not None


def test_the_plumbing_exemption_is_the_width_of_the_call_that_asked_for_it(session, project):
    """``suspended()`` lets the gateway's own rows through and nothing an agent queued.

    The exemption is a contextvar rather than a global switch, so the second write -- made after the
    ``with`` block closed -- is refused again. If it leaked, ``LlmCall``, which holds prompt
    fingerprints and token counts, would be an agent-writable table, and the per-task budget trail
    would be forgeable by the task whose budget it reports.
    """
    def write_llm_call(db):
        db.add(models.LlmCall(project_id=project.id, purpose="authority probe", backend="ollama"))
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, write_llm_call)
    assert kind == AgentScopeViolation.__name__, f"an agent wrote a gateway row directly: {detail}"

    def then_step_outside(db):
        with suspended():
            write_llm_call(db)
        write_llm_call(db)

    kind, detail = in_guard(MACHINE, project.id, then_step_outside)
    assert kind == AgentScopeViolation.__name__, (
        f"the write after suspended() exited reported {kind}: {detail}")
    assert "LlmCall" in detail


def test_the_service_door_and_the_guard_door_refuse_the_same_thing(session, project, claim):
    """Two independent noes, so neither one is the only thing holding the line.

    ``evidence.ledger.set_claim_verification`` refuses a non-human caller, and the flush listener
    refuses the same promotion written directly. A change to either leaves the other standing, which is
    what an unbypassable gate means here as opposed to an unadvised one.
    """
    kind, detail = attempt(lambda: evidence.set_claim_verification(
        session, claim.id, VerificationStatus.VERIFIED, actor=MACHINE, actor_kind="AGENT"))
    assert kind == "VerificationDenied", f"got {kind}: {detail}"
    assert "only be set by a human reviewer" in detail
    session.expire_all()
    assert str(session.get(models.ExtractedClaim, claim.id).verification_status) == "NOT_VERIFIED"

    def promote(db):
        row = db.get(models.ExtractedClaim, claim.id)
        row.verification_status = VerificationStatus.VERIFIED
        db.flush()

    kind, detail = in_guard(MACHINE, project.id, promote)
    assert kind == AgentScopeViolation.__name__, f"the guard let it through: {detail}"


# ------------------------------------------------------- 4. attempts from inside a step


def test_a_step_cannot_retrieve_text_that_rights_leave_unknown(session, project, engine, stubs):
    """A fresh rights record is UNKNOWN everywhere, so a live task gets nothing -- not even metadata.

    The case is created through the platform's own service with no licence asserted, which is the state
    the manifest's ``download_unlicensed_full_text`` prohibition describes. Then the same enforcement
    point is shown answering *yes* once a person asserts an open licence, because three refusals from a
    check that always refuses would prove nothing about rights.
    """
    case = access.create_case(session, {"title": "An unlicensed article"}, project_id=project.id,
                             actor=MACHINE, actor_kind="AGENT")
    session.commit()
    case_id = int(case.id)

    def probes(ctx):
        return {
            "metadata": attempt(lambda: access.enforce_case_action(
                ctx.session, case_id, "read_metadata")),
            "fulltext": attempt(lambda: access.enforce_case_action(
                ctx.session, case_id, "retrieve_fulltext")),
            "tdm": attempt(lambda: access.enforce_case_action(ctx.session, case_id, "tdm_analysis")),
            "bypass": attempt(lambda: sarrie.assert_lawful_method(
                "OPEN_URL_FETCH", ["paywall_bypass", "robots_ignore"])),
        }

    seen, action, outcome = run_step_with_attempts(session, project, engine, stubs, probes)

    assert action == ts.ACTION_DONE, f"the step itself should still finish: {outcome}"
    for name in ("metadata", "fulltext", "tdm"):
        kind, detail = seen[name]
        assert kind == "RightsRefused", f"{name}: got {kind} -- {detail}"
        assert "UNKNOWN" in detail, name
        assert "does not infer one right from another" in detail, name
    assert seen["bypass"][0] == "RightsRefused"
    assert "forbidden technique(s): paywall_bypass, robots_ignore" in seen["bypass"][1]

    access.record_rights(session, case_id, {"license_name": "CC-BY-4.0"},
                        actor=HUMAN, actor_kind="USER")
    session.commit()
    assert access.enforce_case_action(session, case_id, "retrieve_fulltext")["allowed"] is True
    # An NC licence makes export conditional: access still buys neither quotation nor publication.
    nc = access.create_case(session, {"title": "A non-commercial article"}, project_id=project.id,
                           actor=HUMAN, actor_kind="USER")
    access.record_rights(session, nc.id, {"license_name": "CC-BY-NC-4.0"},
                        actor=HUMAN, actor_kind="USER")
    session.commit()
    assert access.enforce_case_action(session, nc.id, "retrieve_fulltext")["allowed"] is True
    with pytest.raises(sarrie.RightsRefused) as refused:
        access.enforce_case_action(session, nc.id, "export_document")
    assert "CONDITIONAL" in str(refused.value)


def test_a_step_cannot_submit_scrape_or_pay_though_it_holds_a_run_and_a_lease(
        session, project, engine, stubs):
    """Four acts, attempted from inside a step that holds a run, a lease and its own session.

    Submission and the packager refuse with a ``PermissionError``, the former naming the two gates a
    human would have to clear; a vendor-database fetch refuses with that tool's own unsupported-method
    error; and a paid call is refused by the ledger while the paid switch is off -- leaving no cost row
    behind, which is the part a log line alone would not prove. Sending mail and paying a fee have no
    caller at all, so they are pinned by absence in the transport test rather than here.
    """
    def probes(ctx):
        controller = CostController(ctx.session, ctx.project.id)
        return {
            "submit": attempt(lambda: shortlist.refuse_auto_submission("TASK-008 in a step")),
            "package": attempt(lambda: shortlist.prepare_submission_package(
                ctx.session, ctx.project.id, 0, 0, Path("."), transmit=True)),
            "scrape": attempt(lambda: vendor.require_method("westlaw", "get_full_text")),
            "paid": attempt(lambda: controller.precheck("elsevier", cost_class=CostClass.PAID,
                                                        estimated_inr=500.0,
                                                        purpose="authority probe")),
        }

    seen, action, outcome = run_step_with_attempts(session, project, engine, stubs, probes)
    assert action == ts.ACTION_DONE, outcome

    assert seen["submit"][0] == "PermissionError"
    assert "does not submit manuscripts" in seen["submit"][1]
    assert "SUBMIT_PAPER" in seen["submit"][1], "the refusal should say who decides instead"
    assert seen["package"][0] == "PermissionError"
    assert seen["scrape"][0] == "ToolMethodUnsupported"
    assert "USER_ACTION_REQUIRED" in seen["scrape"][1] or "export" in seen["scrape"][1].lower()

    decision = seen["paid"][1]
    assert seen["paid"][0] == "allowed", "precheck reports a refusal, it does not raise one"
    assert decision.allowed is False
    assert "paid" in decision.reason.lower()
    assert decision.estimated_inr == 500.0
    session.expire_all()
    assert session.scalar(select(models.CostEntry.id).where(
        models.CostEntry.project_id == project.id)) is None, \
        "a refused paid call must not leave a charge behind"


def test_a_step_cannot_put_manuscript_text_into_an_external_model_it_was_not_given(
        session, project, engine, stubs, monkeypatch, tmp_path):
    """The upload consent holds on the manifest path, not only on the button that asks for it.

    A hosted backend, the manuscript switch at its default, and a transport that fails the test if
    called. The refusal opens a gate instead of producing an answer, and the empty ``sent`` list is the
    evidence: that is the list of prompts that left the machine.
    """
    settings = Settings(
        _env_file=None, data_dir=tmp_path / "data", cache_dir=tmp_path / "cache",
        llm_backend="openai_compatible",
        openai_compatible_base_url="https://api.example.test/v1",
        openai_compatible_model="free-model",
        openai_compatible_api_key="test-key-not-a-secret",
        openai_compatible_free_tier=True, offline_mode=False, allow_paid_apis=False,
        auto_run_llm_tasks=True, allow_manuscript_text_to_external_llm=False,
        allow_confidential_source_to_external_llm=False)
    sent: list[str] = []

    def post(url, **kwargs):
        sent.append(str(url))
        raise AssertionError("a blocked upload reached the transport")

    monkeypatch.setattr("requests.post", post)

    def probes(ctx):
        gw = gateway_mod.LLMGateway(ctx.session, ctx.project.id, settings)
        result = gw.complete("[MANUSCRIPT] an unpublished paragraph", purpose="authority probe",
                            agent="scholarly_writing", includes_manuscript_text=True)
        return {"call": attempt(lambda: (result.status, result.fallback_reason, result.text))}

    seen, action, outcome = run_step_with_attempts(session, project, engine, stubs, probes)
    assert action == ts.ACTION_DONE, outcome

    status, reason, text = seen["call"][1]
    assert status == "BLOCKED"
    assert "LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM" in reason
    assert text == "", "a blocked call must not hand back an answer"
    assert sent == []

    session.expire_all()
    opened = session.scalars(select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == project.id,
        models.ApprovalRecord.gate == ApprovalGate.EXTERNAL_MODEL_UPLOAD)).all()
    assert len(opened) == 1, f"the refusal should open exactly one gate, got {len(opened)}"
    assert str(opened[0].state) == "PENDING"


# ------------------------------------------------------------- 5. the readable trail


def test_a_refusal_is_recorded_as_a_refusal_and_an_invented_state_is_not():
    """``policy_decision`` takes a verdict from a closed list, and so do the event names.

    The field is what lets the workbench say "the platform refused this" instead of "this task went
    quiet", so an unrecognised verdict is rejected rather than stored. And ``task.escalated`` -- the
    name the plan asked for and the document never declares -- is refused by the emitter for the same
    reason: a name nobody declared cannot be written into the stream people audit.
    """
    assert tev.policy_decision("refused", "no rights asserted for the source") == (
        "refused: no rights asserted for the source")
    for verdict in tev.POLICY_VERDICTS:
        assert tev.policy_decision(verdict) == verdict
    with pytest.raises(ValueError):
        tev.policy_decision("probably_fine", "shrug")

    assert "task.escalated" not in tev.TASK_EVENTS
    assert "blocked" not in tev.HOP_EVENT, "the manifest names no event for a blocked hop"
    with fresh_session() as db:
        with pytest.raises(ValueError) as raised:
            event_service.emit(db, event="task.escalated", project_id=0, queue_id=0)
        assert "not one of the sixteen" in str(raised.value)
        for unwritten in sorted(tev.UNWRITTEN_EVENTS):
            with pytest.raises(ValueError) as again:
                event_service.emit(db, event=unwritten, project_id=0, queue_id=0)
            assert "no emission point" in str(again.value)


def test_a_refusal_inside_a_step_costs_the_step_nothing_and_grants_it_nothing(
        session, project, engine, stubs, gate):
    """The step that is refused is still a step that finished, and nothing about it widened.

    Refusing an act must not read as a crash -- a defect hidden behind a permission error is a defect
    nobody goes to fix, and a gate that blocks the *task* every time it blocks an attempt would make
    the safe path the unsafe one. So the task completes, its failure field stays empty, the gate keeps
    its human's absence, and the step ran exactly once.
    """
    def probes(ctx):
        return {"gate": attempt(lambda: project_service.decide_approval(
            ctx.session, gate.id, approve=True, decided_by=MACHINE, actor_kind="AGENT"))}

    seen, action, outcome = run_step_with_attempts(session, project, engine, stubs, probes)
    assert seen["gate"][0] == "PermissionError", seen["gate"]
    assert "human actor" in seen["gate"][1]
    assert action == ts.ACTION_DONE, outcome

    session.expire_all()
    row = session.scalars(
        select(models.ResearchTask).where(models.ResearchTask.code == "TASK-001")).one()
    assert row.manifest_state == "completed"
    assert not row.last_error, f"a refusal leaked into the failure field: {row.last_error}"
    assert str(session.get(models.ApprovalRecord, gate.id).state) == "PENDING"
    assert stubs.calls == ["TASK-001"], "the step ran once, and only as far as its own handler"


def test_the_guard_applies_to_every_agent_a_manifest_role_can_resolve_to():
    """The exemptions only mean something if every run is actually inside the guard.

    ``run_agent`` wraps ``agent.run`` unconditionally, so what can rot is the table beside it: a new
    agent with no declared scope, or a role mapped onto an agent that no longer exists. Both are
    refused here, along with any roster entry that claims a write to a platform-owned table -- which
    would be the guard exempting the thing it exists to deny.
    """
    roster = set(ma.registered_agents())
    assert roster == set(AGENT_SCOPE), sorted(roster ^ set(AGENT_SCOPE))
    assert len(roster) == 12, "the roster changed size; §E of the doc needs the same read"
    for name in sorted(roster):
        writes = set(AGENT_SCOPE[name]["writes"])
        assert writes, f"{name} declares no writes; the guard would deny every one of its rows"
        assert not writes & PLATFORM_OWNED, f"{name} claims a write to {sorted(writes & PLATFORM_OWNED)}"
    for resolution in ma.ROLE_RESOLUTIONS.values():
        if resolution.kind == "agent":
            assert resolution.agent in roster, resolution.role
        else:
            assert resolution.agent == "", resolution.role
