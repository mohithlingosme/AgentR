"""Legal research services: statutes, cases, comparators.

Split by the kind of authority, because the honesty rules differ per source. Statutes are
text to be quoted and dated; cases need a source URL and a reading of ratio versus obiter;
comparators need a justification for being in the comparison at all.

All three modules write rows that leave as `NOT_VERIFIED`. Verification is a human action,
recorded through `evidence.ledger`, never here.
"""
from __future__ import annotations

from legalresearch.legal import cases, comparative, statutes

__all__ = ["statutes", "cases", "comparative"]
