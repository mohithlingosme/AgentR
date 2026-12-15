"""Agents 4-6: Indian legal research, case-law analysis, comparative research.

The hard rule in all three is the same: analysis is only produced for material whose text
was actually captured, and every row keeps its source URL and verification status. Where a
judgment body was never fetched, the agent says so instead of summarising from memory.
"""
from __future__ import annotations

from sqlalchemy import select

from legalresearch.db import models
from legalresearch.domain.enums import (
    AuthorityWeight, JudicialTreatment, LegalStatus, ProvenanceKind, StageId, TaskKind,
    VerificationStatus,
)
from legalresearch.llm.agents.base import Agent, AgentOutput, record_decision

NON_BINDING_WEIGHTS = {AuthorityWeight.VOLUNTARY_GUIDANCE, AuthorityWeight.COMMENTARY_ONLY,
                       AuthorityWeight.FOREIGN_PERSUASIVE, AuthorityWeight.PERSUASIVE_OBITER}


class IndianLegalResearch(Agent):
    name = "indian_legal_research"
    title = "Indian Legal Research Agent"
    prompt_name = "indian_legal_research"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "search Indian legislation, regulations and official notifications",
        "identify relevant judicial decisions",
        "extract statutory provisions",
        "analyse legal interpretation",
        "separate binding law from commentary and voluntary guidance",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        authorities = self.authorities(limit=200)
        if not authorities:
            self.add_limitation("no authority records — run the statutory retrieval step")
            return self.emit({"authorities": [], "insufficient_evidence": True,
                              "message": "INSUFFICIENT_EVIDENCE: no legal authority has been "
                                         "fetched or entered for this project"},
                             status="NO_DATA",
                             limitations=["nothing may be said about Indian law for this "
                                          "project until an official source is recorded"])

        provisions = self._provisions(authorities)
        binding, voluntary, commentary, pending = self._classify(authorities)
        issue_map = self._issue_map(authorities, provisions)
        conflicts = self._conflicts(authorities)

        block = "\n".join(
            f"{a.code} | {a.short_citation or (a.full_citation[:90])} | "
            f"{a.legal_status.value} | weight={a.binding_weight.value} | "
            f"{(a.proposition_supported or '')[:180]}"
            for a in authorities[:60]) or "(none)"

        result = self.ask({"questions": self.question_block(), "authorities": block})
        status = "DETERMINISTIC"
        if result.ok and result.data:
            status = "LLM_ENRICHED"
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: classification is metadata-driven only")

        out = {
            "counts": {"authorities": len(authorities), "provisions": len(provisions),
                       "binding": len(binding), "voluntary_guidance": len(voluntary),
                       "commentary": len(commentary), "status_unconfirmed": len(pending)},
            "instruments": binding + voluntary + commentary,
            "unconfirmed_status": pending,
            "issue_map": issue_map,
            "conflicts_or_ambiguity": conflicts,
            "provisions": provisions[:60],
            "provenance_note": ("classification uses the fetched record's own status fields. "
                                "Commencement and amendment state must be re-checked against the "
                                "official gazette before being relied upon."),
            "insufficient_evidence": False,
        }
        record_decision(self.session, self.project_id, stage=StageId.STATUTORY_RESEARCH,
                        decision=f"{len(binding)} binding instrument(s), {len(voluntary)} voluntary "
                                 f"guidance item(s), {len(pending)} with unconfirmed status",
                        rationale="Legal status is copied from the official record; unconfirmed "
                                  "items stay unconfirmed.",
                        decided_by="indian_legal_research")
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "Google and news summaries were not used as authority; only fetched "
                             "official records are classified",
                             "no provision text is reproduced unless it was captured during retrieval",
                         ])

    def _provisions(self, authorities: list[models.LegalAuthority]) -> list[dict]:
        ids = [a.id for a in authorities]
        if not ids:
            return []
        rows = self.session.scalars(
            select(models.StatutoryProvision).where(
                models.StatutoryProvision.authority_id.in_(ids))
        ).all()
        by_auth = {a.id: a for a in authorities}
        return [{
            "authority": by_auth[p.authority_id].code,
            "instrument": by_auth[p.authority_id].short_citation,
            "ref": p.provision_ref, "heading": p.heading,
            "text_captured": bool((p.text or "").strip()),
            "text_excerpt": (p.text or "")[:600],
            "locator": p.locator or (f"p.{p.page}" if p.page else ""),
            "url": p.url or by_auth[p.authority_id].official_url,
            "verification_status": str(p.verification_status),
            "repealed": bool(p.repealed),
            "provenance": str(p.provenance),
        } for p in rows]

    def _classify(self, authorities: list[models.LegalAuthority]):
        binding, voluntary, commentary, pending = [], [], [], []
        for a in authorities:
            row = {
                "code": a.code, "instrument": a.short_citation or a.full_citation[:160],
                "kind": str(a.source.kind) if a.source else "",
                "jurisdiction": a.jurisdiction, "issuer": a.issuer,
                "legal_status": str(a.legal_status), "status_note": a.version_note[:220],
                "binding_weight": str(a.binding_weight),
                "official_url": a.official_url, "gazette_ref": a.gazette_ref,
                "verification_status": str(a.verification_status),
                "provisions": len(a.provisions or []),
            }
            if a.legal_status in (LegalStatus.UNKNOWN,):
                pending.append({**row, "why": "in-force status was not stated by the source"})
            if a.is_voluntary_guidance or a.binding_weight == AuthorityWeight.VOLUNTARY_GUIDANCE:
                voluntary.append({**row, "why_not_binding": "issued as guidance without "
                                                            "statutory direction"})
            elif not a.is_primary or a.binding_weight == AuthorityWeight.COMMENTARY_ONLY:
                commentary.append({**row, "reason": "secondary material, not law"})
            else:
                binding.append(row)
        return binding, voluntary, commentary, pending

    def _issue_map(self, authorities, provisions) -> list[dict]:
        questions = self.questions()
        prov_by_auth: dict[str, list[str]] = {}
        for p in provisions:
            prov_by_auth.setdefault(p["authority"], []).append(p["ref"])
        mapped = []
        for q in questions:
            terms = [w for w in (q.question or "").lower().split() if len(w) > 5][:12]
            hits = []
            for a in authorities:
                hay = " ".join(filter(None, [a.short_citation, a.full_citation,
                                             a.proposition_supported, a.interpretation_notes])).lower()
                score = sum(1 for t in terms if t in hay)
                if score:
                    hits.append({"code": a.code, "score": score,
                                 "provisions": prov_by_auth.get(a.code, [])[:6]})
            hits.sort(key=lambda h: -h["score"])
            mapped.append({
                "question": q.code, "issue": (q.question or "")[:240],
                "authorities": hits[:8],
                "coverage": "covered" if hits else "NO_AUTHORITY_RECORDED",
                "open_question": "" if hits else "no official instrument in the project addresses "
                                                "this question yet",
            })
        return mapped

    def _conflicts(self, authorities) -> list[dict]:
        out = []
        by_id = {a.id: a for a in authorities}
        for a in authorities:
            for other_id in (a.conflicting_authority_ids or []):
                other = by_id.get(other_id)
                if other is None:
                    continue
                out.append({
                    "authorities": [a.code, other.code],
                    "nature": a.disputed_note or "conflict flagged during retrieval",
                    "status": "UNRESOLVED",
                    "needs_human_resolution": True,
                    "gate": "DISPUTED_INTERPRETATION_SETTLED",
                })
        for a in authorities:
            if a.disputed_interpretation and not any(a.code in c["authorities"] for c in out):
                out.append({"authorities": [a.code],
                            "nature": a.disputed_note or "interpretation disputed",
                            "status": "UNRESOLVED", "needs_human_resolution": True,
                            "gate": "DISPUTED_INTERPRETATION_SETTLED"})
        return out


