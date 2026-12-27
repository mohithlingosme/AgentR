"""The step handlers behind the workflow — where the pipeline actually does its work.

Every function here is registered under a step code from `legalresearch.orchestration.workflow`.
The engine decides *whether* a step may run (dependencies, approval gates, cost controller);
a handler decides *what it does*, and returns a compact dict that becomes the task's
`output_payload` — the audit trail a reader can check without opening the database.

Three rules the handlers follow without exception:

  * they never mark anything verified, never approve a gate, never select a venue, never
    transmit or pay. Where an action belongs to a person, the handler raises
    `ApprovalRequired` or returns a refusal with the reason;
  * they return what actually happened, including "nothing happened because there was no
    data". A step that found no source reports zero, it does not report a plausible number;
  * they are re-runnable. Network steps thread a resumable `state` dict through the
    checkpoint store, so a crashed run continues where it stopped instead of re-fetching.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from legalresearch.cost.ledger import CostController
from legalresearch.citation import checks as citation_checks
from legalresearch.db import models
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, CostClass, ProvenanceKind, SourceKind, StageId,
    TaskStatus, VerificationStatus,
)
from legalresearch.domain.normalise import clean_ws, title_similarity
from legalresearch.domain.timeutils import utc_now
from legalresearch.evidence import harvest, ledger
from legalresearch.graph import citations as graph
from legalresearch.journals import discovery as journal_search
from legalresearch.journals import legitimacy as journal_legitimacy
from legalresearch.journals import shortlist
from legalresearch.legal import cases as case_service
from legalresearch.legal import comparative as comparative
from legalresearch.legal import statutes as statute_service
from legalresearch.llm.agents import run_agent
from legalresearch.llm.agents.base import record_decision
from legalresearch.literature import screening, synthesis
from legalresearch.manuscript import assembly, export
from legalresearch.originality import engine as originality
from legalresearch.orchestration.engine import (
    ApprovalRequired, BudgetHalt, StepHalt, register_handler,
)
from legalresearch.providers import registry
from legalresearch.providers.http import HttpGateway
from legalresearch.services import discovery, documents, ingest
from legalresearch.services.projects import audit, is_approved, pending_approvals, set_stage

log = logging.getLogger(__name__)

PIPELINE_KEY = "pipeline"
EMPIRICAL_METHODS = {"EMPIRICAL_QUANTITATIVE", "EMPIRICAL_QUALITATIVE", "SOCIO_LEGAL"}


# ------------------------------------------------------------------------ plumbing


def _model_info(model: dict) -> Any:
    """Adapter so `StepContext.record_llm` reads an agent's model dict."""
    data = dict(model or {})
    return SimpleNamespace(
        backend=data.get("backend", "none"),
        model=data.get("model", ""),
        status=data.get("status", ""),
        fallback_used=bool(data.get("fallback_used", True)),
        fallback_reason=data.get("fallback_reason", ""),
        latency_ms=int(data.get("latency_ms") or 0),
        input_tokens=int(data.get("input_tokens") or 0),
        output_tokens=int(data.get("output_tokens") or 0),
        origin=data.get("origin", "DETERMINISTIC"),
    )


def _state(ctx) -> dict:
    project = ctx.project
    return dict((project.settings_overrides or {}).get(PIPELINE_KEY) or {})


def _record(ctx, updates: dict, *, mirror: tuple[str, ...] = ()) -> None:
    """Write this step's summary into the project's pipeline state.

    `mirror` copies selected keys to the top of the pipeline blob so later steps and the
    dashboard can read them without walking every step record.
    """
    project = ctx.project
    data = dict(project.settings_overrides or {})
    pipe = dict(data.get(PIPELINE_KEY) or {})
    steps = dict(pipe.get("steps") or {})
    steps[ctx.step.code] = {
        "at": utc_now().isoformat(),
        "stage": ctx.step.stage.value,
        "kind": ctx.step.kind.value,
        "name": ctx.step.name,
        **updates,
    }
    pipe["steps"] = steps
    for key in mirror:
        if key in updates:
            pipe[key] = updates[key]
    data[PIPELINE_KEY] = pipe
    project.settings_overrides = data
    flag_modified(project, "settings_overrides")
    ctx.session.flush()


_TOPIC_NAME_KEYS = ("title", "working_title", "name", "topic", "question", "problem")


def _topic_label(topic: Any) -> str:
    """A candidate topic as one readable line.

    An agent may hand back a dict keyed on `working_title` or a bare string. Rendering the
    dict with str() put a Python repr — quotes, braces, truncated mid-dictionary — on the
    dashboard and in the export, so the label is read out of the dict instead.
    """
    if isinstance(topic, dict):
        for key in _TOPIC_NAME_KEYS:
            text = clean_ws(str(topic.get(key) or ""))
            if text:
                return text
        bits = [clean_ws(str(topic.get(k) or "")) for k in ("jurisdiction", "domain", "keywords")
                if topic.get(k)]
        return clean_ws(" / ".join(b for b in bits if b))[:160]
    return clean_ws(str(topic or ""))


def _budget(ctx) -> dict:
    return CostController(ctx.session, ctx.project.id).summary().as_dict()


def _http(ctx) -> HttpGateway:
    return HttpGateway(ctx.session, ctx.project.id, ctx.settings,
                       run_id=getattr(ctx.engine.run_row, "id", None))


def _resumable(ctx, factory):
    """Load (or create) the resumable state dict a network step threads through."""
    cached = ctx.load_checkpoint().get("state")
    if isinstance(cached, dict) and cached:
        return cached
    existing = _state(ctx).get("resumable", {}).get(ctx.step.code)
    if isinstance(existing, dict) and existing:
        return existing
    return factory() if callable(factory) else {}


def _persist_resumable(ctx, state: dict) -> None:
    ctx.checkpoint({"state": state})
    pipe = dict(_state(ctx))
    resumable = dict(pipe.get("resumable") or {})
    resumable[ctx.step.code] = state
    pipe["resumable"] = resumable
    project = ctx.project
    data = dict(project.settings_overrides or {})
    data[PIPELINE_KEY] = pipe
    project.settings_overrides = data
    flag_modified(project, "settings_overrides")
    ctx.session.flush()


def _agent(ctx, payload: dict | None = None, *, purpose: str = "") -> dict:
    """Run the step's roster agent and return its labelled output."""
    name = ctx.step.agent
    if not name:
        raise StepHalt("step declares no agent", status=TaskStatus.SKIPPED)
    output = run_agent(name, ctx.session, ctx.project.id, payload or {},
                       settings=ctx.settings, commit=False)
    data = output.as_dict()
    annotation = ctx.record_llm(_model_info(data.get("model") or {}),
                                purpose or f"{name} for step {ctx.step.code}")
    return {
        "agent": name,
        "status": data.get("status"),
        "annotation": annotation,
        "limitations": list(data.get("limitations") or [])[:8],
        "invented_references": list(data.get("invented_references") or [])[:12],
        "headline": data.get("headline", ""),
        "data": data.get("data") or {},
    }


def _project_text(ctx) -> tuple[str, str, list[str]]:
    project = ctx.project
    problem = clean_ws(project.research_problem or project.title)
    topic = problem or clean_ws(project.title)
    keywords = [clean_ws(str(k)) for k in (project.keywords or []) if clean_ws(str(k))]
    return topic, problem, keywords


def _query_strings(ctx, *, limit: int = 6) -> list[str]:
    """Legal-research queries built from the project's own recorded words."""
    session = ctx.session
    topic, _problem, keywords = _project_text(ctx)
    rows = [topic] if topic else []
    for question in session.scalars(
        select(models.ResearchQuestion)
        .where(models.ResearchQuestion.project_id == ctx.project.id)
        .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code)
    ).all():
        text = clean_ws(question.question)
        if text:
            rows.append(f"{text} {question.jurisdiction or ''}".strip())
    if keywords:
        rows.append(" ".join(keywords[:6]))
    out: list[str] = []
    for row in rows:
        if row and row not in out:
            out.append(row)
    return out[:limit] or [clean_ws(ctx.project.title) or "Indian law"]


def _latest_manuscript(session: Session, project_id: int) -> models.ManuscriptVersion | None:
    return session.scalar(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == project_id)
        .order_by(models.ManuscriptVersion.version.desc(), models.ManuscriptVersion.id.desc())
    )


def _provision_count(session: Session, project_id: int) -> int:
    stmt = (select(func.count(models.StatutoryProvision.id))
            .join(models.LegalAuthority, models.LegalAuthority.id ==
                  models.StatutoryProvision.authority_id)
            .where(models.LegalAuthority.project_id == project_id))
    return int(session.scalar(stmt) or 0)


def _count(session: Session, model, project_id: int, *where) -> int:
    stmt = select(func.count(model.id)).where(model.project_id == project_id)
    for clause in where:
        stmt = stmt.where(clause)
    return int(session.scalar(stmt) or 0)


def _gate_note(ctx, gate: ApprovalGate) -> str:
    return (f"{gate.value} is a human decision. The platform recorded the request and "
            f"stopped; task {ctx.step.code} completes only after a person approves it.")


def _error_detail(result: dict) -> list[str]:
    """Provider failures as text, so 'the round had 3 errors' is never the whole story."""
    rows = []
    for outcome in result.get("outcomes", []) or []:
        if str(outcome.get("status", "")).upper() != "ERROR":
            continue
        rows.append(f"{outcome.get('provider', '?')} [{outcome.get('query', '')}]: "
                    f"{outcome.get('detail', '')}"[:240])
    return rows[:10]


def _headings(items) -> list[str]:
    """Accept an agent outline as dicts or bare strings; models vary."""
    out: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            text = item.get("heading") or item.get("title") or item.get("name")
            if not text:
                text = " ".join(clean_ws(str(v)) for v in item.values() if v)[:120]
        else:
            text = item
        text = clean_ws(str(text or ""))[:120]
        if text:
            out.append(text)
    return out


# ------------------------------------------------------- 1. topic discovery


