"""Per-task budgets: the ceilings one declared task asked for, enforced where the calls happen.

``CostController`` (``cost/ledger.py``) answers a project-level question -- how much money this project
may still commit. A manifest task asks a different one: ``resource_budget`` names how many model calls,
how many tokens and how many outbound requests *this task* may make, and the platform has to honour that
without every handler remembering to. So this module does two things:

* it carries the identity of the task whose work is running, the same way ``deadline.py`` carries the
  step's remaining seconds and ``cancellation.py`` carries the stop check -- a context variable, because
  the two doors a call goes through (``llm/gateway.py``, ``providers/http.py``) are reached from inside
  agents, adapters and research tools that have no argument slot for a task, and threading one through
  twenty-one adapters would be a second scheduling system wearing an adapter's clothes;
* it keeps the running totals on the task row and refuses the call that would pass a declared ceiling.

Four rules are deliberate:

* **A ceiling means what the document wrote.** The compiled block carries `declared`, the names the
  manifest actually spelled out, so ``max_external_requests: 0`` is read as "this task fetches nothing"
  while an unwritten field is read as "no per-task rule". Neither is ever read as unlimited, and the
  project-level controls -- the per-run request ceiling, the paid-API switch, the project budget --
  apply to a task with no declared rule exactly as they apply to one with a generous rule.
* **The ceilings come from the row this step was started from.** They are compiled into
  ``ResearchTask.input_payload["resource_budget"]`` and never rewritten while the row is live, so
  reading them once at ``install`` is both cheaper and stabler than re-deriving them at every call.
* **A count is written by the door that passed the call.** A refused call adds nothing to
  ``actual_model_calls`` (nothing was called) but adds a refusal to this context, which is what turns
  the task ``blocked`` at its step boundary. That is the difference between "the task ran out" and
  "the task ran", and it cannot be recovered afterwards from the totals alone.
* **Increments are atomic.** ``SET col = col + n`` in one conditional statement, the same discipline
  ``services/versioning.py:claim_state`` uses for state, because a handler may fan out and two threads
  that each read-then-write would lose one of the two calls.
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from legalresearch.db import models

#: Which manifest budget field each usage column answers, and the two doors that fill them in.
USAGE_COLUMNS: dict[str, str] = {
    "max_model_calls": "actual_model_calls",
    "max_input_tokens": "actual_input_tokens",
    "max_output_tokens": "actual_output_tokens",
    "max_external_requests": "actual_external_requests",
}

#: What a call through the model gateway has to clear before the transport runs.
MODEL_CALL_CEILINGS: tuple[str, ...] = ("max_model_calls", "max_input_tokens", "max_output_tokens")

#: What a call through the outbound gateway has to clear.
EXTERNAL_REQUEST_CEILINGS: tuple[str, ...] = ("max_external_requests",)

#: The only columns this module may move: the four counters a ceiling is measured against, plus money.
#: Declared as columns rather than reuse of ``USAGE_COLUMNS``' keys, because a filter written against the
#: manifest field names silently drops every increment and still looks like a working counter.
COUNTER_COLUMNS: frozenset[str] = frozenset(USAGE_COLUMNS.values()) | {"actual_cost_inr"}

_LABELS: dict[str, str] = {
    "max_model_calls": "model calls", "max_input_tokens": "input tokens",
    "max_output_tokens": "output tokens", "max_external_requests": "external requests",
    "cost_limit": "committed cost",
}

#: The refusal says what to change, in the words the manifest document itself uses.
_HOW_TO_CLEAR: dict[str, str] = {
    "max_model_calls": "raise resource_budget.max_model_calls, or ask the model with less material",
    "max_input_tokens": "raise resource_budget.max_input_tokens, or send fewer tokens per prompt",
    "max_output_tokens": "raise resource_budget.max_output_tokens, or ask for a shorter reply",
    "max_external_requests": "raise resource_budget.max_external_requests, or resume on the material "
                            "already fetched -- nothing was sent, so a retry is safe",
    "cost_limit": "raise resource_budget.cost_limit, or accept the spend the task already booked",
}


@dataclass(frozen=True)
class Attempt:
    """The declared task whose work is running in this execution context.

    ``code`` is the manifest task code, which is what the audit fields name; ``row_id`` is what an
    increment is written against; ``declared`` is the set of ceilings the manifest document itself
    wrote, which is what separates "this task may make no calls" from "nobody said". ``refusals`` and
    ``unwritten`` are mutable on purpose: the doors append to them, ``services/tasks.py`` reads the
    refusals once at the step boundary to decide whether the task may complete, and ``unwritten`` is
    what a gateway with no session of its own counted anyway (see ``_totals``).
    """

    project_id: int
    code: str
    row_id: int
    ceilings: dict[str, Any] = field(default_factory=dict)
    declared: frozenset[str] = frozenset()
    refusals: list[dict[str, Any]] = field(default_factory=list)
    unwritten: dict[str, int] = field(
        default_factory=lambda: {column: 0 for column in USAGE_COLUMNS.values()})


_ATTEMPT: contextvars.ContextVar[Attempt | None] = contextvars.ContextVar(
    "lr_task_attempt", default=None)


#: The payload key the manifest compiler writes the ceilings to, and the only shape ``install`` reads.
PAYLOAD_KEY = "resource_budget"


def install(task: models.ResearchTask) -> contextvars.Token | None:
    """Say which declared task the calls from here belong to; ``None`` when there is no task row."""
    code = str(getattr(task, "code", "") or "")
    row_id = int(getattr(task, "id", 0) or 0)
    if not code or not row_id:
        return None
    payload = getattr(task, "input_payload", None)
    budget = payload.get(PAYLOAD_KEY) if isinstance(payload, dict) else None
    if not isinstance(budget, dict):
        budget = {}
    written = budget.get("declared")
    return _ATTEMPT.set(Attempt(
        project_id=int(task.project_id), code=code, row_id=row_id, ceilings=dict(budget),
        declared=frozenset(str(name) for name in written) if isinstance(written, (list, tuple, set))
        else frozenset()))


def clear(token: contextvars.Token | None) -> None:
    if token is not None:
        _ATTEMPT.reset(token)


def current() -> Attempt | None:
    return _ATTEMPT.get()


def task_code() -> str:
    """The ``task_instance_id`` for a usage row written from this context; empty when there is none.

    Empty is the truthful answer, not a gap: a call made by a person running one agent, or by a
    pipeline step no manifest declares, belongs to no task instance and must not borrow one.
    """
    attempt = _ATTEMPT.get()
    return attempt.code if attempt is not None else ""


def _declared(attempt: Attempt, ceiling: str) -> bool:
    """Whether the manifest document wrote a rule for this ceiling.

    A payload compiled without the ``declared`` marker is read the weaker way -- a positive number is a
    rule -- so enforcement cannot vanish merely because a row is older than this module. What it never
    does is treat an absent marker as licence to ignore a zero the document named.
    """
    if attempt.declared:
        return ceiling in attempt.declared
    try:
        return float(attempt.ceilings.get(ceiling) or 0) > 0
    except (TypeError, ValueError):
        return False


def _limit(attempt: Attempt, ceiling: str) -> int | None:
    """The count this task may reach, or ``None`` when the document set no rule for it.

    ``0`` is a rule that forbids the call outright; a negative or unusable number is not a rule, and the
    manifest's own validation is what reports such a field to whoever wrote it. A mis-declared number
    must not be guessed at here, because enforcement that guesses is enforcement that can be evaded by
    writing the mistake on purpose.
    """
    if not _declared(attempt, ceiling):
        return None
    try:
        number = float(attempt.ceilings.get(ceiling) or 0)
    except (TypeError, ValueError):
        return None
    return int(number) if number >= 0 else None


def _totals(session: Session | None, attempt: Attempt) -> dict[str, int | float]:
    """What this task has used, read fresh from its row.

    Read rather than remembered, because the point of a ceiling is to hold across the threads one
    handler fans out into -- a total kept in the context would be per-thread and would under-count.
    ``unwritten`` is added on top: a session-less gateway is a real worker-thread case in
    ``providers/http.py``, and work it dispatched has to count for the rest of this step even though
    the row could not be touched from there. ``{}`` means the row is gone (a deleted project), which
    leaves nothing to enforce against and nothing to charge.
    """
    totals: dict[str, int | float] = {column: 0 for column in USAGE_COLUMNS.values()}
    totals["actual_cost_inr"] = 0.0
    if session is not None:
        found = session.execute(
            select(
                models.ResearchTask.actual_model_calls,
                models.ResearchTask.actual_input_tokens,
                models.ResearchTask.actual_output_tokens,
                models.ResearchTask.actual_external_requests,
                models.ResearchTask.actual_cost_inr,
            ).where(models.ResearchTask.id == attempt.row_id,
                    models.ResearchTask.project_id == attempt.project_id)
        ).first()
        if found is None:
            return {}
        for column, value in zip(
                ("actual_model_calls", "actual_input_tokens", "actual_output_tokens",
                 "actual_external_requests", "actual_cost_inr"), found):
            totals[column] = value
    for column, delta in attempt.unwritten.items():
        if delta:
            totals[column] = int(totals[column]) + int(delta)
    totals["actual_cost_inr"] = float(totals["actual_cost_inr"] or 0.0)
    return totals


def _breached(ceilings: tuple[str, ...], session: Session | None,
              attempt: Attempt) -> dict[str, Any] | None:
    """The first declared ceiling this task has reached, with the numbers that say so."""
    totals = _totals(session, attempt)
    if not totals:
        return None
    for ceiling in ceilings:
        limit = _limit(attempt, ceiling)
        if limit is None:
            continue
        column = USAGE_COLUMNS[ceiling]
        reached = int(totals.get(column) or 0)
        if reached >= limit:
            breach = {
                "ceiling": ceiling, "limit": limit, "used": reached,
                "detail": f"{ceiling} ({_LABELS.get(ceiling, ceiling)}): "
                          f"{reached} of {limit} declared used",
            }
            attempt.refusals.append({"task_id": attempt.code, **breach})
            return breach
    return None


def how_to_clear(ceiling: str) -> str:
    """The advice attached to a refusal for one ceiling, in the manifest's own field names."""
    return _HOW_TO_CLEAR.get(ceiling, "the manifest declares this ceiling")


