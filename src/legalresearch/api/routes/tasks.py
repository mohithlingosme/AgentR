"""The manifest over HTTP: plan it, run it, and read what the database says actually happened.

Two reads came with Phase 1 (``/tasks/manifest``, ``/tasks/graph``) and still describe the committed
document without touching storage. Everything added here is a command or a read over rows, and each one
is delegated: this module imports no storage layer, so a handler cannot invent a state a scheduler
would have to obey. The line it is not allowed to cross is the one the product rests on -- ``POST
/tasks/run`` enqueues work, and **no route here decides a gate**. Approvals live on
``routes/approvals.py``, which already holds the human-signature guard; a second approve route would be
a second approval system. So ``release`` refuses while a gate is undecided instead of opening it.

    POST /projects/{ident}/tasks/manifest/validate   can this build honour this document?
    POST /projects/{ident}/tasks/run                 plan it into the existing queue
    POST /projects/{ident}/tasks/resume              wake what a decision freed
    GET  /projects/{ident}/tasks/board               the 12-state board for the live run
    GET  /projects/{ident}/tasks/workers             pool ceilings against leases held
    GET  /projects/{ident}/tasks/blocked             what is not moving and what would move it
    GET  /projects/{ident}/tasks/artifacts           artifacts and their contract verdicts
    GET  /projects/{ident}/tasks/events              the replayable event stream
    GET  /projects/{ident}/tasks/{code}              one task: declaration, row, budget, evidence
    POST /projects/{ident}/tasks/{code}/retry        a human reopens a failed task
    POST /projects/{ident}/tasks/{code}/cancel       a human stops one task
    POST /projects/{ident}/tasks/{code}/release      a human hands a parked task back to the run

Reads answer 200 with ``status: "rejected"`` when the document cannot be honoured: the refusal is the
answer to the question, and a dashboard has to be able to render it. Writes answer 400/404/409, because
a command that was not carried out must not look like one that was.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from legalresearch.api import deps
from legalresearch.config import Settings
from legalresearch.domain.task_states import MANIFEST_STATES
from legalresearch.orchestration import flow_runner
from legalresearch.orchestration import manifest as manifest_service
from legalresearch.services import task_artifacts
from legalresearch.services import task_events
from legalresearch.services import tasks as task_service

router = APIRouter(tags=["tasks"])

#: Refusals that mean "the thing you named is not here", not "its state forbids this".
_NOT_FOUND = ("gate_missing", "no_manifest_run", "task_not_in_manifest", "task_not_planned")

#: Said on every write, because a 200 here means a row changed, not that the gated act was done.
_NOT_PERFORMED = ("nothing was submitted, nobody was contacted, nothing was paid and no approval was "
                  "decided by this call")

#: ``GET /tasks`` already belongs to the agent monitor (``routes/pipeline.py``), whose rows are being
#: extended with the manifest columns rather than reimplemented here. ``/tasks/board`` answers the
#: other question: the compiled graph of the run this project is on.
_BOARD_NOTE = ("the board is read against the run's own document, so it cannot show one plan while a "
               "worker executes another")


class ValidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any] | None = Field(
        default=None, description="a candidate manifest to validate; omit it to check the "
                                  "committed config/tasks.json")
    path: str = Field(default="", max_length=260,
                      description="an alternate manifest file, used only when no document is given")
    actor: str = Field(default="api-client", max_length=120)


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any] | None = Field(
        default=None, description="run this document instead of the file. It is recorded on the run, "
                                  "so a restart resumes the plan it started from")
    path: str = Field(default="", max_length=260,
                      description="an alternate manifest file, used only when no document is given")
    actor: str = Field(default="task-manifest", max_length=120)


class ResumeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="task-manifest", max_length=120)


class SignBody(BaseModel):
    """A body whose ``actor`` has to be a person. Used by retry, cancel and release."""

    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=120,
                       description="the named human authorising this; an agent-shaped name is "
                                  "refused with human_actor_required")
    note: str = Field(default="", max_length=2000)


# --------------------------------------------------------------------- the refusal plumbing


def _rejected_document(project: Any, view: dict[str, Any]) -> dict[str, Any]:
    """A document this build cannot honour, reported instead of quietly repaired."""
    body = dict(view)
    body.setdefault("kind", "validation")
    return {
        "status": "rejected", "project": project.code, "count": 0, "error": body,
        "note": (f"the manifest is refused with code {body.get('code')}; nothing compiled from it "
                 "can run, and the platform does not fall back to a guess about what was meant"),
    }


def _rejected(project: Any, exc: Any) -> dict[str, Any]:
    return _rejected_document(project, exc.view() if hasattr(exc, "view") else {"code": str(exc)})


def _refused(project: Any, exc: Any, request: Request) -> JSONResponse:
    """The same refusal as an HTTP status: a command that was not carried out says so."""
    view = exc.view() if hasattr(exc, "view") else {"code": str(exc)}
    view = dict(view)
    code = str(view.pop("code", "manifest_refused"))
    message = str(view.pop("message", "") or code)
    kind = str(view.pop("kind", ""))
    view.setdefault("project", project.code)
    if code in _NOT_FOUND:
        return deps.refuse(404, code, message, kind="http_error", request=request, **view)
    if kind == "validation":
        return deps.refuse(400, code, message, kind="validation", request=request, **view)
    return deps.refuse(409, code, message, kind="conflict", request=request, **view)


def _signed(body_actor: str, request: Request, verb: str) -> tuple[str, JSONResponse | None]:
    """The actor a state-changing write is recorded under, or the refusal that stops it.

    ``advance`` persists ``actor_kind="USER"`` on the event it writes, so accepting a machine-shaped
    name here would put a person in the audit trail who was never there.
    """
    actor, actor_kind = deps.human_signature(body_actor, request)
    if actor_kind != "USER":
        return "", deps.refuse(
            403, "human_actor_required",
            f"only a named human may {verb}; {actor or 'an unnamed caller'!r} is treated as an "
            "automated signer",
            request=request,
            note="a machine may report that a task is stuck; reopening, cancelling and releasing it "
                 "are human acts")
    return actor, None


def _plan_for_read(project: Any, session: Any, settings: Settings):
    """``(run, graph, None)`` to render, or ``(None, None, envelope)`` when the plan cannot compile."""
    try:
        run, graph = task_service.graph_for_project(session, project.id, settings)
        return run, graph, None
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return None, None, _rejected(project, exc)


# --------------------------------------------------------------------- the reads that existed


@router.get("/projects/{ident}/tasks/manifest",
            summary="The declared task manifest, validated and resolved against this build")
def get_manifest(ident: str, project=Depends(deps.get_project),
                 settings: Settings = Depends(deps.settings_dep)) -> dict:
    payload = manifest_service.describe(settings=settings)
    if not payload.get("accepted"):
        return _rejected_document(project, payload["error"])
    return {"status": "ok", "project": project.code, "count": payload["counts"]["tasks"],
            "manifest": payload,
            "note": ("the document is a request, not a grant: every tool, role and gate is listed "
                     "with the code that implements it, and anything without a backing returns an "
                     "explicit refusal rather than a result")}


@router.get("/projects/{ident}/tasks/graph", summary="The compiled task graph and what blocks it")
def get_graph(ident: str, project=Depends(deps.get_project),
              settings: Settings = Depends(deps.settings_dep)) -> dict:
    try:
        document = manifest_service.validate_manifest(manifest_service.load_manifest())
        graph = manifest_service.compile_graph(document, settings)
    except manifest_service.ManifestRejected as exc:
        return _rejected(project, exc)
    gates = [{"task_id": n.task_id, "approval_type": n.gate.get("approval_type", ""),
              "gate": n.step.approval_gate.value if n.step.approval_gate else "",
              "declared": bool(n.step.approval_gate), "behavior": n.gate.get("behavior", "")}
             for n in graph.nodes.values() if n.task.human_gate.required]
    return {
        "status": "ok", "project": project.code, "count": len(graph.order),
        "graph": graph.view(), "gates": gates, "platform_states": list(MANIFEST_STATES),
        "note": (f"{len(graph.order)} tasks in a {len(graph.edges)}-edge order; {len(gates)} of them "
                 "stop for a named human, and the gaps list says what this build does not have"),
    }


@router.post("/projects/{ident}/tasks/manifest/validate",
             summary="Ask whether this build can honour a manifest, without planning anything")
def validate_manifest(
    body: ValidateBody,
    request: Request,
    project=Depends(deps.get_project),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Validation is a question, so its answer is a verdict rather than an HTTP error.

    A rejected document returns 200 with ``valid: false`` and the rejection code; 400 would mean the
    client asked wrongly, and here the client asked correctly about a manifest that is wrong. No row is
    written either way, because a dry run has to stay a dry run.
    """
    actor, actor_kind = deps.actor_identity(body.actor, request)
    payload = manifest_service.describe(body.document, settings=settings, path=(body.path or None))
    if not payload.get("accepted"):
        return {"status": "rejected", "valid": False, "project": project.code, "count": 0,
                "actor": actor, "actor_kind": actor_kind, "error": payload["error"],
                "note": ("nothing was planned or written: this is the verdict the run route would "
                         "refuse with, asked before it makes any rows")}
    return {"status": "ok", "valid": True, "project": project.code,
            "count": payload["counts"]["tasks"], "manifest": payload,
            "actor": actor, "actor_kind": actor_kind, "performs_gated_action": False,
            "note": (f"{payload['counts']['tasks']} tasks compile and {payload['counts']['gaps']} "
                     "declared capabilities have no backing in this build. Validating a manifest "
                     "grants no permission: the platform's prohibitions stay in force")}