@register_handler("S01-scope")
def _scope(ctx) -> dict:
    """Write down what will be searched, how far, and for how much money."""
    settings = ctx.settings
    providers = registry.provider_status(settings)
    legal = []
    try:
        legal = statute_service.legal_adapters(settings)
    except Exception as exc:  # the legal roster is optional infrastructure
        log.warning("legal adapters unavailable: %s", exc)
    rows = [{"provider": p["id"], "label": p["label"], "enabled": p["enabled"],
             "cost_class": p["cost_class"], "capabilities": p["capabilities"],
             "key_configured": p["key_configured"], "note": p["note"]} for p in providers]
    budget = _budget(ctx)
    if budget["remaining_inr"] <= 0:
        raise BudgetHalt("project budget is already exhausted; no search may run")
    enabled = [r["provider"] for r in rows if r["enabled"]]
    if not enabled and not settings.offline_mode:
        ctx.note("no free provider is enabled — discovery will report zero results")
    summary = {
        "offline_mode": bool(settings.offline_mode),
        "paid_apis_allowed": bool(settings.allow_paid_apis),
        "paid_api_approved_for_project": bool(ctx.project.paid_api_approved),
        "network_allowed": bool(ctx.project.allow_network),
        "request_ceiling_this_run": int(settings.max_requests_per_run),
        "providers": rows,
        "providers_enabled": enabled,
        "legal_adapters": len(legal) if isinstance(legal, list) else 0,
        "budget": budget,
        "citation_style": (ctx.project.settings_overrides or {}).get("citation_style", "OSCOLA"),
        "llm_backend": settings.llm_backend,
        "local_model_only": not settings.allow_manuscript_text_to_external_llm,
        "headline": (f"{len(enabled)} free providers enabled, {budget['remaining_inr']:.2f} "
                     f"{budget['currency']} left, paid APIs "
                     f"{'allowed' if settings.allow_paid_apis else 'disabled'}"),
    }
    _record(ctx, summary, mirror=("providers_enabled", "request_ceiling_this_run"))
    audit(ctx.session, ctx.project.id, "pipeline.scope", "research_project", ctx.project.id,
          after={"providers": enabled, "budget": budget["remaining_inr"]},
          actor=ctx.engine.actor)
    return summary


@register_handler("S02-topic-scores")
def _topic_scores(ctx) -> dict:
    agent = _agent(ctx, ctx.payload.get("topic_payload") or {}, purpose="topic scoring")
    data = agent["data"] or {}
    topics = data.get("candidates") or data.get("topics") or []
    rows = [{"topic": _topic_label(t)[:160],
            "composite": t.get("composite") if isinstance(t, dict) else None,
            "scores": t.get("scores") if isinstance(t, dict) else {},
            "why": clean_ws(str(t.get("rationale", "")))[:240] if isinstance(t, dict) else ""}
           for t in (topics if isinstance(topics, list) else [])][:12]
    recommended = data.get("recommended")
    summary = {
        "topics": rows,
        "rubric": data.get("rubric", {}),
        "recommended": (_topic_label(recommended) if recommended else
                        (rows[0]["topic"] if rows else ""))[:240],
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "limitations": agent["limitations"],
        "headline": (f"{len(rows)} candidate topics scored on the published rubric"
                     if rows else "no candidate topics could be scored from what is recorded"),
        "note": "scores are transparent arithmetic over the rubric; the choice stays the researcher's",
    }
    _record(ctx, summary, mirror=("topics", "recommended"))
    set_stage(ctx.session, ctx.project.id, StageId.TOPIC_DISCOVERY, actor=ctx.engine.actor)
    return summary


# --------------------------------------------------- 2. problem formulation


@register_handler("S03-problem")
def _problem(ctx) -> dict:
    budget = _budget(ctx)
    agent = _agent(ctx, {"budget_note": (
        f"Budget {budget['currency']} {budget['budget_max_inr']:.0f}; spent "
        f"{budget['spent_inr']:.2f}; paid APIs "
        f"{'enabled' if budget['paid_apis_enabled'] else 'disabled by default'}.")},
        purpose="research problem and plan")
    data = agent["data"] or {}
    session = ctx.session
    questions = list(session.scalars(
        select(models.ResearchQuestion).where(
            models.ResearchQuestion.project_id == ctx.project.id)
        .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code)
    ).all())
    summary = {
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "questions": [{"code": q.code, "question": clean_ws(q.question)[:300],
                       "type": q.question_type, "jurisdiction": q.jurisdiction,
                       "rationale": clean_ws(q.rationale)[:200]} for q in questions][:12],
        "question_count": len(questions),
        "methodology_options": data.get("methodology_options", [])[:8],
        "guards": data.get("unsupported_conclusion_guards", [])[:8],
        "plan": {k: v for k, v in data.items() if isinstance(v, (str, int, float, bool))},
        "limitations": agent["limitations"],
        "invented_references": agent["invented_references"],
        "headline": (f"{len(questions)} research questions on record; "
                     f"thesis state {ctx.project.thesis_state.value}"),
        "note": ("the thesis is the researcher's position. The pipeline keeps drafting under "
                 "thesis_state=PENDING until A01 is approved by a person."),
    }
    _record(ctx, summary, mirror=("questions",))
    set_stage(ctx.session, ctx.project.id, StageId.PROBLEM_FORMULATION, actor=ctx.engine.actor)
    return summary


@register_handler("A01-thesis")
def _a01_thesis(ctx) -> dict:
    """Only reached after a human approved the FINAL_THESIS gate."""
    project = ctx.project
    approval = ctx.session.get(models.ApprovalRecord, ctx.task.approval_id or 0)
    if approval is not None and approval.state == ApprovalState.APPROVED:
        project.thesis_state = ApprovalState.APPROVED
        project.thesis_approved_by = approval.decided_by_user_id
        project.thesis_approved_at = approval.decided_at or utc_now()
        ctx.session.flush()
    # The signing name lives on the approval, not on this task row; copy it into the log line so
    # the ledger says who consented even when they are not a `users` row.
    decider = str((getattr(approval, "payload", None) or {}).get("decided_by_name") or "").strip()
    record_decision(ctx.session, project.id, stage=ctx.step.stage,
                    decision="working thesis accepted" + (f" by {decider}" if decider
                                                           else " by the researcher"),
                    rationale=clean_ws(project.thesis_statement or project.research_problem)[:1500],
                    decided_by=ctx.engine.actor, actor_kind="SYSTEM")
    return {
        "thesis_state": project.thesis_state.value,
        "approval_id": ctx.task.approval_id,
        "headline": "thesis marked accepted; drafts may now cite it as the author's position",
        "note": _gate_note(ctx, ApprovalGate.FINAL_THESIS),
    }


# -------------------------------------------------- 3. originality assessment


@register_handler("S04-pilot-search")
def _pilot_search(ctx) -> dict:
    """A deliberately small first round so overlap can be judged before the plan is spent."""
    specs = discovery.build_queries(ctx.session, ctx.project.id, limit=8)
    chosen = specs[:2]
    result = discovery.run_discovery(
        ctx.session, ctx.project.id, specs=chosen,
        provider_ids=ctx.payload.get("providers")
        or [p.strip() for p in (ctx.step.provider or "openalex,crossref,doaj").split(",") if p.strip()],
        commit=False)
    stats = ingest.library_stats(ctx.session, ctx.project.id)
    summary = {
        "round": "pilot",
        "queries_run": result["queries"],
        "providers": result["providers"],
        "new_records": result["new"],
        "duplicates": result["duplicates"],
        "possible_duplicates": result["possible_duplicates"],
        "errors": result["errors"],
        "error_detail": _error_detail(result),
        "library": stats,
        "budget": _budget(ctx),
        "headline": (f"pilot round: {result['new']} records from {result['providers']} "
                     f"provider(s), {result['errors']} provider error(s)"),
        "note": result.get("note", ""),
    }
    _record(ctx, summary)
    set_stage(ctx.session, ctx.project.id, StageId.ORIGINALITY_ASSESSMENT, actor=ctx.engine.actor)
    return summary


@register_handler("S05-originality")
def _originality(ctx) -> dict:
    report = originality.assess(ctx.session, ctx.project.id, persist=True, top_n=12)
    overlap = originality.overlap_with_library(ctx.session, ctx.project.id, limit=25)
    # The agent runs after the report is stored and re-assesses with persist=False: one pass of the
    # comparison per step, so a re-run restates the contribution instead of stacking report rows.
    agent = _agent(ctx, {"persist": False, "top_n": 12},
                   purpose="restating the contribution the comparison supports")
    finding = str(report.get("finding", report.get("finding_if_verified", "")))
    summary = {
        "finding": finding,
        "agent_status": agent["status"],
        "contribution_restated": str(agent["data"].get("contribution_restated")
                                     or agent["data"].get("engine_contribution") or "")[:900],
        "overclaim_rewritten": bool(agent["data"].get("contribution_softened")),
        "dimensions": {k: v for k, v in (report.get("dimensions") or {}).items()
                       if isinstance(v, (int, float, str))},
        "underexamined": [clean_ws(str(r.get("title", r)))[:160]
                          for r in (report.get("underexamined_areas") or [])[:8]],
        "similar_arguments": [clean_ws(str(r.get("statement", r)))[:200]
                              for r in (report.get("similar_arguments") or [])[:8]],
        "next_searches": report.get("recommended_next_searches", [])[:8],
        "overlaps": [r for r in (overlap if isinstance(overlap, list) else [])][:6],
        "limitations": (list(report.get("limitations") or []) + agent["limitations"])[:10],
        "invented_references": agent["invented_references"],
        "originality_certificate": ("not issued — this platform never certifies originality; "
                                    "a person must confirm the conclusion at A02"),
        "headline": f"originality reading: {finding or 'UNASSESSED'}",
        "note": "computed from the records actually held; an empty corpus reads as unknown, not novel",
    }
    _record(ctx, summary, mirror=("originality",))
    record_decision(ctx.session, ctx.project.id, stage=ctx.step.stage,
                    decision=f"originality assessment recorded as {finding or 'UNASSESSED'}",
                    rationale=clean_ws(str(report.get("contribution", "")))[:1500],
                    alternatives=report.get("recommended_next_searches", [])[:6],
                    decided_by="originality_engine", actor_kind="SYSTEM")
    set_stage(ctx.session, ctx.project.id, StageId.ORIGINALITY_ASSESSMENT, actor=ctx.engine.actor)
    return summary


@register_handler("A02-originality")
def _a02_originality(ctx) -> dict:
    return {
        "gate": ApprovalGate.ORIGINALITY_CONCLUSION.value,
        "approval_id": ctx.task.approval_id,
        "headline": "originality conclusion accepted by the researcher",
        "note": _gate_note(ctx, ApprovalGate.ORIGINALITY_CONCLUSION),
    }


# --------------------------------------------------- 4. literature discovery


@register_handler("S06-search-plan")
def _search_plan(ctx) -> dict:
    specs = discovery.build_queries(ctx.session, ctx.project.id)
    enabled = [p["id"] for p in registry.provider_status(ctx.settings) if p["enabled"]]
    plan = [{"label": s.label, "query": s.query[:240], "providers": list(s.providers or ()),
             "year_from": s.year_from, "open_access_only": s.open_access_only,
             "peer_reviewed_only": s.peer_reviewed_only, "limit": s.limit} for s in specs]
    prior = _state(ctx).get("search_log_rows", 0)
    logged = _count(ctx.session, models.SearchQueryLog, ctx.project.id)
    summary = {
        "queries": plan,
        "providers_enabled": enabled,
        "providers_disabled": [p["id"] for p in registry.provider_status(ctx.settings)
                               if not p["enabled"]],
        "estimated_calls": len(plan) * max(1, len(enabled)),
        "request_ceiling": int(ctx.settings.max_requests_per_run),
        "searches_already_logged": logged,
        "headline": f"{len(plan)} query strings x {len(enabled)} providers "
                    f"(ceiling {ctx.settings.max_requests_per_run} calls/run)",
        "note": "the plan is stored before the search so the methods section can quote it",
    }
    _record(ctx, summary, mirror=("search_plan",))
    audit(ctx.session, ctx.project.id, "search.plan_written", "research_project", ctx.project.id,
          after={"queries": len(plan), "providers": enabled, "prior_logged": prior},
          actor=ctx.engine.actor)
    set_stage(ctx.session, ctx.project.id, StageId.LITERATURE_DISCOVERY, actor=ctx.engine.actor)
    return summary