def _sentence(breach: dict[str, Any]) -> str:
    """The refusal as the platform states it: which ceiling, how full, and what would clear it."""
    ceiling = str(breach["ceiling"])
    return (f"task {task_code() or 'unknown'} has reached its declared {ceiling} "
            f"({breach['used']} of {breach['limit']}): nothing was sent. To clear it, "
            f"{how_to_clear(ceiling)}")


def model_call_refusal(session: Session | None) -> str:
    """Why the next model call may not be made, or ``""`` when it may."""
    attempt = _ATTEMPT.get()
    if attempt is None:
        return ""
    breach = _breached(MODEL_CALL_CEILINGS, session, attempt)
    return "" if breach is None else _sentence(breach)


def external_request_refusal(session: Session | None) -> str:
    """Why the next outbound request may not be made, or ``""`` when it may."""
    attempt = _ATTEMPT.get()
    if attempt is None:
        return ""
    breach = _breached(EXTERNAL_REQUEST_CEILINGS, session, attempt)
    return "" if breach is None else _sentence(breach)


def cost_rule() -> float | None:
    """The task's declared ``cost_limit`` in rupees, or ``None`` when it declares none.

    The ledger keeps the money arithmetic; this only says which number the document wrote. ``null``
    reads as ``None`` -- unset, not unlimited and not a ban -- so with paid APIs switched off the
    project's own controls are what refuse the call, which is the stricter answer and the document's.
    """
    attempt = _ATTEMPT.get()
    if attempt is None:
        return None
    value = attempt.ceilings.get("cost_limit")
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def note_cost_breach(*, limit: float, used: float) -> None:
    """Record that the ledger refused a call for this task's own money ceiling."""
    attempt = _ATTEMPT.get()
    if attempt is None:
        return
    attempt.refusals.append({
        "task_id": attempt.code, "ceiling": "cost_limit",
        "limit": round(float(limit), 4), "used": round(float(used), 4),
        "detail": f"cost_limit ({_LABELS['cost_limit']}): "
                  f"{used:,.4f} of {limit:,.4f} declared committed",
    })


