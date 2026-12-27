"""Research projects: list, create, read, patch, stage changes, overview, guarded delete.

Money and deletion rules live here:

* A new project inherits ``LRP_DEFAULT_PROJECT_BUDGET_INR`` (₹500 in the shipped
  ``.env.example``; ₹200 compiled fallback) and a
  **zero** paid-API budget; ``paid_api_approved`` is never switched on by an API call.
* ``PATCH`` may lower or raise the *total* research budget only when a human actor signs
  it, and may never touch ``paid_api_budget_inr`` / ``paid_api_approved`` — those are
  environment + human-approval territory (see ``/api/v1/costs``).
* ``DELETE`` requires the project's own code in ``confirm_code``, exactly as
  ``services.projects.delete_project`` demands. There is no "delete everything" route.
* The labelled sample project has its own pair of routes: ``GET /projects/sample/exists`` reports
  whether it is on file, ``POST /projects/sample`` writes it through the existing idempotent
  seeder — and only when a named human repeats its code. Nothing in this module creates a project
  without being asked.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.config import Settings
from legalresearch.cost.ledger import CostController
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, StageId, VerificationStatus
from legalresearch.services import projects as project_service
from legalresearch.services import versioning

router = APIRouter(tags=["projects"])

#: Fields a machine client may never write, whatever the endpoint.
FORBIDDEN_WRITES = (
    "paid_api_budget_inr", "paid_api_approved", "thesis_approved_by", "thesis_approved_at",
    "verification_status", "is_sample_data", "budget_spent_inr",
)


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=400)
    research_problem: str = ""
    jurisdiction: str = "India"
    comparators: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    code: str = ""
    budget_inr: float | None = Field(default=None, ge=0)
    cut_off_date: date | None = None


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=3, max_length=400)
    research_problem: str | None = None
    abstract: str | None = None
    jurisdiction: str | None = None
    comparators: list[str] | None = None
    keywords: list[str] | None = None
    status: str | None = None
    thesis_statement: str | None = None
    allow_network: bool | None = None
    budget_inr: float | None = Field(default=None, ge=0)
    cut_off_date: date | None = None
    actor: str = ""


class StageSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: str
    actor: str = "api-client"
    #: Name the stage this write expects the project to be at — the version the caller read.
    #: The same precondition as the ``If-Match`` header; whichever is supplied is honoured.
    expected_stage: str = ""
    reason: str = ""


class SampleSeed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_code: str = Field(min_length=1)
    actor: str = ""
    force: bool = False


class DeleteConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_code: str = Field(min_length=1)
    actor: str = ""


# ------------------------------------------------------------------ serialisation

def _iso(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return "" if value is None else str(value)


def _sample_flag(project: models.ResearchProject) -> bool:
    """The stored sample marker, read the way the seeder writes it.

    An override blob that is not a dict — or a dict without the flag — is "not ours", mirroring
    ``samples.seed._project_flagged``. A demonstration banner must not be attachable to a real
    researcher's project by an unrelated override, and must not be missing because of one either.
    """
    overrides = project.settings_overrides
    return bool(overrides.get("is_sample_data")) if isinstance(overrides, dict) else False


def summary_row(project: models.ResearchProject) -> dict:
    return {
        "id": project.id,
        "code": project.code,
        "title": project.title,
        "jurisdiction": project.jurisdiction,
        "comparator_jurisdictions": list(project.comparator_jurisdictions or []),
        "status": project.status,
        "current_stage": str(project.current_stage or ""),
        # The stage is also this row's version token: POST /projects/{ident}/stage accepts it as
        # `expected_stage` or `If-Match`, so a client can make the write conditional on what it read.
        "stage_version": str(project.current_stage or ""),
        "etag": f'"{project.current_stage or ""}"',
        "thesis_state": str(project.thesis_state),
        "publication_readiness": float(project.publication_readiness or 0),
        "budget_max_inr": float(project.budget_max_inr or 0),
        "budget_spent_inr": float(project.budget_spent_inr or 0),
        "budget_remaining_inr": float(project.budget_remaining_inr or 0),
        "paid_api_budget_inr": float(project.paid_api_budget_inr or 0),
        "paid_api_approved": bool(project.paid_api_approved),
        "allow_network": bool(project.allow_network),
        # Every record-level route already carries this; the project row is what a workspace
        # header and a project card read, and a SAMPLE banner has to come from the stored flag
        # rather than from the client remembering which button it pressed.
        "is_sample_data": _sample_flag(project),
        "cut_off_date": _iso(project.cut_off_date),
        "updated_at": _iso(project.updated_at),
    }


def detail_row(project: models.ResearchProject) -> dict:
    row = summary_row(project)
    row.update({
        "research_problem": project.research_problem,
        "abstract": project.abstract,
        "keywords": list(project.keywords or []),
        "thesis_statement": project.thesis_statement,
        "settings_overrides": overrides_row(project),
        "guarantees": deps.product_guarantees(),
    })
    return row


def overrides_row(project: models.ResearchProject) -> dict:
    """Only what a researcher set, never the run history that shares the same column.

    ``settings_overrides`` also holds the pipeline's per-step provenance and the agent run records.
    Those are execution history — 41 step records each carrying the whole provider registry made this
    response about 200 kB — and they already have routes that read them properly:
    ``GET /projects/{ident}/pipeline``, ``/runs`` and ``/tasks``. Here they are reduced to counts, so
    the settings panel can still say that a run happened without shipping it.
    """
    raw = deps.redact(dict(project.settings_overrides or {}))
    pipeline = raw.pop("pipeline", None)
    runs = raw.pop("agent_runs", None)
    if isinstance(pipeline, dict):
        steps = [s for s in (pipeline.get("steps") or {}).values() if isinstance(s, dict)]
        raw["pipeline_steps_recorded"] = len(steps)
        raw["pipeline_last_step_at"] = max((str(s.get("at") or "") for s in steps), default="")
        raw["pipeline_read_via"] = f"GET /projects/{project.code}/pipeline"
    if isinstance(runs, dict) and runs:
        raw["agent_runs_recorded"] = sorted(str(kind) for kind in runs)
    return raw


# ----------------------------------------------------------------------- routes

@router.get("/projects", summary="List research projects")
def list_projects(
    session: Session = Depends(deps.db_session),
    status: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    rows = project_service.list_projects(session, status=status, limit=limit)
    return {"status": "ok", "count": len(rows), "projects": [summary_row(p) for p in rows]}


@router.post("/projects", status_code=201, summary="Create a research project")
def create_project(
    body: ProjectCreate,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Create a project with the default INR ceiling and a **zero** paid-API budget.

    ``budget_inr`` is the total research budget. The paid-API budget comes from
    ``LRP_DEFAULT_PAID_API_BUDGET_INR`` (0 by default) and cannot be set here.
    """
    project = project_service.create_project(
        session,
        title=body.title,
        code=body.code.strip(),
        research_problem=body.research_problem,
        jurisdiction=body.jurisdiction or settings.default_jurisdiction,
        comparators=body.comparators,
        budget_inr=body.budget_inr,
        keywords=body.keywords,
        cut_off_date=body.cut_off_date,
    )
    actor, actor_kind = deps.actor_identity(request.headers.get("x-actor"), request)
    project_service.audit(
        session, project.id, "api.project_created", "research_project", project.id,
        after={"code": project.code, "budget_max_inr": project.budget_max_inr},
        actor=actor, actor_kind=actor_kind,
    )
    return {"status": "created", "project": detail_row(project),
            "budget_note": f"total ceiling INR {project.budget_max_inr}; paid-API budget "
                           f"INR {project.paid_api_budget_inr} "
                           f"(global allow_paid_apis={bool(settings.allow_paid_apis)})"}


