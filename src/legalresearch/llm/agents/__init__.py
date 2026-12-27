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
from legalresearch.llm.agents.privilege import AgentScopeViolation, guard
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


#: What each agent is allowed to touch (`TASK-LRAI-SEC-002-04`). These are not model-callable tools:
#: no agent in this system can be handed a tool by a prompt, because the reply is parsed into a JSON
#: structure and the structure is all the pipeline reads. What *is* real is the code around the model —
#: which rows an agent may create or update, and that every read is scoped to `project_id`. That surface
#: is declared here so `scripts/check_prompt_isolation.py` can compare it against the source: an agent
#: that starts writing a table nobody declared fails the build instead of widening its own authority.
#:
#: `ProjectDecision` appears wherever `record_decision` is called, because a decision-log row is still a
#: write. Nothing here may write an approval, a gate, a verification state, a credential or a budget:
#: those tables are absent from every entry, and that absence is the point.
AGENT_SCOPE: dict[str, dict[str, tuple[str, ...]]] = {
    "research_director": {
        "reads": ("ResearchProject", "ResearchSource", "ResearchQuestion", "ResearchTask",
                  "LegalAuthority", "LiteratureTheme", "ResearchGap", "ApprovalRecord"),
        "writes": ("ResearchQuestion", "ProjectDecision"),
    },
    "topic_discovery": {
        "reads": ("ResearchProject", "ResearchSource", "LiteratureTheme", "ResearchGap",
                  "TopicCandidate"),
        # candidates are stored as PROPOSED rows by `planning.topics.generate(persist=True)`;
        # promotion to a ResearchQuestion remains a human gate, never an agent write
        "writes": ("TopicCandidate", "ProjectDecision"),
    },
    "academic_literature": {
        "reads": ("ResearchSource", "SearchQueryLog", "AcademicPaper", "LiteratureTheme"),
        # `literature.synthesis.classify_themes` stores theme assignments on papers/sources and
        # ensures the taxonomy rows; relevance_score and analysis_provenance move with them
        "writes": ("AcademicPaper", "ResearchSource", "LiteratureTheme", "ProjectDecision"),
    },
    "evidence_auditor": {
        "reads": ("ExtractedClaim", "ClaimEvidence", "ResearchQuestion", "ResearchSource"),
        # `evidence.harvest` creates machine-derived claims and evidence links, always open as
        # NOT_VERIFIED; the guard pins verification_status to its safe value
        "writes": ("ExtractedClaim", "ClaimEvidence"),
    },
    "originality_position": {
        "reads": ("ResearchGap", "ResearchQuestion", "OriginalityReport", "AcademicPaper",
                  "ResearchSource", "SearchQueryLog"),
        # `originality.engine.assess(persist=True)` stores one bounded comparison report
        "writes": ("OriginalityReport",),
    },
    "indian_legal_research": {
        "reads": ("LegalAuthority", "StatutoryProvision", "ResearchQuestion"),
        "writes": ("ProjectDecision",),
    },
    "case_law_analyst": {
        "reads": ("Case", "DocumentChunk"),
        # analysis fields only; verification_status is pinned to NOT_VERIFIED by the prompt and the code
        "writes": ("Case", "ProjectDecision"),
    },
    "comparative_research": {
        "reads": ("ComparativeAnalysis", "LegalAuthority", "ResearchQuestion"),
        "writes": ("ProjectDecision",),
    },
    "critical_review": {
        "reads": ("ExtractedClaim", "ClaimEvidence", "AcademicPaper", "ResearchSource",
                  "ComparativeAnalysis"),
        "writes": ("ProjectDecision",),
    },
    "scholarly_writing": {
        "reads": ("ManuscriptSection", "ManuscriptVersion", "ResearchQuestion", "WritingSample"),
        "writes": ("ManuscriptSection", "ManuscriptVersion", "ProjectDecision"),
    },
    "peer_review": {
        "reads": ("Case", "Citation", "ManuscriptVersion", "ResearchReview"),
        "writes": ("ResearchReview", "ProjectDecision"),
    },
    "journal_discovery": {
        "reads": ("Journal", "ManuscriptVersion", "ResearchProject"),
        # match_score/shortlisted_rank are the platform's own ranking fields, never a submission
        "writes": ("Journal", "ProjectDecision"),
    },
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

    The agent's own `run` executes inside `privilege.guard`: its writes are held to the declared
    `AGENT_SCOPE` at runtime (default deny, project-scoped, no deletes, no protected-field moves),
    and a violation is rolled back, audited as `agent.scope_denied` and re-raised.

    Nothing here marks an item verified: agents write proposals and machine-derived rows,
    and `verify_*` remains a human-only action in `legalresearch.evidence.ledger`.
    """
    agent = make(name, session, project_id, settings=settings, attended=attended)
    try:
        with guard(session, agent.name, project_id):
            output = agent.run(payload or {})
    except AgentScopeViolation as denied:
        # The guard refused before the statement reached the database. Roll back whatever the run
        # had queued, record the attempt where the researcher looks, and let the caller see it.
        session.rollback()
        from legalresearch.services.projects import audit

        audit(session, project_id, "agent.scope_denied", "agent", denied.agent,
              after={"table": denied.table, "operation": denied.operation,
                     "detail": denied.detail},
              note=(f"{denied.agent} attempted to {denied.operation.lower()} {denied.table}; "
                    f"refused by the least-privilege guard before any statement reached the "
                    f"database"),
              actor=denied.agent, actor_kind="AGENT")
        if commit:
            session.commit()
        else:
            session.flush()
        raise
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
        # what retrieved text tried to do to the model, and whether the reply kept its shape
        "prompt_injections": output.injection_refs[:6],
        "reply_schema": output.model.get("schema"),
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
    from legalresearch.cancellation import RequestCancelled
    from legalresearch.cancellation import checkpoint as check_cancelled

    results: dict[str, dict] = {}
    for name in (names or ORDER):
        check_cancelled()
        try:
            output = run_agent(name, session, project_id, (payloads or {}).get(name),
                               settings=settings, commit=False, attended=attended)
            results[name] = output.as_dict()
        except RequestCancelled:
            session.rollback()
            raise
        except AgentScopeViolation as exc:
            # run_agent already rolled the agent's work back and wrote `agent.scope_denied`;
            # commit that audit row before moving on so a later agent cannot discard it.
            session.commit()
            results[name] = {"agent": name, "status": "ERROR",
                             "error": f"{type(exc).__name__}: {exc}",
                             "requires_human_review": True}
        except Exception as exc:  # keep the pipeline moving and report honestly
            session.rollback()
            results[name] = {"agent": name, "status": "ERROR",
                             "error": f"{type(exc).__name__}: {exc}",
                             "requires_human_review": True}
        session.flush()
    session.commit()
    return results


__all__ = ["Agent", "AgentOutput", "AGENT_CLASSES", "AGENT_SCOPE", "AGENT_STAGES", "ORDER",
           "AgentScopeViolation", "fence_codes", "make", "record_decision", "roster", "run_agent",
           "run_all", "guard"]
