"""Call-for-papers discovery, extraction, monitoring and fit scoring.

The subsystem is deliberately split so each claim is checkable:

* :mod:`.feeds` reads RSS/Atom and index-page links;
* :mod:`.extract` turns one official page into fields, each with the sentence it came from;
* :mod:`.service` fetches through the shared polite gateway, stores and de-duplicates rows, and
  monitors watches;
* :mod:`.matching` computes the deterministic fit score.

Nothing here approves a call, contacts an organiser, or treats availability as legitimacy.
"""
from __future__ import annotations

__all__ = ["extract", "feeds", "matching", "service"]