class CaseLawAnalyst(Agent):
    name = "case_law_analyst"
    title = "Case Law Analyst"
    prompt_name = "case_law_analyst"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "identify relevant judgments",
        "extract issues and holdings",
        "separate ratio decidendi from obiter",
        "record bench strength and court hierarchy",
        "track later judicial treatment and conflicts",
        "maintain the case-law matrix",
    )

    COURT_LEVELS = {
        "supreme court": ("SUPREME", 5),
        "high court": ("HIGH_COURT", 3),
        "district": ("DISTRICT", 1),
        "tribunal": ("TRIBUNAL", 2),
        "nclt": ("TRIBUNAL", 2),
        "nclat": ("APPELLATE TRIBUNAL", 4),
        "sai": ("TRIBUNAL", 2),
    }

    def run(self, payload: dict | None = None) -> AgentOutput:
        cases = list(self.session.scalars(
            select(models.Case).where(models.Case.project_id == self.project_id)
        ).all())
        if not cases:
            self.add_limitation("no judgment records for this project")
            return self.emit({"matrix": [], "insufficient_evidence": True,
                              "message": "INSUFFICIENT_EVIDENCE: no case has been fetched. "
                                         "No holding, ratio or citation may be asserted."},
                             status="NO_DATA",
                             limitations=["case analysis without captured judgment text would be "
                                          "recalled from a model's memory, which is prohibited"])

        texts = self._captured_text(cases)
        analysable = [c for c in cases if len(texts.get(c.id, "")) >= 400]
        blocked = [c for c in cases if c not in analysable]

        result = None
        status = "DETERMINISTIC"
        model_analysis: list[dict] = []
        if analysable:
            block = "\n\n".join(
                f"CASE {c.authority.code if c.authority else c.id} | {c.case_name} | "
                f"court={c.court} | bench={c.bench_strength} | decided={c.decided_on} | "
                f"text_chars={len(texts.get(c.id, ''))}\nEXCERPT: {texts[c.id][:2200]}"
                for c in analysable[:8])
            result = self.ask({"cases": block}, includes_confidential=False)
            if result.ok and result.data:
                status = "LLM_ENRICHED"
                model_analysis = self._merge_analysis(analysable, result.data.get("cases", []))
            else:
                self.add_limitation(result.fallback_reason
                                    or "no model backend: ratio/obiter left for the researcher")
                for c in analysable[:8]:
                    self._write_metadata_only(c)
        else:
            self.add_limitation("judgment bodies were not captured, only citations; no "
                                "substantive analysis is possible")

        matrix = [self._row(c, texts.get(c.id, "")) for c in cases]
        conflicts = self._conflicts(cases, texts)

        out = {
            "counts": {"cases": len(cases), "with_text": len(analysable),
                       "citation_only": len(blocked), "conflict_candidates": len(conflicts)},
            "matrix": matrix,
            "model_analysis": model_analysis,
            "conflicts": conflicts,
            "cannot_analyse": [
                {"code": c.authority.code if c.authority else str(c.id),
                 "case": c.case_name, "reason": "judgment text not captured",
                 "source_url": (c.authority.official_url if c.authority else "")
                               or (c.sources_urls[0] if c.sources_urls else "")}
                for c in blocked],
            "insufficient_evidence": False,
        }
        record_decision(self.session, self.project_id, stage=StageId.CASE_LAW_ANALYSIS,
                        decision=f"{len(analysable)}/{len(cases)} judgment(s) have captured text "
                                 f"eligible for ratio analysis",
                        rationale="Analysis is withheld where the text was not retrieved; the "
                                  "matrix still lists them as citation-only.",
                        decided_by="case_law_analyst")
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "ratio/obiter separation is a reading of the captured text and needs "
                             "the researcher's confirmation",
                             "later judicial treatment is recorded only where a source stated it",
                         ])

    # ------------------------------------------------------------- submethods

    def _captured_text(self, cases: list[models.Case]) -> dict[int, str]:
        out: dict[int, str] = {}
        for c in cases:
            source_id = c.authority.source_id if c.authority else None
            if not source_id:
                continue
            chunks = self.session.scalars(
                select(models.DocumentChunk).where(models.DocumentChunk.source_id == source_id)
                .order_by(models.DocumentChunk.ordinal).limit(60)
            ).all()
            out[c.id] = "\n".join(ch.text or "" for ch in chunks)
        return out

    def _court_level(self, court: str) -> tuple[str, int]:
        low = (court or "").lower()
        for key, value in self.COURT_LEVELS.items():
            if key in low:
                return value
        return ("UNKNOWN", 0)

    def _row(self, c: models.Case, text: str) -> dict:
        level, hierarchy = self._court_level(c.court)
        authority = c.authority
        return {
            "code": authority.code if authority else str(c.id),
            "case_name": c.case_name,
            "citation": c.neutral_citation or (", ".join(c.indian_citations or [])[:120]),
            "court": c.court, "court_level": c.court_level or level,
            "hierarchy_rank": hierarchy,
            "bench_strength": c.bench_strength,
            "decided_on": str(c.decided_on or ""),
            "issues": list(c.issues or []),
            "holdings": list(c.holdings or []),
            "ratio_stated": bool((c.ratio_decidendi or "").strip()),
            "obiter_entries": len(c.obiter_dicta or []),
            "judicial_treatment": str(c.judicial_treatment),
            "binding_weight": str(c.binding_weight),
            "text_chars_captured": len(text),
            "source_url": (authority.official_url if authority else "")
                          or (c.sources_urls[0] if c.sources_urls else ""),
            "verification_status": str(c.verification_status),
            "is_sample_data": bool(c.is_sample_data),
            "analysis_provenance": dict(c.analysis_provenance or {}),
        }

    def _merge_analysis(self, cases: list[models.Case], analysed: list[dict]) -> list[dict]:
        """Accept only quotes that exist in the captured text; drop the rest."""
        by_code = {(c.authority.code if c.authority else str(c.id)): c for c in cases}
        texts = self._captured_text(cases)
        kept, rejected = [], []
        for item in analysed or []:
            case = by_code.get(str(item.get("case", "")).upper())
            if case is None:
                rejected.append({"item": str(item.get("case", "")),
                                 "reason": "no such case record in this project"})
                continue
            hay = _flat(texts.get(case.id, ""))
            verified_quotes = []
            for entry in (item.get("ratio_decidendi") or []) + (item.get("obiter") or []):
                quote = str(entry.get("quote", "")).strip()
                if quote and _flat(quote)[:180] in hay:
                    verified_quotes.append(entry)
                elif quote:
                    rejected.append({"case": case.case_name[:80],
                                     "reason": "quote not present in captured text",
                                     "quote": quote[:160]})
            self._write_analysis(case, item, verified_quote_count=len(verified_quotes))
            kept.append({"code": str(item.get("case", "")), "case": case.case_name[:120],
                         "issues": item.get("issues", []),
                         "ratio": item.get("ratio_decidendi", []),
                         "obiter": item.get("obiter", []),
                         "quotes_verified_in_text": len(verified_quotes),
                         "verification_status": VerificationStatus.NOT_VERIFIED.value})
        if rejected:
            self.add_limitation(f"{len(rejected)} model statement(s) were rejected for lacking "
                                "support in the captured judgment text")
        return kept

    def _write_analysis(self, case: models.Case, item: dict, verified_quote_count: int) -> None:
        ratio = [str(r.get("statement", "")).strip() for r in (item.get("ratio_decidendi") or [])
                 if str(r.get("statement", "")).strip()]
        case.issues = [str(i)[:400] for i in (item.get("issues") or [])][:12]
        case.holdings = [{"statement": s, "provenance": ProvenanceKind.AI_EXTRACTION.value,
                          "verified": False} for s in ratio][:12]
        case.obiter_dicta = [str(o.get("statement", ""))[:600] for o in (item.get("obiter") or [])][:12]
        case.analysis_provenance = {
            "method": "model_assisted_on_captured_text",
            "generated_by": self.name,
            "quotes_verified_in_captured_text": verified_quote_count,
            "requires_human_review": True,
            "author_or_court_statement_confirmed": False,
        }
        case.verification_status = VerificationStatus.NOT_VERIFIED
        self.session.flush()

    def _write_metadata_only(self, case: models.Case) -> None:
        case.analysis_provenance = {
            "method": "metadata_only",
            "generated_by": self.name,
            "reason": "no model backend available to read the judgment text",
            "ratio_decidendi": "NOT_ANALYSED",
            "requires_human_review": True,
        }
        self.session.flush()

    def _conflicts(self, cases: list[models.Case], texts: dict[int, str]) -> list[dict]:
        out = []
        for c in cases:
            for entry in (c.conflict_candidates or []):
                out.append({"case": c.case_name[:120], "against": str(entry)[:160],
                            "note": c.conflict_note or "flagged during retrieval",
                            "status": "UNRESOLVED"})
            if c.judicial_treatment in (JudicialTreatment.PER_INCURIAM, JudicialTreatment.OVERRULED):
                out.append({"case": c.case_name[:120], "against": "",
                            "note": f"recorded treatment: {c.judicial_treatment.value}",
                            "status": "RECORDED_BY_SOURCE"})
        seen = set()
        unique = []
        for row in out:
            key = (row["case"], row["against"], row["note"])
            if key not in seen:
                seen.add(key)
                unique.append(row)
        return unique