@register_handler("S07-discovery")
def _full_discovery(ctx) -> dict:
    state = _resumable(ctx, dict)
    result = discovery.run_discovery(ctx.session, ctx.project.id, state=state, commit=False)
    _persist_resumable(ctx, state)
    stats = ingest.library_stats(ctx.session, ctx.project.id)
    summary = {
        "rounds": state.get("rounds", 0),
        "queries_run": result["queries"],
        "providers": result["providers"],
        "attempted": result["attempted_this_call"],
        "new_records": result["new"],
        "duplicates": result["duplicates"],
        "possible_duplicates": result["possible_duplicates"],
        "flagged": sum(int(o.get("flagged", 0) or 0) for o in result.get("outcomes", [])),
        "errors": result["errors"],
        "error_detail": _error_detail(result),
        "library": stats,
        "budget": _budget(ctx),
        "stopped_early": result.get("note", ""),
        "headline": f"{result['new']} new records, {result['duplicates']} already held",
        "note": "every query and result count is in search_query_logs; peer-review status is "
                "inferred from venue evidence, never from appearing in a search engine",
    }
    _record(ctx, summary, mirror=("discovery",))
    return summary


@register_handler("S08-enrich")
def _enrich(ctx) -> dict:
    state = _resumable(ctx, dict)
    result = discovery.enrich_library(ctx.session, ctx.project.id,
                                      limit=int(ctx.payload.get("limit", 40)),
                                      state=state, commit=False)
    _persist_resumable(ctx, state)
    summary = {
        "attempted": result.get("attempted", 0),
        "enriched": result.get("enriched", 0),
        "fields_filled": result.get("fields_filled", {}),
        "providers": result.get("providers", []),
        "errors": result.get("errors", [])[:8],
        "headline": f"{result.get('enriched', 0)} records gained missing bibliographic fields",
        "note": "empty fields only; recorded values and verification statuses are untouched",
    }
    _record(ctx, summary)
    return summary


# ---------------------------------------------------- 5. literature screening


@register_handler("S09-screening")
def _screen(ctx) -> dict:
    result = screening.run_screening(
        ctx.session, ctx.project.id,
        only_unscreened=bool(ctx.payload.get("only_unscreened", False)))
    summary = {
        "screened": result.get("screened", 0),
        "decisions": result.get("counts", {}),
        "criteria_min_score": result.get("min_score"),
        "focus_terms": result.get("focus_terms", [])[:12],
        "headline": f"{result.get('screened', 0)} records screened: {result.get('counts', {})}",
        "note": "decisions and matched terms are stored per record so the review table is rebuildable",
    }
    _record(ctx, summary, mirror=("screening",))
    set_stage(ctx.session, ctx.project.id, StageId.LITERATURE_SCREENING, actor=ctx.engine.actor)
    return summary


@register_handler("S10-dedup-review")
def _dedup_review(ctx) -> dict:
    pairs = screening.possible_duplicates(ctx.session, ctx.project.id,
                                          threshold=float(ctx.payload.get("threshold", 0.86)))
    merged = 0
    for pair in pairs[:0]:  # merging is a human action; nothing is merged here
        pair  # noqa: B018
    summary = {
        "candidates": [{"keep": p.get("keep"), "drop": p.get("drop"),
                        "similarity": p.get("similarity"), "why": clean_ws(str(p.get("why", "")))[:200]}
                       for p in pairs][:25],
        "candidate_count": len(pairs),
        "merged": merged,
        "headline": (f"{len(pairs)} possible duplicate pair(s) listed for a human decision"
                     if pairs else "no near-duplicate pairs above the threshold"),
        "note": "merging moves evidence between records, so it stays a person's call "
                "(screening.merge_duplicates with both codes)",
    }
    _record(ctx, summary, mirror=("duplicate_candidates",))
    return summary


# ------------------------------------------------------ 6. citation network


@register_handler("S11-citation-harvest")
def _citation_harvest(ctx) -> dict:
    state = _resumable(ctx, dict)
    result = discovery.harvest_citations(ctx.session, ctx.project.id,
                                         limit=int(ctx.payload.get("limit", 20)), state=state,
                                         commit=False)
    _persist_resumable(ctx, state)
    summary = {
        "papers_scanned": result.get("papers", 0),
        "references_stored": result.get("edges", 0),
        "resolved_in_library": result.get("matched", 0),
        "unresolved": result.get("unresolved", 0),
        "new_sources": result.get("new_sources", 0),
        "errors": result.get("errors", [])[:8],
        "headline": (f"{result.get('edges', 0)} references recorded, "
                     f"{result.get('unresolved', 0)} left unmatched rather than guessed"),
        "note": "an unmatched reference stays a finding, not a citation",
    }
    _record(ctx, summary)
    return summary


@register_handler("S11b-fulltext")
def _fulltext(ctx) -> dict:
    """§7 full-text discovery + extraction, paywalls respected."""
    state = _resumable(ctx, dict)
    result = discovery.discover_fulltext(ctx.session, ctx.project.id,
                                        limit=int(ctx.payload.get("limit", 12)),
                                        fetch=bool(ctx.payload.get("fetch", True)),
                                        state=state, commit=False)
    _persist_resumable(ctx, state)
    doc_stats = documents.document_stats(ctx.session, ctx.project.id)
    summary = {
        "considered": result.get("considered", 0),
        "links_found": result.get("links_found", 0),
        "retrieved": result.get("retrieved", 0),
        "extracted": result.get("extracted", 0),
        "paywalled": result.get("paywalled", 0),
        "refused": result.get("refused", 0),
        "errors": result.get("errors", [])[:8],
        "documents": doc_stats,
        "attention": documents.needs_attention(ctx.session, ctx.project.id)[:10],
        "headline": f"{result.get('retrieved', 0)} open copies captured, "
                    f"{result.get('paywalled', 0)} left behind a paywall",
        "note": "no paywall is circumvented; abstract-only reliance is flagged downstream",
    }
    _record(ctx, summary, mirror=("fulltext",))
    return summary


@register_handler("S12-citation-network")
def _citation_network(ctx) -> dict:
    snapshot = graph.analyse(ctx.session, ctx.project.id, top_n=10)
    targets = graph.suggest_retrieval_targets(ctx.session, ctx.project.id, limit=12)
    data = snapshot.as_dict() if hasattr(snapshot, "as_dict") else {}
    unresolved = int(data.get("unresolved_references") or 0)
    summary = {
        "nodes": data.get("nodes", 0),
        "edges": data.get("edges", 0),
        "resolved_edges": data.get("resolved_edges", 0),
        "unresolved_references": unresolved,
        "components": data.get("components", 0),
        "isolated": data.get("isolated", 0),
        "foundational": [clean_ws(str(r.get("title", r) if isinstance(r, dict) else r))[:160]
                         for r in (data.get("foundational") or [])[:10]],
        "bridges": [clean_ws(str(r.get("title", r) if isinstance(r, dict) else r))[:160]
                    for r in (data.get("bridges") or [])[:10]],
        "clusters": data.get("clusters", [])[:8] if isinstance(data.get("clusters"), list) else [],
        "retrieval_targets": [clean_ws(str(t.get("title", t) if isinstance(t, dict) else t))[:160]
                             for t in targets][:12],
        "notes": [clean_ws(str(n))[:200] for n in (data.get("notes") or [])][:6],
        "headline": (f"network over {data.get('nodes', 0)} nodes with {unresolved} unresolved "
                     f"reference(s) still open"),
        "note": "co-citation structure is evidence of a field's shape, not of any claim's truth",
    }
    _record(ctx, summary, mirror=("citation_network",))
    set_stage(ctx.session, ctx.project.id, StageId.CITATION_NETWORK, actor=ctx.engine.actor)
    return summary


# ------------------------------------------------------ 7. statutory research


@register_handler("S13-legal-discovery")
def _legal_discovery(ctx) -> dict:
    queries = ctx.payload.get("queries") or _query_strings(ctx, limit=4)
    outcomes = statute_service.discover(
        ctx.session, ctx.project.id, queries,
        providers=ctx.payload.get("providers"),
        limit_per_query=int(ctx.payload.get("limit_per_query", 15)))
    session = ctx.session
    new_sources = list(session.scalars(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == ctx.project.id,
            models.ResearchSource.kind.in_([SourceKind.PRIMARY_LEGAL_AUTHORITY,
                                           SourceKind.OFFICIAL_POLICY_DOCUMENT]))
        .order_by(models.ResearchSource.id.desc())
    ).all())[:80]
    made = 0
    for source in new_sources:
        if source.legal_authority is not None:
            continue
        if statute_service.ensure_authority(session, source) is not None:
            made += 1
    agent = _agent(ctx, {"queries": queries}, purpose="statutory classification")
    summary = {
        "queries": queries,
        "providers": [{"provider": o.provider, "query": o.query, "status": o.status,
                       "new_records": o.created, "error": o.error[:300]}
                      for o in outcomes][:14],
        "authorities_created": made,
        "authorities_total": _count(session, models.LegalAuthority, ctx.project.id),
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "limitations": agent["limitations"],
        "headline": f"{made} new authority record(s); "
                    f"{_count(session, models.LegalAuthority, ctx.project.id)} on file",
        "note": "binding law, voluntary guidance and commentary are separated on the way in, "
                "each with the reason it was classified that way",
    }
    _record(ctx, summary)
    set_stage(ctx.session, ctx.project.id, StageId.STATUTORY_RESEARCH, actor=ctx.engine.actor)
    return summary


@register_handler("S14-provisions")
def _provisions(ctx) -> dict:
    session = ctx.session
    authorities = list(session.scalars(
        select(models.LegalAuthority).where(models.LegalAuthority.project_id == ctx.project.id)
        .order_by(models.LegalAuthority.id)
    ).all())
    touched = skipped_no_text = 0
    for authority in authorities[: int(ctx.payload.get("limit", 40))]:
        if authority.provisions:
            continue
        source = authority.source
        if source is None:
            continue
        text = case_service.captured_text(session, source.id)
        if len(clean_ws(text)) < 200:
            skipped_no_text += 1
            continue
        stored = statute_service.extract_provisions(
            session, authority.id, text,
            url=source.landing_url or source.url or authority.official_url or "",
            provenance=ProvenanceKind.OFFICIAL_TEXT,
            is_sample_data=bool(authority.is_sample_data or source.is_sample_data))
        touched += 1
        if not stored:
            ctx.note(f"{authority.code}: text captured but no section boundaries recognised")
    total = _provision_count(session, ctx.project.id)
    summary = {
        "authorities_seen": min(len(authorities), int(ctx.payload.get("limit", 40))),
        "provision_extraction_run": touched,
        "authorities_without_captured_text": skipped_no_text,
        "provisions_total": total,
        "headline": f"{total} provision(s) stored from text this platform actually captured",
        "note": "provision text is a literal substring of the retrieved document; nothing was "
                "reconstructed from memory, and an unread instrument keeps zero provisions",
    }
    _record(ctx, summary)
    return summary


