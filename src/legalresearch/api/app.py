"""The LexResearch AI HTTP backend: ``create_app`` plus a module-level ``app`` for uvicorn.

Run it with::

    uvicorn legalresearch.api.app:app --port 8030

What this module owns:

* the ``/api/v1`` surface (one router per area, mounted from :mod:`legalresearch.api.routes`);
* a lifespan that only *creates* schema — ``init_schema`` never drops anything;
* a request audit middleware that writes one ``AuditLog`` row per mutating call
  (method, path, project, actor, status, duration_ms). Paths are stored, never raw query
  strings that could carry a key;
* one structured error state for every failure, so a client never parses a stack trace;
* optional API-key gating (``LRP_API_REQUIRE_KEY``) — the key itself only ever comes from
  the environment and is never echoed back.

CORS is **off by default**: this is a single-workstation research tool, so cross-origin
access is something an operator opts into with ``create_app(cors_origins=[...])``.
"""
from __future__ import annotations

import logging
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Sequence

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from legalresearch import __version__
from legalresearch.api.deps import (
    MUTATING_METHODS, RejectedValue, actor_identity, begin_request, error_state, looks_secret,
    redact, settings_dep,
)
from legalresearch.api.routes import ALL_ROUTERS
from legalresearch.config import (
    PROJECT_ROOT, Settings, activate_settings, effective_bind, get_settings,
)
from legalresearch.db import models
from legalresearch.source_access.sarrie import RightsRefused
from legalresearch.db.base import get_session_factory
from legalresearch.services import projects as project_service
from legalresearch.services import versioning

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"

DESCRIPTION = """
HTTP backend for the LexResearch AI legal-research platform.

**Product guarantees, restated because they are the API's contract:**

* No endpoint submits a manuscript, uploads to a journal portal, or emails an editor.
  Asking for any of that returns `409` with the reason.
* No endpoint pays. The global paid-API switch is off by default, the per-project paid
  budget is zero by default, and a chargeable write is refused with the name of the
  control that blocked it. The only cost write allowed is a human-declared amount.
* Nothing is verified silently. `VERIFIED` / `PARTIALLY_VERIFIED` on a claim or a source
  requires a named human actor and goes through the evidence ledger, which refuses an
  automated signer with `403`.
* Approving a gate records a decision. It never performs the gated act.
* No originality certificate is issued: the originality endpoint returns a bounded,
  calibrated assessment with its search limitations attached.
* Every list row carries its own `verification_status`, and a `source_url` wherever the
  stored row has one. Machine-derived text stays labelled as machine-derived.
""".strip()


# --------------------------------------------------------------------- schema setup

def ensure_schema() -> dict:
    """Create tables/indexes/FTS mirrors if absent. Idempotent, never destructive.

    ``init_schema`` builds what is missing at table level; ``migrations.repair`` adds a column an
    older database lacks, which is otherwise a crash on the first write. Both are additive, so a
    startup against a database holding real research cannot lose it. The ledger itself is only
    written by ``legalresearch migrate``, so starting the API never rewrites history.
    """
    try:
        from legalresearch.db.base import init_schema
        from legalresearch.db.migrations import repair

        report = dict(init_schema())
        try:
            report["repair"] = repair()
        except Exception as exc:  # pragma: no cover - drift must not block startup
            log.exception("schema drift repair failed")
            report["repair"] = {"error": f"{type(exc).__name__}: {exc}"}
        return report
    except Exception as exc:  # pragma: no cover - a broken DB must still report honestly
        log.exception("schema initialisation failed")
        return {"tables_created": [], "table_count": 0, "fts_enabled": False,
                "dialect": "unknown", "error": f"{type(exc).__name__}: {exc}"}


def db_reachable() -> dict:
    """``SELECT 1`` through the live engine — the honest answer for /health."""
    try:
        with get_session_factory().bind.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"ok": True, "dialect": conn.engine.dialect.name if conn else ""}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ------------------------------------------------------------------------ web client

def resolve_web_dir(raw: object) -> Path | None:
    """The built SPA directory, if one is configured and actually holds an index page."""
    text_value = str(raw or "").strip()
    if not text_value:
        return None
    path = Path(text_value)
    if not path.is_absolute():
        path = (PROJECT_ROOT / path).resolve()
    return path if (path / "index.html").is_file() else None


