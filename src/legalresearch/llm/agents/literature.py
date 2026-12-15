"""Agent 3: Academic Literature Research.

Search itself is a deterministic provider call (see `orchestration/handlers.py`); this
agent is the analytical layer over the inventory that already exists — clustering,
foundational-work signals, recency, overlap with the project, and snowball targets. The
distinction matters because "foundational" must be a stated signal, never an assertion.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from legalresearch.db import models
from legalresearch.domain.enums import StageId, TaskKind
from legalresearch.graph import citations as graph
from legalresearch.llm.agents.base import Agent, AgentOutput, record_decision
from legalresearch.literature.synthesis import classify_themes
from legalresearch.originality.engine import overlap_with_library
from legalresearch.services.ingest import library_stats

RECENCY_YEARS = 3


class AcademicLiterature(Agent):
    name = "academic_literature"
    title = "Academic Literature Research Agent"
    prompt_name = "academic_literature"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "search academic papers and related work",
        "identify foundational and recent publications",
        "perform citation and reference discovery where a provider supports it",
        "maintain the literature inventory",
        "identify overlap with the current project",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        payload = payload or {}
        inventory = library_stats(self.session, self.project_id)
        sources = self.sources(limit=200)
        if not sources:
            self.add_limitation("no literature records yet — run the discovery step first")
            return self.emit(
                {"inventory": inventory, "clusters": [], "overlap": [],
                 "likely_foundational": [], "recent_publications": [],
                 "citation_based_retrieval_targets": [], "searched_queries": [],
                 "insufficient_evidence": True,
                 "message": "INSUFFICIENT_EVIDENCE: the inventory is empty"},
                status="NO_DATA",
                limitations=["nothing to analyse until the literature discovery step has run"])

        snapshot = graph.analyse(self.session, self.project_id, top_n=12)
        foundational = self._foundational(sources, snapshot)
        recent = self._recent(sources)
        overlap = overlap_with_library(self.session, self.project_id, limit=25)
        theme_result = classify_themes(self.session, self.project_id, max_themes=5)
        retrieval_targets = graph.suggest_retrieval_targets(self.session, self.project_id, limit=15)

        block = "\n".join(
            f"{s.code} | {s.year or '?'} | {s.title[:160]} | {s.venue[:60] or 'n/a'} | "
            f"{(s.abstract or '')[:280]}" for s in sources[:60])

        result = self.ask({"questions": self.question_block(), "records": block})
        status = "DETERMINISTIC"
        model_clusters: list[dict] = []
        if result.ok and result.data:
            status = "LLM_ENRICHED"
            model_clusters = result.data.get("themes", [])
            self.add_limitation("model cluster names are labels over codes already in the "
                                "inventory, not additional findings")
            if not self._codes_agree(model_clusters):
                self.add_limitation("model-proposed clusters referenced records inconsistently; "
                                    "deterministic classification is used for stored data")
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: themes come from the keyword classifier")

        out = {
            "inventory": inventory,
            "network": snapshot.as_dict(),
            "themes": theme_result["themes"],
            "theme_assignment": {"assigned": theme_result["assigned"],
                                 "unclassified": theme_result["unclassified"],
                                 "unclassified_codes": theme_result["unclassified_codes"]},
            "model_clusters": model_clusters,
            "likely_foundational": foundational,
            "recent_publications": recent,
            "overlap_with_project": overlap,
            "citation_based_retrieval_targets": retrieval_targets,
            "searched_queries": self._query_log(),
            "insufficient_evidence": False,
        }
        record_decision(self.session, self.project_id, stage=StageId.LITERATURE_DISCOVERY,
                        decision=f"literature inventory analysed: {len(sources)} record(s), "
                                 f"{len(retrieval_targets)} snowball target(s), "
                                 f"{len(overlap)} overlapping work(s)",
                        rationale="Foundational status is reported as a signal (in-degree / "
                                  "provider citation count), not as a conclusion.",
                        decided_by="academic_literature")
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "peer-review status is not inferred from presence in an academic "
                             "search engine; it is recorded only when a provider states it",
                             "abstract-only records cannot support a finding attributed to a "
                             "paper's full text",
                         ])

    # ------------------------------------------------------------- submethods

    def _foundational(self, sources: list[models.ResearchSource],
                      snapshot: graph.NetworkSnapshot) -> list[dict]:
        """Report network signals, never a verdict: 'foundational' is a human judgement."""
        by_code = {x.code: x for x in sources}
        out: list[dict] = []
        for brief in (snapshot.foundational or snapshot.most_cited_local):
            src = by_code.get(brief.get("code", ""))
            if src is None:
                continue
            links = brief.get("local_cited_by", 0) or 0
            cites = brief.get("external_citations", 0) or 0
            score = min(5.0, links * 0.8 + (cites ** 0.5) / 4.0 + brief.get("pagerank", 0.0) * 20)
            out.append({
                "code": src.code, "title": src.title[:220], "year": src.year,
                "signal": {"cited_by_records_in_library": links,
                           "provider_citation_count": cites,
                           "pagerank": brief.get("pagerank", 0.0)},
                "signal_score": round(score, 2),
                "basis": "referenced by records already in the library and/or a reported "
                         "citation count",
                "status": "SIGNAL_ONLY_NOT_ASSERTION",
                "peer_review_known": src.peer_reviewed is not None,
            })
        out.sort(key=lambda r: -r["signal_score"])
        return out[:12]

    def _recent(self, sources: list[models.ResearchSource]) -> list[dict]:
        this_year = date.today().year
        rows = [s for s in sources if s.year and s.year >= this_year - RECENCY_YEARS]
        rows.sort(key=lambda s: (-(s.year or 0), s.title))
        return [{"code": s.code, "title": s.title[:200], "year": s.year,
                 "venue": s.venue[:80], "provider": s.provider} for s in rows[:15]]

    def _codes_agree(self, clusters: list[dict]) -> bool:
        allowed = self.known_codes()
        for cluster in clusters or []:
            for code in cluster.get("records", []) or []:
                if str(code).upper() not in allowed:
                    return False
        return True

    def _query_log(self) -> list[dict]:
        rows = self.session.scalars(
            select(models.SearchQueryLog)
            .where(models.SearchQueryLog.project_id == self.project_id)
            .order_by(models.SearchQueryLog.id.desc()).limit(25)
        ).all()
        return [{"provider": r.provider, "label": r.label, "query": r.query_text[:240],
                 "returned": r.results_returned, "new_records": r.new_records,
                 "duplicates": r.duplicate_records, "cost_inr": r.cost_inr,
                 "at": r.searched_at.isoformat() if r.searched_at else None}
                for r in rows]