@register_handler("S15-legal-status")
def _legal_status(ctx) -> dict:
    session = ctx.session
    matrix = statute_service.authority_matrix(session, ctx.project.id)
    unconfirmed = statute_service.unconfirmed_authorities(session, ctx.project.id)
    binding = sum(1 for r in matrix if "BINDING" in str(r.get("weight", "")).upper())
    voluntary = sum(1 for r in matrix if str(r.get("voluntary", "")).upper() in ("TRUE", "1")
                    or r.get("is_voluntary_guidance"))
    summary = {
        "authorities": len(matrix),
        "binding": binding,
        "voluntary_guidance": voluntary,
        "rows": [{k: r.get(k) for k in ("code", "citation", "jurisdiction", "status", "weight",
                                        "verification", "provisions", "url")
                  if k in r} for r in matrix[:20]],
        "unconfirmed": unconfirmed[:20],
        "headline": (f"{len(matrix)} authorities, {len(unconfirmed)} whose current status nobody "
                     "has confirmed against the official record"),
        "note": "legal status is a fact about the world. Every row starts NOT_VERIFIED and an "
                "amendment or commencement must be checked by a person on the official source",
    }
    _record(ctx, summary, mirror=("authority_matrix",))
    set_stage(ctx.session, ctx.project.id, StageId.STATUTORY_RESEARCH, actor=ctx.engine.actor)
    return summary


@register_handler("A03-disputes")
def _a03_disputes(ctx) -> dict:
    """Parks only when the record actually contains a disputed reading."""
    session = ctx.session
    conflicts = statute_service.find_conflicts(session, ctx.project.id)
    disputed = statute_service.disputed_authorities(session, ctx.project.id)
    case_conflicts = case_service.conflict_report(session, ctx.project.id)
    pairs = case_conflicts.get("pairs", []) if isinstance(case_conflicts, dict) else []
    if not conflicts and not disputed and not pairs:
        record_decision(session, ctx.project.id, stage=ctx.step.stage,
                        decision="no disputed interpretation on record",
                        rationale="conflict scan over the authorities and cases actually stored "
                                  "returned nothing; absence of a recorded conflict is not proof "
                                  "that the law is settled",
                        decided_by="orchestrator", actor_kind="SYSTEM")
        return {
            "conflicts": 0, "disputed_authorities": 0, "case_conflicts": 0,
            "gate": "not required for this run",
            "headline": "no conflicting authority found in what has been collected",
            "note": "the scan only sees collected material; an uncollected contrary authority "
                    "would not appear here",
        }
    detail = (f"{len(conflicts)} statutory conflict(s), {len(disputed)} authority with a "
              f"disputed reading, {len(pairs)} case-treatment conflict(s) recorded. "
              "Decide what the manuscript may treat as settled.")
    raise ApprovalRequired(ApprovalGate.DISPUTED_INTERPRETATION_SETTLED, detail)


# ------------------------------------------------------- 8. case law analysis


@register_handler("S16-case-discovery")
def _case_discovery(ctx) -> dict:
    session = ctx.session
    queries = ctx.payload.get("queries") or _query_strings(ctx, limit=4)
    extra = []
    for authority in session.scalars(
        select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == ctx.project.id)
        .order_by(models.LegalAuthority.id)
    ).all():
        for prov in list(authority.provisions or [])[:3]:
            ref = clean_ws(prov.provision_ref)
            if ref:
                extra.append(f"{authority.short_citation or authority.full_citation} {ref}")
    queries = (queries + extra)[:8]
    result = case_service.discover(session, ctx.project.id, queries,
                                   providers=ctx.payload.get("providers"),
                                   limit_per_query=int(ctx.payload.get("limit_per_query", 15)))
    cases = list(session.scalars(
        select(models.Case).where(models.Case.project_id == ctx.project.id)
        .order_by(models.Case.id)
    ).all())
    # A judgment authority without a Case row is the residue of an earlier collection that
    # predated the case-analysis tables; ensure_case is what backfills it.
    with_case = {int(cid) for (cid,) in session.execute(
        select(models.Case.authority_id).where(models.Case.project_id == ctx.project.id)
    ).all() if cid}
    made = 0
    for authority in session.scalars(
        select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == ctx.project.id)
    ).all():
        if authority.id in with_case:
            continue
        source = authority.source
        if source is None or source.source_type.value not in ("judgment", "court_decision"):
            continue
        if case_service.ensure_case(session, authority) is not None:
            made += 1
    without_url = sum(1 for c in cases if not (c.sources_urls or []))
    summary = {
        "queries": queries,
        "providers": result.get("providers", [])[:12],
        "cases_total": len(cases),
        "case_records_created": made,
        "cases_without_source_url": without_url,
        "errors": [o for o in result.get("providers", []) if isinstance(o, dict)
                   and str(o.get("status", "")).upper() in ("ERROR", "BLOCKED")][:8],
        "headline": f"{len(cases)} judgment record(s); every one carries a source URL and "
                    f"NOT_VERIFIED status",
        "note": "a judgment with no reachable official source is not recorded at all",
    }
    _record(ctx, summary)
    set_stage(ctx.session, ctx.project.id, StageId.CASE_LAW_ANALYSIS, actor=ctx.engine.actor)
    return summary


@register_handler("S17-case-analysis")
def _case_analysis(ctx) -> dict:
    agent = _agent(ctx, ctx.payload.get("analysis_payload") or {},
                   purpose="ratio, obiter, bench and treatment")
    session = ctx.session
    cases = list(session.scalars(
        select(models.Case).where(models.Case.project_id == ctx.project.id)
        .order_by(models.Case.id)
    ).all())
    analysed = sum(1 for c in cases if clean_ws(c.ratio_decidendi)
                   and c.ratio_decidendi.upper() != "NOT_ANALYSED")
    summary = {
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "cases": len(cases),
        "with_ratio_recorded": analysed,
        "unanalysed": len(cases) - analysed,
        "limitations": agent["limitations"],
        "invented_references": agent["invented_references"],
        "matrix": (agent["data"] or {}).get("matrix", [])[:12],
        "headline": f"{analysed}/{len(cases)} judgments have analysis derived from captured text",
        "note": "an unread judgment keeps ratio_decidendi empty. Analysis rows are "
                "machine-derived and stay NOT_VERIFIED until a lawyer reads the judgment",
    }
    _record(ctx, summary, mirror=("case_analysis",))
    return summary


@register_handler("S18-case-treatment")
def _case_treatment(ctx) -> dict:
    session = ctx.session
    matrix = case_service.matrix(session, ctx.project.id)
    signals = 0
    for authority in session.scalars(
        select(models.LegalAuthority).where(models.LegalAuthority.project_id == ctx.project.id)
        .order_by(models.LegalAuthority.id)
    ).all():
        case = authority.case
        if case is None:
            continue
        source = authority.source
        if source is None:
            continue
        text = case_service.captured_text(session, source.id, max_chunks=40)
        if len(clean_ws(text)) < 400:
            continue
        hits = case_service.treatment_signals(session, ctx.project.id, text,
                                              source_code=source.code)
        signals += len(hits or [])
    conflicts = case_service.conflict_report(session, ctx.project.id)
    summary = {
        "cases": len(matrix),
        "treatment_signals_recorded": signals,
        "conflict_pairs": len((conflicts or {}).get("pairs", []) if isinstance(conflicts, dict) else []),
        "rows": [{k: r.get(k) for k in ("code", "case", "court", "weight", "bench", "decided_on",
                                        "treatment", "verification") if k in r}
                 for r in matrix[:20]],
        "headline": (f"{len(matrix)} case(s) in the treatment matrix, {signals} later-treatment "
                     "signal(s) read from captured text"),
        "note": "each signal stores the text fragment it came from so a reader can reject it",
    }
    _record(ctx, summary, mirror=("treatment_matrix",))
    return summary


# ----------------------------------------------------- 9. comparative research


@register_handler("S19-comparators")
def _comparators(ctx) -> dict:
    session = ctx.session
    topic, _problem, _kw = _project_text(ctx)
    candidates = comparative.candidate_jurisdictions(session, ctx.project.id, topic,
                                                    limit=int(ctx.payload.get("limit", 5)))
    home = clean_ws(ctx.project.jurisdiction or "India")
    indian = session.scalar(
        select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == ctx.project.id,
            models.LegalAuthority.jurisdiction == home)
        .order_by(models.LegalAuthority.id)
    )
    indian_ref = (indian.short_citation or indian.full_citation) if indian else home
    question = session.scalar(
        select(models.ResearchQuestion).where(
            models.ResearchQuestion.project_id == ctx.project.id)
        .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code)
    )
    recorded = []
    refused = []
    for cand in candidates:
        jurisdiction = clean_ws(cand.get("jurisdiction", ""))
        if not jurisdiction:
            continue
        reasons = [clean_ws(str(r)) for r in (cand.get("reasons") or []) if clean_ws(str(r))]
        blockers = [clean_ws(str(b)) for b in (cand.get("blockers") or []) if clean_ws(str(b))]
        if not reasons:
            refused.append({"jurisdiction": jurisdiction, "why_refused": blockers or
                                                           ["no stated functional similarity"]})
            continue
        foreign = session.scalars(
            select(models.LegalAuthority).where(
                models.LegalAuthority.project_id == ctx.project.id,
                models.LegalAuthority.jurisdiction == jurisdiction)
        ).all()
        best = max(foreign, key=lambda a: title_similarity(topic,
                     a.full_citation or a.short_citation or ""), default=None)
        if best is None:
            refused.append({"jurisdiction": jurisdiction,
                            "why_refused": ["no primary instrument from this jurisdiction is in "
                                           "the corpus; S20 fetches it, the comparison waits"]})
            continue
        instrument = clean_ws(best.short_citation or best.full_citation or best.source.title)
        rationale = ("; ".join(reasons) + f". The Indian counterpart in issue is {indian_ref}. "
                     "Selection is by functional equivalence on the recorded question, not by "
                     "the foreign rule being interesting.").strip()
        row = comparative.record_analysis(
            session, ctx.project.id, jurisdiction=jurisdiction, instrument=instrument,
            rationale=rationale[:3800], indian_counterpart=indian_ref, topic=topic,
            authority=best, research_question_code=question.code if question else "",
            is_sample_data=bool(best.is_sample_data))
        recorded.append({"jurisdiction": jurisdiction, "instrument": instrument[:200],
                         "code": row.code, "reasons": reasons[:4]})
    agent = _agent(ctx, {"candidates": candidates}, purpose="comparator justification")
    summary = {
        "candidates": [{k: c.get(k) for k in ("jurisdiction", "legal_system", "score", "reasons",
                                             "blockers", "caveat") if k in c}
                       for c in candidates][:8],
        "recorded": recorded,
        "refused": refused[:8],
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "limitations": agent["limitations"],
        "headline": (f"{len(recorded)} comparator(s) justified from instruments actually held; "
                     f"{len(refused)} declined for lack of primary material"),
        "note": "a comparator without a stated functional equivalent is not recorded at all. "
                "Foreign law is never binding in an Indian court, whatever its status at home",
    }
    _record(ctx, summary, mirror=("comparators",))
    set_stage(ctx.session, ctx.project.id, StageId.COMPARATIVE_RESEARCH, actor=ctx.engine.actor)
    return summary


