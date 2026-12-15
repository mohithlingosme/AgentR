"""The research director and its eleven specialised agents (brief §4) and a single entry point to run one.

Registration is explicit so a missing implementation shows up as a clear `KeyError` rather than a
silent no-op. Each agent has a deterministic core: with no model configured it still returns what the
records support, labelled ``DETERMINISTIC``, and the roster order is the order the pipeline runs them.
"""
from __future__ import annotations

from typing import Iterable

from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.llm.agents.base import Agent, AgentOutput, fence_codes, record_decision
from legalresearch.llm.agents.director import ResearchDirector, TopicDiscovery
from legalresearch.llm.agents.evidence import EvidenceAuditor
from legalresearch.llm.agents.legal import CaseLawAnalyst, ComparativeResearch, IndianLegalResearch
from legalresearch.llm.agents.literature import AcademicLiterature
from legalresearch.llm.agents.originality import OriginalityPosition
from legalresearch.llm.agents.review import CriticalReview, PeerReview
from legalresearch.llm.agents.writing import JournalDiscovery, ScholarlyWriting

AGENT_CLASSES: dict[str, type[Agent]] = {
    ResearchDirector.name: ResearchDirector,
    TopicDiscovery.name: TopicDiscovery,
    AcademicLiterature.name: AcademicLiterature,
    EvidenceAuditor.name: EvidenceAuditor,
    OriginalityPosition.name: OriginalityPosition,
    IndianLegalResearch.name: IndianLegalResearch,
    CaseLawAnalyst.name: CaseLawAnalyst,
    ComparativeResearch.name: ComparativeResearch,
    CriticalReview.name: CriticalReview,
    ScholarlyWriting.name: ScholarlyWriting,
    PeerReview.name: PeerReview,
    JournalDiscovery.name: JournalDiscovery,
}

ORDER = list(AGENT_CLASSES)

# Which pipeline stage each agent primarily serves, for the dashboard and director notes.
AGENT_STAGES = {
    "research_director": "PROBLEM_FORMULATION",
    "topic_discovery": "TOPIC_DISCOVERY",
    "academic_literature": "LITERATURE_DISCOVERY",
    "evidence_auditor": "LITERATURE_SCREENING",
    "originality_position": "ORIGINALITY_ASSESSMENT",
    "indian_legal_research": "STATUTORY_RESEARCH",
    "case_law_analyst": "CASE_LAW_ANALYSIS",
    "comparative_research": "COMPARATIVE_RESEARCH",
    "critical_review": "LEGAL_ANALYSIS",
    "scholarly_writing": "MANUSCRIPT_DRAFTING",
    "peer_review": "PEER_REVIEW",
    "journal_discovery": "JOURNAL_DISCOVERY",
}


def make(name: str, session: Session, project_id: int, settings=None,
         attended: bool = False) -> Agent:
    agent = AGENT_CLASSES[name](session, project_id, settings=settings)
    agent.attended = attended
    return agent


def run_agent(name: str, session: Session, project_id: int, payload: dict | None = None,
              *, settings=None, commit: bool = True, attended: bool = False) -> AgentOutput:
    """Run one agent and persist its traceable output.

    ``attended=True`` means a person asked for this run, which is what exempts it from
    ``LRP_AUTO_RUN_LLM_TASKS=false``. A pipeline or scheduler call leaves it False.

    Nothing here marks an item verified: agents write proposals and machine-derived rows,
    and `verify_*` remains a human-only action in `legalresearch.evidence.ledger`.
    """
    agent = make(name, session, project_id, settings=settings, attended=attended)
    output = agent.run(payload or {})
    _persist_run(session, project_id, agent, output)
    if commit:
        session.commit()
    return output


def _persist_run(session: Session, project_id: int, agent: Agent,
                 output: AgentOutput) -> None:
    from legalresearch.domain.timeutils import utc_now

    project = session.get(models.ResearchProject, project_id)
    state = dict(project.settings_overrides or {})
    runs = dict(state.get("agent_runs", {}))
    runs[agent.name] = {
        "at": utc_now().isoformat(),
        "status": output.status,
        "model": output.model.get("backend", "none"),
        "model_name": output.model.get("model", ""),
        "origin": output.model.get("origin", "DETERMINISTIC"),
        "fallback": bool(output.model.get("fallback_used")),
        "latency_ms": output.model.get("latency_ms", 0),
        "input_tokens": output.model.get("input_tokens", 0),
        "output_tokens": output.model.get("output_tokens", 0),
        "attended": bool(output.model.get("attended")),
        "limitations": output.limitations[:8],
        "invented_references": output.invented_refs[:20],
    }
    state["agent_runs"] = runs
    project.settings_overrides = state
    from sqlalchemy.orm.attributes import flag_modified

    flag_modified(project, "settings_overrides")
    session.flush()


def roster(session: Session | None = None, project_id: int | None = None) -> list[dict]:
    """Agent descriptions for the dashboard, with the last recorded run state."""
    runs = {}
    if session is not None and project_id is not None:
        project = session.get(models.ResearchProject, project_id)
        if project:
            runs = dict((project.settings_overrides or {}).get("agent_runs", {}))
    out = []
    for name, cls in AGENT_CLASSES.items():
        last = runs.get(name, {})
        out.append({
            "name": name,
            "title": cls.title,
            "kind": cls.kind.value,
            "stage": AGENT_STAGES.get(name, ""),
            "duties": list(cls.duties),
            "prompt": cls.prompt_name,
            "last_run": last,
            "origin": last.get("origin", "DETERMINISTIC"),
            "deterministic_fallback": True,
        })
    return out


def run_all(session: Session, project_id: int, names: Iterable[str] | None = None,
            payloads: dict | None = None, *, settings=None, attended: bool = False) -> dict[str, dict]:
    """Run agents in roster order; each failure is recorded, never silently skipped."""
    results: dict[str, dict] = {}
    for name in (names or ORDER):
        try:
            output = run_agent(name, session, project_id, (payloads or {}).get(name),
                               settings=settings, commit=False, attended=attended)
            results[name] = output.as_dict()
        except Exception as exc:  # keep the pipeline moving and report honestly
            session.rollback()
            results[name] = {"agent": name, "status": "ERROR",
                             "error": f"{type(exc).__name__}: {exc}",
                             "requires_human_review": True}
        session.flush()
    session.commit()
    return results


__all__ = ["Agent", "AgentOutput", "AGENT_CLASSES", "AGENT_STAGES", "ORDER",
           "fence_codes", "make", "record_decision", "roster", "run_agent", "run_all"]
