"""Read-only visibility into the declared task manifest.

Two ``GET`` routes: what the document says once it is checked against this build
(``/tasks/manifest``) and the graph that falls out of it (``/tasks/graph``). Nothing here starts,
resumes, cancels or approves anything -- the execution endpoints arrive with the scheduler, and
until they exist the honest state of a manifest is *planned, not run*. Approval decisions in
particular stay where they already are, on ``routes/approvals.py``; a second approve route would be
a second approval system.

The module imports no storage layer. ``api -> db`` is a ratcheted edge sitting exactly at its
ceiling in ``scripts/check_architecture.py``, so a route here that wanted a task row would have to
raise that ceiling; when rows exist this module will read them through ``services/tasks.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from legalresearch.api import deps
from legalresearch.domain.task_states import MANIFEST_STATES
from legalresearch.orchestration import manifest as manifest_service

router = APIRouter(tags=["tasks"])


def _rejected(project: Any, exc: manifest_service.ManifestRejected) -> dict[str, Any]:
    """A document this build cannot honour, reported instead of quietly repaired."""
    view = exc.view()
    return {
        "status": "rejected", "project": project.code, "count": 0, "error": view,
        "note": (f"the manifest is refused with code {view['code']}; nothing compiled from it can run, "
                 "and the platform does not fall back to a guess about what was meant"),
    }


@router.get("/projects/{ident}/tasks/manifest",
            summary="The declared task manifest, validated and resolved against this build")
def get_manifest(ident: str, project=Depends(deps.get_project),
                 settings=Depends(deps.settings_dep)) -> dict:
    payload = manifest_service.describe(settings=settings)
    if not payload.get("accepted"):
        return {"status": "rejected", "project": project.code, "count": 0,
                "error": payload["error"],
                "note": ("the committed manifest is refused; the workbench shows the reason instead "
                         "of a plan this build cannot honour")}
    return {"status": "ok", "project": project.code, "count": payload["counts"]["tasks"],
            "manifest": payload,
            "note": ("the document is a request, not a grant: every tool, role and gate is listed "
                     "with the code that implements it, and anything without a backing returns an "
                     "explicit refusal rather than a result")}


@router.get("/projects/{ident}/tasks/graph", summary="The compiled task graph and what blocks it")
def get_graph(ident: str, project=Depends(deps.get_project),
              settings=Depends(deps.settings_dep)) -> dict:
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
