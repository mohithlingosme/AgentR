"""Optimistic concurrency for writes that must not quietly replace someone else's decision.

Two researchers can open the same gate. Both see ``PENDING``, both sign, both commit — and the
project ends up carrying one name while the audit trail carries two. Nothing errors; the loser
simply never learns their signature was discarded. That is the shape this module exists to stop.

The fix is a *claim*: one ``UPDATE ... WHERE state IN (<expected>)`` whose row count tells the
caller whether it is the one that moved the row. SQLite picks the winner, so no version column,
no migration and no lock table is needed — the state the caller read is the version it names.

``StalePrecondition`` is what a route turns into ``409 stale_version``; the handler lives in
``api/app.py`` so every endpoint refuses a stale write with the same envelope.
"""
from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import update
from sqlalchemy.orm import Session


class StalePrecondition(Exception):
    """The row is not in the state the caller believed it was.

    ``expected`` is what the caller named (body field ``expected_state`` or an ``If-Match``
    header); ``actual`` is what the database holds. The distinction matters to the person on the
    other end of the screen: their click did not fail, it arrived late.
    """

    def __init__(self, *, resource: str, identity: Any, expected: str, actual: str,
                 detail: str = "", **extra: Any) -> None:
        self.resource = resource
        self.identity = identity
        self.expected = str(expected)
        self.actual = str(actual)
        self.detail = detail
        self.extra = extra
        super().__init__(detail or f"{resource} {identity} is {self.actual}, not {self.expected}")


class ApprovalExpired(StalePrecondition):
    """A gate whose expiry passed before a decision; the row has been moved to EXPIRED."""

    def __init__(self, *, approval_id: Any, expired_at: str = "") -> None:
        super().__init__(
            resource="approval", identity=approval_id, expected="PENDING", actual="EXPIRED",
            detail=(f"approval {approval_id} expired at {expired_at or 'an earlier time'}; "
                    "a fresh gate must be opened and decided by a named human"),
            expired_at=expired_at, approval_expired=True)


def check_state(actual: Any, expected: str, *, resource: str, identity: Any) -> None:
    """Raise ``StalePrecondition`` unless ``actual`` is the state the caller expected."""
    now = str(getattr(actual, "value", actual) or "")
    want = str(expected or "").strip().upper()
    if want and now != want:
        raise StalePrecondition(resource=resource, identity=identity, expected=want, actual=now)


def claim_state(session: Session, row: Any, *, field: str, from_states: Iterable[Any],
                values: dict[str, Any]) -> bool:
    """Write ``values`` only while ``row.field`` is still one of ``from_states``.

    Returns whether this caller moved it. A ``False`` leaves the row untouched — nothing in
    ``values`` is applied — and refreshes the in-memory copy so the caller reports the state that
    won instead of the one it hoped for.
    """
    model = type(row)
    guard = getattr(model, field).in_(list(from_states))
    result = session.execute(
        update(model)
        .where(getattr(model, "id") == getattr(row, "id"), guard)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    won = int(getattr(result, "rowcount", 0) or 0) == 1
    if not won:
        session.refresh(row)
    return won