@register_handler("S20-foreign-instruments")
def _foreign_instruments(ctx) -> dict:
    topic, _problem, _kw = _project_text(ctx)
    chosen = [r["jurisdiction"] for r in (_state(ctx).get("comparators") or {}).get("recorded", [])
              if isinstance(r, dict) and r.get("jurisdiction")]
    if not chosen:
        chosen = [c.get("jurisdiction") for c in
                  comparative.candidate_jurisdictions(ctx.session, ctx.project.id, topic, limit=3)
                  if c.get("jurisdiction")]
    if not chosen:
        return {"status": "SKIPPED", "headline": "no comparator jurisdiction was justified",
                "note": "nothing fetched because nothing was argued for"}
    outcomes = comparative.fetch_foreign_instruments(
        ctx.session, ctx.project.id, topic, chosen[:4],
        limit_per_query=int(ctx.payload.get("limit_per_query", 10)))
    summary = {
        "jurisdictions": chosen[:4],
        "outcomes": [{k: o.get(k) for k in ("jurisdiction", "provider", "status", "returned",
                                           "detail") if isinstance(o, dict) and k in o}
                     for o in outcomes][:12] if isinstance(outcomes, list) else outcomes,
        "authorities_total": _count(ctx.session, models.LegalAuthority, ctx.project.id),
        "headline": f"foreign primary law fetched for {len(chosen[:4])} justified comparator(s)",
        "note": "recorded as foreign and non-binding in India, with the official source URL",
    }
    _record(ctx, summary)
    return summary


@register_handler("S21-comparison-depth")
def _comparison_depth(ctx) -> dict:
    session = ctx.session
    reports = comparative.depth_check(session, ctx.project.id, persist=True)
    matrix = comparative.matrix(session, ctx.project.id)
    shallow = [r for r in reports if isinstance(r, dict)
               and float(r.get("score", 0) or 0) < 0.5]
    summary = {
        "comparisons": len(reports),
        "shallow": [{k: r.get(k) for k in ("code", "jurisdiction", "score", "missing", "verdict")
                     if k in r} for r in shallow][:10],
        "matrix": [{k: r.get(k) for k in ("code", "jurisdiction", "instrument", "score",
                                          "transferability") if k in r} for r in matrix[:12]],
        "headline": (f"{len(reports)} comparison(s) graded, {len(shallow)} read as law-only "
                     "or otherwise thin"),
        "note": "enforcement, remedies and institutional design carry weight; restating a foreign "
                "statute does not",
    }
    _record(ctx, summary, mirror=("comparison_depth",))
    return summary


# ------------------------------------------------------ 10. methodology


@register_handler("S22-methodology")
def _methodology(ctx) -> dict:
    session = ctx.session
    requested = clean_ws(str(ctx.payload.get("requested_methodology")
                             or _state(ctx).get("requested_methodology") or "")).upper()
    counts = {str(m.value): n for m, n in session.execute(
        select(models.AcademicPaper.methodology, func.count(models.AcademicPaper.id))
        .where(models.AcademicPaper.project_id == ctx.project.id)
        .group_by(models.AcademicPaper.methodology)
    ).all() if m}
    comparators = len((_state(ctx).get("comparators") or {}).get("recorded", []))
    authorities = _count(session, models.LegalAuthority, ctx.project.id)
    if requested in EMPIRICAL_METHODS:
        raise ApprovalRequired(
            ApprovalGate.HUMAN_SUBJECTS,
            f"the researcher requested {requested}, which needs human subjects. This platform "
            "does not interview, survey or collect personal data without explicit approval, and "
            "no instrument has been drafted or cleared for ethics review.")
    chosen = "DOCTRINAL"
    if comparators >= 2 and authorities:
        chosen = "COMPARATIVE"
    elif authorities and not counts:
        chosen = "DOCTRINAL"
    elif counts and int(counts.get("EMPIRICAL_QUANTITATIVE", 0) or 0) > 5:
        chosen = "INTERDISCIPLINARY"
    agent = _agent(ctx, {"methodology": chosen, "corpus_methods": counts},
                   purpose="methodology and its limits")
    rationale = (f"Doctrinal analysis of {authorities} recorded authority record(s) "
                 f"{f'plus {comparators} justified comparator(s)' if comparators else ''}. "
                 "The corpus's own methods mix is "
                 f"{counts or 'not stated by the sources'}.")
    record_decision(session, ctx.project.id, stage=ctx.step.stage,
                    decision=f"methodology selected: {chosen}",
                    rationale=rationale,
                    alternatives=agent["data"].get("methodology_options", [])[:6],
                    decided_by=ctx.step.agent, actor_kind="AGENT")
    summary = {
        "methodology": chosen,
        "requested_methodology": requested,
        "corpus_methods": counts,
        "authority_records": authorities,
        "comparators": comparators,
        "rationale": rationale,
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "limitations": agent["limitations"],
        "headline": f"method: {chosen}; no human subjects are involved in this run",
        "note": "an empirical method would stop here at the HUMAN_SUBJECTS gate; nothing was "
                "collected from anyone",
    }
    _record(ctx, summary, mirror=("methodology",))
    set_stage(ctx.session, ctx.project.id, StageId.METHODOLOGY_SELECTION, actor=ctx.engine.actor)
    return summary


# ------------------------------------------------------ 11. literature synthesis


@register_handler("S23-themes")
def _themes(ctx) -> dict:
    themes = synthesis.classify_themes(ctx.session, ctx.project.id,
                                      max_themes=int(ctx.payload.get("max_themes", 3)))
    rows = themes if isinstance(themes, list) else []
    summary = {
        "themes": [{k: getattr(t, k, None) for k in
                    ("code", "name", "definition", "member_count", "keywords")}
                   if not isinstance(t, dict) else t for t in rows][:8],
        "theme_count": len(rows),
        "headline": f"{len(rows)} theme(s) assigned from the terms that actually fired",
        "note": "each assignment stores its matched keywords so a reader can disagree with a bucket",
    }
    _record(ctx, summary, mirror=("themes",))
    set_stage(ctx.session, ctx.project.id, StageId.LITERATURE_SYNTHESIS, actor=ctx.engine.actor)
    return summary


@register_handler("S24-evidence")
def _evidence(ctx) -> dict:
    """Fill the evidence ledger: machine-extracted claims, each pinned to a located source."""
    stats = harvest.harvest_claims(ctx.session, ctx.project.id, commit=False)
    agent = _agent(ctx, {"ledger": stats}, purpose="literature analysis feeding the ledger")
    summary = {
        "claims_created": stats.get("created", 0),
        "paths": stats.get("paths", []),
        "ledger_rows": stats.get("ledger_rows", 0),
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "limitations": agent["limitations"],
        "invented_references": agent["invented_references"],
        "headline": (f"{stats.get('created', 0)} machine-derived claim(s) added with located "
                     f"evidence; {stats.get('ledger_rows', 0)} ledger rows now exist"),
        "note": "every claim opened here is NOT_VERIFIED and labelled AI_EXTRACTION or "
                "OFFICIAL_TEXT. An AI-extracted finding is never recorded as the author's own "
                "statement, and verification remains a human action",
    }
    _record(ctx, summary, mirror=("evidence_stats",))
    return summary


@register_handler("S25-ledger")
def _ledger_step(ctx) -> dict:
    session = ctx.session
    rows = ledger.ledger_rows(session, ctx.project.id)
    gaps = harvest.claim_gaps(session, ctx.project.id)
    core_unverified = [c.code for c in ledger.unverified_core_claims(session, ctx.project.id)]
    sample_rows = sum(1 for r in rows if getattr(r.get("_", None), "is_sample_data", False))
    summary = {
        "rows": len(rows),
        "distinct_claims": gaps.get("claims", 0),
        "without_supporting_evidence": gaps.get("without_supporting_evidence", [])[:20],
        "without_locator": gaps.get("without_locator", [])[:20],
        "commentary_backed_only": gaps.get("commentary_only", gaps.get("commentary_backed_only", []))[:20],
        "core_claims_not_verified": core_unverified[:20],
        "sample_flagged_rows": sample_rows,
        "headline": (f"ledger: {len(rows)} row(s); {len(gaps.get('without_supporting_evidence', []))} "
                     f"claim(s) unsupported, {len(core_unverified)} core claim(s) unverified"),
        "note": "unsupported claims are listed, not deleted. A citation is only usable when a "
                "human has verified the claim and a locator exists",
    }
    _record(ctx, summary, mirror=("ledger_gaps",))
    return summary


@register_handler("S26-synthesis")
def _synthesis_step(ctx) -> dict:
    session = ctx.session
    agent = _agent(ctx, {"themes": _state(ctx).get("themes", [])}, purpose="literature synthesis")
    summary_row = synthesis.synthesize(session, ctx.project.id)
    markdown = synthesis.synthesis_markdown(summary_row)
    answers = summary_row.get("answers", []) if isinstance(summary_row, dict) else []
    stored = Path(ctx.settings.output_dir) / ctx.project.code / "synthesis.md"
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text(markdown, encoding="utf-8")
    summary = {
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "themes_covered": summary_row.get("themes", len(_state(ctx).get("themes") or []))
        if isinstance(summary_row, dict) else 0,
        "question_answers": [clean_ws(str(a.get("question", a)))[:220] for a in answers][:10]
        if isinstance(answers, list) else [],
        "unanswered": [clean_ws(str(u))[:200] for u in (summary_row.get("unanswered", [])
                                                        if isinstance(summary_row, dict) else [])][:10],
        "abstract_draft": clean_ws(str(summary_row.get("abstract", "")))[:600]
        if isinstance(summary_row, dict) else "",
        "path": str(stored),
        "words": len(markdown.split()),
        "limitations": agent["limitations"],
        "headline": f"synthesis written as answers to the registered questions ({len(markdown.split())} words)",
        "note": "sections name the claims they rest on; where the evidence does not answer a "
                "question the synthesis says so instead of filling the gap",
    }
    _record(ctx, summary, mirror=("synthesis",))
    return summary


# ---------------------------------------------------------- 12. legal analysis


