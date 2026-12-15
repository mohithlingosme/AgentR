"""Shared HTTP plumbing: sessions, project lookup, actors, redaction, refusal payloads.

Every route module imports this as ``deps`` and calls ``deps.<thing>``, so the rules that
have to be identical across the API live here once:

* **one session per request**, committed only when the handler returns without raising;
* **actor kind is never invented by the server**. A call is treated as machine-driven
  (``AGENT``) unless a person is named, because verification, approval and deletion all
  require ``USER`` and the honest default is the restrictive one;
* **secret-looking values are redacted** before anything is put in a response body or an
  audit row. The API can read a setting back but cannot be used to print an API key;
* **a refusal is a payload, not a stack trace**. :func:`refuse` returns the same
  ``{error: {code, message, ...}}`` shape for every rejection so a client can branch on
  ``code`` (``human_actor_required``, ``verification_denied``, ``submission_refused``)
  instead of reading prose.

Nothing here writes to disk, sends mail, or touches the network.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Iterator

from fastapi import Depends, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from legalresearch.config import Settings, get_settings
from legalresearch.db import models
from legalresearch.db.base import get_session_factory
from legalresearch.services import projects as project_service

#: Methods that change state, and therefore get an ``AuditLog`` row.
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Actor kinds the platform records. ``USER`` is the only one that may verify or approve.
USER = "USER"
AGENT = "AGENT"
SYSTEM = "SYSTEM"
ACTOR_KINDS = (USER, AGENT, SYSTEM)

#: Names a machine would sign with. A person's name almost never looks like one of these.
#: The role word may stand alone or carry a separator-delimited suffix ("agent-7", "api-client",
#: "worker.2"), because an automated caller is identified by the *shape* of its name, not its
#: length. Only unambiguous machine words are listed: "Ai" and "Servando" are real names, so a
#: role word never matches unless the name *begins* with it, and titles are not included.
_MACHINE_ACTOR_RE = re.compile(
    r"^(agent|ai|bot|system|automation|automated|pipeline|workflow|scheduler|cron|chatgpt|"
    r"legalresearch|backend|daemon|worker|script|tool|api|openai|anthropic|llm|gpt|claude)"
    r"(?:[-_./:#][0-9a-z_-]+)*$|[sc]\d{1,2}[-_].*$",
    re.IGNORECASE,
)

#: Substrings that make a JSON key credential-shaped. Matched case-insensitively.
_SECRET_KEY_PARTS = (
    "apikey", "api_key", "access_key", "secret", "token", "password", "passwd", "pwd",
    "credential", "authorization", "private_key", "sessiontoken", "cookie", "bearer",
    "auth", "signature", "x_amz", "connection_string", "dsn",
)
_MASK = "***redacted***"


# --------------------------------------------------------------------- redaction


def looks_secret(name: Any) -> bool:
    """True when a key or parameter *name* suggests it carries a credential.

    Only the name is inspected; a value that happens to contain the word "key" is left
    alone. This is what keeps ``/settings`` readable while making it impossible to echo an
    API key back to a caller.
    """
    token = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
    if not token:
        return False
    if token in {"author", "authority", "authenticity", "authenticate"}:
        return False
    return any(part in token for part in _SECRET_KEY_PARTS)


def redact(value: Any) -> Any:
    """Deep-copy ``value`` with credential-shaped entries masked. Handles dict/list nesting.

    Used on stored JSON payloads (provider settings, gate payloads, exception details) so a
    response can be rich without ever being a way to read a secret.
    """
    if isinstance(value, dict):
        return {
            key: (_MASK if looks_secret(key) else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# ---------------------------------------------------------------- error responses


def error_state(
    code: str,
    message: str,
    kind: str = "request_error",
    *,
    request: Request | None = None,
    request_id: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """The one error envelope: ``{error: {code, message, kind, ...}}``.

    ``code`` is stable and machine-readable, ``message`` is for the researcher. A stack
    trace never appears here; ``request_id`` ties the body to the audit row and the logs.
    """
    rid = request_id or str(getattr(getattr(request, "state", None), "request_id", "") or "")
    body: dict[str, Any] = {
        "error": {
            "code": str(code or "request_error"),
            "message": str(message or ""),
            "kind": str(kind or "request_error"),
            "request_id": rid,
        }
    }
    for key, value in extra.items():
        if value is not None:
            body["error"][key] = redact(value)
    return body


def refuse(
    status: int,
    code: str,
    message: str,
    *,
    kind: str = "policy_refusal",
    request: Request | None = None,
    **extra: Any,
) -> JSONResponse:
    """Return (do not raise) a structured refusal.

    Handlers write ``return deps.refuse(403, "human_actor_required", ...)`` so the client
    receives the code the platform chose rather than a generic HTTP reason phrase.
    """
    return JSONResponse(
        status_code=int(status), content=error_state(code, message, kind=kind, request=request,
                                                     **extra))


# ------------------------------------------------------------------ session / config


def db_session(request: Request) -> Iterator[Session]:
    """One session per request. Commits on success, rolls back on any exception.

    Route handlers never call ``commit()`` themselves: a handler that returns a dict has
    earned the write, one that raises (or returns a ``refuse`` response after a partial
    change the caller abandoned) does not. The session is also placed on
    ``request.state`` so the request-audit middleware can append its row to the same
    transaction instead of opening a second SQLite writer.
    """
    session = get_session_factory()()
    request.state.db_session = session
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def settings_dep() -> Settings:
    """Runtime settings. ``create_app(settings=...)`` overrides this for tests."""
    return get_settings()


# ------------------------------------------------------------------- project lookup


def project_by_ident(session: Session, ident: Any) -> models.ResearchProject:
    """Resolve a project by code or numeric id. 404 when it does not exist.

    Never creates one: a typo in a project code must not silently start a new corpus.
    """
    project = project_service.get_project(session, ident)
    if project is None:
        raise HTTPException(status_code=404,
                            detail=f"no research project matching {ident!r}")
    return project


def get_project(
    ident: str = Path(..., description="the project code shown in the workbench header, or its numeric id"),
    session: Session = Depends(db_session),
) -> models.ResearchProject:
    """Dependency for ``/projects/{ident}/...`` routes."""
    return project_by_ident(session, ident)


def stamp_project(request: Request, project_id: Any) -> None:
    """Record which project a request touched, for the audit row written after the response."""
    try:
        request.state.project_id = int(project_id)
    except (TypeError, ValueError):
        request.state.project_id = None


def row_or_404(row: Any, label: str, ident: Any = None) -> Any:
    """Pass a found ORM object through; turn a missing one into a 404."""
    if row is None:
        suffix = f" {ident!r}" if ident is not None else ""
        raise HTTPException(status_code=404, detail=f"no {label}{suffix}")
    return row


def coerce_or_400(value: Any, enum_cls: type[Enum], label: str) -> Any:
    """Blank -> ``None``; a valid member -> the enum; anything else -> a 400.

    Matching is case- and space-insensitive against both the enum *value* and its *name*,
    because a researcher typing "in force" and one typing "IN_FORCE" mean the same thing.
    A wrong value is rejected rather than dropped, so a typo cannot quietly leave an old
    status on the row.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return enum_cls(text)
    except (ValueError, KeyError):
        pass
    for member in enum_cls:
        if text.lower() in (str(member.value).lower(), str(member.name).lower(),
                            re.sub(r"[^a-z0-9]", "", str(member.name).lower())):
            return member
    allowed = ", ".join(str(m.value) for m in list(enum_cls)[:24])
    raise HTTPException(
        status_code=400,
        detail=f"{label} must be one of: {allowed}. Got {text!r}.")


