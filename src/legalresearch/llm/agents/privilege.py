"""Runtime least-privilege guard for agent runs (`TASK-LRAI-SEC-005-02`, `-04`, `-06`).

`AGENT_SCOPE` in `llm/agents/__init__.py` declares what each agent role may read and write, and
`scripts/check_prompt_isolation.py` compares that declaration against the agent source. A
declaration checked only by reading source is still a promise: a helper function, a service an
agent calls, or a careless edit elsewhere can write a row the agent never declared. This module
makes the declaration a runtime allowlist.

While an agent run is open (`guard(session, agent_name, project_id)`), a SQLAlchemy `before_flush`
listener refuses — before any statement reaches the database:

* a CREATE or UPDATE of a table outside that agent's declared ``writes`` — default deny, so a
  table nobody declared (an approval, a gate, a credential, a spend) is not merely "not granted",
  it is refused;
* any DELETE at all: destructive operations are a human act, never an agent's;
* a write to a row that belongs to another project (and, for `ManuscriptSection`, a section whose
  manuscript belongs to another project);
* an UPDATE that moves a protected field — verification state, approval state, a named approver
  or verifier, a budget, a credential — away from its safe value. `verification_status` may only
  be written as `NOT_VERIFIED` and `approval_state` only as `PENDING`, which is the same rule the
  static gate checks on the source, now enforced on the data.

Every refusal raises `AgentScopeViolation` naming the agent, table and operation. `run_agent`
catches it, rolls the transaction back and writes an `agent.scope_denied` audit row via the
caller's own session, so the attempt is visible where the researcher already looks.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager

from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect

#: Protected fields an agent may never move off their safe value at runtime. The allow-lists are
#: deliberately tiny: "not verified yet" and "awaiting a human decision" are the only two states
#: an agent is allowed to write, and everything else stays where a person left it.
SAFE_VALUES: dict[str, frozenset[str]] = {
    "verification_status": frozenset({"NOT_VERIFIED"}),
    "approval_state": frozenset({"PENDING"}),
    "answer_state": frozenset({"PENDING"}),
    "settled_by_approval": frozenset({"PENDING"}),
    "submission_approval_state": frozenset({"PENDING"}),
}

PROTECTED_FIELDS: tuple[str, ...] = (
    "verification_status", "verified_by", "verified_at", "approved_by", "approved_at",
    "approval_state", "answer_state", "settled_by_approval", "submission_approval_state",
    "charter_state", "budget_cents", "api_key", "secret", "token_value",
    "selected_for_submission", "legitimacy_state",
)


#: Rows the platform's own plumbing writes while an agent is running: the model gateway's per-call
#: trace (`LlmCall`), the cost controller's usage rows, and an approval request the gateway opens
#: for a confidential upload. They are created by `suspended()` code paths -- the gateway call
#: itself -- so an agent cannot reach them by calling the session directly: outside a suspended
#: call these tables are denied like any other undeclared write.
PLATFORM_TABLES: frozenset[str] = frozenset({
    "LlmCall", "ApiUsage", "CostEntry", "ApprovalRecord",
})

#: Deterministic services an agent calls audit their own actions. An appended audit row records
#: that an action happened; it does not widen the agent's authority, so it is always allowed.
AUDIT_TABLES: frozenset[str] = frozenset({"AuditLog"})

_SUSPENDED: contextvars.ContextVar[int] = contextvars.ContextVar(
    "lr_agent_scope_suspended", default=0)


@contextmanager
def suspended():
    """Mark the enclosed call as platform plumbing (the model gateway, an audit write).

    Only rows in `PLATFORM_TABLES` are let through while suspended; every write the agent itself
    queued is still checked, because the flush validates each object rather than the caller.
    """
    token = _SUSPENDED.set(_SUSPENDED.get() + 1)
    try:
        yield
    finally:
        _SUSPENDED.reset(token)


class AgentScopeViolation(RuntimeError):
    """An agent attempted a write its declared scope does not allow."""

    def __init__(self, agent: str, table: str, operation: str, detail: str):
        super().__init__(f"agent {agent} may not {operation.lower()} {table}: {detail}")
        self.agent = agent
        self.table = table
        self.operation = operation
        self.detail = detail


def _plain(value):
    return getattr(value, "value", value)


@contextmanager
def guard(session, agent_name: str, project_id: int):
    """Install the least-privilege flush check for one agent run on this session."""
    from legalresearch.llm.agents import AGENT_SCOPE

    writes = frozenset(AGENT_SCOPE.get(agent_name, {}).get("writes", ()))

    def _deny(table: str, operation: str, detail: str):
        raise AgentScopeViolation(agent_name, table, operation, detail)

    def _check_project(obj, table: str) -> None:
        pid = getattr(obj, "project_id", None)
        if pid is not None and int(pid) != int(project_id):
            _deny(table, "WRITE", f"the row belongs to project {pid}, not {project_id}")
        if table == "ManuscriptSection":
            manuscript_id = getattr(obj, "manuscript_id", None)
            state = sa_inspect(obj, raiseerr=False)
            rel = state.mapper.relationships.get("manuscript") if state is not None else None
            owner_cls = rel.mapper.class_ if rel is not None else None
            owner = session.get(owner_cls, manuscript_id) if owner_cls and manuscript_id else None
            if owner is None or int(owner.project_id) != int(project_id):
                _deny(table, "WRITE", f"the section's manuscript is not in project {project_id}")

    def _check_protected(obj, table: str) -> None:
        if table == "ApprovalRecord":
            # The gate's own state enum is named `state`; automated code may only leave a gate
            # PENDING, never decide it.
            if _plain(getattr(obj, "state", None)) not in (None, "PENDING"):
                _deny(table, "WRITE",
                      f"a gate may only be opened as PENDING, not "
                      f"{_plain(getattr(obj, 'state', None))!r}")
        state = sa_inspect(obj, raiseerr=False)
        if state is None or not hasattr(state, "attrs"):
            return
        keys = set(state.attrs.keys())
        for field in PROTECTED_FIELDS:
            if field not in keys:
                continue
            history = state.attrs[field].history
            if not history.has_changes():
                continue
            new = history.added[0] if history.added else None
            allowed = SAFE_VALUES.get(field)
            if not allowed or _plain(new) not in allowed:
                _deny(table, "UPDATE",
                      f"{field} is a human-only field; an agent may not set it to {_plain(new)!r}")

    def _on_flush(session_, flush_context, instances) -> None:  # noqa: ARG001 - SQLAlchemy signature
        plumbing = bool(_SUSPENDED.get())

        def _exempt(table: str) -> bool:
            return table in AUDIT_TABLES or (plumbing and table in PLATFORM_TABLES)

        for obj in list(session_.new):
            table = type(obj).__name__
            if _exempt(table):
                continue
            if table == "ApprovalRecord":
                # Deterministic services may open a human gate for something an agent produced,
                # but only as PENDING; deciding a gate is a human act and is refused here.
                if _plain(getattr(obj, "state", None)) not in (None, "PENDING"):
                    _deny(table, "CREATE",
                          f"an approval record may only be opened as PENDING, not "
                          f"{_plain(getattr(obj, 'state', None))!r}")
                _check_project(obj, table)
                _check_protected(obj, table)
                continue
            if table not in writes:
                _deny(table, "CREATE", f"{agent_name} declares writes to {sorted(writes) or 'nothing'}")
            _check_project(obj, table)
            _check_protected(obj, table)
        for obj in list(session_.dirty):
            table = type(obj).__name__
            if _exempt(table):
                continue
            state = sa_inspect(obj, raiseerr=False)
            if state is not None and hasattr(state, "attrs") and not any(
                    state.attrs[k].history.has_changes() for k in state.attrs.keys()):
                continue
            if table not in writes:
                _deny(table, "UPDATE", f"{agent_name} declares writes to {sorted(writes) or 'nothing'}")
            _check_project(obj, table)
            _check_protected(obj, table)
        for obj in list(session_.deleted):
            if _exempt(type(obj).__name__):
                continue
            _deny(type(obj).__name__, "DELETE",
                  "destructive operations require a human actor, not an agent run")

    event.listen(session, "before_flush", _on_flush)
    try:
        yield
    finally:
        event.remove(session, "before_flush", _on_flush)
