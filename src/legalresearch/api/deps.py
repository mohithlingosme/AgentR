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
from contextvars import ContextVar
from enum import Enum
from typing import Any, Iterator, Sequence

from fastapi import Depends, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from legalresearch.config import Settings, get_settings
from legalresearch.db import models
from legalresearch.db.base import get_session_factory
from legalresearch.domain import identity as actor_rules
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
_MACHINE_ACTOR_RE = actor_rules.MACHINE_ACTOR_RE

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


#: The id of the request being served, set once by the middleware.
#:
#: A refusal should always be traceable to the audit row and the log line, but most handlers call
#: :func:`refuse` without threading the `Request` through — 133 of the 166 refusal sites. Requiring
#: the argument at every one of them would be a large diff for no extra safety, so the id is carried
#: in the context instead and read here as a fallback.
_current_request_id: ContextVar[str] = ContextVar("lrp_request_id", default="")


def begin_request(request_id: str) -> None:
    """Record the id for the duration of this request."""
    _current_request_id.set(str(request_id or ""))


def current_request_id() -> str:
    return _current_request_id.get()


# ------------------------------------------------------------- rejected input


class RejectedValue(ValueError):
    """A caller named something outside a closed vocabulary — a status, a stage, a gate.

    It subclasses :class:`ValueError` so the existing handler answers 400 for it wherever a service
    raises one, and the route layer adds the part a service cannot know: **which field** and **what
    was allowed**. A researcher who types ``IN_FORCE`` as ``in forvce`` gets the list back rather
    than a sentence saying the request was bad, and a client can render the choices without parsing
    prose.

    Nothing about a rejected value is a policy refusal: the platform is not saying no to the action,
    it is saying the request never identified one.
    """

    def __init__(self, field: str, value: Any, allowed: list[str], message: str = "") -> None:
        self.field = str(field or "value")
        self.value = str(value if value is not None else "")
        self.allowed = [str(item) for item in allowed]
        self.message = message or (
            f"{self.field} must be one of: {', '.join(self.allowed)}. Got {self.value!r}.")
        super().__init__(self.message)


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
    rid = (request_id
           or str(getattr(getattr(request, "state", None), "request_id", "") or "")
           or current_request_id())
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


# --------------------------------------------------------------- write preconditions


def if_match(request: Request | None) -> str:
    """The precondition carried in the ``If-Match`` header, with its ETag quotes removed.

    ``*`` means "whatever is there now", which is the same as naming nothing. Every route that
    accepts a versioned write reads the header through this function so the two spellings —
    ``If-Match: "PENDING"`` and ``{"expected_state": "PENDING"}`` — mean the same thing.
    """
    raw = str(request.headers.get("if-match") or "").strip() if request is not None else ""
    if not raw:
        return ""
    text = raw.strip('"').strip()
    return "" if text == "*" else text


def version_precondition(
    request: Request | None,
    *candidates: Any,
    enum_cls: type[Enum] | None = None,
    allowed: Sequence[str] | None = None,
    field: str = "expected_state",
) -> str:
    """The single canonical string a route compares a row against, or ``""`` for "no precondition".

    One function so every versioned write treats its two spellings identically: the body field
    (``expected_state``, ``expected_status``, ``expected_verdict``) wins, and ``If-Match`` is the
    header form of the same claim. A blank or ``*`` names nothing, which is what a client that
    never read the version sends.

    The value is checked against the field's own vocabulary before it is returned. That is the
    difference between the two refusals a stale write can be: a precondition that is misspelled
    could never have matched anything, so it is a 400 that lists the members, while a
    well-formed one that no longer holds is a 409 that says what the row became. Returning the
    canonical member value keeps that comparison honest — a caller that sends ``not verified``
    means ``NOT_VERIFIED`` and reads back as it.
    """
    text = ""
    for value in candidates:
        text = str(value or "").strip()
        if text:
            break
    if not text:
        text = if_match(request)
    if not text:
        return ""
    if enum_cls is not None:
        return str(coerce_or_400(text, enum_cls, field).value)
    if allowed is not None:
        members = [str(a) for a in allowed]
        key = text.upper().replace(" ", "_").replace("-", "_")
        if key not in {m.upper() for m in members}:
            raise RejectedValue(field, text, members)
        return key
    return text.upper()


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
    raise RejectedValue(label, text, [str(member.value) for member in enum_cls])


# -------------------------------------------------------------------------- actors


def _configured_operator_name(request: Request | None) -> str:
    """The operator name pinned for this app instance, when one is configured."""
    state = getattr(getattr(request, "app", None), "state", None)
    settings = getattr(state, "settings", None)
    if settings is None:
        try:
            settings = get_settings()
        except Exception:
            settings = None
    return str(getattr(settings, "operator_name", "") or "")


def actor_identity(actor: Any = None, request: Request | None = None) -> tuple[str, str]:
    """``(actor_name, actor_kind)`` for a write.

    The kind is **self-declared** — this is a single-workstation tool with no identity
    provider — and the declaration is what lands in the audit trail. Three claims are refused
    whatever the header says: an unnamed or control-character caller (recorded ``AGENT``), a
    machine-shaped name like ``agent-7`` or ``s07-discovery``, which stays ``AGENT`` even when the
    caller insists it is a person, and a kind that is not one of ``ACTOR_KINDS``. When an operator
    name is configured (``LRP_OPERATOR_NAME``), only that person is treated as ``USER``; any other
    name claiming to be human is an unauthenticated claim and stays ``AGENT``. An anonymous or
    automated signer cannot be held to a verification decision.
    """
    name = str(actor or "")
    declared = ""
    if request is not None:
        declared = str(request.headers.get("x-actor-kind") or "")
    return actor_rules.classify_actor(
        name, declared, operator_name=_configured_operator_name(request))


def actor_name_is_human(name: Any, request: Request | None = None) -> bool:
    """True only when ``name`` is a canonical human name under the configured operator policy."""
    return actor_rules.is_human_actor_name(
        name, operator_name=_configured_operator_name(request))


def same_actor(left: Any, right: Any) -> bool:
    """Case- and whitespace-insensitive comparison of two canonical actor names."""
    return actor_rules.same_actor_name(left, right)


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
    "RejectedValue",
    "SYSTEM",
    "USER",
    "actor_identity",
    "coerce_or_400",
    "db_session",
    "error_state",
    "get_project",
    "human_signature",
    "if_match",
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
