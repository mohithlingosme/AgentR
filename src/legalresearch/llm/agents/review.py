"""Agents 7 and 9: the two roles whose job is to say no.

Critical Review runs on ledger state, so it still objects when no model is configured: an
argument that rests on a claim with no supporting evidence is a blocking objection
regardless of how fluent the prose is. Peer Review is capped by the same facts — a draft
with zero verified claims cannot be recommended for acceptance.
"""
from __future__ import annotations

from sqlalchemy import func, select

from legalresearch.db import models
from legalresearch.domain.enums import (
    SourceKind, StageId, TaskKind, VerificationStatus,
)
from legalresearch.evidence.ledger import support_summary
from legalresearch.llm.agents.base import Agent, AgentOutput, record_decision
from legalresearch.literature.screening import possible_duplicates

CORE_IMPORTANCE = {"CORE", "CRITICAL", "HIGH"}


class CriticalReview(Agent):
    name = "critical_review"
    title = "Critical Review Agent"
    prompt_name = "critical_review"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "identify unsupported propositions",
        "locate contrary scholarship and contrary legal authority",
        "challenge the working thesis",
        "detect duplicate research",
        "flag superficial comparative analysis",
        "test methodology against research questions",
        "reject unsupported originality claims",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        payload = payload or {}
        objections: list[dict] = []
        objections += self._unsupported_claims()
        objections += self._contradicted_claims()
        objections += self._thesis_challenges(payload)
        objections += self._duplicate_risk(payload)
        objections += self._comparative_depth()
        objections += self._method_question_mismatch()
        objections += self._abstract_only_reliance()
        objections += self._primary_authority_gap()

        ranked = sorted(objections, key=lambda o: SEVERITY_ORDER.get(o["severity"], 9))
        blocking = [o for o in ranked if o["severity"] == "blocking"]
        residual = self._residual_risks(ranked)

        evidence_summary = self._evidence_summary()
        literature_block = "\n".join(
            f"{s.code} | {s.year or '?'} | {s.title[:130]} | relevance={s.relevance_score:.2f}"
            for s in self.sources(limit=40)) or "(no records)"

        result = self.ask({
            "claims": "\n".join(
                f"{c.code} [{c.importance}] {c.claim_text[:200]} (status={c.verification_status})"
                for c in self.claims()[:40]) or "(no claims recorded)",
            "evidence_summary": evidence_summary,
            "literature": literature_block,
        })
        model_objections: list[dict] = []
        status = "DETERMINISTIC"
        if result.ok and result.data:
            status = "LLM_ENRICHED"
            model_objections = result.data.get("objections", [])
            ranked += [self._normalise_model_objection(o) for o in model_objections]
            ranked = sorted(ranked, key=lambda o: SEVERITY_ORDER.get(o["severity"], 9))
            blocking = [o for o in ranked if o["severity"] == "blocking"]
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: objections come from the deterministic checks "
                                   "only, which is a floor and not a full critique")

        out = {
            "objections": ranked,
            "blocking": blocking,
            "contrary_authorities_to_find": self._contrary_targets(),
            "originality_claims_rejected": self._reject_originality_claims(payload),
            "residual_risks": residual,
            "agreement_where_warranted": self._warranted(ranked),
            "evidence_summary": evidence_summary,
            "model_objections": model_objections,
            "counts": {"objections": len(ranked), "blocking": len(blocking)},
        }
        record_decision(self.session, self.project_id, stage=StageId.LEGAL_ANALYSIS,
                        decision=f"{len(ranked)} objection(s) recorded, {len(blocking)} blocking",
                        rationale="Independently derived from the ledger; not aligned to the "
                                  "Research Director's plan by construction.",
                        decided_by="critical_review",
                        blocked=bool(blocking))
        # The reviewer's own independence claim, stated plainly.
        self.add_limitation("this agent is not instructed to agree with the Research Director; "
                            "an empty objection list means the checks found nothing, not that "
                            "the argument is sound")
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None)

    # ------------------------------------------------------------- submethods

    def _unsupported_claims(self) -> list[dict]:
        rows = []
        for claim in self.claims():
            summary = support_summary(self.session, claim.id)
            if summary.supporting:
                continue
            rows.append({
                "claim": claim.code, "type": "unsupported",
                "statement": claim.claim_text[:300],
                "severity": "blocking" if (claim.importance or "").upper() in CORE_IMPORTANCE
                            else "major",
                "explanation": "the ledger holds no supporting evidence for a proposition the "
                               "manuscript would assert",
                "what_evidence_would_settle_it": summary.reasons or ["attach a source with a "
                                                                     "pinpoint locator"],
                "contrary_records": [],
            })
        return rows

    def _contradicted_claims(self) -> list[dict]:
        ids = [c.id for c in self.claims()]
        if not ids:
            return []
        rows = self.session.execute(
            select(models.ClaimEvidence, models.ExtractedClaim, models.ResearchSource)
            .join(models.ExtractedClaim, models.ExtractedClaim.id == models.ClaimEvidence.claim_id)
            .join(models.ResearchSource, models.ResearchSource.id == models.ClaimEvidence.source_id)
            .where(models.ClaimEvidence.claim_id.in_(ids),
                   models.ClaimEvidence.relation == "CONTRADICTS")
        ).all()
        return [{
            "claim": claim.code, "type": "contradicted",
            "statement": claim.claim_text[:300], "severity": "blocking",
            "explanation": f"{source.code} ({source.title[:120]}) is recorded as contradicting "
                           f"this proposition",
            "contrary_records": [source.code],
            "what_evidence_would_settle_it": ["resolve the conflict explicitly in the text and "
                                              "state which authority is treated as controlling"],
        } for ev, claim, source in rows]

    def _thesis_challenges(self, payload: dict) -> list[dict]:
        rows = []
        thesis = (self.project.thesis_statement or "").strip()
        if not thesis:
            return rows
        overlaps = payload.get("overlap") or []
        for row in overlaps[:6]:
            if row.get("thesis_overlap_flag") or row.get("dimension") == "thesis_overlap":
                rows.append({
                    "claim": row.get("code", ""), "type": "duplicate_research",
                    "statement": row.get("title", "")[:200],
                    "severity": "blocking" if float(row.get("composite_overlap", 0)) >= 0.6
                                else "major",
                    "explanation": "a recorded work overlaps the working thesis closely; the "
                                   "difference in argument must be stated, not assumed",
                    "contrary_records": [row.get("code", "")],
                    "what_evidence_would_settle_it": [
                        "read the overlapping work's argument in full and show where this project "
                        "reaches a different conclusion"],
                })
        if str(self.project.thesis_state) != "APPROVED":
            rows.append({
                "claim": "THESIS", "type": "out_of_scope",
                "statement": "the working thesis has not been accepted by the researcher",
                "severity": "minor",
                "explanation": f"thesis_state={self.project.thesis_state}; the FINAL_THESIS gate "
                               f"is a human decision",
                "contrary_records": [],
                "what_evidence_would_settle_it": ["researcher approval of the thesis"],
            })
        return rows

    def _duplicate_risk(self, payload: dict) -> list[dict]:
        dupes = possible_duplicates(self.session, self.project_id)
        return [{
            "claim": d.get("keep_code", ""), "type": "duplicate_research",
            "statement": f"{d.get('keep_title', '')[:110]} / {d.get('drop_title', '')[:110]}",
            "severity": "minor",
            "explanation": "two library records look like the same work (title similarity "
                           f"{d.get('similarity', 0)}); the inventory would double-count it",
            "contrary_records": [d.get("keep_code", ""), d.get("drop_code", "")],
            "what_evidence_would_settle_it": ["compare DOIs and publication venues, then merge or "
                                             "keep both with a stated reason"],
        } for d in dupes[:10]]

    def _comparative_depth(self) -> list[dict]:
        rows = list(self.session.scalars(select(models.ComparativeAnalysis).where(
            models.ComparativeAnalysis.project_id == self.project_id)).all())
        out = []
        for r in rows:
            shallow = (not (r.selection_rationale or "").strip()
                       or len(r.legal_principles or []) == 0
                       or not (r.enforceability or "").strip())
            if shallow:
                out.append({
                    "claim": r.code, "type": "superficial",
                    "statement": f"{r.jurisdiction}: {r.instrument[:120]}",
                    "severity": "major",
                    "explanation": "the comparison records no selection rationale, no stated "
                                   "principle, or no enforceability/remedies analysis",
                    "contrary_records": [],
                    "what_evidence_would_settle_it": ["fetch the foreign primary text and state "
                                                      "why this jurisdiction is the right comparator"],
                })
        return out

    def _method_question_mismatch(self) -> list[dict]:
        out = []
        methods = dict(self.session.execute(
            select(models.AcademicPaper.methodology, func.count(models.AcademicPaper.id))
            .where(models.AcademicPaper.project_id == self.project_id)
            .group_by(models.AcademicPaper.methodology)
        ).all())
        present = {str(k) for k in methods if k}
        for q in self.questions():
            hint = (q.methodology_hint or "").strip()
            qtype = (q.question_type or "").lower()
            if qtype in ("empirical", "comparative") and hint and hint.lower() not in {p.lower() for p in present}:
                out.append({
                    "claim": q.code, "type": "method_mismatch",
                    "statement": (q.question or "")[:240], "severity": "major",
                    "explanation": f"a {qtype} question is paired with methodology '{hint}', "
                                   f"which no screened record in the library uses "
                                   f"(methods seen: {sorted(present)[:5] or 'none'})",
                    "contrary_records": [],
                    "what_evidence_would_settle_it": ["collect data/authorities of that type or "
                                                      "restate the question"],
                })
            if qtype == "empirical" and not any(k for k in present):
                out.append({
                    "claim": q.code, "type": "method_mismatch",
                    "statement": (q.question or "")[:240], "severity": "blocking",
                    "explanation": "an empirical question is posed but no empirical material "
                                   "exists in the library",
                    "contrary_records": [],
                    "what_evidence_would_settle_it": ["primary data, a documented instrument and "
                                                      "human-subjects approval"],
                })
        return out

    def _abstract_only_reliance(self) -> list[dict]:
        rows = []
        claims = self.claims()
        ids = [c.id for c in claims]
        if not ids:
            return rows
        evs = self.session.scalars(
            select(models.ClaimEvidence).where(models.ClaimEvidence.claim_id.in_(ids))
        ).all()
        by_id = {s.id: s for s in self.sources(limit=500)}
        for ev in evs:
            src = by_id.get(ev.source_id)
            if src is None:
                continue
            if src.access.value == "METADATA_ONLY" or (src.full_text_status or "") == "NOT_RETRIEVED":
                rows.append({
                    "claim": next((c.code for c in claims if c.id == ev.claim_id), ""),
                    "type": "overgeneralised",
                    "statement": f"{src.code} {src.title[:120]}",
                    "severity": "minor",
                    "explanation": "evidence rests on a record whose full text was never retrieved",
                    "contrary_records": [src.code],
                    "what_evidence_would_settle_it": ["obtain the open-access full text; otherwise "
                                                      "describe the support as abstract-only"],
                })
        return rows[:12]

    def _primary_authority_gap(self) -> list[dict]:
        """Legal conclusions resting only on scholarly or commentary sources."""
        out = []
        for claim in self.claims():
            if claim.expected_source_kind != SourceKind.PRIMARY_LEGAL_AUTHORITY:
                continue
            summary = support_summary(self.session, claim.id)
            if summary.supporting and summary.commentary_only:
                out.append({
                    "claim": claim.code, "type": "unsupported",
                    "statement": claim.claim_text[:300], "severity": "blocking",
                    "explanation": "a legal proposition is supported only by secondary commentary",
                    "contrary_records": [],
                    "what_evidence_would_settle_it": ["cite the statute, regulation or judgment "
                                                      "itself"],
                })
        return out

    def _contrary_targets(self) -> list[str]:
        hints = []
        for q in self.questions()[:6]:
            hints.append(f"literature arguing against the reading implied by {q.code}: "
                         f"{(q.question or '')[:140]}")
        for a in self.authorities(limit=12):
            if a.disputed_interpretation:
                hints.append(f"authority taking a contrary view of {a.short_citation or a.code}")
        return hints

    def _reject_originality_claims(self, payload: dict) -> list[dict]:
        report = payload.get("originality") or {}
        composite = float(report.get("composite_overlap", 0.0) or 0.0)
        claimed = payload.get("originality_claims") or []
        rejected = []
        if composite >= 0.55:
            rejected.append({
                "claim": "project-level originality",
                "reason": f"measured overlap with the collected literature is {composite:.2f}; "
                          "the contribution must be restated in terms of what differs",
            })
        if not payload.get("screened_count", 0):
            rejected.append({"claim": "project-level originality",
                             "reason": "no screened records: the search landscape has not been "
                                       "established, so novelty cannot be claimed"})
        for item in claimed:
            rejected.append({"claim": str(item)[:200],
                             "reason": "asserted without a ledger entry showing what it adds"})
        return rejected

    def _residual_risks(self, objections: list[dict]) -> list[str]:
        risks = []
        if not objections:
            risks.append("no objections were raised, but that reflects the checks available: "
                         "full texts of the closest competing works were not necessarily read")
        if self.settings.llm_backend == "none":
            risks.append("no model was used, so framing-level weaknesses (argument structure, "
                         "missing counterargument) were not reviewed")
        risks.append("coverage is limited to what free providers returned; a paywalled "
                     "counter-authority may exist that the system never saw")
        risks.append("verification status of every authority remains NOT_VERIFIED until a human "
                     "confirms it against the official text")
        return risks

    def _warranted(self, objections: list[dict]) -> list[dict]:
        """Where the evidence genuinely holds, say so — criticism is not reflexive denial."""
        supported = []
        for claim in self.claims():
            summary = support_summary(self.session, claim.id)
            objected = any(o.get("claim") == claim.code for o in objections)
            if summary.supporting and summary.has_pinpoint_support and not objected:
                supported.append({
                    "claim": claim.code,
                    "reason": f"{summary.supporting} supporting record(s) with pinpoint locator; "
                              f"primary legal support: {summary.primary_legal}",
                })
        return supported[:10]

    def _evidence_summary(self) -> str:
        total_claims = len(self.claims())
        verified = self.session.scalar(
            select(func.count(models.ExtractedClaim.id)).where(
                models.ExtractedClaim.project_id == self.project_id,
                models.ExtractedClaim.verification_status == VerificationStatus.VERIFIED)
        ) or 0
        evidences = self.session.scalar(
            select(func.count(models.ClaimEvidence.id)).join(
                models.ExtractedClaim, models.ExtractedClaim.id == models.ClaimEvidence.claim_id
            ).where(models.ExtractedClaim.project_id == self.project_id)
        ) or 0
        return (f"claims={total_claims} verified_claims={verified} evidence_links={evidences} "
                f"sources={len(self.sources(limit=1000))}")

    def _normalise_model_objection(self, raw: dict) -> dict:
        return {
            "claim": str(raw.get("claim", ""))[:40],
            "type": str(raw.get("type", "unsupported"))[:40],
            "statement": str(raw.get("explanation", ""))[:400],
            "severity": str(raw.get("severity", "major"))[:20],
            "explanation": str(raw.get("explanation", ""))[:600],
            "contrary_records": list(raw.get("contrary_records", []) or []),
            "what_evidence_would_settle_it": list(
                raw.get("what_evidence_would_settle_it", []) or []),
            "source": "model",
        }