# ------------------------------------------------------------- the labelled sample project

@router.get("/projects/sample/exists", summary="Report whether the labelled sample project is on file")
def sample_project_state(
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Read-only probe so the workbench can offer "open the sample" instead of "make a duplicate".

    No route here creates anything on a GET: the sample project is a project, and a project is
    only written when a person asks for it (see ``POST /projects/sample``).
    """
    from legalresearch.samples import dataset as sample_dataset

    row = session.scalar(select(models.ResearchProject)
                         .where(models.ResearchProject.code == sample_dataset.SAMPLE_PROJECT_CODE))
    tasks = 0
    if row is not None:
        tasks = int(session.scalar(
            select(func.count()).select_from(models.ResearchTask)
            .where(models.ResearchTask.project_id == row.id)
        ) or 0)
    return {
        "status": "ok",
        "code": sample_dataset.SAMPLE_PROJECT_CODE,
        "title": sample_dataset.PROJECT["title"],
        "dataset_version": sample_dataset.SAMPLE_DATASET_VERSION,
        "exists": row is not None,
        "is_sample_data": True,
        "warning": sample_dataset.SAMPLE_WARNING,
        "project": None if row is None else summary_row(row),
        "planned_tasks": tasks,
        "resume_read": None if row is None else f"GET /projects/{row.code}/pipeline",
        "note": "the sample project is synthetic test content; every record in it is labelled "
                "unverified and none of it is legal authority",
        "budget_note": f"seeding makes no network request and spends nothing "
                       f"(global allow_paid_apis={bool(settings.allow_paid_apis)})",
    }


@router.post("/projects/sample", summary="Seed the labelled sample research project")
def seed_sample_project(
    body: SampleSeed,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Write the §11 sample dataset through the **existing** idempotent seeder.

    Consent is explicit and two-fold — a named human actor and ``confirm_code`` equal to the sample
    project's own code — because this creates a project, and the brief forbids creating one for a
    demonstration nobody asked for. ``force`` re-writes the sample rows in place; it never touches
    another project, and it is refused unless the caller also names itself.

    The heavy lifting is :func:`legalresearch.samples.seed.seed`, the same function
    ``python -m legalresearch.cli seed`` runs, called with the live engine so the request keeps
    pointing at one database (the seeder resets the global engine when handed none). Records are
    labelled sample, budgeted at the default INR ceiling, and every paid-API field stays at zero.
    """
    from fastapi.responses import JSONResponse

    from legalresearch.db import base as db_base
    from legalresearch.samples import dataset as sample_dataset
    from legalresearch.samples import seed as sample_seed

    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"seeding the sample project needs a named human actor; got {actor!r}",
            control="projects.sample", request=request,
            reason="this creates a research project, so the brief requires a person to ask for it "
                   "rather than a page load or an automated client doing it quietly")
    if body.confirm_code.strip() != sample_dataset.SAMPLE_PROJECT_CODE:
        return deps.refuse(
            409, "confirm_code_mismatch",
            "confirm_code must repeat the sample project's own code so the request cannot be "
            "replayed against another project",
            expected=sample_dataset.SAMPLE_PROJECT_CODE, got=body.confirm_code, request=request)

    existing = session.scalar(select(models.ResearchProject)
                              .where(models.ResearchProject.code == sample_dataset.SAMPLE_PROJECT_CODE))
    if existing is not None and not body.force:
        return {
            "status": "already_present",
            "code": existing.code,
            "project": detail_row(existing),
            "is_sample_data": _sample_flag(existing),
            "warning": sample_dataset.SAMPLE_WARNING,
            "note": "the sample project is already on file; nothing was written and no duplicate "
                    "record was created. Re-run with force=true (and a named actor) to rewrite the "
                    "sample rows in place.",
        }

    summary = sample_seed.seed(engine=db_base.get_engine(), force=body.force, verbose=False)
    # The seeder runs in its own session and commits there; this request's identity map is now
    # stale, and reading the project without expiring it would report the pre-seed row.
    session.expire_all()
    project = session.scalar(select(models.ResearchProject)
                             .where(models.ResearchProject.code == sample_dataset.SAMPLE_PROJECT_CODE))
    if project is None:  # pragma: no cover - the seeder always leaves the project behind
        return deps.refuse(500, "seed_incomplete",
                           "the seeder reported success but the sample project is not readable",
                           request=request, kind="error")
    deps.stamp_project(request, project.id)
    counts = {
        "research_questions": summary["research_questions"]["total"],
        "library_records": summary["state"]["library"]["sources"],
        "legal_authorities": summary["legal_register"]["total"],
        "claims": summary["claims"]["claims"],
        "evidence_links": summary["claims"]["evidence_links"],
        "manuscript_sections": summary["manuscript"]["sections"],
        "journal_candidates": 1,
        "cost_entries": summary["costs"]["entry_count"],
        "pending_gates": summary["approvals"]["pending"],
        "workflow_steps_planned": (summary.get("workflow") or {}).get("steps", 0),
    }
    return JSONResponse(status_code=201, content={
        "status": "reseeded" if body.force else "created",
        "code": project.code,
        "project": detail_row(project),
        "counts": counts,
        "seed": {
            "dataset_version": summary["dataset_version"],
            "forced": bool(summary["forced"]),
            "network_requests_made": summary["network_requests_made"],
            "verified_authorities": summary["state"]["authorities"]["verified"],
            "verified_claims": summary["state"]["claims"]["verified"],
            "submissions": summary["state"]["submissions"],
            "workflow": summary.get("workflow") or {"planned": False},
        },
        "warning": sample_dataset.SAMPLE_WARNING,
        "requested_by": actor,
        "budget_note": f"total ceiling INR {float(project.budget_max_inr or 0):.2f}; paid-API budget "
                       f"INR {float(project.paid_api_budget_inr or 0):.2f}; spent INR "
                       f"{float(summary['costs']['spent_inr']):.2f}; nothing was purchased "
                       f"(global allow_paid_apis={bool(settings.allow_paid_apis)})",
        "note": "the sample project is synthetic, labelled and unverified. It is drivable through "
                "the normal routes; the records in it are not legal authority and must not be cited.",
    })


