"""Agent 1 (Research Director) and Agent 2 (Topic Discovery).

Both keep a deterministic spine: the Director's progress and stop-conditions come from
real task/approval/ledger state, and the Topic Discovery rubric is a transparent weighted
sum over observable project signals. The model only adds wording and alternatives.
"""
from __future__ import annotations

from sqlalchemy import func, select

from legalresearch.db import models
from legalresearch.domain.enums import (
    ApprovalState, StageId, TaskKind, TaskStatus,
)
from legalresearch.evidence.ledger import support_summary, unverified_core_claims
from legalresearch.llm.agents.base import Agent, AgentOutput, record_decision
from legalresearch.services.ingest import library_stats
from legalresearch.services.projects import next_code

DIRECTOR_DELEGABLES = {
    "topic_discovery": StageId.TOPIC_DISCOVERY,
    "academic_literature": StageId.LITERATURE_DISCOVERY,
    "indian_legal_research": StageId.STATUTORY_RESEARCH,
    "case_law_analyst": StageId.CASE_LAW_ANALYSIS,
    "comparative_research": StageId.COMPARATIVE_RESEARCH,
    "critical_review": StageId.LEGAL_ANALYSIS,
    "scholarly_writing": StageId.MANUSCRIPT_DRAFTING,
    "peer_review": StageId.PEER_REVIEW,
    "journal_discovery": StageId.JOURNAL_DISCOVERY,
}