SEVERITY_ORDER = {"blocking": 0, "major": 1, "minor": 2}


class PeerReview(Agent):
    name = "peer_review"
    title = "Academic Peer-Review Agent"
    prompt_name = "peer_review"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "evaluate the completed draft as an independent referee",
        "assess novelty and legal significance",
        "check methodological suitability",
        "identify analytical weaknesses and untested counterarguments",
        "produce major and minor revision reports",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        payload = payload or {}
        sections = self._sections()
        if not sections:
            self.add_limitation("no manuscript sections exist to review")
            return self.emit({"recommendation": "NOT_APPLICABLE",
                              "reason": "no draft has been assembled",
                              "major_revisions": ["draft the manuscript before review"],
                              "minor_revisions": [], "insufficient_evidence": True},
                             status="NO_DATA")

        stats = payload.get("stats") or self._stats()
        integrity = payload.get("integrity_issues") or []
        critical = payload.get("critical_objections") or []

        major, minor = self._deterministic_revisions(stats, integrity, critical, sections)
        recommendation = self._recommendation(stats, major, critical)

        draft_block = "\n\n".join(
            f"## {s['title']} (evidence rows: {s['evidence_rows']}/{s['paragraphs']} "
            f"paragraph(s))\n{s['excerpt']}" for s in sections[:8])

        result = self.ask({
            "questions": self.question_block(),
            "draft": draft_block,
            "n_sources": stats.get("sources", 0),
            "n_claims": stats.get("claims", 0),
            "n_verified": stats.get("verified_claims", 0),
            "n_refs": stats.get("references", 0),
            "integrity": len(integrity),
        })
        model_report = {}
        status = "DETERMINISTIC"
        if result.ok and result.data:
            status = "LLM_ENRICHED"
            model_report = result.data
            # never let the model upgrade past what the ledger permits
            if stats.get("verified_claims", 0) == 0 and model_report.get("recommendation") in (
                    "accept", "minor_revisions"):
                model_report["recommendation"] = "major_revisions"
                self.add_limitation("model recommendation overridden: no verified claim may carry "
                                    "an accept/minor-revision judgement")
            major = self._merge(model_report.get("major_revisions", []), major)
            minor = self._merge(model_report.get("minor_revisions", []), minor)
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: review is limited to measurable checks")

        out = {
            "recommendation": recommendation if status != "LLM_ENRICHED" else model_report.get(
                "recommendation", recommendation),
            "recommendation_floor": recommendation,
            "model_recommendation": model_report.get("recommendation", ""),
            "summary_assessment": model_report.get("summary_assessment",
                                                   "deterministic review only"),
            "novelty": model_report.get("novelty", {"view": "not assessed by a model",
                                                    "basis": f"overlap stats: {stats}"}),
            "methodological_suitability": model_report.get("methodological_suitability", []),
            "counterarguments_tested": model_report.get("counterarguments_tested", []),
            "literature_coverage": model_report.get("literature_coverage",
                                                    {"adequate": False,
                                                     "missing_perspectives": ["model not used"]}),
            "major_revisions": major,
            "minor_revisions": minor,
            "analytical_weaknesses": model_report.get("analytical_weaknesses", []),
            "objections": critical,
            "questions_for_author": model_report.get("questions_for_author", []),
            "stats": stats,
            "sections_reviewed": len(sections),
        }
        self._persist(out, status)
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "an independent human reviewer is still required; this report was "
                             "produced by the same platform that drafted the text",
                         ])

    def _sections(self) -> list[dict]:
        version = self.session.scalars(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == self.project_id)
            .order_by(models.ManuscriptVersion.id.desc())
        ).first()
        if version is None:
            return []
        out = []
        for sec in sorted(version.sections or [], key=lambda x: x.ordinal):
            body = sec.content_markdown or ""
            out.append({
                "code": f"SEC-{sec.ordinal}", "title": sec.heading or f"Section {sec.ordinal}",
                "order": sec.ordinal, "words": sec.word_count or len(body.split()),
                "paragraphs": max(1, len([q for q in body.splitlines() if q.strip()])),
                "evidence_rows": len(sec.claim_codes or []),
                "source_count": len(sec.source_ids or []),
                "excerpt": body[:1400],
                "status": sec.status,
                "generated_by": sec.generated_by,
            })
        return out

    def _stats(self) -> dict:
        s = self.session
        pid = self.project_id
        claims = self.claims()
        verified = sum(1 for c in claims if c.verification_status == VerificationStatus.VERIFIED)
        refs = s.scalar(select(func.count(models.Citation.id))
                        .where(models.Citation.project_id == pid)) or 0
        return {
            "sources": len(self.sources(limit=2000)),
            "claims": len(claims),
            "verified_claims": verified,
            "references": refs,
            "authorities": len(self.authorities(limit=500)),
            "cases": s.scalar(select(func.count(models.Case.id))
                              .where(models.Case.project_id == pid)) or 0,
        }

    def _deterministic_revisions(self, stats, integrity, critical, sections) -> tuple[list, list]:
        major, minor = [], []
        if stats.get("verified_claims", 0) == 0:
            major.append("every claim in the ledger is unverified; verification against the "
                         "official text must precede any submission decision")
        if stats.get("sources", 0) < 12:
            major.append(f"only {stats.get('sources', 0)} records in the library — the "
                         "literature base is too thin to claim a survey")
        for item in integrity:
            (major if item.get("severity") in ("high", "blocking", "error") else minor).append(
                f"[integrity:{item.get('check', '?')}] {item.get('detail', '')}")
        for obj in critical:
            (major if obj.get("severity") == "blocking" else minor).append(
                f"[critical review:{obj.get('type', '?')}] {obj.get('explanation', '')[:200]}")
        for sec in sections:
            if sec["evidence_rows"] == 0 and sec["words"] > 120:
                minor.append(f"section '{sec['title']}' has {sec['words']} words and no ledger "
                             "reference attached")
        if not any(s["title"].lower().startswith(("limitation", "method")) for s in sections):
            minor.append("no limitations or methodology section is present")
        return major, minor

    def _recommendation(self, stats, major, critical) -> str:
        """The deterministic floor. `accept` is never returned: only a human may accept a draft."""
        if stats.get("verified_claims", 0) == 0:
            return "major_revisions"
        if any(obj.get("severity") == "blocking" for obj in critical):
            return "major_revisions"
        if major:
            return "major_revisions"
        return "minor_revisions"

    def _merge(self, model_items: list, deterministic: list) -> list[str]:
        merged = [str(x) for x in deterministic]
        for item in model_items or []:
            text = item if isinstance(item, str) else str(item.get("problem", ""))
            if text.strip() and text not in merged:
                merged.append(text.strip())
        return merged

    def _persist(self, out: dict, status: str) -> None:
        s = self.session
        version = s.scalars(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == self.project_id)
            .order_by(models.ManuscriptVersion.id.desc())
        ).first()
        if version is None:
            return
        code = "PR-%s-%s" % (version.id, self.settings.llm_backend)
        existing = s.scalars(select(models.ResearchReview).where(
            models.ResearchReview.project_id == self.project_id,
            models.ResearchReview.code == code)).first()
        row = existing or models.ResearchReview(
            project_id=self.project_id, manuscript_id=version.id, code=code)
        row.reviewer_role = "AI_PEER_REVIEWER"
        row.recommendation = (out.get("recommendation_floor") or "").upper()
        row.summary = str(out.get("summary_assessment", ""))[:4000]
        row.novelty_assessment = _as_text(out.get("novelty"))
        row.legal_significance = _as_text(out.get("legal_significance"))
        row.methodology_assessment = _as_text(out.get("methodological_suitability"))
        row.literature_coverage = _as_text(out.get("literature_coverage"))
        row.major_revisions = [m[:1200] for m in out.get("major_revisions", [])][:40]
        row.minor_revisions = [m[:1200] for m in out.get("minor_revisions", [])][:40]
        row.analytical_weaknesses = [_as_text(w)[:600] for w in out.get("analytical_weaknesses", [])][:30]
        row.counterarguments = out.get("counterarguments_tested", [])[:20]
        row.unsupported_propositions = [o.get("statement", "")[:400]
                                       for o in out.get("objections", []) if
                                       o.get("type") == "unsupported"][:30]
        backend = self.settings.llm_backend
        row.model_used = f"{backend}:{self.settings.ollama_model}" if backend == "ollama" else backend
        row.scores = {"sources": out.get("stats", {}).get("sources", 0),
                      "verified_claims": out.get("stats", {}).get("verified_claims", 0),
                      "questions_for_author": out.get("questions_for_author", [])[:20],
                      "deterministic_only": status == "DETERMINISTIC"}
        row.is_sample_data = False
        if existing is None:
            s.add(row)
        s.flush()
        record_decision(s, self.project_id, stage=StageId.PEER_REVIEW,
                        decision=f"peer review recommendation: {out.get('recommendation_floor')}",
                        rationale="Floored by ledger facts: unverified claims cap the "
                                  "recommendation regardless of model opinion.",
                        decided_by="peer_review",
                        blocked=out.get("recommendation_floor") == "major_revisions")


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value[:2000]
    import json as _json
    try:
        return _json.dumps(value, ensure_ascii=False, default=str)[:2000]
    except (TypeError, ValueError):
        return str(value)[:2000]
