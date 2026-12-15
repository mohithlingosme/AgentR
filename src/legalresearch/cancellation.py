"""Cooperative cancellation checked between outbound calls (WP3.6).

Cancelling a run sets its stored status; a handler already inside a network loop cannot be
interrupted, so the flow worker installs a cheap check here and every gateway asks it before
the next call. A call that was already in flight finishes; the one after it does not start.
"""
from __future__ import annotations

import contextvars
from typing import Callable

_Check = Callable[[], str | None]
_CHECK: contextvars.ContextVar[_Check | None] = contextvars.ContextVar(
    "lr_cancel_check", default=None)


class RequestCancelled(RuntimeError):
    """The enclosing run was cancelled; stop before the next network or model call."""


def install(check: _Check) -> contextvars.Token:
    return _CHECK.set(check)


def remove(token: contextvars.Token) -> None:
    _CHECK.reset(token)


def checkpoint() -> None:
    check = _CHECK.get()
    if check is None:
        return
    reason = check()
    if reason:
        raise RequestCancelled(reason)