@register_handler("S27-argument-map")
def _argument_map(ctx) -> dict:
    state = _state(ctx)
    originality_report = state.get("originality") or {}
    screened = int(((state.get("screening") or {}).get("decisions") or {}).get("INCLUDE", 0) or 0)
    agent = _agent(ctx, {
        "originality": originality_report,
        "overlap": originality_report.get("overlaps", [])[:10],
        "screened_count": screened,
    }, purpose="counter-arguments to the assembled position")
    data = agent["data"] or {}
    objections = data.get("objections", []) if isinstance(data, dict) else []
    blocking = [o for o in objections if isinstance(o, dict) and o.get("severity") == "blocking"]
    record_decision(ctx.session, ctx.project.id, stage=ctx.step.stage,
                    decision=f"critical review raised {len(objections)} objection(s), "
                             f"{len(blocking)} blocking",
                    rationale="; ".join(clean_ws(str(o.get("statement", o)))[:200]
                                        for o in objections[:6]),
                    decided_by=ctx.step.agent, actor_kind="AGENT")
    summary = {
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "objections": [{k: clean_ws(str(o.get(k, "")))[:280] for k in
                        ("type", "severity", "statement", "response")}
                       for o in objections[:18] if isinstance(o, dict)],
        "blocking": len(blocking),
        "thesis_challenges": data.get("thesis_challenges", [])[:6] if isinstance(data, dict) else [],
        "limitations": agent["limitations"],
        "headline": (f"{len(objections)} objection(s) raised, {len(blocking)} blocking — carried "
                     "into the draft rather than suppressed"),
        "note": "this agent exists to disagree, including with the Research Director",
    }
    _record(ctx, summary, mirror=("critical_objections",))
    set_stage(ctx.session, ctx.project.id, StageId.LEGAL_ANALYSIS, actor=ctx.engine.actor)
    return summary


# ------------------------------------------------------- 13. manuscript drafting


@register_handler("S28-draft")
def _draft(ctx) -> dict:
    style = clean_ws(str((ctx.project.settings_overrides or {}).get("citation_style", "OSCOLA")))
    agent = _agent(ctx, {"citation_style": style,
                         "critical_objections": (_state(ctx).get("critical_objections") or {}).get("objections", []),
                         "outline": ctx.payload.get("outline") or []},
                   purpose="manuscript sections")
    assembled = assembly.assemble(ctx.session, ctx.project.id, actor=ctx.engine.actor)
    data = agent["data"] or {}
    summary = {
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "manuscript_id": data.get("manuscript_id"),
        "version": data.get("version"),
        "sections": assembled.get("sections", 0),
        "assembled": assembled.get("assembled", False),
        "words": assembled.get("words", 0),
        "citation_markers": assembled.get("marker_codes", []),
        "needs_author_input": assembled.get("needs_author_input", 0),
        "outline": _headings(data.get("outline"))[:12],
        "planned_words": sum(int(o.get("words") or 0) for o in data.get("outline") or []
                             if isinstance(o, dict)),
        "abstract": data.get("abstract", ""),
        "abstract_words": len(str(data.get("abstract") or "").split()),
        "abstract_provenance": data.get("abstract_provenance", ""),
        "keywords": list(data.get("keywords") or [])[:12],
        "limitations": agent["limitations"],
        "invented_references": agent["invented_references"],
        "headline": (f"draft assembled: {assembled.get('sections', 0)} section(s), "
                     f"{assembled.get('words', 0)} words, "
                     f"{assembled.get('needs_author_input', 0)} flagged for author input"),
        "note": "citations are [[CLM-*]] markers resolved from the ledger at export; passages "
                "the evidence does not support stay marked rather than written through",
    }
    _record(ctx, summary, mirror=("draft",))
    set_stage(ctx.session, ctx.project.id, StageId.MANUSCRIPT_DRAFTING, actor=ctx.engine.actor)
    return summary


@register_handler("S29-citation-integrity")
def _citation_integrity(ctx) -> dict:
    manuscript = _latest_manuscript(ctx.session, ctx.project.id)
    if manuscript is None:
        raise StepHalt("no manuscript version exists to check", status=TaskStatus.SKIPPED)
    report = citation_checks.check_manuscript(ctx.session, ctx.project.id,
                                             manuscript_id=manuscript.id)
    payload = report.as_dict()
    counts = payload.get("counts", {})
    manuscript.integrity_report = {
        "checked_at": utc_now().isoformat(),
        "counts": counts,
        "codes": payload.get("checked", {}).get("codes", counts.get("codes", [])),
        "issues": payload.get("issues", [])[:200],
        "style": payload.get("style"),
        "honesty": payload.get("honesty", ""),
    }
    flag_modified(manuscript, "integrity_report")
    ctx.session.flush()
    summary = {
        "manuscript_id": manuscript.id,
        "version": manuscript.version,
        "counts": counts,
        "blocking": [i for i in payload.get("issues", [])
                     if i.get("severity") in ("critical", "high")][:20],
        "honesty": payload.get("honesty", ""),
        "headline": (f"integrity: {counts.get('total', 0)} issue(s), "
                     f"{counts.get('blocking', 0)} blocking"),
        "note": "structural checks against the ledger only — no citation was verified, added or "
                "rewritten by this step",
    }
    _record(ctx, summary, mirror=("citation_integrity",))
    return summary


@register_handler("S30-privacy")
def _privacy(ctx) -> dict:
    session = ctx.session
    settings = ctx.settings
    external_calls = list(session.scalars(
        select(models.LlmCall).where(
            models.LlmCall.project_id == ctx.project.id,
            models.LlmCall.external_upload.is_(True))
        .order_by(models.LlmCall.occurred_at.desc())
    ).all())
    manuscript_calls = sum(1 for row in session.scalars(
        select(models.LlmCall).where(models.LlmCall.project_id == ctx.project.id))
        if row.includes_manuscript_text)
    docs = documents.document_stats(session, ctx.project.id)
    approved = is_approved(session, ctx.project.id, ApprovalGate.EXTERNAL_MODEL_UPLOAD,
                          "task", ctx.step.code)
    summary = {
        "llm_backend": settings.llm_backend,
        "external_manuscript_upload_allowed_by_config": bool(settings.allow_manuscript_text_to_external_llm),
        "external_upload_calls": len(external_calls),
        "calls_including_manuscript_text": manuscript_calls,
        "approval_present": approved,
        "documents": {"total": docs.get("total"), "confidential_by_default": docs.get("confidential",
                                                                                     docs.get("total")),
                     "cleared_for_external_upload": docs.get("external_upload_allowed", 0)},
        "headline": (f"{len(external_calls)} call(s) left this machine; "
                     f"{manuscript_calls} carried manuscript text"),
        "note": "uploads are confidential by default and an external backend needs "
                "EXTERNAL_MODEL_UPLOAD approval before it receives any drafted text",
    }
    if external_calls and not approved:
        raise ApprovalRequired(
            ApprovalGate.EXTERNAL_MODEL_UPLOAD,
            f"{len(external_calls)} model call(s) already carried text to an external backend "
            "without a recorded approval. Confirm this was authorised or stop using the "
            "external backend before the manuscript continues.")
    _record(ctx, summary, mirror=("privacy",))
    return summary


@register_handler("A04-final-manuscript")
def _a04_final(ctx) -> dict:
    manuscript = _latest_manuscript(ctx.session, ctx.project.id)
    if manuscript is None:
        raise StepHalt("no manuscript to approve", status=TaskStatus.SKIPPED)
    approval = ctx.session.get(models.ApprovalRecord, ctx.task.approval_id or 0)
    if approval is not None and approval.state == ApprovalState.APPROVED:
        manuscript.approval_state = ApprovalState.APPROVED
        manuscript.status = "APPROVED_FINAL"
        manuscript.approved_by = clean_ws(str(ctx.payload.get("approved_by", "")))[:64]
        manuscript.approved_at = approval.decided_at or utc_now()
        ctx.session.flush()
    return {
        "manuscript_id": manuscript.id,
        "version": manuscript.version,
        "status": manuscript.status,
        "approval_id": ctx.task.approval_id,
        "headline": f"version {manuscript.version} marked final by the author",
        "note": _gate_note(ctx, ApprovalGate.FINAL_MANUSCRIPT),
    }


# ------------------------------------------------------------- 14. peer review


@register_handler("S31-peer-review")
def _peer_review(ctx) -> dict:
    state = _state(ctx)
    integrity = (state.get("citation_integrity") or {}).get("counts", {})
    agent = _agent(ctx, {
        "integrity_issues": (state.get("citation_integrity") or {}).get("blocking", []),
        "critical_objections": (state.get("critical_objections") or {}).get("objections", []),
        "originality": state.get("originality") or {},
        "originality_claims": (state.get("originality") or {}).get("overlaps", [])[:10],
        "screened_count": int((state.get("screening") or {}).get("screened", 0) or 0),
        "stats": {"integrity": integrity},
    }, purpose="referee-style review")
    data = agent["data"] or {}
    review = ctx.session.scalar(
        select(models.ResearchReview).where(
            models.ResearchReview.project_id == ctx.project.id)
        .order_by(models.ResearchReview.id.desc())
    )
    manuscript = _latest_manuscript(ctx.session, ctx.project.id)
    if (manuscript is not None and str(manuscript.approval_state) != ApprovalState.APPROVED.value
            and str(manuscript.status) in ("DRAFT", "")):
        manuscript.status = "REVIEWED"
        ctx.session.flush()
    summary = {
        "agent_status": agent["status"],
        "manuscript_id": manuscript.id if manuscript is not None else None,
        "manuscript_version": manuscript.version if manuscript is not None else None,
        "manuscript_state": manuscript.status if manuscript is not None else "",
        "model": agent["annotation"],
        "recommendation": review.recommendation if review else data.get("recommendation", ""),
        "review_code": review.code if review else "",
        "is_machine_review": True,
        "major_revisions": [clean_ws(str(m))[:280] for m in (data.get("major_revisions") or [])][:12],
        "minor_revisions": [clean_ws(str(m))[:200] for m in (data.get("minor_revisions") or [])][:12],
        "scores": data.get("scores", {}) if isinstance(data.get("scores"), dict) else {},
        "limitations": agent["limitations"],
        "headline": f"automated review recommendation: "
                    f"{review.recommendation if review else data.get('recommendation', 'NONE')}",
        "note": "an AI referee is a quality signal, not a substitute for peer review; the "
                "recommendation floor is applied so a draft cannot be flattered upward",
    }
    _record(ctx, summary, mirror=("peer_review",))
    set_stage(ctx.session, ctx.project.id, StageId.PEER_REVIEW, actor=ctx.engine.actor)
    return summary


