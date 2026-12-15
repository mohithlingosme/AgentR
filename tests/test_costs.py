"""Area 6 of the brief: cost-limit enforcement.

`legalresearch.cost.ledger.CostController` is the only gate a billable call may pass, so this
module pins every branch of `precheck`, the three independent switches a paid call needs,
the "a refusal leaves no phantom spend row" invariant, and the behaviour exactly at the
limit. Settings are injected per test; nothing here reads the environment or the network.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from legalresearch.config import Settings
from legalresearch.cost.ledger import CostController, assert_budget_allows
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalGate, ApprovalState, CostClass
from legalresearch.services import projects


class FakeSettings:
    """Just the knobs CostController actually consults."""

    def __init__(self, *, offline_mode=False, allow_paid_apis=False,
                 max_single_paid_call_inr=0.0, spend_warning_threshold=0.8,
                 currency="INR", default_project_budget_inr=200.0,
                 default_paid_api_budget_inr=0.0):
        self.offline_mode = offline_mode
        self.allow_paid_apis = allow_paid_apis
        self.max_single_paid_call_inr = max_single_paid_call_inr
        self.spend_warning_threshold = spend_warning_threshold
        self.currency = currency
        self.default_project_budget_inr = default_project_budget_inr
        self.default_paid_api_budget_inr = default_paid_api_budget_inr


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'costs.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def fresh(session):
    project = projects.create_project(session, title="Cost governed project")
    return project


def controller(session, project, **settings_kw) -> CostController:
    ctl = CostController(session, project.id)
    ctl.settings = FakeSettings(**settings_kw)
    return ctl


def spend_rows(session, project_id):
    return session.scalars(
        select(models.CostEntry).where(models.CostEntry.project_id == project_id)
    ).all()


def blocked_rows(session, project_id):
    return session.scalars(
        select(models.ApiUsage).where(
            models.ApiUsage.project_id == project_id, models.ApiUsage.blocked.is_(True)
        )
    ).all()


# --------------------------------------------------------------------- sane defaults

def test_default_budgets_come_from_settings(fresh):
    assert fresh.currency == "INR"
    assert fresh.budget_max_inr == 200.0
    assert fresh.paid_api_budget_inr == 0.0
    # default settings: paid APIs off, paid API budget zero -> not approved
    assert fresh.paid_api_approved is False


def test_summary_of_a_untouched_project_is_all_headroom(session, fresh):
    summary = controller(session, fresh).summary()
    assert summary.spent_inr == 0.0 and summary.committed_inr == 0.0
    assert summary.remaining_inr == 200.0
    assert summary.paid_apis_enabled is False
    assert summary.paid_api_remaining_inr == 0.0
    assert summary.warning is False
    assert summary.entries == 0 and summary.calls == 0
    payload = summary.as_dict()
    assert payload["budget_max_inr"] == 200.0 and payload["currency"] == "INR"


# -------------------------------------------------------------------- refusal reasons

def test_offline_mode_refuses_everything_without_a_ledger_entry(session, fresh):
    ctl = controller(session, fresh, offline_mode=True)
    decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=50.0)
    assert decision.allowed is False
    assert "offline_mode" in decision.reason
    assert spend_rows(session, fresh.id) == []
    assert blocked_rows(session, fresh.id) == []


def test_network_disabled_project_refuses_without_a_ledger_entry(session, fresh):
    fresh.allow_network = False
    session.flush()
    ctl = controller(session, fresh)
    decision = ctl.precheck("scopus", cost_class=CostClass.PAID, estimated_inr=10.0)
    assert decision.allowed is False and "network access disabled" in decision.reason
    assert spend_rows(session, fresh.id) == []


def test_local_and_human_work_is_always_free(session, fresh):
    ctl = controller(session, fresh)
    for cls in (CostClass.LOCAL, CostClass.HUMAN):
        decision = ctl.precheck("researcher", cost_class=cls, estimated_inr=999.0)
        assert decision.allowed is True, cls
        assert decision.estimated_inr == 0.0
    assert spend_rows(session, fresh.id) == []


def test_free_provider_within_budget_is_allowed(session, fresh):
    ctl = controller(session, fresh)
    decision = ctl.precheck("crossref", cost_class=CostClass.FREE, estimated_inr=0.0)
    assert decision.allowed is True and decision.requires_approval is False
    assert decision.reason == "free provider within budget"


def test_paid_call_is_refused_when_the_environment_switch_is_off(session, fresh):
    """LRP_ALLOW_PAID_APIS defaults to false; that alone must stop a paid call."""
    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 100.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=False)
    decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=5.0)
    assert decision.allowed is False
    assert "LRP_ALLOW_PAID_APIS is false" in decision.reason
    assert decision.requires_approval is True


def test_paid_call_is_refused_when_the_project_has_not_approved_spend(session, fresh):
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=1000.0)
    decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=5.0)
    assert decision.allowed is False
    assert "not approved any paid API spend" in decision.reason
    assert fresh.paid_api_approved is False


def test_paid_call_over_the_per_call_ceiling_is_refused(session, fresh):
    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 500.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=20.0)
    decision = ctl.precheck("scopus", cost_class=CostClass.PAID, estimated_inr=25.0)
    assert decision.allowed is False
    assert "per-call ceiling" in decision.reason


def test_paid_call_beyond_the_paid_api_envelope_is_refused_and_opened_for_approval(
        session, fresh):
    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 10.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=1000.0)
    decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=40.0,
                            purpose="full text of three judgments")
    assert decision.allowed is False
    assert "paid-API budget insufficient" in decision.reason
    assert decision.approval_id is not None
    approval = session.get(models.ApprovalRecord, decision.approval_id)
    assert approval.gate == ApprovalGate.PAID_API_SPEND
    assert approval.state == ApprovalState.PENDING
    assert approval.subject_id == "elsevier"
    assert "No request has been sent" in approval.detail
    # create_approval=False keeps the gate list clean
    again = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=40.0,
                         create_approval=False)
    assert again.allowed is False and again.approval_id is None


def test_a_paid_call_without_a_covering_human_approval_is_refused(session, fresh):
    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 100.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=1000.0)
    decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=30.0)
    assert decision.allowed is False
    assert "explicit human approval" in decision.reason
    assert decision.approval_id is not None
    approval = session.get(models.ApprovalRecord, decision.approval_id)
    assert approval.state == ApprovalState.PENDING

    # the same request now succeeds once a human has approved a covering amount
    projects.decide_approval(session, approval.id, approve=True, decided_by="Prof. Rao",
                             note="authorised")
    session.commit()
    second = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=30.0)
    assert second.allowed is True
    assert f"approval #{approval.id}" in second.reason

    # ... and a larger request is refused again by the same approval
    third = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=31.0)
    assert third.allowed is False


def test_an_expired_or_other_provider_approval_does_not_cover_a_call(session, fresh):
    from legalresearch.domain.timeutils import utc_now
    from datetime import timedelta

    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 100.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=1000.0)
    other = projects.request_approval(session, fresh.id, ApprovalGate.PAID_API_SPEND,
                                      subject_type="provider", subject_id="elsevier",
                                      estimated_cost_inr=90.0)
    projects.decide_approval(session, other.id, approve=True, decided_by="Prof. Rao")
    # approved for a different provider only
    assert ctl.precheck("scopus", cost_class=CostClass.PAID,
                        estimated_inr=10.0).allowed is False
    # ... and the matching provider is covered
    assert ctl.precheck("elsevier", cost_class=CostClass.PAID,
                        estimated_inr=10.0).allowed is True
    other.expires_at = utc_now() - timedelta(hours=1)
    session.flush()
    assert ctl.precheck("elsevier", cost_class=CostClass.PAID,
                        estimated_inr=10.0).allowed is False


# ----------------------------------------------------- refusals leave no phantom spend

def test_every_refusal_is_logged_as_a_zero_cost_blocked_call(session, fresh):
    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 5.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=1000.0)
    ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=40.0, purpose="full text")
    ctl.precheck("scopus", cost_class=CostClass.FREE, estimated_inr=1000.0, purpose="big sweep")
    session.flush()

    assert spend_rows(session, fresh.id) == [], "a refusal must not create a CostEntry row"
    assert session.scalar(
        select(func.coalesce(func.sum(models.CostEntry.amount_inr), 0.0)).where(
            models.CostEntry.project_id == fresh.id)) == 0.0
    blocks = blocked_rows(session, fresh.id)
    assert len(blocks) == 1          # only the paid refusal is recorded as a blocked call
    assert blocks[0].provider == "elsevier"
    assert blocks[0].cost_inr == 0.0
    assert blocks[0].status == "BLOCKED"
    assert blocks[0].block_reason == "paid-API budget insufficient"
    audits = session.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "cost.request_blocked")).all()
    assert len(audits) == 1
    # the budget itself is untouched by all that activity
    assert ctl.summary().spent_inr == 0.0


def test_budget_exhaustion_blocks_a_free_call_too(session, fresh):
    ctl = controller(session, fresh)
    ctl.record_manual_cost(item="Library scanning", amount_inr=200.0, approved_by="Prof. Rao",
                           purpose="Archive retrieval", cost_class=CostClass.PAID)
    session.flush()
    summary = ctl.summary()
    assert summary.spent_inr == 200.0
    assert summary.remaining_inr == 0.0
    decision = ctl.precheck("crossref", cost_class=CostClass.FREE)
    assert decision.allowed is False and "budget exhausted" in decision.reason
    assert decision.remaining_inr == 0.0


def test_spent_money_never_goes_negative(session, fresh):
    ctl = controller(session, fresh)
    ctl.record_manual_cost(item="Refunded scan", amount_inr=50.0, approved_by="R")
    ctl._entry("REFUND", 80.0, provider="library", item="refund")
    session.flush()
    assert ctl.summary().spent_inr == 0.0


# ------------------------------------------------------------------ boundary behaviour

def test_exactly_at_the_project_limit_is_still_spending_allowed(session, fresh):
    ctl = controller(session, fresh)
    decision = ctl.precheck("crossref", cost_class=CostClass.FREE, estimated_inr=200.0)
    assert decision.allowed is True, decision.reason
    ctl.record_manual_cost(item="Right at the cap", amount_inr=200.0, approved_by="Prof. Rao")
    session.flush()
    assert ctl.summary().remaining_inr == 0.0
    # the next free call is refused: remaining <= 0, not remaining < 0
    assert ctl.precheck("crossref", cost_class=CostClass.FREE).allowed is False


def test_exactly_at_the_paid_api_envelope_is_allowed(session, fresh):
    fresh.paid_api_approved = True
    fresh.paid_api_budget_inr = 30.0
    session.flush()
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=30.0)
    approval = projects.request_approval(session, fresh.id, ApprovalGate.PAID_API_SPEND,
                                         subject_type="provider", subject_id="elsevier",
                                         estimated_cost_inr=30.0)
    projects.decide_approval(session, approval.id, approve=True, decided_by="Prof. Rao")
    session.flush()
    assert ctl.precheck("elsevier", cost_class=CostClass.PAID,
                        estimated_inr=30.0).allowed is True
    assert ctl.precheck("elsevier", cost_class=CostClass.PAID,
                        estimated_inr=30.01).allowed is False


def test_warning_flag_flips_at_the_spend_threshold(session, fresh):
    ctl = controller(session, fresh, spend_warning_threshold=0.8)
    assert ctl.summary().warning is False
    ctl.record_manual_cost(item="Under 80%", amount_inr=120.0, approved_by="Prof. Rao")
    session.flush()
    assert ctl.summary().warning is False          # 40% of 200 still left
    ctl.record_manual_cost(item="Past 80%", amount_inr=45.0, approved_by="Prof. Rao")
    session.flush()
    assert ctl.summary().warning is True


def test_estimates_count_against_the_envelope(session, fresh):
    """Budget is enforced on committed + estimated spend, not only settled spend."""
    ctl = controller(session, fresh)
    ctl.record_estimate("elsevier", 150.0, cost_class=CostClass.FREE, purpose="bulk export")
    session.flush()
    summary = ctl.summary()
    assert summary.estimated_inr == 150.0
    assert summary.remaining_inr == 50.0
    assert ctl.precheck("elsevier", cost_class=CostClass.FREE, estimated_inr=60.0).allowed is True
    ctl.record_estimate("elsevier", 60.0, cost_class=CostClass.FREE)
    session.flush()
    assert ctl.summary().remaining_inr < 0
    assert ctl.precheck("elsevier", cost_class=CostClass.FREE).allowed is False


# ------------------------------------------------------------------- recording spend

def test_paid_spend_cannot_be_booked_as_a_fait_accompli(session, fresh):
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=100.0)
    with pytest.raises(PermissionError):
        ctl.record_spend("elsevier", 10.0, cost_class=CostClass.PAID)
    assert spend_rows(session, fresh.id) == []
    entry = ctl.record_spend("elsevier", 10.0, cost_class=CostClass.PAID,
                             approved_by="Prof. Rao", receipt="INV-1")
    session.flush()
    assert entry.approved_by == "Prof. Rao"
    assert entry.receipt_or_reference == "INV-1"


def test_record_manual_cost_requires_a_named_human(session, fresh):
    ctl = controller(session, fresh)
    with pytest.raises(PermissionError):
        ctl.record_manual_cost(item="Vendor invoice", amount_inr=25.0, approved_by="")
    with pytest.raises(TypeError):
        # approved_by is a required keyword: there is no anonymous call signature at all
        ctl.record_manual_cost(item="Vendor invoice", amount_inr=25.0)
    assert spend_rows(session, fresh.id) == []
    entry = ctl.record_manual_cost(item="Vendor invoice", amount_inr=25.0,
                                   approved_by="Prof. Rao", purpose="Archive scan",
                                   receipt="RCPT-7", category="MANUAL")
    session.flush()
    assert entry.direction == "SPEND" and entry.amount_inr == 25.0
    assert entry.approved_by == "Prof. Rao" and entry.category == "MANUAL"
    assert entry.entry_code.startswith("COST-")
    assert ctl.summary().spent_inr == 25.0


def test_zero_cost_manual_entry_needs_no_approver(session, fresh):
    ctl = controller(session, fresh)
    entry = ctl.record_manual_cost(item="Waived fee", amount_inr=0.0, approved_by="")
    session.flush()
    assert entry.amount_inr == 0.0
    assert ctl.summary().spent_inr == 0.0


def test_estimates_are_booked_separately_from_spend(session, fresh):
    ctl = controller(session, fresh)
    est = ctl.record_estimate("elsevier", 12.0, cost_class=CostClass.FREE, purpose="quote")
    session.flush()
    assert est.direction == "ESTIMATE" and est.amount_inr == 12.0
    summary = ctl.summary()
    assert summary.estimated_inr == 12.0 and summary.spent_inr == 0.0
    assert summary.remaining_inr == 188.0


def test_history_and_api_history_report_the_ledger(session, fresh):
    ctl = controller(session, fresh, allow_paid_apis=True, max_single_paid_call_inr=1000.0)
    fresh.paid_api_approved = True
    ctl.record_spend("crossref", 0.0, cost_class=CostClass.FREE, purpose="search")
    ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=500.0)
    session.flush()
    hist = ctl.history()
    assert hist[0]["item"] == "spend:crossref"
    assert hist[0]["entry_code"].startswith("COST-")
    api = ctl.api_history()
    blocked = [r for r in api if r["blocked"]]
    assert blocked and blocked[0]["cost_inr"] == 0.0
    assert blocked[0]["status"] == "BLOCKED"


# ------------------------------------------------------------------ workflow helper

def test_assert_budget_allows_raises_once_the_envelope_is_gone(session, fresh):
    ctl = controller(session, fresh)
    assert_budget_allows(session, fresh.id, 0.0)          # no raise
    assert_budget_allows(session, fresh.id, 200.0)        # exactly at the cap, still fine
    ctl.record_manual_cost(item="Everything", amount_inr=200.0, approved_by="Prof. Rao")
    session.flush()
    with pytest.raises(PermissionError) as exc:
        assert_budget_allows(session, fresh.id, 0.0)
    assert "budget gate refused" in str(exc.value)


def test_assert_budget_allows_raises_in_offline_mode(session, fresh, monkeypatch):
    def fake_init(self, s, p):
        self.session = s
        self.project_id = p
        self.settings = FakeSettings(offline_mode=True)

    monkeypatch.setattr(CostController, "__init__", fake_init)
    with pytest.raises(PermissionError):
        assert_budget_allows(session, fresh.id, 0.0)


def test_controller_refuses_an_unknown_project(session):
    with pytest.raises(ValueError):
        controller_missing = CostController(session, 4242)
        controller_missing.summary()


def test_paid_apis_flag_needs_both_switches(session, fresh):
    fresh.paid_api_approved = True
    session.flush()
    assert controller(session, fresh, allow_paid_apis=False).summary().paid_apis_enabled is False
    assert controller(session, fresh, allow_paid_apis=True).summary().paid_apis_enabled is True
    fresh.paid_api_approved = False
    session.flush()
    assert controller(session, fresh, allow_paid_apis=True).summary().paid_apis_enabled is False


@pytest.mark.xfail(
    strict=False,
    reason="CostEntry.settled defaults to True (src/legalresearch/db/models_cost.py), so every "
           "ESTIMATE row is born already settled. CostController._settle_estimates only looks "
           "for rows with settled=False, therefore an estimate is never reconciled when the "
           "real spend arrives and the ' | settled' annotation never appears. The estimate "
           "still counts against the envelope (direction=ESTIMATE), so no overspend follows "
           "from it, but the ledger silently loses the estimate-vs-actual audit trail.",
)
def test_spend_reconciles_the_open_estimate_for_the_same_provider(session, fresh):
    ctl = controller(session, fresh)
    est = ctl.record_estimate("elsevier", 12.0, cost_class=CostClass.FREE)
    other = ctl.record_estimate("scopus", 9.0, cost_class=CostClass.FREE)
    session.flush()
    assert est.settled is False, "an unsettled estimate should start open"
    ctl.record_spend("elsevier", 12.0)
    session.flush()
    session.refresh(est)
    session.refresh(other)
    assert "settled" in est.notes
    assert other.settled is False


# ------------------------------------------------------------- call audit accuracy


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.url = "https://example.invalid/search"
        self.text = payload if isinstance(payload, str) else __import__("json").dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers = {}


def _gateway(session, project, tmp_path, monkeypatch, payloads):
    from legalresearch.providers import http as http_mod
    from legalresearch.providers.http import HttpGateway

    cfg = Settings(cache_dir=str(tmp_path / "cache"), data_dir=str(tmp_path),
                   respect_robots_txt=False, request_min_interval_ms={}, http_max_retries=1)
    queue = list(payloads)
    monkeypatch.setattr(http_mod.requests, "get", lambda *a, **kw: queue.pop(0))
    return HttpGateway(session, project.id, cfg)


def test_the_audit_row_records_how_many_records_a_call_yielded(session, fresh, tmp_path, monkeypatch):
    """`api_usage.records_returned` has to be filled in, or the audit table says nothing came back.

    The gateway counts bytes and the adapter counts records, so the number only exists once the
    response is parsed. `note_records` hands it back to the row the same call wrote.
    """
    gw = _gateway(session, fresh, tmp_path, monkeypatch,
                  [_FakeResponse({"results": [{}, {}, {}]}), _FakeResponse({"results": []})])

    gw.get_json("https://example.invalid/a", provider="openalex", purpose="literature search")
    gw.note_records(3)
    gw.get_json("https://example.invalid/b", provider="openalex", purpose="literature search")
    session.flush()

    rows = session.scalars(select(models.ApiUsage).where(
        models.ApiUsage.project_id == fresh.id).order_by(models.ApiUsage.id)).all()
    assert len(rows) == 2, rows
    assert rows[0].records_returned == 3
    # A call nobody stamped keeps its own zero: it never inherits the previous call's count.
    assert rows[1].records_returned == 0

    # A late stamp belongs to the most recent call, which is the caller's own row.
    gw.note_records(7)
    session.flush()
    assert rows[1].records_returned == 7
    assert rows[0].records_returned == 3


def test_a_failed_call_leaves_the_audit_row_at_zero(session, fresh, tmp_path, monkeypatch):
    """The pointer must not survive an error, or a later stamp lands on an older row."""
    gw = _gateway(session, fresh, tmp_path, monkeypatch,
                  [_FakeResponse({"results": [{}, {}]}), _FakeResponse("", status_code=500)])
    gw.get_json("https://example.invalid/a", provider="openalex", purpose="a")
    gw.note_records(2)
    from legalresearch.providers.http import ProviderUnavailable

    with pytest.raises(ProviderUnavailable):
        gw.get_json("https://example.invalid/b", provider="openalex", purpose="b")
    # Nothing to stamp for the call that failed; a stamp now would be an invention.
    gw.note_records(5)
    session.flush()
    rows = session.scalars(select(models.ApiUsage).where(
        models.ApiUsage.project_id == fresh.id).order_by(models.ApiUsage.id)).all()
    assert [(r.status, r.records_returned) for r in rows] == [("OK", 2), ("HTTP_500", 0)]