def mount_web_client(app: FastAPI, settings: Settings) -> Path | None:
    """Serve ``frontend/dist`` from this process so the workstation runs on a single origin.

    Registered after the API routers, so ``/api/v1``, ``/docs`` and ``/openapi.json`` keep answering
    as they do. Files are resolved inside the configured directory only — a path that escapes it gets
    the SPA shell, never the file. With ``LRP_WEB_DIR`` unset nothing is mounted and the service stays
    pure JSON.
    """
    root = resolve_web_dir(getattr(settings, "web_dir", ""))
    if root is None:
        return None

    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="web-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> Response:
        if full_path.startswith(("api/", "docs", "redoc", "openapi.json")) or full_path in {
            "api", "favicon.ico",
        }:
            return JSONResponse(status_code=404, content=error_state(
                "not_found", f"no API route at /{full_path}", kind="http_error",
                note="the web client is served from this process; the API lives under "
                     f"{API_PREFIX}"))
        candidate = (root / full_path).resolve() if full_path else root
        if candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        # Unmatched non-API paths are client-side routes: the SPA decides what is real.
        return FileResponse(root / "index.html")

    @app.get("/", include_in_schema=False)
    def web_client_root() -> FileResponse:
        """Once a client is mounted, the bare host is the app — the API index stays at /api/v1."""
        return FileResponse(root / "index.html")

    # Starlette matches in registration order and the JSON index already owns "/", so the handler
    # above is moved to the front. It is an exact-path route, so nothing else is affected.
    app.router.routes.insert(0, app.router.routes.pop())

    return root


# ------------------------------------------------------------------ request audit

def _resolve_project_id(session, request: Request) -> int | None:
    """Which project a call touched: what a dependency stamped, else the path."""
    stamped = getattr(request.state, "project_id", None)
    if stamped:
        try:
            return int(stamped)
        except (TypeError, ValueError):
            return None
    parts = [p for p in str(request.url.path).split("/") if p]
    if "projects" in parts and parts.index("projects") + 1 < len(parts):
        ident = parts[parts.index("projects") + 1]
        try:
            project = project_service.get_project(session, ident)
            return int(project.id) if project else None
        except Exception:
            return None
    return None


def _masked_query_keys(raw_query: str) -> str:
    """Parameter *names* only; a credential-shaped value is never written to the audit trail."""
    names = []
    for chunk in (raw_query or "").split("&"):
        if not chunk:
            continue
        key, sep, _value = chunk.partition("=")
        names.append(f"{key}={'***' if looks_secret(key) else 'set'}" if sep else key)
    return "&".join(names)


def write_request_audit(request: Request, status_code: int, duration_ms: int,
                        request_id: str, actor: str, actor_kind: str,
                        session=None) -> None:
    """One append-only audit row per mutating call. Never raises into the response.

    When ``session`` is the request's own session, the row is added inside a savepoint and
    left uncommitted: the route's dependency commits it with the work it describes, or rolls
    it back with a refused write. Opening a second SQLite connection here would wait on the
    first connection's write lock while the response is still being assembled.
    """
    if session is not None:
        if _write_audit_once(request, status_code, duration_ms, request_id, actor, actor_kind,
                             session=session, commit=False):
            return
        log.warning("request audit could not be attached for %s %s",
                    request.method, request.url.path)
        return
    for attempt in range(4):
        if _write_audit_once(request, status_code, duration_ms, request_id, actor, actor_kind):
            return
        time.sleep(0.12 * (2 ** attempt))
    log.warning("request audit could not be written for %s %s after retries",
                request.method, request.url.path)


async def _audit_request(request: Request, status_code: int, duration_ms: int, request_id: str,
                         actor: str, actor_kind: str) -> None:
    """Attach the audit row on the request's own session *in this task*, or off-loop otherwise.

    A request session must not be touched from a worker thread: the dependency teardown that
    commits it runs on the event loop, and two threads driving one SQLAlchemy ``Session`` is an
    ``IllegalStateChangeError`` waiting to happen. When no request session was exposed, the
    audit opens its own and is safe to run in the threadpool.
    """
    session = getattr(request.state, "db_session", None)
    if session is not None:
        write_request_audit(request, status_code, duration_ms, request_id, actor, actor_kind,
                            session=session)
        return
    await run_in_threadpool(write_request_audit, request, status_code, duration_ms, request_id,
                            actor, actor_kind)


