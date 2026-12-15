"""Shared agent scaffolding: model access, provenance stamping, fabrication guards.

Every agent returns an `AgentOutput` that carries the same honesty metadata, so a
downstream consumer can never mistake machine reasoning for a verified finding:

  * `provenance` is AI_INFERENCE (or AI_EXTRACTION for material lifted from a source);
  * `requires_human_review` is always True — no agent self-certifies;
  * `model` records which backend produced the text, or why a deterministic path ran;
  * `limitations` states what the run could not establish.

The code-fence helpers are the load-bearing anti-fabrication guard: a record code that
does not exist in the project is stripped from the model output and reported.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import Settings, get_settings
from legalresearch.db import models
from legalresearch.domain.enums import ProvenanceKind, TaskKind
from legalresearch.llm.gateway import LLMGateway, LLMResult
from legalresearch.llm.prompts import PROMPTS

log = logging.getLogger(__name__)

CODE_RE = re.compile(r"\b(REC|CLM|LEG|CASE|CMP|JR|RQ|SRC)-(\d{1,4})\b")

# List keys whose items are record references. An unknown code inside one of these is
# dropped from the output rather than kept as if it referred to a real record.
LIST_KEYS_WITH_CODES = {
    "records", "authorities", "cases", "journal", "contrary_records",
    "supported_by_records", "citations_used", "evidence", "comparators", "members",
}


@dataclass
class AgentOutput:
    agent: str
    title: str
    duties: tuple[str, ...]
    kind: str
    status: str
    data: dict = field(default_factory=dict)
    provenance: ProvenanceKind = ProvenanceKind.AI_INFERENCE
    machine_generated: bool = True
    requires_human_review: bool = True
    limitations: list[str] = field(default_factory=list)
    model: dict = field(default_factory=dict)
    invented_refs: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "agent": self.agent, "title": self.title, "duties": list(self.duties),
            "kind": self.kind, "status": self.status, "data": self.data,
            "provenance": self.provenance.value, "machine_generated": True,
            "requires_human_review": True, "limitations": self.limitations,
            "model": self.model, "invented_references": self.invented_refs,
            "headline": _headline(self.data),
        }


class Agent:
    name = "agent"
    title = "Agent"
    prompt_name = ""
    duties: tuple[str, ...] = ()
    kind = TaskKind.LLM_ANALYTICAL

    def __init__(self, session: Session, project_id: int,
                 settings: Settings | None = None):
        self.session = session
        self.project_id = project_id
        self.settings = settings or get_settings()
        self.project = session.get(models.ResearchProject, project_id)
        self.gateway = LLMGateway(session, project_id, self.settings)
        self.limitations: list[str] = []
        self.invented: list[str] = []
        self.last_result: LLMResult | None = None
        # True when a person asked for this run. `LRP_AUTO_RUN_LLM_TASKS=false` refuses the model
        # only for unattended execution, and this is the flag that tells the two apart.
        self.attended = False

    # ------------------------------------------------------------ model access

    def ask(self, values: dict, *, includes_confidential: bool = False,
            includes_manuscript_text: bool = False) -> LLMResult:
        prompt = PROMPTS[self.prompt_name].render(**values)
        result = self.gateway.complete(
            prompt,
            system=PROMPTS[self.prompt_name].system,
            purpose=self.prompt_name,
            agent=self.name,
            expects_json=True,
            includes_confidential=includes_confidential,
            includes_manuscript_text=includes_manuscript_text,
            attended=self.attended,
        )
        self.last_result = result
        return result

    def model_meta(self, result: LLMResult) -> dict:
        return {
            "backend": result.backend, "model": result.model, "status": result.status,
            "fallback_used": result.fallback_used, "fallback_reason": result.fallback_reason,
            "cached": result.cached, "chars": len(result.text),
            "latency_ms": result.latency_ms, "attempts": result.attempts,
            "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
            "repaired_json": result.repaired_json, "external": result.external,
            "attended": self.attended,
            # The one field a reader should look at first: did a model write this, or did the code?
            "origin": ("AI_INFERENCE" if result.status in ("OK", "CACHE_HIT") and not result.cached
                       else "MODEL_CACHE_HIT" if result.cached
                       else "DETERMINISTIC_FALLBACK"),
            "prompt": self.prompt_name,
        }

    # ------------------------------------------------------------- provenance

    def emit(self, data: dict, *, status: str, result: LLMResult | None = None,
             provenance: ProvenanceKind = ProvenanceKind.AI_INFERENCE,
             limitations: Iterable[str] = ()) -> AgentOutput:
        """Stamp the output. `result` defaults to the last model call this agent made.

        Agents pass ``result`` only when they adopted model text, so without this default a run whose
        model call timed out, was refused by a gate, or was skipped while unattended would report the
        same ``DETERMINISTIC`` as a run with no model configured at all. Those are different facts and
        a researcher reads them differently: one is a working fallback, one is a failure to infer.
        """
        self.limitations.extend(x for x in limitations if x and x not in self.limitations)
        cleaned, invented = fence_codes(data, self.known_codes())
        self.invented.extend(invented)
        consulted = result or self.last_result
        return AgentOutput(
            agent=self.name, title=self.title, duties=self.duties, kind=self.kind.value,
            status=status, data=cleaned, provenance=provenance,
            limitations=list(dict.fromkeys(self.limitations)),
            model=self.model_meta(consulted) if consulted else {
                "backend": "none", "status": "NOT_CALLED", "fallback_used": True,
                "origin": "DETERMINISTIC"},
            invented_refs=list(dict.fromkeys(self.invented)),
        )

    # ------------------------------------------------------------- data access

    def known_codes(self) -> set[str]:
        codes: set[str] = set()
        s = self.session
        codes |= {f"REC-{r[0]}" for r in s.execute(
            select(models.ResearchSource.id).where(
                models.ResearchSource.project_id == self.project_id)).all()}
        codes |= {r[0] for r in s.execute(
            select(models.ResearchSource.code).where(
                models.ResearchSource.project_id == self.project_id)).all()}
        codes |= {r[0] for r in s.execute(
            select(models.ExtractedClaim.code).where(
                models.ExtractedClaim.project_id == self.project_id)).all()}
        codes |= {r[0] for r in s.execute(
            select(models.LegalAuthority.code).where(
                models.LegalAuthority.project_id == self.project_id)).all()}
        codes |= {r[0] for r in s.execute(
            select(models.ResearchQuestion.code).where(
                models.ResearchQuestion.project_id == self.project_id)).all()}
        return codes

    def sources(self, limit: int = 120) -> list[models.ResearchSource]:
        return list(self.session.scalars(
            select(models.ResearchSource)
            .where(models.ResearchSource.project_id == self.project_id)
            .order_by(models.ResearchSource.relevance_score.desc(),
                      models.ResearchSource.year.desc())
            .limit(limit)
        ).all())

    def questions(self) -> list[models.ResearchQuestion]:
        return list(self.session.scalars(
            select(models.ResearchQuestion)
            .where(models.ResearchQuestion.project_id == self.project_id)
            .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code)
        ).all())

    def authorities(self, limit: int = 80) -> list[models.LegalAuthority]:
        return list(self.session.scalars(
            select(models.LegalAuthority)
            .where(models.LegalAuthority.project_id == self.project_id)
            .limit(limit)
        ).all())

    def claims(self) -> list[models.ExtractedClaim]:
        return list(self.session.scalars(
            select(models.ExtractedClaim)
            .where(models.ExtractedClaim.project_id == self.project_id)
            .order_by(models.ExtractedClaim.code)
        ).all())

    def question_block(self) -> str:
        rows = self.questions()
        if not rows:
            return "(no research questions recorded yet)"
        return "\n".join(f"{q.code} [{q.question_type}] {q.question}" for q in rows)

    def add_limitation(self, text: str) -> None:
        if text and text not in self.limitations:
            self.limitations.append(text)


def fence_codes(payload: Any, allowed: set[str]) -> tuple[Any, list[str]]:
    """Remove model references to records that do not exist in this project.

    Returns the cleaned structure plus the list of invented codes that were dropped, so
    the caller can surface them instead of quietly discarding them.
    """
    invented: list[str] = []

    def walk(node: Any, key_hint: str = "") -> Any:
        if isinstance(node, dict):
            return {k: walk(v, k) for k, v in node.items()}
        if isinstance(node, list):
            out = []
            for item in node:
                if isinstance(item, str):
                    codes = [f"{p}-{n}" for p, n in CODE_RE.findall(item)]
                    if codes and allowed and not any(c in allowed for c in codes):
                        invented.extend(codes)
                        if key_hint in LIST_KEYS_WITH_CODES:
                            continue
                out.append(walk(item, key_hint))
            return out
        if isinstance(node, str):
            for prefix, number in CODE_RE.findall(node):
                code = f"{prefix}-{number}"
                if allowed and code not in allowed:
                    invented.append(code)
            return node
        return node

    cleaned = walk(payload)
    return cleaned, sorted(set(invented))


def _headline(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    for key in ("headline", "summary", "assessment", "recommendation", "message"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:240]
    counts = {k: len(v) for k, v in data.items() if isinstance(v, (list, dict))}
    if counts:
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
        return ", ".join(f"{k}: {n}" for k, n in top)
    return ""


def record_decision(session: Session, project_id: int, *, stage=None, decision: str,
                    rationale: str = "", alternatives: list | None = None,
                    dependencies: list | None = None, decided_by: str = "research_director",
                    blocked: bool = False, actor_kind: str = "AGENT") -> models.ProjectDecision:
    """Write to the decisions log. `blocked=True` marks a prevented unsupported conclusion."""
    row = models.ProjectDecision(
        project_id=project_id, stage=stage, decision=decision[:4000],
        rationale=rationale[:4000], alternatives=alternatives or [],
        dependencies=dependencies or [], decided_by=decided_by,
        actor_kind=actor_kind, unsupported_conclusion_blocked=blocked,
    )
    session.add(row)
    session.flush()
    return row