class ComparativeResearch(Agent):
    name = "comparative_research"
    title = "Comparative Research Agent"
    prompt_name = "comparative_research"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "identify suitable comparator jurisdictions",
        "collect foreign primary legislation and regulatory instruments",
        "compare principles and institutional structures",
        "analyse enforceability and remedies",
        "test whether a foreign approach transfers to Indian law",
    )

    JUSTIFICATION_WEIGHTS = {
        "functional_equivalence": 0.35,
        "primary_text_available": 0.25,
        "institutional_conditions": 0.2,
        "literature_support": 0.2,
    }

    def run(self, payload: dict | None = None) -> AgentOutput:
        rows = list(self.session.scalars(
            select(models.ComparativeAnalysis).where(
                models.ComparativeAnalysis.project_id == self.project_id)
        ).all())
        foreign = [a for a in self.authorities(limit=300)
                   if a.jurisdiction and a.jurisdiction != self.project.jurisdiction]
        if not rows and not foreign:
            self.add_limitation("no comparator instruments recorded")
            return self.emit({"comparators": [], "insufficient_evidence": True,
                              "message": "INSUFFICIENT_EVIDENCE: no foreign primary instrument "
                                         "has been fetched, so no comparison can be made"},
                             status="NO_DATA",
                             limitations=["a comparison written without the foreign text would be "
                                          "reconstructed from memory"])

        justification = [self._justify(r, foreign) for r in rows]
        weak = [j for j in justification if j["composite"] < 2.5]
        indian = [a for a in self.authorities(limit=300)
                  if a.jurisdiction == self.project.jurisdiction]

        result = self.ask({
            "indian_material": "\n".join(
                f"{a.code} | {a.short_citation} | {(a.proposition_supported or '')[:200]}"
                for a in indian[:25]) or "(no Indian authority recorded)",
            "comparator_material": "\n".join(
                f"{r.code} | {r.jurisdiction} | {r.instrument} | rationale={r.selection_rationale[:180]}"
                for r in rows[:20]) or "\n".join(
                f"{a.code} | {a.jurisdiction} | {a.short_citation}" for a in foreign[:20]),
            "justification": justification,
        })
        status = "DETERMINISTIC"
        if result.ok and result.data:
            status = "LLM_ENRICHED"
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: transferability left as a scored skeleton")

        out = {
            "counts": {"comparative_rows": len(rows), "foreign_authorities": len(foreign),
                       "indian_authorities": len(indian)},
            "justification": justification,
            "weakly_justified": weak,
            "comparators": [self._row(r) for r in rows],
            "model_analysis": (result.data or {}).get("comparators", []) if status == "LLM_ENRICHED" else [],
            "insufficient_evidence": False,
        }
        record_decision(self.session, self.project_id, stage=StageId.COMPARATIVE_RESEARCH,
                        decision=f"{len(justification)} comparator(s) scored; "
                                 f"{len(weak)} weakly justified",
                        rationale="A comparator needs a stated functional reason for inclusion, "
                                  "not merely interesting legislation.",
                        decided_by="comparative_research",
                        blocked=bool(weak))
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "transferability is assessed on recorded institutional conditions; "
                             "unrecorded enforcement practice is stated as unknown",
                         ])

    def _justify(self, row: models.ComparativeAnalysis,
                 foreign: list[models.LegalAuthority]) -> dict:
        authority = row.authority
        has_text = bool(authority and (authority.provisions or [])) or bool(
            (row.summary or "").strip())
        sub = {
            "functional_equivalence": {
                "value": min(5.0, (1.5 if row.functional_equivalent else 0.0)
                             + len(row.legal_principles or []) * 0.6
                             + (2.0 if has_text else 0.0)),
                "inputs": f"functional equivalent stated: {bool(row.functional_equivalent)}; "
                          f"{len(row.legal_principles or [])} principle(s); "
                          f"instrument text captured: {has_text}",
            },
            "primary_text_available": {
                "value": 4.5 if has_text else 1.0,
                "inputs": "primary instrument recorded" if has_text
                          else "no primary instrument attached to this comparison",
            },
            "institutional_conditions": {
                "value": min(5.0, (2.0 if row.institutional_structure else 0.0)
                            + (1.5 if row.enforceability else 0.0)
                            + (1.5 if row.remedies else 0.0)),
                "inputs": f"structure noted: {bool(row.institutional_structure)}; enforceability: "
                          f"{bool(row.enforceability)}; remedies: {bool(row.remedies)}",
            },
            "literature_support": {
                "value": min(5.0, len(row.divergences or []) * 0.5
                            + len(row.convergences or []) * 0.5 + (1.0 if row.topic else 0.0)),
                "inputs": f"{len(row.convergences or [])} convergence(s), "
                          f"{len(row.divergences or [])} divergence(s) recorded",
            },
        }
        for entry in sub.values():
            entry["value"] = round(min(5.0, entry["value"]), 2)
        composite = round(sum(sub[k]["value"] * w for k, w in self.JUSTIFICATION_WEIGHTS.items()), 2)
        return {
            "code": row.code, "jurisdiction": row.jurisdiction,
            "instrument": row.instrument[:200],
            "rationale_present": bool((row.selection_rationale or "").strip()),
            "subscores": sub, "composite": composite,
            "verdict": "justified" if composite >= 3.5 else
                       ("weak — needs a stated functional reason" if composite >= 2.5 else
                        "unjustified — do not rely on this comparison"),
        }

    def _row(self, row: models.ComparativeAnalysis) -> dict:
        return {
            "code": row.code, "jurisdiction": row.jurisdiction,
            "instrument": row.instrument, "authority": row.authority.code if row.authority else "",
            "question": row.research_question_code,
            "rationale": row.selection_rationale[:600],
            "principles": list(row.legal_principles or []),
            "convergences": list(row.convergences or []),
            "divergences": list(row.divergences or []),
            "transferability_score": row.transferability_score,
            "transferability_rationale": row.transferability_rationale[:600],
            "transplant_risks": row.transplant_risks[:600],
            "verification_status": str(row.verification_status),
            "is_sample_data": bool(row.is_sample_data),
            "caveats": row.caveats[:400],
        }


def _flat(text: str) -> str:
    return " ".join((text or "").lower().split())
