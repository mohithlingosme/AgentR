"""Canonical actor identity and human-only signature rules.

The platform has no identity provider: an actor name arrives in a request field or header and the
kind (``USER`` / ``AGENT`` / ``SYSTEM``) is a declaration. This module turns that untrusted claim
into one canonical ``(name, kind)`` pair so the API boundary and the service layer classify the
same caller the same way, and so a configured local operator name can be enforced as the single
person allowed to sign.

Rules, restrictive by default:

* a missing, blank or control-character name is an unnamed caller and is always ``AGENT``;
* names are canonicalised (trimmed, inner whitespace collapsed) before comparison or storage;
* a machine-shaped name (``agent-7``, ``scheduler``, ``s07-discovery`` ...) is ``AGENT`` no matter
  what kind the caller claims;
* a declared kind outside ``ACTOR_KINDS`` is a machine claim, never a human typo;
* when ``operator_name`` is configured, only that person (case- and whitespace-insensitive) is
  ``USER``; anyone else claiming to be human is treated as ``AGENT``.

Pure domain: no database, HTTP or settings import.
"""
from __future__ import annotations

import re
import unicodedata

USER = "USER"
AGENT = "AGENT"
SYSTEM = "SYSTEM"
ACTOR_KINDS = (USER, AGENT, SYSTEM)

#: Unambiguous machine role words plus ``s\d``/``c\d`` step ids. Matched case-insensitively at the
#: start of the name; a role word may carry a separator-delimited suffix ("api-client", "worker.2").
MACHINE_ACTOR_RE = re.compile(
    r"^(agent|ai|bot|system|automation|automated|pipeline|workflow|scheduler|cron|chatgpt|"
    r"legalresearch|backend|daemon|worker|script|tool|api|openai|anthropic|llm|gpt|claude)"
    r"(?:[-_./:#][0-9a-z_-]+)*$|[sc]\d{1,2}[-_].*$",
    re.IGNORECASE,
)

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")
MAX_NAME_LENGTH = 120


def canonical_actor_name(value: object) -> str:
    """A trimmed, whitespace-collapsed actor name; blank when the input has control/format chars."""
    text = str(value or "")
    if _CONTROL_RE.search(text) or any(unicodedata.category(ch) == "Cf" for ch in text):
        return ""
    text = _SPACE_RE.sub(" ", text).strip()
    return text[:MAX_NAME_LENGTH]


def same_actor_name(left: object, right: object) -> bool:
    """Compare two names after canonicalisation, case-insensitively."""
    a = canonical_actor_name(left)
    b = canonical_actor_name(right)
    return bool(a) and bool(b) and a.casefold() == b.casefold()


def is_machine_actor_name(name: object) -> bool:
    canonical = canonical_actor_name(name)
    return bool(canonical) and bool(MACHINE_ACTOR_RE.match(canonical))


def is_human_actor_name(name: object, *, operator_name: str = "") -> bool:
    canonical = canonical_actor_name(name)
    if not canonical or is_machine_actor_name(canonical):
        return False
    operator = canonical_actor_name(operator_name)
    if operator and canonical.casefold() != operator.casefold():
        return False
    return True


def classify_actor(
    actor: object = "",
    declared_kind: object = "",
    operator_name: str = "",
) -> tuple[str, str]:
    """Return the canonical ``(name, kind)`` for an untrusted actor claim."""
    name = canonical_actor_name(actor)
    if not name:
        return "", AGENT
    declared = str(declared_kind or "").strip().upper()
    machine_named = bool(MACHINE_ACTOR_RE.match(name))
    if declared and declared not in ACTOR_KINDS:
        return name, AGENT
    if machine_named:
        return name, declared if declared in (AGENT, SYSTEM) else AGENT
    operator = canonical_actor_name(operator_name)
    if operator and name.casefold() != operator.casefold():
        return name, declared if declared in (AGENT, SYSTEM) else AGENT
    if declared in ACTOR_KINDS:
        return name, declared
    return name, USER
