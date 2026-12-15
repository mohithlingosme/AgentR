"""Timed jobs. Off by default, and the database — not a process — owns the schedule.

``LRP_ENABLE_SCHEDULER=false`` is the shipped value, so installing this platform starts no timer.
:func:`runner.run_due` can still be invoked by the CLI, the API or a Windows scheduled task the
operator created, which is the documented path when APScheduler is absent.

Nothing in this package can approve a gate, verify a claim, contact an editor or pay: a job runs as
``scheduler:<name>`` with actor kind ``SCHEDULER``, and the human-only checks downstream refuse that.
"""
from __future__ import annotations

from legalresearch.scheduler import runner

__all__ = ["runner"]
