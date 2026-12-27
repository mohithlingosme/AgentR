"""Research synthesis, simulated peer review, and the agent roster.

These three areas share a router because they share one property: everything here is
**machine-derived**. A synthesis skeleton, a reviewer's recommendation, and an agent run are all
proposals a researcher reads, never findings the platform asserts. The payloads say so in the
same place the data is, so a UI cannot render one without the other.

* ``GET  /projects/{ident}/synthesis`` — theme-by-theme coverage, debates, and the markers that say
  which parts rest on screened-in records and which are inferences from thin ones.
* ``GET  /projects/{ident}/reviews`` — stored ``research_reviews`` rows, each labelled with the
  backend that produced it. A simulated reviewer is not a peer reviewer.
* ``POST /projects/{ident}/peer-review/run`` — asks the PeerReview agent for another round against
  the current manuscript version. Needs a local model or an opted-in endpoint; with none it returns
  the deterministic skeleton and says that is what it is.
* ``GET  /projects/{ident}/agents`` / ``POST .../agents/{name}/run`` — the roster and one run.
  Nothing an agent writes becomes verified, approved, or submitted by being written.
* ``GET  /projects/{ident}/model-log`` — every model call this project made, labelled so a reader
  can tell local inference from hosted inference from a deterministic fallback.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.literature import synthesis as synthesis_service
from legalresearch.llm.gateway import LLMGateway, call_summary, list_recent_calls
from legalresearch.services import projects as project_service

router = APIRouter(tags=["analysis"])

#: Every analysis this router serves, in these words.
MACHINE_DERIVED = (
    "machine-derived: produced from the rows this project holds, by the backend named in the "
    "payload. Not a finding, not a citation, and not a substitute for reading the sources"
)


class PeerReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manuscript_version: int | None = Field(
        default=None, description="defaults to the current version of the record")
    focus: str = Field(default="", max_length=600,
                       description="what to press on, e.g. 'the attribution argument'")
    actor: str = Field(default="", max_length=120)


class AgentRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: dict[str, Any] = Field(default_factory=dict)
    actor: str = Field(default="", max_length=120)


def _status_tally(results: dict[str, Any]) -> dict[str, list[str]]:
    """Group the roster's outcome words so a reader can see which ran without a model.

    Values may be an agent's output dict or an outcome word already picked out of it, because the
    two tallies below ask different questions of the same run.
    """
    tally: dict[str, list[str]] = {}
    for name, out in results.items():
        word = (str(out.get("status") or "UNKNOWN") if isinstance(out, dict)
                else str(out or "UNKNOWN"))
        tally.setdefault(word, []).append(name)
    return {k: sorted(v) for k, v in sorted(tally.items())}


def _review_row(r: models.ResearchReview) -> dict:
    return {
        "id": r.id,
        "code": r.code,
        "round_no": int(r.round_no or 1),
        "reviewer_role": r.reviewer_role,
        "manuscript_version_id": r.manuscript_id,
        "recommendation": r.recommendation,
        "summary": r.summary,
        "model_used": r.model_used,
        "novelty": r.novelty_assessment,
        "legal_significance": r.legal_significance,
        "methodology": r.methodology_assessment,
        "literature_coverage": r.literature_coverage,
        "analytical_weaknesses": list(r.analytical_weaknesses or []),
        "counterarguments": list(r.counterarguments or []),
        "unsupported_propositions": list(r.unsupported_propositions or []),
        "major_revisions": list(r.major_revisions or []),
        "minor_revisions": list(r.minor_revisions or []),
        "backend": r.model_used,
        "created_at": "" if r.created_at is None else r.created_at.isoformat(),
        "is_sample_data": bool(r.is_sample_data),
    }


# --------------------------------------------------------------------- synthesis


@router.get("/projects/{ident}/synthesis", summary="Literature synthesis skeleton, theme by theme")
def get_synthesis(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    out = synthesis_service.synthesize(session, project.id)
    return {"status": "ok", "project": project.code, "synthesis": out,
            "machine_derived": MACHINE_DERIVED,
            "refresh": f"POST /projects/{project.code}/synthesis/refresh"}


@router.post("/projects/{ident}/synthesis/refresh", summary="Rebuild synthesis and store its markers")
def refresh_synthesis(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Same computation as the GET, plus the theme/gap rows the pipeline step writes.

    The step itself stays in the workflow; this is the "I changed the library and want the
    synthesis tab to catch up" path, and it is deterministic, so it costs nothing and asks nothing.
    """
    from legalresearch.orchestration import handlers  # registers the S23/S25/S26 handlers

    handlers  # noqa: F401
    actor, actor_kind = deps.actor_identity(None, request)
    out = synthesis_service.synthesize(session, project.id)
    project_service.audit(session, project.id, "api.synthesis_refreshed", "project", project.code,
                          after={"themes": len(out.get("themes") or []),
                                 "coverage_gaps": len(out.get("coverage_gaps") or [])},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "refreshed", "project": project.code, "synthesis": out,
            "machine_derived": MACHINE_DERIVED}