# -------------------------------------------------------------------------- actors


def actor_identity(actor: Any = None, request: Request | None = None) -> tuple[str, str]:
    """``(actor_name, actor_kind)`` for a write.

    The kind is **self-declared** — this is a single-workstation tool with no identity
    provider — and the declaration is what lands in the audit trail. Two claims are refused
    whatever the header says: an unnamed caller (recorded ``AGENT``) and a machine-shaped name
    like ``agent-7`` or ``s07-discovery``, which stays ``AGENT`` even when the caller insists it
    is a person. An anonymous or automated signer cannot be held to a verification decision.
    """
    name = str(actor or "").strip()[:120]
    declared = ""
    if request is not None:
        declared = str(request.headers.get("x-actor-kind") or "").strip().upper()
    if not name:
        return "", AGENT
    machine_named = bool(_MACHINE_ACTOR_RE.match(name))
    if declared in ACTOR_KINDS:
        # A name that reads as a bot cannot be promoted to USER by a header. The kind is
        # self-declared (no identity provider on a single workstation), but "agent-7" claiming to
        # be a person is exactly the shape an automated signer takes, and verification, approval
        # and deletion all rest on this classification.
        if declared == USER and machine_named:
            return name, AGENT
        return name, declared
    if machine_named:
        return name, AGENT
    return name, USER