@router.get("/projects/{ident}", summary="Get one project (code or id)")
def get_project(project: models.ResearchProject = Depends(deps.get_project)) -> dict:
    return {"status": "ok", "project": detail_row(project)}


@router.patch("/projects/{ident}", summary="Update project metadata")
def patch_project(
    body: ProjectPatch,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Metadata only. Paid-API fields are refused; budget changes need a human actor."""
    data = body.model_dump(exclude_unset=True)
    attempted = [f for f in FORBIDDEN_WRITES if f in data]
    if attempted:
        return deps.refuse(409, "field_not_writable",
                           f"these fields are not writable through the API: {attempted}",
                           fields=attempted,
                           reason="paid-API budget/approval are set by environment and by a "
                                  "human approval record, never by an API call")

    actor, actor_kind = deps.human_signature(body.actor)
    if "budget_inr" in data and data["budget_inr"] is not None:
        if actor_kind != "USER":
            return deps.refuse(
                403, "human_actor_required",
                f"changing the budget ceiling needs a named human actor; got {actor!r}",
                control="project.budget_max_inr")
        before = float(project.budget_max_inr or 0)
        project.budget_max_inr = float(data.pop("budget_inr"))
        project_service.audit(session, project.id, "project.budget_set", "research_project",
                              project.id, before={"budget_max_inr": before},
                              after={"budget_max_inr": project.budget_max_inr},
                              actor=actor, actor_kind="USER")
    else:
        data.pop("budget_inr", None)

    mapping = {
        "title": "title", "research_problem": "research_problem", "abstract": "abstract",
        "jurisdiction": "jurisdiction", "status": "status",
        "thesis_statement": "thesis_statement", "allow_network": "allow_network",
        "cut_off_date": "cut_off_date",
    }
    before: dict[str, Any] = {}
    for key, attr in mapping.items():
        if key not in data or data[key] is None:
            continue
        before[attr] = _iso(getattr(project, attr))
        setattr(project, attr, data[key])
        if attr == "title":
            project.short_title = str(data[key])[:240]
        if attr == "thesis_statement" and str(project.thesis_state) != ApprovalState.APPROVED.value:
            # A new statement is a draft until a human approves the FINAL_THESIS gate.
            project.thesis_state = ApprovalState.PENDING
    if "comparators" in data and data["comparators"] is not None:
        before["comparator_jurisdictions"] = list(project.comparator_jurisdictions or [])
        project.comparator_jurisdictions = [str(c) for c in data["comparators"]]
    if "keywords" in data and data["keywords"] is not None:
        before["keywords"] = list(project.keywords or [])
        project.keywords = [str(k) for k in data["keywords"]]

    session.flush()
    project_service.audit(session, project.id, "api.project_updated", "research_project",
                          project.id, before=before, after=deps.redact(data),
                          actor=actor, actor_kind=actor_kind)
    return {"status": "updated", "changed": sorted(before), "project": detail_row(project)}


@router.post("/projects/{ident}/stage", summary="Move the project to a named stage")
def set_stage(
    body: StageSet,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """``StageId`` is validated against the 16 documented stages (400 lists them).

    The move is classified — stay, advance, skip_forward, revisit — and the stages a forward jump
    passed over are named back, because sitting at stage 12 is a claim about progress and a silent
    jump over nine stages is the one thing a workbench header must not get to assert on its own.
    Direction is not a permission: research goes backwards and a single-step run jumps ahead.

    ``expected_stage`` (or ``If-Match``) makes it a versioned write: name the stage you read and the
    API refuses with 409 ``stale_version`` if the project has moved since — including because a
    pipeline step parked it somewhere else mid-request.
    """
    member = deps.coerce_or_400(body.stage, StageId, "stage")
    before = str(project.current_stage or "")
    actor, actor_kind = deps.actor_identity(body.actor, request)
    precondition = str(body.expected_stage or "").strip() or deps.if_match(request)
    if precondition:
        # Validated before the write so a typo in a version says "bad version", not "unknown field".
        precondition = str(deps.coerce_or_400(precondition, StageId, "expected_stage"))
    try:
        move = project_service.set_stage(session, project.id, member, actor=actor,
                                         expected_stage=precondition, reason=body.reason,
                                         actor_kind=actor_kind)
    except versioning.StalePrecondition as exc:
        return deps.refuse(409, "stale_version", str(exc), kind="conflict", request=request,
                           resource=exc.resource, identity=exc.identity,
                           expected_state=exc.expected, current_state=exc.actual)
    session.flush()
    kind = str(move.get("kind") or "")
    return {
        "status": "ok", "project_id": project.id, "code": project.code,
        "before": before, "stage": str(member), "actor": actor, "actor_kind": actor_kind,
        "move": kind, "moved": bool(kind) and kind != "stay",
        "skipped_stages": list(move.get("skipped") or []),
        "expected_stage": precondition, "reason": body.reason,
        "stage_version": str(member), "etag": f'"{member}"',
        "note": str(move.get("note") or ""),
        "guarantee": "moving a stage is a bookkeeping act; it does not run any step and opens no approval",
    }


@router.get("/projects/{ident}/overview", summary="Everything a caller needs in one view")
def overview(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Stage, thesis state, publication readiness, counts, budget, pending approvals."""
    def count(model) -> int:
        return int(session.scalar(
            select(func.count()).select_from(model).where(model.project_id == project.id)
        ) or 0)

    counts = {
        "questions": count(models.ResearchQuestion),
        "sources": count(models.ResearchSource),
        "papers": count(models.AcademicPaper),
        "claims": count(models.ExtractedClaim),
        "gaps": count(models.ResearchGap),
        "authorities": count(models.LegalAuthority),
        "cases": count(models.Case),
        "comparative_analyses": count(models.ComparativeAnalysis),
        "documents": count(models.Document),
        "manuscript_versions": count(models.ManuscriptVersion),
        "journals": count(models.Journal),
        "tasks": count(models.ResearchTask),
        "cost_entries": count(models.CostEntry),
        "api_calls": count(models.ApiUsage),
        "audit_rows": count(models.AuditLog),
    }
    verification: dict[str, int] = {}
    for value, in session.execute(
        select(models.ResearchSource.verification_status)
        .where(models.ResearchSource.project_id == project.id)
    ).all():
        key = str(value or "UNKNOWN")
        verification[key] = verification.get(key, 0) + 1
    counts["sources_verified"] = verification.get(VerificationStatus.VERIFIED.value, 0)

    budget = CostController(session, project.id).summary().as_dict()
    pending = project_service.pending_approvals(session, project.id)
    gates = [{"id": a.id, "gate": str(a.gate), "title": a.title,
              "state": str(a.state), "estimated_cost_inr": float(a.estimated_cost_inr or 0),
              "requested_by": a.requested_by, "created_at": _iso(a.created_at)}
             for a in pending]
    run = session.scalar(
        select(models.WorkflowRun).where(models.WorkflowRun.project_id == project.id)
        .order_by(models.WorkflowRun.id.desc())
    )
    stage_index = StageId.values()
    current = str(project.current_stage or "")
    return {
        "status": "ok",
        "project": summary_row(project),
        "stage": {
            "current": current,
            "index": stage_index.index(current) if current in stage_index else -1,
            "stages": stage_index,
        },
        "thesis": {
            "statement": project.thesis_statement,
            "state": str(project.thesis_state),
            "settled_only_by_human": True,
            "gate": ApprovalGate.FINAL_THESIS.value,
        },
        "publication_readiness": float(project.publication_readiness or 0),
        "counts": counts,
        "source_verification_breakdown": verification,
        "budget": budget,
        "pending_approvals": gates,
        "pending_approval_count": len(gates),
        "last_run": None if run is None else {
            "id": run.id, "name": run.name, "status": str(run.status),
            "current_stage": str(run.current_stage or ""),
            "started_at": _iso(run.started_at), "finished_at": _iso(run.finished_at),
        },
        "network": deps.network_state(settings, project)[1] or "outbound free providers allowed",
    }


@router.delete("/projects/{ident}", summary="Delete ONE project, with its code as confirmation")
def delete_project(
    body: DeleteConfirm,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Requires ``confirm_code`` equal to the project's own code.

    There is deliberately **no** bulk or cascade-wipe endpoint in this API: the platform
    holds an evidence ledger that cannot be reconstructed, so the widest destructive
    operation it exposes is one named project.
    """
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           f"deleting a project needs a named human actor; got {actor!r}")
    try:
        project_service.delete_project(session, project.id, confirm_code=body.confirm_code)
    except PermissionError as exc:
        return deps.refuse(409, "confirm_code_mismatch", str(exc),
                           expected="the project's own code", got=body.confirm_code)
    return {"status": "deleted", "code": project.code, "actor": actor,
            "note": "one project removed; no other project was touched"}