def _write_audit_once(request: Request, status_code: int, duration_ms: int,
                      request_id: str, actor: str, actor_kind: str,
                      session=None, commit: bool = True) -> bool:
    own_session = session is None
    try:
        if own_session:
            session = get_session_factory()()
            # A request session was not exposed (an embedding app replaced the dependency).
            # Do not inherit the 20-second SQLite timeout while the route still owns the write
            # lock: retry briefly and log rather than delaying the response by minutes.
            session.execute(text("PRAGMA busy_timeout=300"))
        project_id = _resolve_project_id(session, request)
        if commit:
            row = project_service.audit(
                session,
                project_id,
                f"http.{request.method.lower()}",
                entity_type="api_request",
                entity_id=f"{request.method} {request.url.path}"[:64],
                after={
                    "method": request.method,
                    "path": str(request.url.path),
                    "query_keys": _masked_query_keys(str(request.url.query or "")),
                    "status_code": int(status_code),
                    "duration_ms": int(duration_ms),
                },
                actor=(actor or "api-client")[:64],
                actor_kind=actor_kind,
            )
            row.request_id = request_id[:64]
            session.commit()
        else:
            # A savepoint keeps a bad audit row from invalidating the route's transaction;
            # the request session's own commit decides whether both rows are durable.
            with session.begin_nested():
                row = models.AuditLog(
                    project_id=project_id,
                    actor=(actor or "api-client")[:64],
                    actor_kind=actor_kind,
                    action=f"http.{request.method.lower()}",
                    entity_type="api_request",
                    entity_id=f"{request.method} {request.url.path}"[:64],
                    before={},
                    after={
                        "method": request.method,
                        "path": str(request.url.path),
                        "query_keys": _masked_query_keys(str(request.url.query or "")),
                        "status_code": int(status_code),
                        "duration_ms": int(duration_ms),
                    },
                    note="",
                    request_id=request_id[:64],
                )
                session.add(row)
                session.flush()
        return True
    except Exception as exc:  # pragma: no cover - auditing must never break a response
        if session is not None:
            session.rollback()
        if "locked" not in str(exc).lower():
            log.warning("request audit failed for %s %s: %s", request.method, request.url.path, exc)
        return False
    finally:
        if own_session and session is not None:
            session.close()


# ------------------------------------------------------------------------ app