def count_model_call(session: Session | None, *, input_tokens: int = 0,
                     output_tokens: int = 0) -> None:
    """One model call happened: add it, and the tokens it reported, to the task's totals."""
    attempt = _ATTEMPT.get()
    if attempt is None:
        return
    _add(session, attempt, actual_model_calls=1,
         actual_input_tokens=max(0, int(input_tokens or 0)),
         actual_output_tokens=max(0, int(output_tokens or 0)))


def count_external_request(session: Session | None) -> None:
    """One outbound request was dispatched: add it to the task's totals."""
    attempt = _ATTEMPT.get()
    if attempt is None:
        return
    _add(session, attempt, actual_external_requests=1)


def count_cost(session: Session | None, amount_inr: float, *,
               attributed_to: int | None = None) -> None:
    """Money was actually spent for this task; ``ResearchTask.actual_cost_inr`` is where it lands.

    ``attributed_to`` is the row the ledger stamp ended up on, and it has to be this attempt's row. A
    spend the ledger declined to attribute -- or attributed somewhere else, as it must when a task from
    another project is what happens to be installed -- is not this task's money, and raising a total for
    it would move cost onto a researcher who never authorized it.
    """
    attempt = _ATTEMPT.get()
    if attempt is None or attributed_to is None or int(attributed_to) != attempt.row_id:
        return
    amount = round(max(0.0, float(amount_inr or 0.0)), 6)
    if amount <= 0:
        return
    _add(session, attempt, actual_cost_inr=amount)


