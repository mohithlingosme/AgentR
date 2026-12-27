"""Paid spend needs one human approval per call, in the scope that was approved (SEC-03).

An approval used to be a reusable ceiling: approve INR 100 once and any number of calls under
100 passed, and a scoped approval for one step silently authorised every step. These tests pin
the stricter contract: project match, provider match, unexpired, scope match, and a single
consumption claimed with a conditional UPDATE so two callers cannot both win.
"""
from __future__ import annotations

import pytest

from legalresearch.cost.ledger import CostController
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalGate, CostClass
from legalresearch.services import projects


class FakeSettings:
    def __init__(self, *, offline_mode=False, allow_paid_apis=True,
                 max_single_paid_call_inr=1000.0, spend_warning_threshold=0.8,
                 currency="INR", default_project_budget_inr=200.0,
                 default_paid_api_budget_inr=0.0, max_run_spend_inr=0.0,
                 global_spend_ceiling_inr=0.0):
        self.offline_mode = offline_mode
        self.allow_paid_apis = allow_paid_apis
        self.max_single_paid_call_inr = max_single_paid_call_inr
        self.spend_warning_threshold = spend_warning_threshold
        self.currency = currency
        self.default_project_budget_inr = default_project_budget_inr
        self.default_paid_api_budget_inr = default_paid_api_budget_inr
        self.max_run_spend_inr = max_run_spend_inr
        self.global_spend_ceiling_inr = global_spend_ceiling_inr


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'scope.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project(session):
    p = projects.create_project(session, title="Scoped paid budget")
    p.paid_api_approved = True
    p.paid_api_budget_inr = 100.0
    session.flush()
    return p


def controller(session, project) -> CostController:
    ctl = CostController(session, project.id)
    ctl.settings = FakeSettings()
    return ctl


def approve(session, project, *, provider="elsevier", cap=50.0, scope=None):
    approval = projects.request_approval(
        session, project.id, ApprovalGate.PAID_API_SPEND,
        subject_type="provider", subject_id=provider, estimated_cost_inr=cap,
    )
    approval.scope_json = scope
    projects.decide_approval(session, approval.id, approve=True, decided_by="Prof. Rao")
    session.flush()
    return approval


def paid_call(ctl, amount, *, provider="elsevier", scope=None):
    return ctl.precheck(provider, cost_class=CostClass.PAID, estimated_inr=amount,
                        scope=scope, create_approval=False)


def test_a_paid_call_with_no_approval_is_refused(session, project):
    decision = controller(session, project).precheck(
        "elsevier", cost_class=CostClass.PAID, estimated_inr=10.0)
    assert decision.allowed is False
    assert "explicit human approval" in decision.reason


def test_a_small_approval_cannot_cover_a_larger_call(session, project):
    approve(session, project, cap=100.0)
    decision = paid_call(controller(session, project), 500.0)
    assert decision.allowed is False


def test_an_approval_is_consumed_by_one_call(session, project):
    approval = approve(session, project, cap=50.0)
    ctl = controller(session, project)
    first = paid_call(ctl, 20.0)
    assert first.allowed is True and first.approval_id == approval.id
    assert approval.consumed_at is not None or session.get(
        models.ApprovalRecord, approval.id).consumed_at is not None
    second = paid_call(ctl, 20.0)
    assert second.allowed is False, "a single approval must not authorise a second call"
    assert session.get(models.ApprovalRecord, approval.id).consumed_at is not None


def test_a_zero_paid_budget_refuses_even_with_a_covering_approval(session, project):
    project.paid_api_budget_inr = 0.0
    session.flush()
    approve(session, project, cap=500.0)
    decision = paid_call(controller(session, project), 10.0)
    assert decision.allowed is False
    assert "zero" in decision.reason


def test_another_projects_approval_does_not_cover_this_project(session, project):
    other = projects.create_project(session, title="Other paid project")
    other.paid_api_approved = True
    other.paid_api_budget_inr = 100.0
    session.flush()
    approve(session, other, provider="elsevier", cap=100.0)
    assert paid_call(controller(session, project), 10.0).allowed is False


def test_a_scoped_approval_covers_only_its_own_scope(session, project):
    approve(session, project, cap=100.0, scope={"run_id": 7, "step": "S21"})
    ctl = controller(session, project)
    assert paid_call(ctl, 10.0).allowed is False, "unscoped request must not use a scoped approval"
    assert paid_call(ctl, 10.0, scope={"run_id": 8, "step": "S21"}).allowed is False
    assert paid_call(ctl, 10.0, scope={"run_id": 7, "step": "S22"}).allowed is False
    assert paid_call(ctl, 10.0, scope={"run_id": 7, "step": "S21"}).allowed is True


def test_an_unscoped_approval_still_covers_any_scope(session, project):
    approve(session, project, cap=100.0, scope=None)
    assert paid_call(controller(session, project), 10.0,
                     scope={"run_id": 7, "step": "S21"}).allowed is True


def test_a_requested_gate_records_the_scope_it_was_raised_for(session, project):
    decision = controller(session, project).precheck(
        "elsevier", cost_class=CostClass.PAID, estimated_inr=10.0,
        scope={"run_id": 7, "step": "S21"}, create_approval=True)
    approval = session.get(models.ApprovalRecord, decision.approval_id)
    assert approval.scope_json == {"run_id": 7, "step": "S21"}
    assert approval.payload["scope"] == {"run_id": 7, "step": "S21"}