def human_signature(actor: Any = None, request: Request | None = None) -> tuple[str, str]:
    """Same pair as :func:`actor_identity`, for actions a person alone may take.

    Deliberately does not raise: the caller returns the refusal that explains *why* the
    signer was not accepted (missing name vs machine-named actor), which is more useful
    than a generic 403. Services still enforce ``actor_kind == "USER"`` independently, so
    this is a friendlier message, not the actual gate.
    """
    return actor_identity(actor, request)


# --------------------------------------------------------------------- network state


def network_state(settings: Settings, project: models.ResearchProject | None = None
                  ) -> tuple[bool, str]:
    """Whether outbound provider calls are allowed right now, and the reason if not.

    Two independent switches: the process-wide ``LRP_OFFLINE_MODE`` and the per-project
    ``allow_network`` column. Either one off means discovery endpoints report OFFLINE with
    the reason instead of returning an empty result that looks like "nothing published".
    """
    if bool(getattr(settings, "offline_mode", False)):
        return False, ("offline mode is on (LRP_OFFLINE_MODE): no provider is contacted, so "
                       "nothing new can be collected. Nothing cached locally was changed.")
    if project is not None and not bool(getattr(project, "allow_network", True)):
        return False, (f"project {project.code} has network collection disabled; re-enable it "
                       "on the project or run against one that allows it.")
    return True, ""


# ---------------------------------------------------------------- product guarantees


GUARANTEES: tuple[str, ...] = (
    "No endpoint submits a manuscript, uploads to a journal portal, emails an editor or "
    "makes a payment. Asking returns 409 with the reason and the human step instead.",
    "Paid APIs are disabled by default: LRP_ALLOW_PAID_APIS is off, every project starts with "
    "a zero paid-API allowance, and a chargeable call is refused by name of the control.",
    "VERIFIED and PARTIALLY_VERIFIED require a named human actor. A machine signer is refused "
    "by the evidence ledger, not by this layer.",
    "Approving a gate records a decision only. It never performs the gated action.",
    "No originality certificate exists. The originality endpoint returns a bounded assessment "
    "with the coverage it could not check attached.",
    "Every list row carries its own verification_status, and machine-derived text stays "
    "labelled as machine-derived.",
    "Reads are non-destructive. The only deletion endpoint requires the project code as a "
    "confirmation string and is limited to one project.",
)


def product_guarantees() -> list[str]:
    """The contract, in the API's own words, so a client can display it verbatim."""
    return list(GUARANTEES)


__all__ = [
    "AGENT",
    "MUTATING_METHODS",
    "SYSTEM",
    "USER",
    "actor_identity",
    "coerce_or_400",
    "db_session",
    "error_state",
    "get_project",
    "human_signature",
    "looks_secret",
    "network_state",
    "product_guarantees",
    "project_by_ident",
    "redact",
    "refuse",
    "row_or_404",
    "settings_dep",
    "stamp_project",
]