def create_app(settings: Settings | None = None, *,
               cors_origins: Sequence[str] | None = None,
               enable_audit_middleware: bool = True) -> FastAPI:
    """Build the application. ``cors_origins`` empty (the default) means CORS is off."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        # Deep call sites (HTTP gateways, the cost controller, the LLM gateway) resolve settings
        # through ``get_settings()``. Activating here is what makes the switches on *this* app —
        # offline mode, paid-API permission, budgets — the ones those layers obey.
        previous = activate_settings(settings) if settings is not None else None
        try:
            application.state.schema = ensure_schema()
            resolved = settings or get_settings()
            try:
                from legalresearch.orchestration import flow_runner

                application.state.flow_recovery = flow_runner.recover_stale()
                # A bounded set of loops per process owns execution; the routes only enqueue.
                application.state.queue_worker = (
                    flow_runner.start_worker()
                    if bool(getattr(resolved, "run_worker_in_process", True)) else None)
            except Exception:  # pragma: no cover - recovery must never block startup
                log.exception("flow run recovery failed")
                application.state.flow_recovery = {"paused": 0}
                application.state.queue_worker = None
            log.info("LexResearch AI API ready: %s tables, fts=%s, queue_worker=%s",
                     application.state.schema.get("table_count"),
                     application.state.schema.get("fts_enabled"),
                     bool(application.state.queue_worker))
            yield
        finally:
            try:
                from legalresearch.orchestration import flow_runner

                flow_runner.stop_worker()
            except Exception:  # pragma: no cover - shutdown must not raise
                log.exception("queue worker shutdown failed")
            activate_settings(previous)

    app = FastAPI(
        title="LexResearch AI API",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        openapi_tags=[
            {"name": "system", "description": "Health, redacted settings, providers, stats."},
            {"name": "environment", "description": "Allowlisted environment configuration; secrets are write-only."},
            {"name": "projects", "description": "Research projects, stages, overview."},
            {"name": "questions", "description": "Research questions and research gaps."},
            {"name": "pipeline", "description": "The 47-step workflow, runs and checkpoints."},
            {"name": "approvals", "description": "Human gates. Reading and deciding only."},
            {"name": "library", "description": "Sources, papers, screening, ingest, dedup, network."},
            {"name": "legal", "description": "Authorities, provisions, cases, comparators."},
            {"name": "evidence", "description": "Claims, evidence ledger, verification."},
            {"name": "originality", "description": "Overlap assessment. No certificate."},
            {"name": "manuscript", "description": "Assembly, integrity checks, exports."},
            {"name": "journals", "description": "Venues, legitimacy, shortlist, packaging. No submission."},
            {"name": "costs", "description": "Budget, ledger, refused paid calls."},
            {"name": "operations", "description": "Backups, diagnostics, storage, recovery, project bundles."},
        ],
    )
    app.state.settings = settings
    app.state.schema = {}
    if settings is not None:
        app.dependency_overrides[settings_dep] = lambda: settings

    # -------------------------------------------------------------- CORS (off default)
    effective = settings or get_settings()
    app.state.bind_host = effective_bind(None, effective)
    try:
        from legalresearch.ops import logsetup
        app.state.logging = logsetup.configure_logging(effective)
    except Exception:  # a read-only log directory must not stop the API
        log.exception("file logging could not be configured; console logging continues")
        app.state.logging = {"status": "unavailable"}
    origins = [str(o).strip() for o in (cors_origins or []) if str(o).strip()]
    if not origins:
        origins = [o.strip() for o in str(effective.api_cors_origins or "").split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-Actor", "X-Actor-Kind", "X-Request-Id",
                           "X-API-Key"],
        )

    # ------------------------------------------------------- audit + key middleware
    @app.middleware("http")
    async def audit_and_guard(request: Request, call_next):
        request_id = str(request.headers.get("x-request-id") or "").strip() or uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        begin_request(request_id)
        actor, actor_kind = actor_identity(request.headers.get("x-actor"), request)

        if _key_required_but_missing(request):
            return JSONResponse(status_code=401, content=error_state(
                "api_key_required",
                "this deployment sets LRP_API_REQUIRE_KEY; supply the configured key in the "
                "X-API-Key header",
                request=request, request_id=request_id))

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # No response to drain, so the route's transaction may still be open: the write is
            # attempted and, if it cannot land, the failure is logged rather than swallowed.
            if enable_audit_middleware and request.method.upper() in MUTATING_METHODS:
                await _audit_request(request, 500,
                                     int((time.perf_counter() - started) * 1000),
                                     request_id, actor, actor_kind)
            raise
        status = int(response.status_code)
        duration_ms = int((time.perf_counter() - started) * 1000)
        response.headers["X-Request-Id"] = request_id

        if not (enable_audit_middleware and request.method.upper() in MUTATING_METHODS):
            return response

        # Drain the body, then append the audit row to the request's own session. The route's
        # dependency commits both rows together (or rolls both back on a refusal); a second
        # connection would block on this one's write lock. Mutating responses are small JSON.
        chunks: list[bytes] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8"))
        body = b"".join(chunks)
        await _audit_request(request, status, duration_ms, request_id, actor, actor_kind)
        return Response(content=body, status_code=response.status_code,
                        headers=dict(response.headers), media_type=response.media_type,
                        background=response.background)

    # --------------------------------------------------------- error surfaces (no trace)
    def _payload(request: Request, code: str, message: str, kind: str, **extra) -> dict:
        return error_state(code, message, kind=kind, request=request,
                           request_id=getattr(request.state, "request_id", ""), **extra)

    def _safe_text(text: str, limit: int = 600) -> str:
        from legalresearch.ops.logsetup import literal_secrets, redact_text

        raw = str(text)
        try:
            cleaned = redact_text(raw, literal_secrets(get_settings()))
        except Exception:
            cleaned = redact_text(raw)
        return cleaned[:limit]

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Covers fastapi.HTTPException *and* the plain Starlette 404/405 that routing itself
        # raises for an unmatched path, which would otherwise answer {"detail": "Not Found"}.
        code = {404: "not_found", 405: "method_not_allowed",
                403: "forbidden", 409: "conflict"}.get(
            exc.status_code, "request_error")
        detail = exc.detail if isinstance(exc.detail, str) else ""
        # The routing headers are echoed with their real values: for 405 that is the Allow list,
        # which is the part of the answer that tells a client which verb the path does take.
        headers = {str(name): str(value)
                   for name, value in (exc.headers or {}).items()} or None
        return JSONResponse(status_code=exc.status_code,
                            content=_payload(request, code,
                                             _safe_text(detail or f"HTTP {exc.status_code}"),
                                             "http_error", headers=headers),
                            headers=dict(exc.headers or {}))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content=_payload(
            request, "invalid_request", "request body or parameters failed validation",
            "validation_error",
            fields=redact([{"location": list(e.get("loc") or []), "msg": e.get("msg"),
                            "type": e.get("type")} for e in exc.errors()][:20])))

    @app.exception_handler(RightsRefused)
    async def rights_refused(request: Request, exc: RightsRefused) -> JSONResponse:
        return JSONResponse(status_code=403, content=_payload(
            request, "rights_refused", _safe_text(str(exc) or "source rights refused this action"),
            "rights_refused", action=exc.action, dimension=exc.dimension, state=exc.state))

    @app.exception_handler(PermissionError)
    async def permission_error(request: Request, exc: PermissionError) -> JSONResponse:
        # VerificationDenied and the no-submission / no-payment guards all land here.
        return JSONResponse(status_code=403, content=_payload(
            request, "refused_by_policy", _safe_text(str(exc) or "the platform refused this action"),
            type(exc).__name__))

    @app.exception_handler(versioning.ApprovalExpired)
    async def approval_expired(request: Request, exc: versioning.ApprovalExpired) -> JSONResponse:
        extra = dict(exc.extra or {})
        return JSONResponse(status_code=409, content=_payload(
            request, "approval_expired", _safe_text(str(exc)), "conflict",
            resource=exc.resource, identity=exc.identity,
            expected_state=exc.expected, current_state=exc.actual,
            expired_at=extra.pop("expired_at", ""), **extra))

    @app.exception_handler(versioning.StalePrecondition)
    async def stale_precondition(request: Request, exc: versioning.StalePrecondition) -> JSONResponse:
        # The caller named a state the row no longer held, or lost a race to reach it. Neither is a
        # bad request (it was valid when read) and neither is a success (its write did not land), so
        # both are 409 with the state that won — the client can re-read and decide again knowingly.
        return JSONResponse(status_code=409, content=_payload(
            request, "stale_version", _safe_text(str(exc)), "conflict",
            resource=exc.resource, identity=exc.identity,
            expected_state=exc.expected, current_state=exc.actual, **exc.extra))

    @app.exception_handler(ValueError)
    async def value_error(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content=_payload(
            request, "invalid_value", _safe_text(str(exc) or "invalid value"), type(exc).__name__))

    @app.exception_handler(RejectedValue)
    async def rejected_value(request: Request, exc: RejectedValue) -> JSONResponse:
        # The same 400 a service's ValueError gets, with the two parts a route knows and a service
        # does not: which field was rejected and what it could have been. A closed vocabulary names
        # its members instead of describing the miss, so a client can show the choices rather than
        # read a sentence. Starlette dispatches on the most specific class, so this wins over the
        # ValueError handler above for every raise of this one.
        return JSONResponse(status_code=400, content=_payload(
            request, "invalid_value", str(exc), "validation",
            fields=[{"location": ["body", exc.field], "field": exc.field, "msg": str(exc),
                     "value": exc.value, "allowed": exc.allowed[:64]}]))

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content=_payload(
            request, "internal_error", _safe_text(f"{type(exc).__name__}: {exc}"), "server_error",
            note="the exception text is truncated deliberately; no stack trace is returned"))

    # ----------------------------------------------------------------------- routers
    for router in ALL_ROUTERS:
        app.include_router(router, prefix=API_PREFIX)

    @app.get("/", tags=["system"], summary="Service identity")
    def root() -> dict:
        from legalresearch.api.deps import product_guarantees

        return {"name": "LexResearch AI API", "version": __version__, "docs": "/docs",
                "api_prefix": API_PREFIX, "guarantees": product_guarantees()}

    # Same answer under the prefix, so the identity stays reachable when a web client owns `/`.
    @app.get(API_PREFIX, tags=["system"], summary="Service identity", include_in_schema=False)
    def api_root() -> dict:
        return root()

    app.state.web_dir = mount_web_client(app, effective)
    if app.state.web_dir is not None:
        log.info("serving the web client from %s", app.state.web_dir)

    return app


def _key_required_but_missing(request: Request) -> bool:
    """Honour ``LRP_API_REQUIRE_KEY`` without ever comparing against a hardcoded value."""
    settings = get_settings()
    if not bool(getattr(settings, "api_require_key", False)):
        return False
    if str(request.url.path) in {"/", "/docs", "/openapi.json", "/redoc", f"{API_PREFIX}/health"}:
        return False
    supplied = str(request.headers.get("x-api-key") or "").strip()
    expected = str(getattr(settings, "api_access_key", "") or "").strip()
    if not expected:
        # A key is demanded but none is configured: refuse rather than run open.
        return True
    return not secrets.compare_digest(supplied, expected)


app = create_app()