@router.get("/projects/{ident}/synthesis/markdown", summary="The synthesis as markdown")
def synthesis_markdown(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    out = synthesis_service.synthesize(session, project.id)
    body = synthesis_service.synthesis_markdown(out)
    return {"status": "ok", "project": project.code, "chars": len(body), "markdown": body,
            "machine_derived": MACHINE_DERIVED}


# --------------------------------------------------------------------- peer review


@router.get("/projects/{ident}/reviews", summary="Simulated peer review rounds")
def list_reviews(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    rows = list(session.scalars(
        select(models.ResearchReview)
        .where(models.ResearchReview.project_id == project.id)
        .order_by(models.ResearchReview.round_no.desc(), models.ResearchReview.id.desc())
        .limit(limit)).all())
    return {"status": "ok", "project": project.code, "count": len(rows),
            "reviews": [_review_row(r) for r in rows],
            "recommendations_seen": sorted({r.recommendation for r in rows}),
            "note": ("a recommendation here comes from a model or from the deterministic skeleton, "
                     "never from a human peer reviewer; submitting to a journal is a separate, "
                     "manual act")}


@router.post("/projects/{ident}/peer-review/run", summary="Run another simulated review round")
def run_peer_review(
    body: PeerReviewBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    from legalresearch.llm import agents

    actor, actor_kind = deps.actor_identity(body.actor, request)
    payload: dict[str, Any] = {}
    if body.focus:
        payload["focus"] = body.focus
    if body.manuscript_version:
        payload["manuscript_version"] = int(body.manuscript_version)
    output = agents.run_agent("peer_review", session, project.id, payload, settings=settings,
                              attended=True)
    rows = list(session.scalars(
        select(models.ResearchReview)
        .where(models.ResearchReview.project_id == project.id)
        .order_by(models.ResearchReview.id.desc()).limit(3)).all())
    return {"status": output.status, "project": project.code,
            "requested_by": {"actor": actor, "kind": actor_kind},
            "reviews": [_review_row(r) for r in rows],
            "agent_output": output.as_dict(),
            "warning": ("this is the platform reviewing its own drafting. It sharpens the argument "
                        "before a real reader sees it; it is not peer review and must not be "
                        "described as one in a response to editors")}


# --------------------------------------------------------------------- agents


@router.get("/projects/{ident}/agents", summary="The agent roster and each one's last run")
def list_agents(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    from legalresearch.llm import agents

    roster = agents.roster(session, project.id)
    model = LLMGateway(session, project.id, settings).describe()
    return {"status": "ok", "project": project.code, "count": len(roster),
            "agents": roster,
            "order": agents.ORDER,
            "model": model,
            "model_log": f"GET /api/v1/projects/{project.code}/model-log",
            "note": ("agents propose; they never verify, approve, submit or pay. Each row above "
                     "carries the backend that last produced its output, and `model.origin` says "
                     "whether that was a model or the deterministic path")}


@router.get("/projects/{ident}/model-log", summary="Every model call, with who ran it and what it cost")
def get_model_log(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=40, ge=1, le=200),
) -> dict:
    """The ``llm_calls`` table for this project, plus a tally of what actually ran.

    Prompt text is not stored anywhere in this platform — only its fingerprint — so this endpoint
    has no way to leak manuscript content, and no credential is ever carried into a log row.
    """
    rows = list_recent_calls(session, project.id, limit=limit)
    return {"status": "ok", "project": project.code, "count": len(rows), "calls": rows,
            "summary": call_summary(session, project.id),
            "legend": {"AI_INFERENCE": "a model answered this call",
                       "DETERMINISTIC_FALLBACK": "the code produced the result instead",
                       "BLOCKED": "refused before any prompt left the process",
                       "NO_MODEL": "the configured model is not installed",
                       "TIMEOUT": "the model did not answer within the configured timeout"},
            "note": "statuses other than OK/CACHE_HIT mean no model text was used anywhere"}


@router.post("/projects/{ident}/agents/{name}/run", summary="Run one agent and persist its trace")
def run_one_agent(
    name: str,
    body: AgentRunBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    from legalresearch.llm import agents

    if name not in agents.AGENT_CLASSES:
        return deps.refuse(404, "unknown_agent", f"no agent named {name!r}",
                           known=list(agents.ORDER))
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        output = agents.run_agent(name, session, project.id, dict(body.payload or {}),
                                  settings=settings, attended=True)
    except agents.AgentScopeViolation as denied:
        return deps.refuse(403, "agent_scope_denied", str(denied),
                           request=request, agent=denied.agent, table=denied.table,
                           operation=denied.operation)
    project_service.audit(session, project.id, "api.agent_ran", "agent", name,
                          after={"status": output.status,
                                 "backend": output.model.get("backend", "none"),
                                 "origin": output.model.get("origin", "DETERMINISTIC"),
                                 "fallback": bool(output.model.get("fallback_used"))},
                          actor=actor, actor_kind=actor_kind)
    return {"status": output.status, "project": project.code, "agent": name,
            "requested_by": {"actor": actor, "kind": actor_kind},
            "output": output.as_dict(),
            "machine_derived": MACHINE_DERIVED}


@router.post("/projects/{ident}/agents/run-all", summary="Run the roster in order, reporting each")
def run_all_agents(
    body: AgentRunBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    from legalresearch.llm import agents

    actor, actor_kind = deps.actor_identity(body.actor, request)
    results = agents.run_all(session, project.id, settings=settings, attended=True)
    project_service.audit(session, project.id, "api.agents_ran_all", "agent", "roster",
                          after={k: str(v.get("status")) for k, v in results.items()},
                          actor=actor, actor_kind=actor_kind)
    origins = {k: str((v.get("model") or {}).get("origin") or v.get("status") or "UNKNOWN")
               for k, v in results.items()}
    # ``DETERMINISTIC`` and ``NO_DATA`` are honest outcomes, not failures. Listing them as failed
    # would tell a researcher the roster broke when what happened is that no model is configured.
    return {"status": "ok", "project": project.code, "results": results,
            "statuses": _status_tally(results),
            "origins": _status_tally(origins),
            "model": LLMGateway(session, project.id, settings).describe(),
            "errored": sorted(k for k, v in results.items() if v.get("status") == "ERROR"),
            "requested_by": {"actor": actor, "kind": actor_kind},
            "machine_derived": MACHINE_DERIVED}
