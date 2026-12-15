"""Planning layer: topic discovery and the research protocol.

Both are deterministic services that the agents, the CLI and the HTTP API call, so a protocol and a
topic list mean the same thing wherever they are read from. Neither module marks anything verified:
a plan is a proposal until a named human approves it, and that rule is enforced in the functions
below rather than in prose.
"""
from __future__ import annotations

from legalresearch.planning import protocol, topics

__all__ = ["protocol", "topics"]