class ResearchDirector(Agent):
    name = "research_director"
    title = "Research Director"
    prompt_name = "research_director"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "receive the research topic and objective",
        "define scope and jurisdiction",
        "formulate the research plan and delegate subtasks",
        "monitor progress, decisions and dependencies",
        "prevent unsupported research conclusions",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        payload = payload or {}
        inventory = library_stats(self.session, self.project_id)
        inventory = dict(inventory)
        inventory["authorities"] = len(self.authorities(limit=1000))
        inventory["claims"] = len(self.claims())
        progress = self._progress()
        guards = self._unsupported_conclusion_guard()

        plan = {
            "objective": self.project.research_problem or self.project.title,
            "scope": {
                "included": [self.project.jurisdiction] + list(self.project.comparator_jurisdictions or []),
                "excluded": ["anything not reachable from recorded sources"],
                "jurisdiction": self.project.jurisdiction,
                "temporal_limits": str(self.project.cut_off_date or "not set"),
            },
            "inventory": inventory,
            "progress": progress,
            "budget_note": payload.get("budget_note", ""),
            "unsupported_conclusion_blocks": guards,
        }

        result = self.ask({
            "title": self.project.title,
            "research_problem": self.project.research_problem or "(not stated)",
            "jurisdiction": self.project.jurisdiction,
            "comparators": self.project.comparator_jurisdictions or [],
            "keywords": self.project.keywords or [],
            "material": _inventory_block(inventory, progress, guards),
        })

        status = "OK"
        if result.ok and result.data:
            plan.update({
                "research_questions": result.data.get("research_questions", []),
                "working_thesis": result.data.get("working_thesis", {}),
                "methodology_options": result.data.get("methodology_options", []),
                "delegations": result.data.get("delegations", []),
                "risks": result.data.get("risks", []),
                "stop_conditions": result.data.get("stop_conditions", []),
            })
            status = "LLM_ENRICHED"
            self._adopt_questions(result.data.get("research_questions", []))
        else:
            status = "DETERMINISTIC"
            plan["delegations"] = self._fallback_delegations(progress)
            plan["stop_conditions"] = _fallback_stop_conditions(inventory, guards)
            self.add_limitation(result.fallback_reason
                                or "no model backend: plan drafted from recorded state only")

        blocked = bool(guards) and any(
            g["importance"] == "CORE" for g in guards)
        record_decision(
            self.session, self.project_id,
            stage=StageId.PROBLEM_FORMULATION,
            decision=("plan refreshed; %s source record(s), %s question(s), %s step(s) done"
                      % (inventory.get("sources", 0), len(self.questions()), progress["completed"])),
            rationale="Derived from recorded project state; core claims without evidence are "
                      "listed as blocked conclusions.",
            alternatives=[],
            dependencies=[d["agent"] for d in plan.get("delegations", [])][:8],
            decided_by="research_director",
            blocked=blocked,
        )
        return self.emit(plan, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "the working thesis remains a hypothesis until a human approves "
                             "the FINAL_THESIS gate",
                         ])

    # ------------------------------------------------------------- submethods

    def _progress(self) -> dict:
        rows = self.session.execute(
            select(models.ResearchTask.status, func.count(models.ResearchTask.id))
            .where(models.ResearchTask.project_id == self.project_id)
            .group_by(models.ResearchTask.status)
        ).all()
        counts = {status.value: n for status, n in rows}
        waiting = list(self.session.scalars(
            select(models.ApprovalRecord).where(
                models.ApprovalRecord.project_id == self.project_id,
                models.ApprovalRecord.state == ApprovalState.PENDING)
        ).all())
        open_steps = list(self.session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == self.project_id,
                models.ResearchTask.status == TaskStatus.PENDING)
            .order_by(models.ResearchTask.id)
        ).all())
        return {
            "by_status": counts,
            "completed": counts.get("COMPLETED", 0),
            "pending": counts.get("PENDING", 0),
            "waiting_approval": counts.get("WAITING_APPROVAL", 0),
            "failed": counts.get("FAILED", 0),
            "budget_halted": counts.get("BUDGET_HALTED", 0),
            "next_step": open_steps[0].code if open_steps else "",
            "pending_approvals": [
                {"gate": a.gate.value, "title": a.title, "id": a.id,
                 "estimated_cost_inr": a.estimated_cost_inr}
                for a in waiting
            ],
        }

    def _unsupported_conclusion_guard(self) -> list[dict]:
        """Core propositions the evidence ledger cannot currently carry."""
        blocked = []
        for claim in unverified_core_claims(self.session, self.project_id):
            summary = support_summary(self.session, claim.id)
            blocked.append({
                "code": claim.code,
                "statement": claim.claim_text[:400],
                "importance": (claim.importance or "SUPPORTING").upper(),
                "missing": summary.reasons or ["verification is a human action"],
                "may_be_stated_as_conclusion": False,
            })
        disputed = list(self.session.scalars(
            select(models.LegalAuthority).where(
                models.LegalAuthority.project_id == self.project_id,
                models.LegalAuthority.disputed_interpretation.is_(True))
        ).all())
        for auth in disputed:
            blocked.append({
                "code": auth.code,
                "statement": f"disputed interpretation of {auth.short_citation or auth.full_citation[:120]}",
                "importance": "CORE",
                "missing": ["the DISPUTED_INTERPRETATION_SETTLED approval gate is not satisfied"],
                "may_be_stated_as_conclusion": False,
            })
        return blocked

    def _fallback_delegations(self, progress: dict) -> list[dict]:
        done_codes = set(progress.get("done_codes", []))
        order = ["topic_discovery", "academic_literature", "indian_legal_research",
                 "case_law_analyst", "comparative_research", "critical_review",
                 "scholarly_writing", "peer_review", "journal_discovery"]
        return [{"agent": agent, "stage": stage.value,
                 "task": f"advance {stage.value} using recorded sources only",
                 "state": "pending"} for agent, stage in zip(order, [DIRECTOR_DELEGABLES[a] for a in order])
                if stage.value not in done_codes][:6]

    def _adopt_questions(self, suggested: list[dict]) -> None:
        """Store model-suggested questions as proposals; never as accepted answers."""
        existing = {q.question.strip().lower() for q in self.questions()}
        for item in suggested or []:
            text = str(item.get("question", "")).strip()
            if len(text) < 20 or text.lower() in existing:
                continue
            self.session.add(models.ResearchQuestion(
                project_id=self.project_id,
                code=str(item.get("code") or next_code(
                    self.session, models.ResearchQuestion, self.project_id, "rq")).upper()[:32],
                question=text[:2000],
                question_type=str(item.get("type", "doctrinal"))[:32],
                rationale=str(item.get("why_it_matters", ""))[:2000],
                jurisdiction=str(item.get("jurisdiction", self.project.jurisdiction))[:64],
                status="PROPOSED",
                answer_state=ApprovalState.PENDING,
            ))
            existing.add(text.lower())
        self.session.flush()