def _add(session: Session | None, attempt: Attempt, **increments: int | float) -> None:
    """``SET col = col + n`` for one task row, or the same numbers held for this step without one.

    A session-less gateway is deliberately not treated as a licence to skip the accounting: the usage
    deltas land on the attempt, where ``_totals`` adds them back into the next check and
    ``services/tasks.py`` writes them once the step's own session is available. Money is not buffered
    that way -- the ledger is its only writer and the ledger is never built without a session.
    """
    columns = {column: increments[column] for column in increments if column in COUNTER_COLUMNS}
    if not columns:
        return
    if session is None:
        for column, delta in columns.items():
            if column in attempt.unwritten:
                attempt.unwritten[column] += int(delta)
        return
    values = {column: getattr(models.ResearchTask, column) + delta
              for column, delta in columns.items()}
    session.execute(
        update(models.ResearchTask)
        .where(models.ResearchTask.id == attempt.row_id,
               models.ResearchTask.project_id == attempt.project_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )


def flush_pending(session: Session | None) -> None:
    """Write what a session-less door counted, using the step's own session.

    Called once at the step boundary by ``services/tasks.py``: a worker-thread gateway buffers its
    dispatches on the attempt because it must not touch the single-writer database from there, and the
    durable row is written by the code that owns the session. The buffer is emptied as it is applied so
    a value is never counted twice.
    """
    attempt = _ATTEMPT.get()
    if attempt is None or session is None:
        return
    pending = {column: delta for column, delta in attempt.unwritten.items() if delta}
    if not pending:
        return
    for column in pending:
        attempt.unwritten[column] = 0
    _add(session, attempt, **pending)


def refusals(*, consume: bool = False) -> list[dict[str, Any]]:
    """What the doors refused during this step, and the totals that made each refusal true.

    ``consume=True`` takes the list out of the attempt, which is what ``services/tasks.py`` does at
    the step boundary: the refusals belong to the attempt that made them, and a retried step must not
    inherit the previous attempt's verdict.
    """
    attempt = _ATTEMPT.get()
    if attempt is None:
        return []
    found = list(attempt.refusals)
    if consume:
        attempt.refusals.clear()
    return found


def view(session: Session | None) -> dict[str, Any]:
    """This task's declared ceilings beside what it has used, for a workbench row or a drill-down.

    Empty outside a declared task, and never a zero-filled stand-in: a reader shown ``0`` where
    nothing was declared would read "used none of its budget" about work that had no budget to use.
    """
    attempt = _ATTEMPT.get()
    if attempt is None:
        return {}
    totals = _totals(session, attempt)
    if not totals:
        return {}
    return {
        "task_id": attempt.code,
        "ceilings": {ceiling: _limit(attempt, ceiling)
                     for ceiling in EXTERNAL_REQUEST_CEILINGS + MODEL_CALL_CEILINGS},
        "cost_limit": None if (cap := cost_rule()) is None else round(cap, 4),
        "used": {column: int(totals.get(column) or 0) for column in USAGE_COLUMNS.values()},
        "actual_cost_inr": round(float(totals.get("actual_cost_inr") or 0.0), 4),
        "refused": len(attempt.refusals),
    }


__all__ = ["EXTERNAL_REQUEST_CEILINGS", "MODEL_CALL_CEILINGS", "PAYLOAD_KEY", "USAGE_COLUMNS",
           "Attempt", "clear", "count_cost", "count_external_request", "count_model_call", "cost_rule",
           "current", "external_request_refusal", "flush_pending", "how_to_clear", "install",
           "model_call_refusal", "note_cost_breach", "refusals", "task_code", "view"]
