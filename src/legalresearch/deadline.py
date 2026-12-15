"""Step deadline carried to every outbound call (WP4.1).

A Python thread cannot be pre-empted mid-handler, so the engine sets a fixed budget before
the handler runs and this module lets each network or model call ask how much of it is
left. A call is never given more wait time than the step has remaining, and once the budget
is gone the next call refuses to start. The handler unwinds with a ``TimeoutError``, which
the engine records against the task and retries under the task's attempt budget, instead of
the worker sitting in a socket read past its deadline.
"""
from __future__ import annotations

import contextvars
import time

_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "lr_step_deadline", default=None)


def begin(seconds: float) -> contextvars.Token:
    """Start a budget of ``seconds`` for the current execution context."""
    return _DEADLINE.set(time.monotonic() + max(0.0, float(seconds)))


def clear(token: contextvars.Token) -> None:
    _DEADLINE.reset(token)


def remaining(default: float) -> float:
    """Clamp an outbound call timeout to what is left of the step budget.

    Outside a step (or when the caller already asked for a smaller timeout) this returns
    ``default`` unchanged.
    """
    cap = _DEADLINE.get()
    if cap is None:
        return default
    left = cap - time.monotonic()
    if left <= 0:
        raise TimeoutError("the step deadline expired before this call was made")
    return min(float(default), left)