class TopicDiscovery(Agent):
    name = "topic_discovery"
    title = "Topic Discovery Agent"
    prompt_name = "topic_discovery"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "identify candidate legal research problems",
        "map interdisciplinary connections",
        "surface legislative, judicial, regulatory and institutional friction",
        "generate alternative research questions",
        "score significance and feasibility transparently",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        """Rank candidates through :mod:`legalresearch.planning.topics` and store them.

        The scoring lives there so the API, the CLI and this agent cannot disagree about why a topic
        sits where it does. Nothing this method does adds a research question: a question states what
        a project undertakes to answer, and promoting one is a named human act behind a
        ``TOPIC_SELECTION`` gate.
        """
        payload = payload or {}
        from legalresearch.planning import topics as topic_service

        stored = topic_service.generate(
            self.session, self.project_id, persist=True,
            extra=[dict(c) for c in payload.get("candidates", []) or []] or None,
            model_used=f"agent:{self.name}")
        result = self.ask({
            "title": self.project.title,
            "jurisdiction": self.project.jurisdiction,
            "keywords": self.project.keywords or [],
            "material": self._material_block(),
        })
        status = "DETERMINISTIC"
        alternatives: list[dict] = []
        if result.ok and result.data:
            alternatives = list(result.data.get("candidates", []))
            status = "LLM_ENRICHED"
            self.add_limitation(
                "model-suggested candidates carry no evidence score until matched against records")
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: candidates derive from recorded signals only")

        unscored = [str(a.get("working_title", ""))[:200] for a in alternatives
                    if not a.get("supported_by_records")][:20]
        out = {
            "rubric_weights": stored["rubric_weights"],
            "rubric_note": stored["rubric_note"],
            "signals": stored["signals"],
            "candidates": stored["candidates"],
            "candidate_count": stored["candidate_count"],
            "floor": stored["floor"],
            "floor_met": stored["floor_met"],
            "model_alternatives": alternatives,
            "unscored_suggestions": unscored,
            "questions_created": 0,
            "note": stored["note"],
            "promotion": ("stored as candidates only; a researcher approves one and then promotes it "
                          "through POST /projects/%s/topics/{code}/promote" % self.project.code),
        }
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=["topic feasibility depends on access to sources that may "
                                      "sit behind subscriptions; no paywall is circumvented"])

    def _material_block(self) -> str:
        """The short evidence strip the prompt reads. Ranking never comes from here."""
        rows = list(self.session.scalars(
            select(models.ResearchSource)
            .where(models.ResearchSource.project_id == self.project_id)
            .order_by(models.ResearchSource.id).limit(40)).all())
        themes = list(self.session.scalars(
            select(models.LiteratureTheme.name)
            .where(models.LiteratureTheme.project_id == self.project_id).distinct()).all())
        gaps = list(self.session.scalars(
            select(models.ResearchGap.title)
            .where(models.ResearchGap.project_id == self.project_id)
            .order_by(models.ResearchGap.confidence.desc()).limit(10)).all())
        lines = [f"records={len(rows)}",
                 f"themes={', '.join(themes)[:220] or 'none'}",
                 f"recorded_gaps={' | '.join(g[:90] for g in gaps if g) or 'none'}"]
        for row in rows[:20]:
            lines.append(f"- {row.code}: {(row.title or '')[:120]}")
        return "\n".join(lines)[:4000]


def _inventory_block(inventory: dict, progress: dict, guards: list[dict]) -> str:
    lines = [
        f"records={inventory.get('sources', 0)} scholarly={inventory.get('by_kind', {}).get('SCHOLARLY_PUBLICATION', 0) if isinstance(inventory.get('by_kind'), dict) else '?'} "
        f"authorities={inventory.get('authorities', 0)} claims={inventory.get('claims', 0)}",
        f"tasks completed={progress.get('completed', 0)} pending={progress.get('pending', 0)} "
        f"waiting_approval={progress.get('waiting_approval', 0)} next={progress.get('next_step', '')}",
    ]
    for a in progress.get("pending_approvals", [])[:6]:
        lines.append(f"approval pending: {a['gate']} — {a['title']}")
    for g in guards[:10]:
        lines.append(f"blocked conclusion: {g['code']} {g['statement']} (missing: {', '.join(g['missing'])})")
    return "\n".join(lines)


def _fallback_stop_conditions(inventory: dict, guards: list[dict]) -> list[str]:
    """Deterministic stop rules used when no model is configured."""
    rules = [
        "stop expanding the search when new queries return only duplicates",
        "stop drafting any section whose core claim has no ledger evidence",
    ]
    if inventory.get("full_text_extracted", 0) == 0:
        rules.append("stop before attributing a finding to a paper's full text: none has been "
                     "captured")
    if any(g["importance"] == "CORE" for g in guards):
        rules.append("stop before stating a core conclusion that the ledger cannot carry")
    if inventory.get("verified_sources", 0) == 0:
        rules.append("stop before describing any authority as verified")
    return rules