# --------------------------------------------------------------------- the board and its parts


@router.get("/projects/{ident}/tasks/board", summary="The live manifest run as a 12-state board")
def task_board(
    ident: str,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Derived from stored rows: no generation, no network call, no enqueue, no write."""
    run, graph, refused = _plan_for_read(project, session, settings)
    if refused is not None:
        return refused
    rows = task_service.task_views(session, project.id, graph)
    states: dict[str, int] = {}
    for row in rows:
        states[str(row["manifest_state"])] = states.get(str(row["manifest_state"]), 0) + 1
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "run": flow_runner.run_view(run) if run is not None else None,
        "platform_states": list(MANIFEST_STATES), "states": states, "tasks": rows,
        "ready_count": sum(1 for r in rows if r["ready"]),
        "waiting_human": [r["task_id"] for r in rows
                          if r["manifest_state"] == "needs_human_review"],
        "gaps": list(graph.gaps),
        "note": _BOARD_NOTE,
    }


@router.get("/projects/{ident}/tasks/workers",
            summary="Declared pools, this build's ceilings, and the leases held in each")
def task_workers(
    ident: str,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """The scheduler's own arithmetic, shown rather than asserted: what each pool may hold and does."""
    run, graph, refused = _plan_for_read(project, session, settings)
    if refused is not None:
        return refused
    pools = task_service.pool_view(session, project.id, graph,
                                   threads=int(settings.task_worker_threads))
    threads = flow_runner.worker_threads()
    return {
        "status": "ok", "project": project.code, "count": len(pools["pools"]),
        "run": flow_runner.run_view(run) if run is not None else None,
        "pools": pools["pools"], "active": pools["active"], "rows": pools["rows"],
        "threads": pools["threads"], "per_task_instances": pools["per_task_instances"],
        "worker_threads_live": sum(1 for t in threads if t.is_alive()),
        "worker_threads": [{"name": t.name, "alive": t.is_alive()} for t in threads],
        "note": ("a ceiling is min(this process's worker threads, the manifest's declared "
                 "parallelism); a lease whose heartbeat went quiet is reclaimed by the next worker, "
                 "not by this read"),
    }


@router.get("/projects/{ident}/tasks/blocked",
            summary="Tasks that are not moving, with the act that would move them")
def task_blocked(
    ident: str,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    run, graph, refused = _plan_for_read(project, session, settings)
    if refused is not None:
        return refused
    rows = task_service.blocked_views(session, project.id, graph)
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "run": flow_runner.run_view(run) if run is not None else None,
        "tasks": rows,
        "human_only": [r["task_id"] for r in rows
                       if r["manifest_state"] in ("needs_human_review", "failed")],
        "note": ("blocked is the platform speaking: an unmet dependency, a spent budget, a gate "
                 "waiting for a person. Nothing here is retried on a timer"),
    }


@router.get("/projects/{ident}/tasks/artifacts",
            summary="Artifacts a manifest run produced and what their contracts said")
def list_artifacts(
    ident: str,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    task: str = Query(default="", max_length=40, description="manifest task id to filter by"),
    limit: int = Query(default=task_artifacts.ROW_LIMIT, ge=1, le=task_artifacts.ROW_LIMIT),
) -> dict:
    rows = task_artifacts.artifact_view(session, project.id, limit=limit)
    if task.strip():
        rows = [r for r in rows if str(r["task_code"]) == task.strip().upper()]
    return {
        "status": "ok", "project": project.code, "count": len(rows), "artifacts": rows,
        "contract_ok_count": sum(1 for r in rows if r["contract_ok"]),
        "note": ("contract_ok is a field check, not a finding of legal truth: an artifact that "
                 "passed it still carries claims with their own verification_status"),
    }


@router.get("/projects/{ident}/tasks/events",
            summary="The task event stream, replayable from a cursor")
def list_events(
    ident: str,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    task: str = Query(default="", max_length=40, description="manifest task id to filter by"),
    after: int = Query(default=0, ge=0, description="event id to read after; 0 reads from the start"),
    limit: int = Query(default=120, ge=1, le=500),
) -> dict:
    rows = list(task_events.replay(session, project.id, task_code=task.strip().upper(),
                                   after=after, limit=limit))
    views = [task_events.event_view(e) for e in rows]
    return {
        "status": "ok", "project": project.code, "count": len(views), "events": views,
        "after": int(rows[-1].id) if rows else int(after), "has_more": len(views) == limit,
        "note": ("the cursor is a run_events id, so a page boundary can neither lose nor repeat an "
                 "event. This is what happened, not what the manifest asked for"),
    }


# --------------------------------------------------------------------- starting and resuming


@router.post("/projects/{ident}/tasks/run",
             summary="Plan the manifest into the existing queue and let the workers take it")
def task_run(
    body: RunBody,
    request: Request,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """One call creates the run, the task rows and the queue rows. It starts no new engine.

    A second call re-plans the same run against that run's own document, which is why it is not an
    error. A call while a lease is held is refused with 409 ``task_already_active`` rather than
    double-enqueueing, and a project whose single active slot belongs to a directed flow run is refused
    with 409 ``flow_run_active``: one project has one run at a time.
    """
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        out = task_service.start_run(session, project, actor=actor or "task-manifest",
                                     settings=settings, document=body.document, path=body.path)
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return _refused(project, exc, request)
    live = [t for t in flow_runner.worker_threads() if t.is_alive()]
    return {
        **out, "project": project.code, "actor": actor, "actor_kind": actor_kind,
        "count": len(out.get("ready") or []), "worker_threads_live": len(live),
        "performs_gated_action": False, "guarantee": _NOT_PERFORMED,
        "note": (str(out.get("note") or "") + ("" if live else
                 "; no worker thread is running in this process, so the queued rows wait for one "
                   "(LRP_RUN_WORKER_IN_PROCESS=true, or the worker CLI)")),
    }


@router.post("/projects/{ident}/tasks/resume",
             summary="Release what a human decision freed and re-check what may run now")
def task_resume(
    body: ResumeBody,
    request: Request,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """This call only notices that a decision happened; making one is ``/approvals/{id}/decision``.

    A run whose gates are still open resumes into the same parked state and reports it as waiting,
    which is the honest reading: nothing was forced past a gate.
    """
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        out = task_service.resume_run(session, project, actor=actor or "task-manifest",
                                      settings=settings)
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return _refused(project, exc, request)
    return {**out, "project": project.code, "actor": actor, "actor_kind": actor_kind,
            "count": len(out.get("released") or []), "performs_gated_action": False,
            "guarantee": _NOT_PERFORMED}


# --------------------------------------------------------------------- one task and its verbs


@router.get("/projects/{ident}/tasks/{code}",
            summary="One declared task beside the row that is executing it")
def task_detail(
    ident: str,
    code: str,
    request: Request,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Declared block, persisted row, budget used, artifacts, events -- in one read.

    Declared after every literal sibling path, because FastAPI matches routes in order and ``board``
    would otherwise be read as a task id.
    """
    run, graph, refused = _plan_for_read(project, session, settings)
    if refused is not None:
        return refused
    try:
        out = task_service.detail_view(session, project.id, graph, code.strip().upper())
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return _refused(project, exc, request)
    return {"status": "ok", "project": project.code, "count": 1,
            "run": flow_runner.run_view(run) if run is not None else None, **out}


@router.post("/projects/{ident}/tasks/{code}/retry",
             summary="A named human reopens a failed task")
def task_retry(
    code: str,
    body: SignBody,
    request: Request,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Refused while the task is in flight, parked on a gate, already complete, or budget-spent.

    A budget halt is not a transient error: retrying it would ask the platform to spend past a ceiling
    a person set, so it stays shut until the budget itself changes.
    """
    deps.stamp_project(request, project.id)
    actor, denied = _signed(body.actor, request, "retry a task")
    if denied is not None:
        return denied
    try:
        out = task_service.retry_task(session, project.id, code.strip().upper(), actor=actor,
                                      note=body.note.strip(), settings=settings)
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return _refused(project, exc, request)
    return {**out, "project": project.code, "actor": actor, "actor_kind": "USER",
            "performed_action": False, "guarantee": _NOT_PERFORMED}


@router.post("/projects/{ident}/tasks/{code}/cancel",
             summary="A named human stops one task and blocks what depended on it")
def task_cancel(
    code: str,
    body: SignBody,
    request: Request,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Queued work is released; a lease already held is left to finish at its own boundary.

    Nothing is deleted. The row, its events and any artifact it wrote stay readable, because the record
    of an attempt is what makes the next decision informed.
    """
    deps.stamp_project(request, project.id)
    actor, denied = _signed(body.actor, request, "cancel a task")
    if denied is not None:
        return denied
    try:
        out = task_service.cancel_task(session, project.id, code.strip().upper(), actor=actor,
                                       reason=body.note.strip(), settings=settings)
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return _refused(project, exc, request)
    return {**out, "project": project.code, "actor": actor, "actor_kind": "USER",
            "performed_action": False, "guarantee": _NOT_PERFORMED}


@router.post("/projects/{ident}/tasks/{code}/release",
             summary="A named human hands a gate-parked task back to the run")
def task_release(
    code: str,
    body: SignBody,
    request: Request,
    project=Depends(deps.get_project),
    session=Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Reads the gate, never writes it: if the decision is not recorded, this refuses.

    The route exists so the workbench can offer "release" for a task that is parked with its gate
    already approved. It cannot approve: ``decide_approval`` is reachable only through
    ``POST /approvals/{id}/decision`` with a human signature, and no path here calls it.
    """
    deps.stamp_project(request, project.id)
    actor, denied = _signed(body.actor, request, "release a parked task")
    if denied is not None:
        return denied
    try:
        out = task_service.release_task(session, project.id, code.strip().upper(), actor=actor,
                                        settings=settings)
    except (manifest_service.ManifestRejected, task_service.ManifestRefused) as exc:
        return _refused(project, exc, request)
    return {**out, "project": project.code, "actor": actor, "actor_kind": "USER",
            "performed_action": False,
            "guarantee": ("the task rejoined the run because a named human had already decided its "
                          "gate; this call decided nothing, submitted nothing and spent nothing")}
