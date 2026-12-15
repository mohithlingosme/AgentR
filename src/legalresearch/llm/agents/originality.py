"""The originality agent: it reads the overlap the engine measured and states what it does not prove.

§10, §11 and §13 want a gap, an originality position and a contribution sentence. The measurement
already exists and is deliberately modest: ``originality.engine`` compares this project's question and
thesis against the *stored* fields of the collected records, refuses a finding below
``MIN_EVIDENCE_RECORDS``, and records the search boundary as part of the result. What a model adds is
the part it is actually good at — phrasing how a contribution could be restated so it is less crowded.

So the split here is strict. ``finding`` and ``confidence`` come from the engine and are copied
unchanged; the model may only write ``contribution_restated``, ``sharper_formulations`` and
``what_would_change_this``. Anything the model says about novelty that the numbers do not say is
dropped, and the gate ``ORIGINALITY_CONCLUSION`` stays open for a person: no endpoint on this
platform issues an originality certificate, and this agent is the reason the guarantee is worth
reading rather than assuming.
"""
from __future__ import annotations

import re

from sqlalchemy import select

from legalresearch.db import models
from legalresearch.domain.enums import TaskKind
from legalresearch.llm.agents.base import Agent, AgentOutput

#: Words that turn a bounded comparison into a claim about the literature. Removed wherever they
#: carry the finding, because the search that produced it did not cover the literature.
_OVERCLAIM_REWRITES = (
    ("first study", "least-overlapping of the collected records"),
    ("no study has", "no collected record"),
    ("no prior work", "no collected record here"),
    ("unprecedented", "not matched by the records searched"),
    ("novel", "differentiated within this record set"),
    ("original contribution", "candidate contribution"),
)


class OriginalityPosition(Agent):
    name = "originality_position"
    title = "Originality, Gap and Contribution Agent"
    prompt_name = "originality_position"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "restate the gap the collected records actually leave",
        "carry the deterministic overlap finding unchanged",
        "propose framings that are less crowded by the collected work",
        "state the coverage the comparison could not reach",
        "leave ORIGINALITY_CONCLUSION open for a named human",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        from legalresearch.originality import engine as originality_engine

        payload = payload or {}
        top_n = int(payload.get("top_n") or 8)
        report = originality_engine.assess(self.session, self.project_id,
                                           persist=bool(payload.get("persist", True)),
                                           top_n=top_n, model_note=f"agent:{self.name}")
        gaps = list(self.session.scalars(
            select(models.ResearchGap).where(models.ResearchGap.project_id == self.project_id)
            .order_by(models.ResearchGap.code)).all())

        result = self.ask({
            "questions": self.question_block(),
            "report": self._report_block(report),
            "gaps": "\n".join(f"{g.code} [{g.gap_type}] {g.title} — {g.description[:200]} "
                              f"(basis: {len(g.evidence_basis or [])} rows)" for g in gaps[:12])
                      or "(no gap rows recorded yet)",
        })
        model = result.data if (result.ok and isinstance(result.data, dict)) else {}
        status = "LLM_ENRICHED" if model else "DETERMINISTIC"
        if not model:
            self.add_limitation(result.fallback_reason
                                or "no model backend: the contribution is the engine's own sentence")

        restated, softened = self._scrub(str(model.get("contribution_restated") or ""))
        out = {
            "finding": report["finding"],
            "confidence": report["confidence"],
            "finding_owner": "legalresearch.originality.engine (deterministic, unchanged)",
            "records_compared": report["records_compared"],
            "records_screened": report["records_screened"],
            "providers_searched": report["providers_searched"],
            "dimensions": report["dimensions"],
            "closest_studies": report["closest_studies"][:top_n],
            "underexamined_authorities": report["underexamined_authorities"],
            "disputed_questions": report["disputed_questions"],
            "engine_contribution": report["potential_contribution"],
            "contribution_restated": restated,
            "contribution_softened": softened,
            "sharper_formulations": model.get("sharper_formulations", []),
            "what_would_change_this": model.get("what_would_change_this", []),
            "alternative_formulations": report["alternative_formulations"],
            "gaps_recorded": [{"code": g.code, "title": g.title[:200], "gap_type": g.gap_type,
                               "status": str(g.status), "basis_rows": len(g.evidence_basis or []),
                               "addressed_by_question": g.addressed_by_question} for g in gaps[:20]],
            "search_limitations": report["search_limitations"],
            "cannot_claim": sorted(set(list(model.get("cannot_claim") or [])
                                       + report["search_limitations"]))[:12],
            "method_notes": report["method_notes"],
            "no_certificate": ("this platform issues no originality certificate; the finding is a "
                               "bounded comparison of stored fields"),
            "gate": "ORIGINALITY_CONCLUSION",
        }
        return self.emit(out, status=status, result=result if model else None,
                         limitations=list(report["search_limitations"]) + [
                             "absence of overlap here means the collected records did not overlap, "
                             "which is not a claim about the literature at large",
                         ])

    def _report_block(self, report: dict) -> str:
        lines = [
            f"finding: {report['finding']} (confidence {report['confidence']})",
            f"records compared: {report['records_compared']}, screened: {report['records_screened']}",
            f"providers searched: {', '.join(report['providers_searched']) or 'none recorded'}",
            "dimensions of the closest record: "
            + (", ".join(f"{k}={v}" for k, v in (report["dimensions"] or {}).items()) or "none"),
            "engine's contribution sentence: " + str(report["potential_contribution"])[:600],
            "closest records:",
        ]
        for row in report["closest_studies"][:8]:
            scores = row["scores"]
            lines.append(f"  {row['code']} | {row['title'][:90]} | {row['year'] or 'n.d.'} | "
                         f"composite {scores.get('composite_overlap')} | {row['why']}")
        lines.append("what the search did not cover:")
        lines.extend(f"  - {x}" for x in report["search_limitations"])
        return "\n".join(lines)

    def _scrub(self, text: str) -> tuple[str, bool]:
        """Replace absolute novelty wording, and say so on the record rather than doing it silently."""
        if not text:
            return "", False
        changed = False
        for needle, replacement in _OVERCLAIM_REWRITES:
            # Matching is case-insensitive and so is the rewrite. Detecting "First study" in the
            # lowered copy but replacing only the exact lowercase form would report a softening
            # that left the absolute claim in the sentence untouched.
            pattern = re.compile(rf"\b{re.escape(needle)}\b", re.IGNORECASE)
            if pattern.search(text):
                text = pattern.sub(replacement, text)
                changed = True
        if changed:
            self.add_limitation("the model's contribution sentence was rewritten: it used absolute "
                                "novelty wording, which a bounded comparison of stored records cannot "
                                "support")
        return text[:1200], changed
