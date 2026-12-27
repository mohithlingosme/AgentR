"""The directed research flow: one start button over the existing 47-step pipeline.

The contract this module implements is a single guided path —

    topics → *approve a topic* → protocol → *approve the protocol*
    → publication opportunities → *choose a target* → research
    → *review the evidence* → manuscript and peer review → *approve the manuscript*
    → publication package

— so a researcher never has to drive individual agents, providers or manuscript tools. It is a
*sequencer*, not a second pipeline: every unit of work is an existing step from
``orchestration.workflow``, every human decision is an existing approval gate or planning
decision, and the only state this module keeps is a small JSON checkpoint under the project's
``settings_overrides["directed_flow"]`` (no migration, nothing destructive).

Two rules shape the implementation:

* **A machine never decides.** ``advance`` can generate topics, write a protocol, run steps,
  scan free registers and *open* gates. It cannot approve one: topic approval, protocol approval,
  gate decisions, target choice and the evidence-review acknowledgement all require a route that
  validates a named human actor. The status payload says which action is waiting.
* **A gate is a stop, not a suggestion.** The pipeline treats approval steps as leaves so it can
  run unattended; this flow is deliberately stricter in the middle: while a gate inside the
  current phase is unapproved, ``advance`` runs nothing. That is what makes the topic, protocol,
  thesis, originality, dispute, manuscript and venue decisions real checkpoints instead of
  bookkeeping.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, TaskStatus, TopicStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.orchestration import handlers as _handlers  # noqa: F401 - registers handlers
from legalresearch.orchestration import workflow as wf
from legalresearch.orchestration.engine import Orchestrator, Step, flag_modified
from legalresearch.planning import protocol as protocol_service
from legalresearch.planning import topics as topic_service
from legalresearch.services import projects as project_service

log = logging.getLogger(__name__)

STATE_KEY = "directed_flow"
PIPELINE_KEY = "pipeline"

#: The contract's phases, named in the order a researcher meets them.
PHASES: tuple[dict[str, str], ...] = (
    {"key": "topics", "title": "Choose the research topic",
     "detail": "candidate topics are scored from this project's own rows; approving one is a "
               "human decision"},
    {"key": "protocol", "title": "Approve the research protocol",
     "detail": "the fifteen-field plan, versioned; a person accepts the method of record"},
    {"key": "publication_target", "title": "Approve the publication target",
     "detail": "free-register candidates are listed with their provenance; a person chooses"},
    {"key": "research", "title": "Research",
     "detail": "the pipeline collects, screens, checks and synthesises, stopping at each gate"},
    {"key": "evidence_review", "title": "Review the evidence",
     "detail": "a person acknowledges what the ledger can and cannot support before drafting"},
    {"key": "manuscript", "title": "Manuscript, peer review and revision",
     "detail": "the draft is checked, refereed and revised; a person calls a version final"},
    {"key": "publication_package", "title": "Publication package",
     "detail": "files and the run report are written locally; submission stays a human act"},
)

RESEARCH_CODES: tuple[str, ...] = (
    "S01-scope", "S02-topic-scores", "S03-problem", "A01-thesis",
    "S04-pilot-search", "S05-originality", "A02-originality",
    "S06-search-plan", "S07-discovery", "S08-enrich", "S09-screening", "S10-dedup-review",
    "S11-citation-harvest", "S11b-fulltext", "S12-citation-network",
    "S13-legal-discovery", "S14-provisions", "S15-legal-status", "A03-disputes",
    "S16-case-discovery", "S17-case-analysis", "S18-case-treatment",
    "S19-comparators", "S20-foreign-instruments", "S21-comparison-depth",
    "S22-methodology", "S23-themes", "S24-evidence", "S25-ledger", "S26-synthesis",
)
MANUSCRIPT_CODES: tuple[str, ...] = (
    "S27-argument-map", "S28-draft", "S29-citation-integrity", "A04-final-manuscript",
    "S30-privacy", "S31-peer-review", "S32-revisions",
)
PUBLICATION_CODES: tuple[str, ...] = (
    "S33-journal-discovery", "S34-journal-verify", "S35-shortlist", "A05-journal",
    "S36-package", "S37-exports", "S38-run-report",
)
ALL_CODES: tuple[str, ...] = tuple(s.code for s in wf.build_workflow())

#: Upper bound for one HTTP advance. A flow call is a chunk, never an unbounded loop.
MAX_STEPS_PER_ADVANCE = 40

_TERMINAL_OK = (TaskStatus.COMPLETED.value, TaskStatus.SKIPPED.value)


# --------------------------------------------------------------------- state


def _raw_state(project: models.ResearchProject) -> dict:
    return dict((project.settings_overrides or {}).get(STATE_KEY) or {})


def _save_state(session: Session, project: models.ResearchProject, **patch: Any) -> dict:
    data = dict(project.settings_overrides or {})
    state = dict(data.get(STATE_KEY) or {})
    state.update(patch)
    state["updated_at"] = utc_now().isoformat()
    data[STATE_KEY] = state
    project.settings_overrides = data
    flag_modified(project, "settings_overrides")
    session.flush()
    return state


def _save_pipeline(session: Session, project: models.ResearchProject, **patch: Any) -> None:
    data = dict(project.settings_overrides or {})
    pipe = dict(data.get(PIPELINE_KEY) or {})
    pipe.update(patch)
    data[PIPELINE_KEY] = pipe
    project.settings_overrides = data
    flag_modified(project, "settings_overrides")
    session.flush()


# --------------------------------------------------------------------- readers


def _approved_topic(session: Session, project_id: int) -> models.TopicCandidate | None:
    return session.scalar(
        select(models.TopicCandidate).where(
            models.TopicCandidate.project_id == project_id,
            models.TopicCandidate.status == TopicStatus.APPROVED.value,
        ).order_by(models.TopicCandidate.decided_at.desc(), models.TopicCandidate.id.desc())
    )


def _topic_count(session: Session, project_id: int) -> int:
    return int(session.scalar(select(func.count(models.TopicCandidate.id)).where(
        models.TopicCandidate.project_id == project_id)) or 0)


def _topic_candidates(session: Session, project_id: int, limit: int = 8) -> list[dict]:
    rows = topic_service.list_topics(session, project_id, status=TopicStatus.PROPOSED.value,
                                     limit=limit)
    return [{k: r[k] for k in ("id", "code", "working_title", "problem_statement",
                               "friction_type", "origin", "composite", "rank", "basis",
                               "limitations", "scores", "draft_questions")} for r in rows]


def _protocol(session: Session, project_id: int) -> models.ResearchProtocol | None:
    return protocol_service.current(session, project_id)


def _target_journal(session: Session, project: models.ResearchProject,
                    state: dict) -> models.Journal | None:
    code = str(state.get("target_journal_code") or "").strip()
    if not code:
        return None
    return session.scalar(select(models.Journal).where(
        models.Journal.project_id == project.id, models.Journal.code == code))


#: A venue register needs short, stored phrases. A 130-character working title never matched, so a
#: single subject term made every score look neutral. "law" is the platform's own domain anchor,
#: not a finding about the project.
_VENUE_DOMAIN_ANCHOR = "law"


def _venue_subjects(project: models.ResearchProject, topic) -> list[str]:
    seeds = [topic.working_title if topic is not None else ""]
    seeds += [str(k) for k in (project.keywords or [])[:4]]
    seeds += [project.title or "", _VENUE_DOMAIN_ANCHOR]
    out: list[str] = []
    for seed in seeds:
        clean = str(seed or "").strip()[:160]
        if clean and clean.lower() not in {s.lower() for s in out}:
            out.append(clean)
    return out[:6]


def _venue_candidates(session: Session, project_id: int, limit: int = 8) -> list[dict]:
    rows = session.scalars(
        select(models.Journal).where(models.Journal.project_id == project_id)
        .order_by(models.Journal.shortlisted_rank.is_(None), models.Journal.shortlisted_rank,
                  models.Journal.match_score.desc(), models.Journal.id)
        .limit(limit)
    ).all()
    return [{
        "id": j.id,
        "code": j.code,
        "title": j.title,
        "publisher": j.publisher,
        "issn": j.issn_print or j.issn_electronic,
        "shortlisted_rank": j.shortlisted_rank,
        "match_score": float(j.match_score or 0.0),
        "match_rationale": (j.match_rationale or "")[:400],
        "legitimacy_state": str(j.legitimacy_state or ""),
        "verification_status": str(j.verification_status or ""),
        "apc_amount": j.APC_amount,
        "source_provider": j.source_provider,
        "selected_for_submission": bool(j.selected_for_submission),
    } for j in rows]


def _task_rows(session: Session, project_id: int, codes: tuple[str, ...]) -> dict[str, models.ResearchTask]:
    rows = session.scalars(select(models.ResearchTask).where(
        models.ResearchTask.project_id == project_id,
        models.ResearchTask.code.in_(list(codes)),
    )).all()
    return {t.code: t for t in rows}


def _phase_progress(session: Session, project_id: int, codes: tuple[str, ...]) -> dict:
    tasks = _task_rows(session, project_id, codes)
    done = sum(1 for code in codes
               if code in tasks and str(tasks[code].status) in _TERMINAL_OK)
    return {"total": len(codes), "done": done, "complete": done == len(codes)}


def _ledger_summary(session: Session, project_id: int) -> dict:
    claims = int(session.scalar(select(func.count(models.ExtractedClaim.id)).where(
        models.ExtractedClaim.project_id == project_id)) or 0)
    supported = int(session.scalar(
        select(func.count(func.distinct(models.ClaimEvidence.claim_id)))
        .select_from(models.ClaimEvidence)
        .join(models.ExtractedClaim, models.ExtractedClaim.id == models.ClaimEvidence.claim_id)
        .where(models.ExtractedClaim.project_id == project_id)
    ) or 0)
    verified = int(session.scalar(select(func.count(models.ExtractedClaim.id)).where(
        models.ExtractedClaim.project_id == project_id,
        models.ExtractedClaim.verification_status.in_(["VERIFIED", "PARTIALLY_VERIFIED"]),
    )) or 0)
    manuscripts = int(session.scalar(select(func.count(models.ManuscriptVersion.id)).where(
        models.ManuscriptVersion.project_id == project_id)) or 0)
    return {
        "claims": claims,
        "claims_with_evidence": supported,
        "claims_without_evidence": max(0, claims - supported),
        "human_verified_claims": verified,
        "manuscript_versions": manuscripts,
        "note": ("acknowledging this page is not verifying any claim: every claim keeps its own "
                 "verification_status and only a named human may move it, one row at a time"),
    }


def _waiting_gate(session: Session, project_id: int,
                  codes: tuple[str, ...]) -> dict | None:
    """The first unapproved gate inside ``codes``, or ``None``.

    A gate whose approval record is APPROVED is skipped: the caller's ``plan(release_approved=True)``
    will turn that task back into runnable work. Only PENDING/REJECTED gates stop the flow.
    """
    for code in codes:
        task = session.scalar(select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == code))
        if task is None or str(task.status) != TaskStatus.WAITING_APPROVAL.value:
            continue
        approval = (session.get(models.ApprovalRecord, task.approval_id)
                    if task.approval_id else None)
        state = str(approval.state) if approval is not None else "PENDING"
        if state == ApprovalState.APPROVED.value:
            continue
        gate = str(task.approval_gate or (approval.gate if approval is not None else "") or "")
        return {
            "code": code,
            "gate": gate,
            "state": state,
            "approval_id": approval.id if approval is not None else None,
            "title": (approval.title if approval is not None else task.name) or "",
            "detail": (approval.detail if approval is not None else task.last_error) or "",
            "requested_by": approval.requested_by if approval is not None else "",
        }
    return None


def _failed_steps(session: Session, project_id: int, codes: tuple[str, ...]) -> list[dict]:
    bad = (TaskStatus.FAILED.value, TaskStatus.BUDGET_HALTED.value, TaskStatus.BLOCKED.value)
    rows = _task_rows(session, project_id, codes)
    return [{"code": code, "status": str(task.status),
             "error": (task.last_error or "")[:400]}
            for code, task in rows.items() if str(task.status) in bad]


# --------------------------------------------------------------------- status


def _phase_state(flag: bool, current: bool) -> str:
    if flag:
        return "done"
    return "current" if current else "pending"


def _next_action(session: Session, project: models.ResearchProject, state: dict,
                 **derived: Any) -> dict:
    approved_topic = derived["approved_topic"]
    if approved_topic is None:
        if derived["topic_count"] == 0:
            return {"type": "run", "requires": "machine", "phase": "topics",
                    "label": "generate candidate topics"}
        if not derived["topic_candidates"]:
            return {"type": "blocked", "requires": "human", "phase": "topics",
                    "reason": "every candidate topic on file has already been decided, and none "
                              "was approved",
                    "human_steps": ["add a researcher-supplied topic on the Topic discovery tab, "
                                    "then approve it"]}
        return {"type": "choose_topic", "requires": "human", "phase": "topics",
                "label": "approve one candidate topic",
                "candidates": derived["topic_candidates"],
                "endpoint": f"POST /projects/{project.code}/topics/{{code}}/decision",
                "note": "approving records the authorial choice; it does not claim the topic is "
                        "unexamined"}

    protocol = derived["protocol"]
    if protocol is None:
        return {"type": "run", "requires": "machine", "phase": "protocol",
                "label": "write the protocol from recorded rows"}
    protocol_state = str(protocol.state)
    if protocol_state == ApprovalState.REJECTED.value:
        return {"type": "blocked", "requires": "human", "phase": "protocol",
                "reason": f"protocol version {protocol.version} was rejected",
                "human_steps": ["edit or regenerate the protocol on the Research protocol tab, "
                                "then approve the new version"]}
    if protocol_state != ApprovalState.APPROVED.value:
        return {"type": "approve_protocol", "requires": "human", "phase": "protocol",
                "label": "approve the research protocol",
                "protocol": {"id": protocol.id, "code": protocol.code,
                             "version": int(protocol.version or 0),
                             "state": protocol_state,
                             "filled": len(protocol_service.FIELD_NAMES)
                             - len(list(protocol.missing_fields or [])),
                             "missing_fields": list(protocol.missing_fields or [])},
                "endpoint": f"POST /projects/{project.code}/protocol/{protocol.code}/approve"}

    target = derived["target"]
    if target is None:
        scan = state.get("venue_scan") or {}
        candidates = derived["venue_candidates"]
        if candidates:
            return {"type": "choose_target", "requires": "human", "phase": "publication_target",
                    "label": "choose the publication target",
                    "candidates": candidates,
                    "approval_id": derived["target_gate"],
                    "endpoint": f"POST /projects/{project.code}/flow/target",
                    "note": "the choice opens and resolves the JOURNAL_SELECTION gate under your "
                            "name; nothing is contacted, reserved or paid"}
        if scan.get("attempted") is False:
            return {"type": "blocked", "requires": "human", "phase": "publication_target",
                    "reason": scan.get("reason") or "no venue discovery could run",
                    "human_steps": ["record a candidate venue by hand on the Journal discovery "
                                    "tab (free; stores what you saw, verifies nothing), then "
                                    "press continue"]}
        return {"type": "run", "requires": "machine", "phase": "publication_target",
                "label": "find publication opportunities in the free registers"}

    research = derived["research"]
    if not research["complete"]:
        gate = derived["research_gate"]
        if gate is not None:
            return _gate_action(gate, "research")
        failed = derived["research_failed"]
        if failed:
            return {"type": "inspect_failure", "requires": "human", "phase": "research",
                    "label": "a research step failed and the flow stopped",
                    "steps": failed}
        return {"type": "run", "requires": "machine", "phase": "research",
                "label": "run the research steps" if research["done"] == 0 else "continue research"}

    if not state.get("evidence_reviewed_at"):
        return {"type": "review_evidence", "requires": "human", "phase": "evidence_review",
                "label": "review the evidence ledger",
                "ledger": derived["ledger"],
                "endpoint": f"POST /projects/{project.code}/flow/evidence-review",
                "note": "continuing records that you read the ledger; it verifies nothing"}

    manuscript = derived["manuscript"]
    if not manuscript["complete"]:
        gate = derived["manuscript_gate"]
        if gate is not None:
            return _gate_action(gate, "manuscript")
        failed = derived["manuscript_failed"]
        if failed:
            return {"type": "inspect_failure", "requires": "human", "phase": "manuscript",
                    "label": "a manuscript step failed and the flow stopped",
                    "steps": failed}
        return {"type": "run", "requires": "machine", "phase": "manuscript",
                "label": "draft, check and referee the manuscript"}

    publication = derived["publication"]
    if not publication["complete"]:
        gate = derived["publication_gate"]
        if gate is not None:
            return _gate_action(gate, "publication_package")
        failed = derived["publication_failed"]
        if failed:
            return {"type": "inspect_failure", "requires": "human", "phase": "publication_package",
                    "label": "a package step failed and the flow stopped",
                    "steps": failed}
        return {"type": "run", "requires": "machine", "phase": "publication_package",
                "label": "write the submission package and run report"}

    return {"type": "complete", "requires": "human", "phase": "publication_package",
            "label": "the package is ready; submission remains yours",
            "human_steps": [
                "read the journal's own author guidelines and format the files to them",
                "check the venue's current indexing lists yourself",
                "decide CONTACT_EDITOR, SUBMIT_PAPER and any MAKE_PAYMENT gate on the approvals "
                "page — approving records your decision and performs nothing",
                "submit on the journal's own site and record the reference afterwards",
            ],
            "guarantee": "no manuscript was submitted, no editor was emailed and no fee was paid "
                         "by this platform"}


def _gate_action(gate: dict, phase: str) -> dict:
    if gate["state"] == ApprovalState.REJECTED.value:
        return {"type": "blocked", "requires": "human", "phase": phase,
                "reason": f"the {gate['gate']} gate was rejected",
                "human_steps": ["revisit the step's inputs, then open a fresh decision on the "
                                "approvals page"]}
    return {"type": "approve_gate", "requires": "human", "phase": phase,
            "label": f"decide the {gate['gate']} gate",
            "gate": gate["gate"], "approval_id": gate["approval_id"],
            "task_code": gate["code"], "title": gate["title"], "detail": gate["detail"],
            "note": "a named human decides; approving records consent and performs no gated act"}


def status(session: Session, project: models.ResearchProject) -> dict:
    """The whole flow, derived from rows. Read-only: no generation, no network, no writes."""
    state = _raw_state(project)
    task_map = _task_rows(session, project.id, ALL_CODES)
    steps_done = sum(1 for code in ALL_CODES
                     if code in task_map and str(task_map[code].status) in _TERMINAL_OK)

    approved_topic = _approved_topic(session, project.id)
    topic_count = _topic_count(session, project.id)
    topic_candidates = _topic_candidates(session, project.id)
    protocol = _protocol(session, project.id)
    target = _target_journal(session, project, state)
    venue_candidates = _venue_candidates(session, project.id)
    pending_target = session.scalar(select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == project.id,
        models.ApprovalRecord.gate == ApprovalGate.JOURNAL_SELECTION.value,
        models.ApprovalRecord.state == ApprovalState.PENDING,
    ).order_by(models.ApprovalRecord.id.desc()))
    ledger = _ledger_summary(session, project.id)

    research = _phase_progress(session, project.id, RESEARCH_CODES)
    manuscript = _phase_progress(session, project.id, MANUSCRIPT_CODES)
    publication = _phase_progress(session, project.id, PUBLICATION_CODES)

    derived = {
        "approved_topic": approved_topic,
        "topic_count": topic_count,
        "topic_candidates": topic_candidates,
        "protocol": protocol,
        "target": target,
        "venue_candidates": venue_candidates,
        "target_gate": pending_target.id if pending_target is not None else None,
        "research": research,
        "manuscript": manuscript,
        "publication": publication,
        "ledger": ledger,
        "research_gate": _waiting_gate(session, project.id, RESEARCH_CODES),
        "manuscript_gate": _waiting_gate(session, project.id, MANUSCRIPT_CODES),
        "publication_gate": _waiting_gate(session, project.id, PUBLICATION_CODES),
        "research_failed": _failed_steps(session, project.id, RESEARCH_CODES),
        "manuscript_failed": _failed_steps(session, project.id, MANUSCRIPT_CODES),
        "publication_failed": _failed_steps(session, project.id, PUBLICATION_CODES),
    }

    done = {
        "topics": approved_topic is not None,
        "protocol": protocol is not None
                    and str(protocol.state) == ApprovalState.APPROVED.value,
        "publication_target": target is not None,
        "research": research["complete"],
        "evidence_review": bool(state.get("evidence_reviewed_at")),
        "manuscript": manuscript["complete"],
        "publication_package": publication["complete"],
    }
    current = next((p["key"] for p in PHASES if not done[p["key"]]), PHASES[-1]["key"])
    phases = [{
        "key": p["key"], "title": p["title"], "detail": p["detail"],
        "state": _phase_state(done[p["key"]], p["key"] == current),
        "steps_total": {"research": research["total"], "manuscript": manuscript["total"],
                        "publication_package": publication["total"]}.get(p["key"], 0),
        "steps_done": {"research": research["done"], "manuscript": manuscript["done"],
                       "publication_package": publication["done"]}.get(p["key"], 0),
    } for p in PHASES]

    return {
        "status": "ok",
        "project": project.code,
        "phases": phases,
        "current_phase": current,
        "progress": {
            "phases_done": sum(1 for value in done.values() if value),
            "phases_total": len(PHASES),
            "steps_done": steps_done,
            "steps_total": len(ALL_CODES),
        },
        "next_action": _next_action(session, project, state, **derived),
        "chosen": {
            "topic": None if approved_topic is None else {
                "code": approved_topic.code, "working_title": approved_topic.working_title,
                "decided_by": approved_topic.decided_by,
                "decided_at": (approved_topic.decided_at.isoformat()
                               if approved_topic.decided_at else ""),
            },
            "protocol": None if protocol is None else {
                "code": protocol.code, "version": int(protocol.version or 0),
                "state": str(protocol.state), "approved_by": protocol.approved_by,
                "approved_at": (protocol.approved_at.isoformat()
                                if protocol.approved_at else ""),
            },
            "journal": None if target is None else {
                "id": target.id, "code": target.code, "title": target.title,
                "legitimacy_state": str(target.legitimacy_state or ""),
                "verification_status": str(target.verification_status or ""),
                "selected_for_submission": bool(target.selected_for_submission),
            },
        },
        "checkpoints": {
            "evidence_reviewed_by": state.get("evidence_reviewed_by", ""),
            "evidence_reviewed_at": state.get("evidence_reviewed_at", ""),
        },
        "venue_scan": state.get("venue_scan") or {},
        "ledger": ledger,
        "policy": ("this flow sequences the existing pipeline steps and stops at every human "
                   "gate; no call in it approves a gate, signs a verification, submits a "
                   "manuscript, contacts an editor or pays a fee"),
    }


# --------------------------------------------------------------------- actions


def _phase_steps(codes: tuple[str, ...]) -> list[Step]:
    wanted = set(codes)
    return [step for step in wf.build_workflow() if step.code in wanted]


def _run_phase(session: Session, project: models.ResearchProject, settings, *,
               phase: str, codes: tuple[str, ...], actor: str, max_steps: int,
               wait_gates: bool) -> tuple[dict | None, dict | None]:
    """Plan (releasing gate steps whose decision exists), optionally wait, then run one chunk."""
    gate = _waiting_gate(session, project.id, codes)
    if wait_gates and gate is not None:
        return None, gate
    from legalresearch.orchestration.engine import project_lock

    with project_lock(project.id):
        engine = Orchestrator(
            session, project.id, _phase_steps(codes), run_name=f"directed-{phase}",
            settings=settings, max_steps=max(1, min(int(max_steps), MAX_STEPS_PER_ADVANCE)),
            halt_on_block=wait_gates, actor=actor)
        engine.plan(release_approved=True)
        summary = engine.run(max_steps=max(1, min(int(max_steps), MAX_STEPS_PER_ADVANCE)))
    project_service.audit(session, project.id, "directed_flow.phase_run", "workflow_runs",
                          summary.get("run_id") or "", after={
                              "phase": phase, "steps_done": summary.get("steps_done"),
                              "stop_reason": (summary.get("stop_reason") or "")[:300]},
                          actor=actor)
    return summary, _waiting_gate(session, project.id, codes)


def _ensure_venues(session: Session, project: models.ResearchProject, settings,
                   actor: str) -> dict:
    stored = int(session.scalar(select(func.count(models.Journal.id)).where(
        models.Journal.project_id == project.id)) or 0)
    if stored:
        return {"attempted": False, "reason": "candidate venues are already stored",
                "stored": stored}
    if bool(getattr(settings, "offline_mode", False)) or not bool(project.allow_network):
        report = {
            "attempted": False, "stored": 0,
            "reason": ("venue discovery did not run: "
                       + ("offline mode is on" if bool(getattr(settings, "offline_mode", False))
                          else f"project {project.code} has network collection disabled")),
        }
        _save_state(session, project, venue_scan=report)
        return report

    from legalresearch.journals import discovery as journal_discovery
    from legalresearch.journals import shortlist as journal_shortlist
    from legalresearch.providers.http import BlockedByBudget, HttpGateway, ProviderUnavailable

    topic = _approved_topic(session, project.id)
    # Registers match short phrases, not a 130-character working title: a single long phrase
    # returned zero venues for a real project. The seeds below are all stored text, and the
    # domain anchor keeps a legal project from being searched as a technology-only query.
    questions = list(session.scalars(
        select(models.ResearchQuestion).where(
            models.ResearchQuestion.project_id == project.id)
        .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code).limit(2)).all())
    seeds = [topic.working_title if topic is not None else project.title]
    seeds += [q.question for q in questions]
    seeds += [str(k) for k in (project.keywords or [])[:3]]
    seeds += [project.title]
    seeds += journal_discovery.significant_words(project.title or "")[:3]
    seeds += ["law"]
    topics: list[str] = []
    for seed in seeds:
        clean = str(seed or "").strip()[:160]
        if clean and clean.lower() not in {t.lower() for t in topics}:
            topics.append(clean)
    topics = topics[:8]
    report: dict[str, Any] = {"attempted": True, "stored": stored}
    gateway = HttpGateway(session, project.id, settings)
    try:
        touched = journal_discovery.discover_journals(
            gateway, session, project.id, topics=topics,
            jurisdiction_focus=project.jurisdiction or "India", limit=20)
        report["discovered"] = len(touched)
        journal_shortlist.rank_shortlist(
            session, project.id, top_n=8,
            subjects=_venue_subjects(project, topic))
        report["ranked"] = True
    except (ProviderUnavailable, BlockedByBudget) as exc:
        report.update({"discovered": 0, "reason": f"free-register discovery refused: {exc}"})
    except Exception as exc:  # a provider fault must not read as "no venue exists"
        log.warning("directed flow venue discovery failed: %s", exc)
        report.update({"discovered": 0, "reason": f"{type(exc).__name__}: {exc}"[:400]})
    report["stored"] = int(session.scalar(select(func.count(models.Journal.id)).where(
        models.Journal.project_id == project.id)) or 0)
    if not report["stored"]:
        report["attempted"] = False
        report["reason"] = report.get("reason") or "the free registers returned no candidate venue"
    _save_state(session, project, venue_scan=report)
    project_service.audit(session, project.id, "directed_flow.venue_scan", "journal", "",
                          after={k: v for k, v in report.items() if k != "reason"},
                          actor=actor)
    return report


def _open_target_gate(session: Session, project: models.ResearchProject,
                      actor: str) -> models.ApprovalRecord:
    from legalresearch.journals import shortlist as journal_shortlist

    # A gate must not present unranked rows: discovery only stores metadata. Re-scoring is
    # deterministic and leaves `selected_for_submission` alone for the human decision.
    journal_shortlist.rank_shortlist(
        session, project.id, top_n=8,
        subjects=_venue_subjects(project, _approved_topic(session, project.id)))
    session.flush()
    candidates = _venue_candidates(session, project.id)
    task = session.scalar(select(models.ResearchTask).where(
        models.ResearchTask.project_id == project.id,
        models.ResearchTask.code == "A05-journal"))
    ranked = [c for c in candidates if c.get("shortlisted_rank")]
    top = ranked[0] if ranked else (candidates[0] if candidates else None)
    registers = sorted({str(c["source_provider"]) for c in candidates
                        if c.get("source_provider")})
    approval = project_service.request_approval(
        session, project.id, ApprovalGate.JOURNAL_SELECTION,
        title="Approve the publication target",
        detail=("Choose one venue from the directed flow's candidates. The decision is recorded "
                "under your name; the platform contacts, reserves and pays nothing."),
        subject_type="task", subject_id="A05-journal",
        payload={
            "candidates": [{"id": c["id"], "code": c["code"], "title": c["title"],
                            "shortlisted_rank": c["shortlisted_rank"],
                            "match_score": c["match_score"],
                            "match_rationale": c["match_rationale"],
                            "legitimacy_state": c["legitimacy_state"],
                            "source_provider": c["source_provider"]}
                           for c in candidates],
            "recommendation": (f"the eight-factor fit score ranks \"{top['title']}\" first "
                               f"({top['match_score']}); the choice is yours and the score is not "
                               f"a guarantee" if top else ""),
            "sources": (", ".join(registers) if registers else "candidate venues recorded by hand"),
            "limitations": ("fit is computed from stored metadata only; register availability is "
                            "not legitimacy, and no acceptance rate, impact factor or review time "
                            "has been verified"),
            "choose_via": f"POST /projects/{project.code}/flow/target",
        },
        requested_by=actor, task_id=task.id if task is not None else None)
    return approval


def advance(session: Session, project: models.ResearchProject, settings, *,
            actor: str = "directed-flow", max_steps: int = 24) -> dict:
    """Do the next machine-runnable chunk, or explain exactly which human act is next."""
    state = _raw_state(project)
    if not state.get("started_at"):
        _save_state(session, project, started_at=utc_now().isoformat(), started_by=actor)
        project_service.audit(session, project.id, "directed_flow.started", "research_project",
                              project.id, actor=actor)

    run_summary: dict | None = None
    gate: dict | None = None
    note = ""

    # 1. Topic. Generated deterministically from this project's own rows; never chosen here.
    if _approved_topic(session, project.id) is None:
        if _topic_count(session, project.id) == 0:
            out = topic_service.generate(
                session, project.id, persist=True,
                model_used=f"directed_flow:{actor}"[:96],
                note="generated for the directed flow from the project's own rows")
            project_service.audit(session, project.id, "directed_flow.topics_generated",
                                  "topic_candidate", "", after={
                                      "candidates": out.get("candidate_count"),
                                      "floor_met": out.get("floor_met")},
                                  actor=actor)
            note = "candidate topics generated; a named human approves one to continue"
        else:
            note = "candidate topics are on file; a named human approves one to continue"
        return _result(session, project, run_summary, gate, note)

    # 2. Protocol. A generated draft is PENDING until a person approves that version.
    protocol = _protocol(session, project.id)
    if protocol is None:
        row = protocol_service.generate(session, project.id, actor=actor,
                                        actor_kind="AGENT", settings=settings,
                                        note="generated by the directed flow")
        note = (f"protocol version {row.get('version')} written; a named human approves it "
                "to continue")
        return _result(session, project, run_summary, gate, note)
    if str(protocol.state) != ApprovalState.APPROVED.value:
        note = "the current protocol is waiting on a human decision"
        return _result(session, project, run_summary, gate, note)

    # 3. Publication target. Free registers only; the choice is a human act.
    target = _target_journal(session, project, state)
    if target is None:
        if _venue_candidates(session, project.id):
            _open_target_gate(session, project, actor)
            note = "candidate venues are on file; choose a target to continue"
        else:
            report = _ensure_venues(session, project, settings, actor)
            if _venue_candidates(session, project.id):
                _open_target_gate(session, project, actor)
                note = "candidate venues discovered; choose a target to continue"
            else:
                note = report.get("reason") or "no candidate venue is stored yet"
        return _result(session, project, run_summary, gate, note)

    # 4. Research. Stops at every unapproved gate in the phase, then at the evidence checkpoint.
    research = _phase_progress(session, project.id, RESEARCH_CODES)
    if not research["complete"]:
        gate = _waiting_gate(session, project.id, RESEARCH_CODES)
        if gate is None:
            run_summary, gate = _run_phase(
                session, project, settings, phase="research", codes=RESEARCH_CODES,
                actor=actor, max_steps=max_steps, wait_gates=True)
        if gate is not None:
            note = f"the flow stopped at the {gate['gate']} gate"
        elif run_summary is not None:
            note = run_summary.get("stop_reason") or "research chunk finished"
        return _result(session, project, run_summary, gate, note)

    # 5. Evidence review. A human acknowledges what the ledger can support.
    if not state.get("evidence_reviewed_at"):
        note = "read the evidence ledger, then record that you reviewed it"
        return _result(session, project, run_summary, gate, note)

    # 6. Manuscript and peer review. The A04 gate parks, but the review and revision steps that
    #    do not depend on it still run — that is the contract's ordering.
    manuscript = _phase_progress(session, project.id, MANUSCRIPT_CODES)
    if not manuscript["complete"]:
        gate = _waiting_gate(session, project.id, MANUSCRIPT_CODES)
        if gate is None:
            run_summary, gate = _run_phase(
                session, project, settings, phase="manuscript", codes=MANUSCRIPT_CODES,
                actor=actor, max_steps=max_steps, wait_gates=False)
        if gate is not None:
            note = f"the manuscript is drafted and reviewed; the {gate['gate']} gate is yours"
        elif run_summary is not None:
            note = run_summary.get("stop_reason") or "manuscript chunk finished"
        return _result(session, project, run_summary, gate, note)

    # 7. Publication package. Writes files locally; the human submission acts are not in the list.
    publication = _phase_progress(session, project.id, PUBLICATION_CODES)
    if not publication["complete"]:
        gate = _waiting_gate(session, project.id, PUBLICATION_CODES)
        if gate is None:
            run_summary, gate = _run_phase(
                session, project, settings, phase="publication", codes=PUBLICATION_CODES,
                actor=actor, max_steps=max_steps, wait_gates=True)
        if gate is not None:
            note = f"the flow stopped at the {gate['gate']} gate"
        elif run_summary is not None:
            note = run_summary.get("stop_reason") or "package chunk finished"
        return _result(session, project, run_summary, gate, note)

    note = "the flow is complete; contacting, submitting and paying remain human acts"
    return _result(session, project, run_summary, gate, note)


def choose_target(session: Session, project: models.ResearchProject, *,
                  journal_id: int, actor: str, actor_kind: str = "USER",
                  note: str = "") -> dict:
    """Record a human's venue choice and resolve the JOURNAL_SELECTION gate under that name.

    The caller's route has already classified the signer. A machine-shaped name is refused here
    again, because this function resolves an approval record and selection is an authorial and
    financial decision.
    """
    if actor_kind.upper() != "USER":
        raise PermissionError("choosing a publication target requires a named human actor")
    journal = session.get(models.Journal, int(journal_id))
    if journal is None or journal.project_id != project.id:
        raise ValueError(f"journal {journal_id} is not in this project")

    approval = session.scalar(select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == project.id,
        models.ApprovalRecord.gate == ApprovalGate.JOURNAL_SELECTION.value,
        models.ApprovalRecord.state == ApprovalState.PENDING,
    ).order_by(models.ApprovalRecord.id.desc()))
    if approval is None:
        approval = _open_target_gate(session, project, actor)
    project_service.decide_approval(
        session, approval.id, approve=True, decided_by=actor, note=note or
        f"target chosen in the directed flow: {journal.title[:200]}", actor_kind="USER")

    journal.selected_for_submission = True
    journal.approval_state = ApprovalState.APPROVED
    session.flush()
    _save_pipeline(session, project, selected_journal_code=journal.code)
    _save_state(session, project, target_journal_code=journal.code,
                target_chosen_by=actor, target_chosen_at=utc_now().isoformat())
    project_service.audit(session, project.id, "directed_flow.target_chosen", "journal", journal.id,
                          after={"code": journal.code, "title": journal.title[:200],
                                 "approval_id": approval.id, "decided_by": actor},
                          actor=actor, actor_kind="USER")
    return status(session, project)


def review_evidence(session: Session, project: models.ResearchProject, *,
                    actor: str, actor_kind: str = "USER", note: str = "") -> dict:
    """Record that a person read the ledger. It verifies no claim and approves nothing."""
    if actor_kind.upper() != "USER":
        raise PermissionError("reviewing the evidence requires a named human actor")
    from legalresearch.services import approval_packet

    approval_packet.record_evidence_review(session, project, actor=actor, actor_kind="USER",
                                           note=note)
    _save_state(session, project, evidence_reviewed_by=actor,
                evidence_reviewed_at=utc_now().isoformat(),
                evidence_review_note=note[:2000])
    project_service.audit(session, project.id, "directed_flow.evidence_reviewed",
                          "research_project", project.id,
                          after={"decided_by": actor, "note": note[:400]},
                          actor=actor, actor_kind="USER")
    return status(session, project)


def _result(session: Session, project: models.ResearchProject,
            run_summary: dict | None, gate: dict | None, note: str) -> dict:
    return {
        "status": "advanced",
        "project": project.code,
        "run": run_summary,
        "gate": gate,
        "note": note,
        "flow": status(session, project),
    }


__all__ = ["PHASES", "RESEARCH_CODES", "MANUSCRIPT_CODES", "PUBLICATION_CODES",
           "advance", "choose_target", "review_evidence", "status"]