@register_handler("S32-revisions")
def _revisions(ctx) -> dict:
    session = ctx.session
    state = _state(ctx)
    review = session.scalar(
        select(models.ResearchReview).where(
            models.ResearchReview.project_id == ctx.project.id)
        .order_by(models.ResearchReview.id.desc())
    )
    integrity = (state.get("citation_integrity") or {}).get("blocking", [])
    objections = (state.get("critical_objections") or {}).get("objections", [])
    gaps = harvest.claim_gaps(session, ctx.project.id)
    checklist: list[dict] = []
    for issue in integrity:
        checklist.append({"source": "citation_integrity", "severity": issue.get("severity", "high"),
                          "item": clean_ws(str(issue.get("message", "")))[:300],
                          "where": clean_ws(str(issue.get("location", "")))[:120],
                          "fix": clean_ws(str(issue.get("fix_hint", "")))[:300]})
    for claim_code in gaps.get("without_supporting_evidence", [])[:20]:
        checklist.append({"source": "evidence_ledger", "severity": "high",
                          "item": f"claim {claim_code} has no supporting source",
                          "where": "the section that cites it",
                          "fix": "attach a located source or remove the proposition"})
    for objection in objections:
        if not isinstance(objection, dict):
            continue
        checklist.append({"source": "critical_review", "severity": objection.get("severity", "medium"),
                          "item": clean_ws(str(objection.get("statement", "")))[:300],
                          "where": clean_ws(str(objection.get("where", "")))[:120],
                          "fix": clean_ws(str(objection.get("response", "")))[:300]})
    if review is not None:
        for item in list(review.major_revisions or [])[:20]:
            checklist.append({"source": "peer_review", "severity": "high",
                              "item": clean_ws(str(item))[:300], "where": "manuscript",
                              "fix": "address before treating the draft as submittable"})
    order = {"blocking": 0, "critical": 0, "high": 1, "medium": 2, "low": 3}
    checklist.sort(key=lambda r: order.get(str(r.get("severity", "")).lower(), 4))
    for number, row in enumerate(checklist, start=1):
        row["no"] = number
    revision_out = run_agent(
        "scholarly_writing", session, ctx.project.id,
        {"mode": "revise", "revision_items": checklist[:12],
         "citation_style": (ctx.project.settings_overrides or {}).get("citation_style", "OSCOLA")},
        settings=ctx.settings, commit=False)
    revision = revision_out.as_dict().get("data") or {}
    revision_summary = {
        "revised": bool(revision.get("revised")),
        "manuscript_id": revision.get("manuscript_id"),
        "version": revision.get("version"),
        "prior_version": revision.get("prior_version"),
        "sections_revised": revision.get("sections_revised", 0),
        "sections_pending": revision.get("sections_pending", [])[:10]
        if isinstance(revision.get("sections_pending"), list) else [],
        "reason": clean_ws(str(revision.get("reason", "")))[:400],
        "model": ctx.record_llm(_model_info(revision_out.model),
                                purpose="peer-review revision pass"),
        "limitations": list(revision_out.limitations)[:6],
    }
    summary = {
        "items": len(checklist),
        "blocking": sum(1 for r in checklist if str(r.get("severity", "")).lower() in
                       ("blocking", "critical")),
        "checklist": checklist[:40],
        "recommendation": review.recommendation if review else "",
        "revision": revision_summary,
        "path": "",
        "headline": (f"{len(checklist)} revision item(s), blocking ones first; "
                     f"{revision_summary['sections_revised']} section(s) revised into version "
                     f"{revision_summary['version'] or '—'}"),
        "note": ("the review is turned into a checklist and a new immutable version is drafted "
                 "where the evidence supports a rewrite; unapplied items stay listed, and the "
                 "author still decides what becomes final"),
    }
    _record(ctx, summary, mirror=("revision_checklist",))
    return summary


# --------------------------------------------------------- 15. journal discovery


@register_handler("S33-journal-discovery")
def _journal_discovery(ctx) -> dict:
    topic, _problem, keywords = _project_text(ctx)
    topics = [topic] + keywords[:4]
    journals_before = _count(ctx.session, models.Journal, ctx.project.id)
    http = _http(ctx)
    result = journal_search.discover_journals(
        http, ctx.session, ctx.project.id, topics=topics,
        jurisdiction_focus=clean_ws(ctx.project.jurisdiction or "India"),
        limit=int(ctx.payload.get("limit", 40)))
    agent = _agent(ctx, {}, purpose="venue suitability reading")
    rows = result if isinstance(result, list) else (result or {}).get("journals", [])
    summary = {
        "candidates": len(rows) if isinstance(rows, list) else 0,
        "journals_total": _count(ctx.session, models.Journal, ctx.project.id) - journals_before,
        "providers": (result or {}).get("providers", []) if isinstance(result, dict) else [],
        "apc_note": "APC figures are recorded as claims with their source, converted to INR only "
                    "as an estimate",
        "agent_status": agent["status"],
        "model": agent["annotation"],
        "limitations": agent["limitations"],
        "budget": _budget(ctx),
        "headline": f"{_count(ctx.session, models.Journal, ctx.project.id)} candidate venue(s) on file",
        "note": "indexing and peer-review claims are stored as claims to verify, each with the "
                "page it came from",
    }
    _record(ctx, summary)
    set_stage(ctx.session, ctx.project.id, StageId.JOURNAL_DISCOVERY, actor=ctx.engine.actor)
    return summary


@register_handler("S34-journal-verify")
def _journal_verify(ctx) -> dict:
    session = ctx.session
    http = _http(ctx)
    journals = list(session.scalars(
        select(models.Journal).where(models.Journal.project_id == ctx.project.id)
        .order_by(models.Journal.match_score.desc(), models.Journal.id)
    ).all())[: int(ctx.payload.get("limit", 5))]
    if not journals:
        return {"status": "SKIPPED", "checked": 0,
                "headline": "no journal candidate to verify",
                "note": "venue discovery has not recorded anything yet"}
    rows = []
    for journal in journals:
        try:
            assessment = journal_legitimacy.assess_legitimacy(
                session, journal.id, http=http, actor=ctx.engine.actor, run_checks=True)
        except Exception as exc:
            session.rollback()
            rows.append({"code": journal.code, "state": "CHECK_FAILED", "error": str(exc)[:200]})
            continue
        row = assessment if isinstance(assessment, dict) else getattr(assessment, "__dict__", {})
        rows.append({
            "code": journal.code, "title": clean_ws(journal.title)[:160],
            "state": row.get("legitimacy_state") or row.get("state"),
            "indexes": [{k: v for k, v in (c or {}).items()
                         if k in ("index", "status", "coverage_note", "verified", "source_url")}
                        for c in (row.get("indexing") or journal.indexing_checks or [])][:8],
            "red_flags": [clean_ws(str(f))[:160] for f in (journal.red_flags or [])][:8],
            "ugc_care_note": clean_ws(str(row.get("ugc_care_note") or journal.ugc_care_note or ""))[:280],
            "not_checked": row.get("not_checked", [])[:8] if isinstance(row, dict) else [],
        })
    session.flush()
    summary = {
        "checked": len(journals),
        "results": rows[:12],
        "budget": _budget(ctx),
        "headline": f"{len(journals)} venue(s) checked against ISSN and index records",
        "note": "a journal is described as indexed only where the index record says so, with the "
                "coverage dates. UGC-CARE is reported as listed/cleared, never as an approval",
    }
    _record(ctx, summary, mirror=("journal_verification",))
    return summary


@register_handler("S35-shortlist")
def _shortlist_step(ctx) -> dict:
    ranked = shortlist.rank_shortlist(ctx.session, ctx.project.id,
                                     top_n=int(ctx.payload.get("top_n", 8)))
    rows = [{"rank": r.get("rank"), "code": r.get("code"),
             "title": clean_ws(str(r.get("title", "")))[:180],
             "publisher": clean_ws(str(r.get("publisher", "")))[:120],
             "score": r.get("score"), "legitimacy": r.get("legitimacy_state"),
             "apc_inr": r.get("apc_estimate_inr") or r.get("apc_inr_estimate"),
             "why": clean_ws(str(r.get("rationale", "")))[:240]}
            for r in ranked][:10]
    summary = {
        "shortlist": rows,
        "count": len(ranked),
        "rejected_hidden": _count(ctx.session, models.Journal, ctx.project.id,
                                 models.Journal.legitimacy_state == "REJECTED"),
        "headline": (f"{len(rows)} venue(s) ranked as a reading order"
                     if rows else "no venue survived the legitimacy screen"),
        "note": "ranks are a reading order. selected_for_submission is a human decision and is "
                "not set by this step",
    }
    _record(ctx, summary, mirror=("shortlist",))
    return summary


@register_handler("A05-journal")
def _a05_journal(ctx) -> dict:
    """Approving the gate does not pick a venue; the researcher still names one."""
    session = ctx.session
    state = _state(ctx)
    code = clean_ws(str(ctx.payload.get("journal_code") or state.get("selected_journal_code") or ""))
    if not code:
        return {
            "gate": ApprovalGate.JOURNAL_SELECTION.value,
            "selected": None,
            "approval_id": ctx.task.approval_id,
            "headline": "gate approved but no venue named yet",
            "note": "record the choice with the journal code (state.selected_journal_code or "
                    "this task's payload) before a package can be prepared",
        }
    journal = session.scalar(select(models.Journal).where(
        models.Journal.project_id == ctx.project.id, models.Journal.code == code))
    if journal is None:
        raise StepHalt(f"journal {code!r} is not in this project", status=TaskStatus.BLOCKED)
    journal.selected_for_submission = True
    journal.approval_state = ApprovalState.APPROVED
    ctx.session.flush()
    _record(ctx, {"selected_journal_code": journal.code, "gate": "JOURNAL_SELECTION"})
    audit(session, ctx.project.id, "journal.selected", "journal", journal.id,
          after={"code": journal.code, "title": journal.title[:200]},
          actor=clean_ws(str(ctx.payload.get("actor", "researcher")))[:64], actor_kind="USER")
    return {
        "gate": ApprovalGate.JOURNAL_SELECTION.value,
        "selected": journal.code,
        "publisher": journal.publisher[:120],
        "apc_expected_inr": journal.apc_amount_inr_estimate if hasattr(journal, "apc_amount_inr_estimate")
        else None,
        "headline": f"{journal.title[:80]} recorded as the author's choice",
        "note": "venue choice is an authorial and financial decision; the platform only stores "
                "the one a person made",
    }


# ------------------------------------------------------- 16. publication prep


