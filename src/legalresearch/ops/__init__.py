"""Local operations: backup, restore, diagnostics, storage, recovery and project portability.

Nothing in this package contacts a provider. A backup is written with SQLite's own online backup
API, never by copying a database file that a writer may be in the middle of changing. Restores and
cleanups are guarded by a typed confirmation at every entry point and never delete research rows.
"""
from __future__ import annotations

from legalresearch.ops import backup, diagnostics, export_project, logsetup, recovery, storage  # noqa: F401

__all__ = ["backup", "diagnostics", "export_project", "logsetup", "recovery", "storage"]