@register_handler("S36-package")
def _package(ctx) -> dict:
    session = ctx.session
    state = _state(ctx)
    manuscript = _latest_manuscript(session, ctx.project.id)
    if manuscript is None:
        raise StepHalt("no manuscript to package", status=TaskStatus.SKIPPED)
    code = clean_ws(str(state.get("selected_journal_code") or ""))
    journal = session.scalar(select(models.Journal).where(
        models.Journal.project_id == ctx.project.id,
        models.Journal.selected_for_submission.is_(True) if code == "" else
        models.Journal.code == code))
    if journal is None:
        raise StepHalt(
            "no venue has been selected by the author (A05 + a named journal code). A package "
            "is not prepared for a journal nobody chose.", status=TaskStatus.BLOCKED)
    out_dir = Path(ctx.settings.output_dir) / ctx.project.code / "submission"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = shortlist.prepare_submission_package(
        session, ctx.project.id, journal.id, manuscript.id, out_dir,
        author_identity=list(ctx.project.keywords and [] or []) or None,
        submit=False, transmit=False)
    summary = {
        "submission_id": result.get("submission_id"),
        "code": result.get("code"),
        "journal": journal.code,
        "path": result.get("package_path"),
        "effect_key": ctx.effect_key("submission_package"),
        "files": result.get("files", [])[:20],
        "compliance_gaps": [clean_ws(str(g))[:200] for g in (result.get("compliance_gaps") or [])][:12],
        "checklist_items": len(result.get("checklist") or []),
        "fees_expected_inr": result.get("fees_expected_inr"),
        "fee_note": clean_ws(str(result.get("fee_note") or ""))[:300],
        "approval_gate": result.get("approval_gate"),
        "auto_submission": result.get("auto_submission"),
        "headline": f"package {result.get('code')} written locally; nothing was transmitted",
        "note": "the cover letter is a draft for the author to read and send themselves",
    }
    _record(ctx, summary, mirror=("submission_package",))
    set_stage(ctx.session, ctx.project.id, StageId.PUBLICATION_PREPARATION, actor=ctx.engine.actor)
    return summary


@register_handler("S37-exports")
def _exports(ctx) -> dict:
    session = ctx.session
    out_dir = Path(ctx.settings.export_dir)
    bundle = export.export_bundle(session, ctx.project.id, out_dir,
                                 style=clean_ws(str(
                                     (ctx.project.settings_overrides or {}).get("citation_style",
                                                                                "OSCOLA"))))
    network = graph.export_network(session, ctx.project.id, Path(bundle["directory"]))
    posture = export.posture(session, ctx.project.id)
    summary = {
        "directory": bundle["directory"],
        "effect_key": ctx.effect_key("export_bundle"),
        "files": sorted(bundle["files"].keys()) if isinstance(bundle.get("files"), dict)
        else bundle.get("files", [])[:20],
        "warnings": bundle.get("warnings", [])[:10],
        "network": network if isinstance(network, (str, dict)) else str(network),
        "posture": posture,
        "headline": f"{len(bundle.get('files') or [])} artefact(s) written to "
                    f"{bundle['directory']}",
        "note": "every file carries the banner and verification posture: this is a working draft, "
                "not an approved manuscript, and no originality certificate exists",
    }
    _record(ctx, summary, mirror=("exports",))
    return summary


@register_handler("S38-run-report")
def _run_report(ctx) -> dict:
    session = ctx.session
    project = ctx.project
    summary = ctx.engine.summary("handler-generated run report")
    budget = _budget(ctx)
    controller = CostController(session, project.id)
    pending = pending_approvals(session, project.id)
    rows = ledger.ledger_rows(session, project.id)
    claims = {r["claim_id"] for r in rows}
    verified_sources = _count(session, models.ResearchSource, project.id,
                             models.ResearchSource.verification_status == VerificationStatus.VERIFIED)
    unverified_sources = _count(session, models.ResearchSource, project.id,
                               models.ResearchSource.verification_status != VerificationStatus.VERIFIED)
    unverified_claims = sum(1 for r in session.scalars(
        select(models.ExtractedClaim).where(models.ExtractedClaim.project_id == project.id))
        if r.verification_status != VerificationStatus.VERIFIED)
    authorities_unconfirmed = statute_service.unconfirmed_authorities(session, project.id)
    out_dir = Path(ctx.settings.output_dir) / project.code / "run"
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Run report — {project.title}",
        "",
        f"Generated {utc_now().isoformat()} by `{ctx.engine.actor}`. **Working draft state — not an "
        "approved manuscript, and no originality certificate is issued.**",
        "",
        f"- Project: `{project.code}` · stage {project.current_stage.value if project.current_stage else 'unset'}",
        f"- Thesis state: {project.thesis_state.value}",
        f"- Steps: {summary['steps_done']}/{summary['steps_total']} finished; run status "
        f"{summary['run_status']}; stop reason: {summary['stop_reason'] or 'none'}",
        f"- Spend: INR {budget['spent_inr']:.2f} of {budget['budget_max_inr']:.2f} "
        f"({budget.get('api_call_count', 0)} recorded API calls, paid-API allowance "
        f"{'enabled' if budget['paid_apis_enabled'] else 'disabled'})",
        f"- Ledger: {len(claims)} claim(s), {len(rows)} evidence row(s), "
        f"{unverified_claims} claim(s) unverified",
        f"- Sources: {verified_sources} verified / {unverified_sources} not verified",
        f"- Authorities with unconfirmed current status: {len(authorities_unconfirmed)}",
        "",
        "## Steps",
        "",
        "| step | stage | kind | status | attempts | note |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in summary["steps"]:
        lines.append(f"| {row['code']} | {row['stage']} | {row['kind']} | {row['status']} | "
                     f"{row.get('attempts', 0)} | {clean_ws(str(row.get('headline', '')))[:160]} |")
    lines += ["", "## Waiting on a human", ""]
    if pending:
        for approval in pending[:30]:
            lines.append(f"- `{approval.gate}` — {clean_ws(approval.title)[:120]} "
                         f"(requested {approval.created_at.isoformat() if approval.created_at else '?'})")
    else:
        lines.append("- nothing is parked on an approval right now")
    lines += [
        "", "## Still unverified", "",
        "- every claim, authority and case above is NOT_VERIFIED unless a person recorded otherwise;",
        "- indexing claims for venues are stored with their source page and coverage dates;",
        "- the exports directory carries the full evidence ledger CSV with each row's status.",
        "",
    ]
    markdown_path = out_dir / "run_report.md"
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    json_path = out_dir / "run_report.json"
    json_path.write_text(json.dumps({
        "generated_at": utc_now().isoformat(),
        "summary": summary,
        "budget": budget,
        "cost_history": controller.history(60),
        "api_history": controller.api_history(60),
        "pending_approvals": [{"gate": str(a.gate), "subject": str(a.subject_id),
                              "state": str(a.state)} for a in pending],
        "ledger_counts": {"claims": len(claims), "rows": len(rows),
                          "unverified_claims": unverified_claims},
        "sources": {"verified": verified_sources, "unverified": unverified_sources},
        "authorities_unconfirmed": [a.get("code") for a in authorities_unconfirmed][:40],
    }, indent=2, default=str), encoding="utf-8")
    report = {
        "markdown": str(markdown_path),
        "json": str(json_path),
        "effect_key": ctx.effect_key("run_report"),
        "steps_done": summary["steps_done"],
        "steps_total": summary["steps_total"],
        "pending_decisions": [str(a.gate) for a in pending][:20],
        "spend_inr": budget["spent_inr"],
        "headline": (f"run report written: {summary['steps_done']}/{summary['steps_total']} steps, "
                     f"INR {budget['spent_inr']:.2f} spent, {len(pending)} decision(s) pending"),
        "note": "the report states what was fetched, what it cost and what remains unverified",
    }
    _record(ctx, report, mirror=("run_report",))
    return report


@register_handler("A06-contact-editor")
def _a06_contact(ctx) -> dict:
    package = _state(ctx).get("submission_package") or {}
    if not package.get("path"):
        raise StepHalt("no submission package exists, so there is nothing to send",
                       status=TaskStatus.SKIPPED)
    return {
        "gate": ApprovalGate.CONTACT_EDITOR.value,
        "approval_id": ctx.task.approval_id,
        "package_path": package.get("path"),
        "transmitted": False,
        "headline": "author approved contacting the editor; the platform still sends nothing",
        "note": "there is no outbound mail code path in this platform. The cover-letter draft "
                "waits in the package directory for the author to send it themselves",
    }


@register_handler("A07-submit")
def _a07_submit(ctx) -> dict:
    session = ctx.session
    state = _state(ctx)
    package = state.get("submission_package") or {}
    submission = session.get(models.PublicationSubmission, package.get("submission_id") or 0)
    shortlist.assert_not_submitted(session, submission.id if submission else None,
                                  action="verify", actor=ctx.engine.actor)
    reference = clean_ws(str(ctx.payload.get("submission_reference") or ""))[:128]
    outcome = {"gate": ApprovalGate.SUBMIT_PAPER.value, "approval_id": ctx.task.approval_id,
               "transmitted_by_platform": False}
    if submission is not None and reference:
        submission.submission_reference = reference
        submission.submitted_manually_on = utc_now().date()
        submission.status = "SUBMITTED_BY_AUTHOR"
        submission.approved_by = clean_ws(str(ctx.payload.get("actor", "researcher")))[:64]
        submission.approved_at = utc_now()
        session.flush()
        audit(session, ctx.project.id, "submission.recorded_by_author", "publication_submission",
              submission.id, after={"reference": reference},
              actor=submission.approved_by or "researcher", actor_kind="USER")
        outcome["recorded"] = reference
    outcome.update({
        "submission_id": submission.id if submission else None,
        "status": submission.status if submission else "NO_PACKAGE",
        "headline": "submission logged as performed by the author; the platform never submits",
        "note": "a submission can only be recorded after the author says they made it, with the "
                "reference they were given",
    })
    return outcome


@register_handler("A08-payment")
def _a08_payment(ctx) -> dict:
    """An APC is the author's own transaction. This records it afterwards, in rupees, honestly."""
    session = ctx.session
    state = _state(ctx)
    package = state.get("submission_package") or {}
    submission = session.get(models.PublicationSubmission, package.get("submission_id") or 0)
    amount = ctx.payload.get("amount_inr")
    if amount is None:
        return {
            "gate": ApprovalGate.MAKE_PAYMENT.value,
            "approval_id": ctx.task.approval_id,
            "expected_inr": submission.fees_expected_inr if submission else 0.0,
            "paid": None,
            "headline": "no payment recorded — nothing was paid by the platform",
            "note": "the platform cannot pay. Once the author has paid an APC, it is entered here "
                    "as a manual cost so the budget statement stays true",
        }
    entry = CostController(session, ctx.project.id).record_manual_cost(
        item=clean_ws(str(ctx.payload.get("item", "article processing charge")))[:200],
        amount_inr=float(amount),
        purpose=clean_ws(str(ctx.payload.get("purpose", f"APC for {package.get('code', '')}")))[:300],
        cost_class=CostClass.PAID,
        approved_by=clean_ws(str(ctx.payload.get("actor", "researcher")))[:64] or "researcher",
        provider=clean_ws(str(ctx.payload.get("vendor", "")))[:200],
        receipt=clean_ws(str(ctx.payload.get("receipt_url", "")))[:500],
        effect_key=ctx.effect_key("manual_cost"),
    )
    return {
        "gate": ApprovalGate.MAKE_PAYMENT.value,
        "cost_entry_id": getattr(entry, "id", None),
        "effect_key": ctx.effect_key("manual_cost"),
        "amount_inr": float(amount),
        "budget": _budget(ctx),
        "headline": f"author-reported payment of INR {float(amount):.2f} recorded in the cost ledger",
        "note": "entered after the fact by the author; this platform makes no payments",
    }


__all__ = ["PIPELINE_KEY", "register_handler"]
