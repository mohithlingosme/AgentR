"""Research-gap and originality engine.

Six separate dimensions are scored rather than one opaque similarity number, because
"similar topic but different question" and "same question and same answer" demand
opposite responses from a researcher.

The engine can never emit an originality certificate: the strongest value it produces
is STRONGLY_DIFFERENTIATED, its output always carries the search's own limitations, and
the conclusion sits behind a human approval gate.

Two numbers come out of one assessment, on purpose. `OriginalityFinding` is how close the
collected corpus looks; `NoveltyClass` is whether the researcher's *gap claim* survives it,
which also needs answered searches, closest-work comparison, citation expansion and contrary
literature (LRAI-PRD-007). A library nobody searched therefore grades UNCERTAIN, not novel.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, NoveltyClass, OriginalityFinding,
)
from legalresearch.domain.normalise import title_similarity
from legalresearch.domain.timeutils import utc_now
from legalresearch.literature.screening import _meaningful_words
from legalresearch.services.projects import audit, next_code, request_approval

SECTION_REF_RE = re.compile(
    r"\b(?:s\.|sec(?:tion)?\.?|clause|para(?:graph)?\.?|reg(?:ulation)?\.?)\s*[0-9]+[A-Za-z0-9()\-]*",
    re.I,
)
CASE_REF_RE = re.compile(r"\(\s*(19|20)\d{2}\s*\)\s*[0-9]{1,4}\s*[A-Z]{1,6}&?\s*[0-9]+")

WEIGHTS = {
    "topic_similarity": 0.15,
    "question_similarity": 0.25,
    "doctrinal_overlap": 0.15,
    "methodological_overlap": 0.10,
    "thesis_overlap": 0.25,
    "contribution_overlap": 0.10,
}

MIN_EVIDENCE_RECORDS = 12

#: LRAI-PRD-007 TASK-04: a single answering provider is a narrow search, not a coverage claim.
#: The acceptance objective wants narrow coverage surfaced rather than buried in a green finding,
#: so a one-provider library can be *probable* at best — never `SUPPORTED`.
MIN_ANSWERING_PROVIDERS = 2

#: The five ingredients the charter names for a research gap ("documented search coverage,
#: closest-work comparison, citation expansion, contrary literature and explicit limitations").
#: Each one is measured from rows the platform holds, never from a checkbox in prose.
GAP_LEGS = (
    "documented_search_coverage",
    "closest_work_comparison",
    "citation_expansion",
    "contrary_literature",
    "explicit_limitations",
)


@dataclass
class DimensionScores:
    topic: float = 0.0
    question: float = 0.0
    doctrinal: float = 0.0
    method: float = 0.0
    thesis: float = 0.0
    contribution: float = 0.0

    def composite(self) -> float:
        return round(
            WEIGHTS["topic_similarity"] * self.topic
            + WEIGHTS["question_similarity"] * self.question
            + WEIGHTS["doctrinal_overlap"] * self.doctrinal
            + WEIGHTS["methodological_overlap"] * self.method
            + WEIGHTS["thesis_overlap"] * self.thesis
            + WEIGHTS["contribution_overlap"] * self.contribution,
            4,
        )

    def as_dict(self) -> dict:
        return {
            "topic_similarity": round(self.topic, 3),
            "question_similarity": round(self.question, 3),
            "doctrinal_overlap": round(self.doctrinal, 3),
            "methodological_overlap": round(self.method, 3),
            "thesis_overlap": round(self.thesis, 3),
            "contribution_overlap": round(self.contribution, 3),
            "composite_overlap": self.composite(),
        }


def _profile(text: str | None) -> set[str]:
    return {w for w in _meaningful_words(text)}


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return round(len(a & b) / max(1, min(len(a), len(b))), 4)


def _refs(text: str | None) -> set[str]:
    blob = text or ""
    return {m.group(0).lower().replace(" ", "") for m in SECTION_REF_RE.finditer(blob)} | {
        m.group(0).lower() for m in CASE_REF_RE.finditer(blob)
    }


def compare_to_project(session: Session, project: models.ResearchProject,
                      paper: models.AcademicPaper,
                      source: models.ResearchSource,
                      project_profile: dict) -> DimensionScores:
    paper_profile = _profile(
        " ".join(filter(None, [source.title, source.abstract, paper.research_question,
                               paper.contribution_summary, paper.findings,
                               " ".join(paper.main_arguments or [])]))
    )
    scores = DimensionScores()
    scores.topic = max(
        _overlap(project_profile["topic"], paper_profile),
        title_similarity(project.title, source.title) * 0.9,
    )
    q_scores = [
        max(
            _overlap(q_profile, paper_profile),
            title_similarity(q_text, source.title) * 0.6 if not paper.research_question else 0.0,
            _overlap(q_profile, _profile(paper.research_question)),
        )
        for q_text, q_profile in project_profile["questions"]
    ]
    scores.question = max(q_scores, default=0.0)
    paper_refs = project_profile["refs"] & (
        _refs(source.title) | _refs(source.abstract) | _refs(paper.research_question)
        | _refs(paper.findings) | {r.lower() for r in (paper.legal_authorities_cited or [])}
    )
    scores.doctrinal = min(1.0, len(paper_refs) * 0.25)
    if paper.methodology and paper.methodology == project_profile["methodology"]:
        scores.method = 0.8
    elif paper.methodology:
        scores.method = 0.25
    scores.thesis = max(
        _overlap(project_profile["thesis"], paper_profile),
        title_similarity(project.thesis_statement or project.title, source.title) * 0.5,
    )
    scores.contribution = _overlap(
        project_profile["contribution"],
        _profile(" ".join(filter(None, [paper.contribution_summary, paper.findings,
                                       paper.research_gap_stated]))),
    )
    return scores


def _project_profile(session: Session, project: models.ResearchProject) -> dict:
    questions = session.scalars(
        select(models.ResearchQuestion)
        .where(models.ResearchQuestion.project_id == project.id)
        .order_by(models.ResearchQuestion.priority)
    ).all()
    claims = session.scalars(
        select(models.ExtractedClaim).where(
            models.ExtractedClaim.project_id == project.id,
            models.ExtractedClaim.importance == "CORE",
        )
    ).all()
    gaps = session.scalars(
        select(models.ResearchGap).where(models.ResearchGap.project_id == project.id)
    ).all()
    gap_text = " ".join(f"{g.title} {g.description}" for g in gaps)
    blobs = [project.title, project.research_problem, project.thesis_statement,
             " ".join(q.question for q in questions)]
    topic_text = " ".join(blobs)
    thesis_text = " ".join([project.thesis_statement or project.research_problem]
                           + [c.claim_text for c in claims])
    contributions = " ".join(
        [c.claim_text for c in claims if c.provenance and str(c.provenance) == "RESEARCHER_INPUT"]
        or [project.thesis_statement]
    )
    method_votes = Counter(str(p.methodology) for p in session.scalars(
        select(models.AcademicPaper).where(models.AcademicPaper.project_id == project.id)
    ) if p.methodology)
    return {
        "topic": _profile(topic_text),
        "questions": [(q.question, _profile(q.question)) for q in questions],
        "thesis": _profile(thesis_text),
        "contribution": _profile(contributions + " " + gap_text),
        "refs": _refs(topic_text + " " + thesis_text),
        "methodology": (method_votes.most_common(1)[0][0]
                        if method_votes and method_votes.most_common(1)[0][0] != "None" else ""),
        "question_count": len(questions),
        "core_claim_count": len(claims),
    }


def _gap_evidence(session: Session, project_id: int) -> dict:
    """What is actually on record for the gap the researcher claims.

    The charter refuses to treat an empty search as a gap, and it also refuses to treat a
    confident sentence as one: a gap needs the five ingredients, each of which leaves a row
    somewhere. This reads those rows and counts nothing that is not there.
    """
    gaps = session.scalars(
        select(models.ResearchGap).where(models.ResearchGap.project_id == project_id)
    ).all()
    open_gaps = [g for g in gaps if bool(g.unresolved) or str(g.status or "").upper() == "OPEN"]
    with_competing = [g for g in open_gaps if (g.competing_work or [])]
    contrary = session.scalars(
        select(models.ContraryAuthorityReport).where(
            models.ContraryAuthorityReport.project_id == project_id)
    ).all()
    edges = int(session.scalar(
        select(func.count(models.Citation.id)).where(models.Citation.project_id == project_id)
    ) or 0)
    resolved_edges = int(session.scalar(
        select(func.count(models.Citation.id)).where(
            models.Citation.project_id == project_id, models.Citation.resolved.is_(True))
    ) or 0)
    return {
        "gaps_recorded": len(gaps),
        "open_gaps": len(open_gaps),
        "open_gaps_with_competing_work": len(with_competing),
        "competing_work_entries": sum(len(g.competing_work or []) for g in open_gaps),
        "contrary_reports": len(contrary),
        "contrary_authorities_recorded": sum(len(r.authorities or []) for r in contrary),
        "contrary_stanced_authorities": sum(
            1 for r in contrary for a in (r.authorities or [])
            if str(a.get("stance") or "").upper() == "CONTRARY"),
        "citation_edges": edges,
        "citation_edges_resolved": resolved_edges,
    }


def _novelty(finding: OriginalityFinding, confidence: str, answered: list[str],
             attempted: list[str], evidence: dict, top_composite: float,
             screened_ok: bool) -> tuple[NoveltyClass, dict, list[str]]:
    """Grade the *claim*, not just the corpus — the five outcomes of LRAI-PRD-007 TASK-04.

    Deterministic and ordered, because the ordering is the product's judgement: a duplicated
    contribution is pre-empted whatever the gap rows say, and an unsearched library is uncertain
    however neatly the gaps are written.
    """
    legs = {
        "documented_search_coverage": bool(answered),
        "closest_work_comparison": evidence["open_gaps_with_competing_work"] > 0,
        "citation_expansion": evidence["citation_edges"] > 0,
        "contrary_literature": evidence["contrary_reports"] > 0,
        # The engine always attaches its own limitations, so this leg is satisfied by the report
        # rather than by the researcher. It is listed anyway because the charter lists it, and a
        # future change that makes limitations optional would then show up as a missing leg.
        "explicit_limitations": True,
    }
    missing = [k for k in GAP_LEGS if not legs[k]]

    if finding is OriginalityFinding.INSUFFICIENT_EVIDENCE:
        cls = NoveltyClass.UNCERTAIN
        why = ("the finding is INSUFFICIENT_EVIDENCE, so there is no graded overlap to reason "
               "from: a gap cannot be called supported by a search that was never answered")
    elif finding is OriginalityFinding.SUBSTANTIALLY_DUPLICATED:
        cls = NoveltyClass.PRE_EMPTED
        why = (f"a collected record reproduces the same question and conclusion "
               f"(closest composite overlap {top_composite})")
    elif evidence["open_gaps"] == 0:
        cls = NoveltyClass.NO_GAP
        why = ("no unresolved research gap is on record, so there is no novelty claim here to "
               "support or reject")
    elif len(answered) < MIN_ANSWERING_PROVIDERS:
        cls = NoveltyClass.UNCERTAIN
        why = (f"narrow coverage: {len(answered)} provider(s) answered "
               f"({', '.join(answered) or 'none'}) out of {len(attempted)} attempted")
    elif not screened_ok:
        cls = NoveltyClass.UNCERTAIN
        why = ("screening was too shallow for the corpus to support a claim: the overlap numbers "
               "cover records nobody read")
    elif finding is OriginalityFinding.PARTIALLY_OVERLAPPING:
        cls = NoveltyClass.UNCERTAIN
        why = (f"the closest record overlaps the question or thesis materially "
               f"(composite {top_composite}), so the gap may not survive a close read")
    elif not missing:
        cls = NoveltyClass.SUPPORTED
        why = (f"{len(answered)} providers answered and every gap ingredient the charter names is "
               f"on record: {evidence['open_gaps_with_competing_work']} open gap(s) with "
               f"competing work, {evidence['citation_edges']} citation edge(s), "
               f"{evidence['contrary_reports']} contrary-authority report(s)")
    else:
        cls = NoveltyClass.PROBABLE
        why = (f"low overlap against {len(answered)} answering provider(s), but the claim is "
               f"under-documented: {', '.join(missing)} not on record")

    basis = {
        "charter": "LRAI-PRD-007 TASK-04",
        "reason": why,
        "legs": legs,
        "missing_legs": missing,
        "measured": {
            "finding": finding.value,
            "confidence": confidence,
            "providers_answered": sorted(answered),
            "providers_attempted": sorted(set(attempted)),
            "top_composite_overlap": top_composite,
            **evidence,
        },
        "provisional_until": (
            "a named human settles the ORIGINALITY_CONCLUSION gate; until then this is an "
            "engine reading, not a settled novelty claim"
        ),
    }
    surfaced = []
    if "closest_work_comparison" in missing and evidence["open_gaps"]:
        surfaced.append(
            "no open gap records closest-work comparison, so the contribution has not been set "
            "against the studies that could have answered it (POST .../gaps/{gap_id}/competing-work)")
    if "citation_expansion" in missing:
        surfaced.append(
            "no citation edges are recorded: the reference lists of the collected works were "
            "never expanded, so prior art reachable only through them was not searched")
    if "contrary_literature" in missing:
        surfaced.append(
            "no contrary-authority report is recorded, so material that argues against the thesis "
            "has not been searched (POST /legal/projects/{code}/contrary-reports)")
    return cls, basis, surfaced


def assess(session: Session, project_id: int, *, persist: bool = True,
           top_n: int = 12, model_note: str = "deterministic") -> dict:
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ValueError("project not found")
    profile = _project_profile(session, project)
    rows = session.execute(
        select(models.AcademicPaper, models.ResearchSource)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id)
    ).all()

    comparable = [(p, s) for p, s in rows
                  if p.screening_decision in (None, "", "INCLUDE", "REVIEW", "UNSCREENED", "DEFER")]
    scored: list[dict] = []
    for paper, source in comparable:
        scores = compare_to_project(session, project, paper, source, profile)
        scored.append({
            "code": source.code,
            "title": source.title[:200],
            "year": source.year,
            "venue": source.venue[:120],
            "doi": source.doi,
            "url": source.landing_url or source.url,
            "screening": paper.screening_decision or "UNSCREENED",
            "methodology": str(paper.methodology or "UNKNOWN"),
            "peer_reviewed": source.peer_reviewed,
            "scores": scores.as_dict(),
            "shared_refs": sorted(profile["refs"] & (
                _refs(source.title) | _refs(source.abstract) | _refs(paper.findings))),
            "why": _why(scores),
        })
    scored.sort(key=lambda x: -x["scores"]["composite_overlap"])

    searched = session.scalars(
        select(models.SearchQueryLog).where(models.SearchQueryLog.project_id == project_id)
    ).all()
    providers = sorted({q.provider for q in searched})
    total_records = len(rows)
    screened = sum(1 for p, _s in rows if p.screening_decision not in ("", None, "UNSCREENED"))
    # A search the provider never answered is an attempt, not coverage (LRAI-PRD-007: "a missing
    # search result is not a research gap"). A search that answered with nothing does count, because
    # the provider spoke. `_limitations` already reports both cases in prose; without this line the
    # prose was the only place the difference appeared, and a project assembled from pasted
    # references could still be reported as strongly differentiated.
    coverage = {q.provider for q in searched if str(q.status) in ("OK", "CACHE_HIT")}

    if total_records < MIN_EVIDENCE_RECORDS or not profile["questions"] or not coverage:
        finding = OriginalityFinding.INSUFFICIENT_EVIDENCE
        confidence = "low"
    else:
        worst = scored[0]["scores"] if scored else {}
        top_q = worst.get("question_similarity", 0.0)
        top_t = worst.get("thesis_overlap", 0.0)
        composite = worst.get("composite_overlap", 0.0)
        if composite >= 0.72 and top_q >= 0.6 and top_t >= 0.6:
            finding = OriginalityFinding.SUBSTANTIALLY_DUPLICATED
            confidence = "moderate"
        elif composite >= 0.52 and (top_q >= 0.5 or top_t >= 0.5):
            finding = OriginalityFinding.PARTIALLY_OVERLAPPING
            confidence = "moderate"
        elif composite >= 0.33:
            finding = OriginalityFinding.DIFFERENTIATED_WITH_QUALIFICATIONS
            confidence = "moderate"
        else:
            finding = OriginalityFinding.STRONGLY_DIFFERENTIATED
            confidence = "moderate"
        if screened < max(6, int(total_records * 0.5)):
            confidence = "low"

    limitations = _limitations(searched, total_records, screened, profile)
    gap_evidence = _gap_evidence(session, project_id)
    novelty_class, novelty_basis, leg_gaps = _novelty(
        finding, confidence, sorted(coverage), providers, gap_evidence,
        scored[0]["scores"]["composite_overlap"] if scored else 0.0,
        screened >= max(6, int(total_records * 0.5)),
    )
    # The charter wants a missing ingredient to read as a limitation, not as a silent downgrade.
    limitations = limitations + leg_gaps
    report = {
        "finding": finding.value,
        "novelty_class": novelty_class.value,
        "novelty_basis": novelty_basis,
        "confidence": confidence,
        "records_compared": total_records,
        "records_screened": screened,
        "providers_searched": providers,
        "providers_answered": sorted(coverage),
        "search_count": len(searched),
        "gap_evidence": gap_evidence,
        "closest_studies": scored[:top_n],
        "dimensions": scored[0]["scores"] if scored else {},
        "similar_arguments": _similar_arguments(scored[:top_n], profile),
        "underexamined_authorities": _underexamined(session, project_id, profile),
        "disputed_questions": _disputed(session, project_id),
        "potential_contribution": _contribution(scored[:6], profile),
        "alternative_formulations": _alternatives(scored[:6], profile),
        "search_limitations": limitations,
        "method_notes": (
            "Six-dimensional lexical overlap over stored metadata and screened abstracts. "
            "Full-text coverage, non-English literature, books, and paywalled scholarship were "
            "not exhaustively searched, so absence of overlap is evidence of a search boundary, "
            "not of novelty."
        ),
        "model_note": model_note,
    }
    if persist:
        _persist(session, project, report)
    return report


def _why(scores: DimensionScores) -> str:
    parts = []
    if scores.question >= 0.5:
        parts.append("addresses a similar research question")
    if scores.thesis >= 0.5:
        parts.append("appears to reach a similar conclusion")
    if scores.doctrinal >= 0.25:
        parts.append("relies on overlapping statutory/case material")
    if scores.method >= 0.6:
        parts.append("uses the same methodology")
    if scores.topic >= 0.5 and not parts:
        parts.append("same subject area only")
    return "; ".join(parts) or "low measured overlap"


def _limitations(searched: Sequence[Any], total: int, screened: int, profile: dict) -> list[str]:
    out = []
    if not searched:
        out.append("no recorded searches: no provider evidence supports this assessment")
    else:
        failed = sorted({q.provider for q in searched if q.status not in ("OK", "CACHE_HIT")})
        if failed:
            out.append("provider(s) returned no usable results: " + ", ".join(failed))
        zero = sorted({q.provider for q in searched if q.results_returned == 0})
        if zero:
            out.append("provider(s) returning nothing: " + ", ".join(zero))
    if screened < total:
        out.append(f"{total - screened} of {total} records were not formally screened")
    out.append("full-text comparison was not performed for every record; abstract-level overlap "
               "understates doctrinal similarity")
    out.append("books, theses, case commentary and non-English scholarship are outside the "
               "providers searched here")
    out.append("very recent publications and preprints may not yet be indexed")
    if profile["core_claim_count"] == 0:
        out.append("no CORE claims registered, so thesis overlap is inferred from the abstract")
    return out


def _similar_arguments(scored: list, profile: dict) -> list[dict]:
    out = []
    for item in scored:
        if item["scores"]["thesis_overlap"] >= 0.35 or item["scores"]["question_similarity"] >= 0.4:
            out.append({
                "code": item["code"], "title": item["title"],
                "overlap": item["scores"], "signal": item["why"],
            })
    return out[:10]


def _underexamined(session: Session, project_id: int, profile: dict) -> list[dict]:
    """Authorities the project relies on that the collected literature barely touches."""
    authorities = session.scalars(
        select(models.LegalAuthority).where(models.LegalAuthority.project_id == project_id)
    ).all()
    rows = session.execute(
        select(models.AcademicPaper, models.ResearchSource)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id)
    ).all()
    corpus_refs = Counter()
    for paper, source in rows:
        for ref in _refs(source.title) | _refs(source.abstract) | _refs(paper.findings):
            corpus_refs[ref] += 1
        for ref in paper.legal_authorities_cited or []:
            corpus_refs[str(ref).lower().replace(" ", "")] += 1
    out = []
    for authority in authorities:
        keys = _refs(authority.short_citation) | _refs(authority.full_citation)
        provisions = session.scalars(
            select(models.StatutoryProvision).where(
                models.StatutoryProvision.authority_id == authority.id)
        ).all()
        provision_hits = {
            p.provision_ref.lower().replace(" ", ""): corpus_refs.get(
                p.provision_ref.lower().replace(" ", ""), 0) for p in provisions
        }
        hits = sum(corpus_refs.get(k, 0) for k in keys) + sum(provision_hits.values())
        out.append({
            "code": authority.code,
            "citation": authority.short_citation or authority.full_citation[:120],
            "literature_mentions": hits,
            "provisions": provision_hits,
            "underexamined": hits <= 1,
            "verification_status": str(authority.verification_status),
        })
    out.sort(key=lambda x: x["literature_mentions"])
    return out


def _disputed(session: Session, project_id: int) -> list[dict]:
    rows = session.scalars(
        select(models.ExtractedClaim).where(
            models.ExtractedClaim.project_id == project_id,
            func.lower(models.ExtractedClaim.claim_text).like("%disputed%")
            | (models.ExtractedClaim.disputed.is_(True)),
        )
    ).all()
    out = [{"code": c.code, "claim": c.claim_text[:220], "status": str(c.verification_status)}
           for c in rows]
    conflicts = session.scalars(
        select(models.Case).where(
            models.Case.project_id == project_id,
            models.Case.conflict_note != "",
        )
    ).all()
    out += [{"code": f"CASE-{c.id}", "claim": c.case_name[:160], "status": c.conflict_note[:200]}
            for c in conflicts]
    return out[:12]


def _contribution(scored: list, profile: dict) -> str:
    crowded = [s for s in scored if s["scores"]["composite_overlap"] >= 0.45]
    if not crowded:
        return (
            "No collected record shows high combined overlap on question and thesis. The "
            "differentiating elements appear to be: "
            + ", ".join(sorted(list(profile["contribution"]))[:8])
            + " — subject to the search limitations below."
        )
    return (
        f"{len(crowded)} record(s) overlap substantially. The contribution needs to be "
        "restated around what those works do not do: "
        + "; ".join(sorted({c["why"] for c in crowded})[:3])
    )


def _alternatives(scored: list, profile: dict) -> list[dict]:
    """Reformulations that move the work away from the closest competitors."""
    crowded = {s["code"] for s in scored if s["scores"]["composite_overlap"] >= 0.45}
    out = []
    for question, _prof in profile["questions"][:6]:
        weak = [
            s for s in scored
            if s["scores"]["question_similarity"] < 0.35 and s["code"] in crowded
        ]
        out.append({
            "original_question": question[:200],
            "tightening": (
                "Narrow to the instrument/section level and to a single regulated activity, then "
                "answer it against authority the overlapping works do not analyse"
                + (f" (e.g. works closest to: {', '.join(w['code'] for w in weak[:3])})" if weak else "")
            ),
        })
    out.append({
        "original_question": "proposed framework contribution",
        "tightening": "State the framework as a tested hypothesis with an explicit counter-thesis, "
                      "and show which existing account it defeats and on what textual basis.",
    })
    return out


def _persist(session: Session, project: models.ResearchProject, report: dict) -> models.OriginalityReport:
    code = next_code(session, models.OriginalityReport, project.id, "originality")
    version = int(session.scalar(
        select(func.max(models.OriginalityReport.version)).where(
            models.OriginalityReport.project_id == project.id)
    ) or 0) + 1
    row = models.OriginalityReport(
        project_id=project.id, code=code, version=version,
        finding=OriginalityFinding.coerce(report["finding"], OriginalityFinding.INSUFFICIENT_EVIDENCE),
        novelty_class=NoveltyClass.coerce(report.get("novelty_class"), NoveltyClass.UNCERTAIN),
        novelty_basis=report.get("novelty_basis", {}) or {},
        dimensions=report.get("dimensions", {}),
        existing_landscape=_landscape(report),
        closest_studies=report.get("closest_studies", []),
        similar_arguments=report.get("similar_arguments", []),
        underexamined_authorities=report.get("underexamined_authorities", []),
        disputed_questions=report.get("disputed_questions", []),
        potential_contribution=report.get("potential_contribution", ""),
        alternative_formulations=report.get("alternative_formulations", []),
        search_limitations=report.get("search_limitations", []),
        method_notes=report.get("method_notes", ""),
        approval_state=ApprovalState.PENDING,
        model_used=report.get("model_note", "deterministic"),
        generated_at=utc_now(),
    )
    session.add(row)
    session.flush()
    request_approval(
        session, project.id, ApprovalGate.ORIGINALITY_CONCLUSION,
        title=f"Originality conclusion {code} (v{version}): {row.finding} / novelty {row.novelty_class}",
        detail=(
            f"The engine reports {row.finding.value} on {report.get('records_compared', 0)} "
            f"compared records across {', '.join(report.get('providers_searched', []) or ['none'])}. "
            f"Gap outcome: {row.novelty_class} — "
            f"{(report.get('novelty_basis') or {}).get('reason', '')}. "
            "This conclusion requires your sign-off; the platform will not treat it as settled."
        ),
        subject_type="originality_report", subject_id=row.id,
        payload={"finding": row.finding.value, "confidence": report.get("confidence"),
                 "novelty_class": str(row.novelty_class)},
        requested_by="originality_engine",
    )
    audit(session, project.id, "originality.report_generated", "originality_report", row.id,
          after={"finding": row.finding.value, "novelty_class": str(row.novelty_class),
                 "version": version},
          actor="originality_engine")
    return row


def _landscape(report: dict) -> str:
    lines = [
        f"Records compared: {report.get('records_compared', 0)} "
        f"(screened: {report.get('records_screened', 0)})",
        f"Providers searched: {', '.join(report.get('providers_searched', []) or ['none'])} "
        f"across {report.get('search_count', 0)} logged search(es)",
        f"Finding: {report.get('finding')} (confidence: {report.get('confidence')})",
        f"Gap outcome: {report.get('novelty_class')} — "
        f"{(report.get('novelty_basis') or {}).get('reason', '')}",
    ]
    for item in (report.get("closest_studies") or [])[:5]:
        lines.append(
            f"- {item['code']} · {item['title']} ({item['year']}) · composite overlap "
            f"{item['scores']['composite_overlap']} · {item['why']}"
        )
    return "\n".join(lines)


def report_markdown(report_row: models.OriginalityReport) -> str:
    dims = report_row.dimensions or {}
    lines = [
        f"# Originality assessment — {report_row.code} (v{report_row.version})",
        "",
        f"**Calibrated finding:** `{report_row.finding}`",
        f"**Generated:** {report_row.generated_at.isoformat() if report_row.generated_at else ''}",
        f"**Approval state:** `{report_row.approval_state}` — awaiting researcher sign-off",
        "",
        "## Dimension scores against the closest competing study",
        "",
        "| dimension | value |",
        "| --- | --- |",
    ]
    for key in ("topic_similarity", "question_similarity", "doctrinal_overlap",
                "methodological_overlap", "thesis_overlap", "contribution_overlap",
                "composite_overlap"):
        lines.append(f"| {key.replace('_', ' ')} | {dims.get(key, 'n/a')} |")
    lines += ["", "## Existing research landscape", "", report_row.existing_landscape or "_none_",
              "", "## Gap outcome", ""]
    basis = dict(report_row.novelty_basis or {})
    lines.append(f"**Outcome:** `{report_row.novelty_class}`")
    if basis:
        lines += ["", basis.get("reason", "no reason recorded"), "",
                  "| what the charter asks a gap to have | on record |", "| --- | --- |"]
        legs = basis.get("legs") or {}
        for leg in GAP_LEGS:
            lines.append(f"| {leg.replace('_', ' ')} | {'yes' if legs.get(leg) else 'no'} |")
        if basis.get("provisional_until"):
            lines += ["", f"> Provisional: {basis['provisional_until']}"]
    else:
        lines += ["", "_This report was written before the gap-outcome vocabulary existed "
                      "(schema step 16), so no basis was recorded for it._"]
    lines += ["", "## Closest competing studies", ""]
    for item in (report_row.closest_studies or [])[:10]:
        lines.append(
            f"- `{item.get('code')}` **{item.get('title')}** ({item.get('year')}) — "
            f"{item.get('why')} (composite {item.get('scores', {}).get('composite_overlap')})"
        )
    if report_row.similar_arguments:
        lines += ["", "## Similar arguments detected", ""]
        for item in report_row.similar_arguments:
            lines.append(f"- `{item['code']}` — {item['signal']}")
    if report_row.underexamined_authorities:
        lines += ["", "## Underexamined authorities", ""]
        for item in report_row.underexamined_authorities[:10]:
            lines.append(
                f"- `{item['code']}` {item['citation']} — mentioned by {item['literature_mentions']} "
                f"collected record(s); verification: {item['verification_status']}"
            )
    if report_row.disputed_questions:
        lines += ["", "## Disputed legal questions", ""]
        for item in report_row.disputed_questions:
            lines.append(f"- `{item['code']}` {item['claim']} → {item['status']}")
    lines += ["", "## Potential contribution", "", report_row.potential_contribution or "_none_",
              "", "## Alternative formulations", ""]
    for item in (report_row.alternative_formulations or []):
        lines.append(f"- Was: {item['original_question']}\n  Now: {item['tightening']}")
    lines += ["", "## Limitations of this search", ""]
    for item in (report_row.search_limitations or []):
        lines.append(f"- {item}")
    lines += ["", "---", f"> {report_row.disclaimer}"]
    return "\n".join(lines)


def overlap_with_library(session: Session, project_id: int, limit: int = 40,
                         min_degree: float = 0.34) -> list[dict]:
    """Per-record dimension overlap against the project, for agents and the dashboard.

    Only the recorded fields are compared, so the result is a screening signal: whether the
    *argument* is duplicated still needs a human reader.
    """
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        return []
    profile = _project_profile(session, project)
    rows: list[dict] = []
    stmt = (
        select(models.AcademicPaper, models.ResearchSource)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id)
        .order_by(models.ResearchSource.relevance_score.desc())
        .limit(max(limit * 3, 60))
    )
    for paper, source in session.execute(stmt):
        dims = compare_to_project(session, project, paper, source, profile)
        named = dims.as_dict()
        top_key, top_val = max(
            ((k, v) for k, v in named.items() if k != "composite_overlap"),
            key=lambda kv: kv[1])
        if top_val < min_degree:
            continue
        rows.append({
            "code": source.code, "title": source.title[:220], "year": source.year,
            "dimension": top_key, "degree": round(top_val, 3),
            "composite_overlap": named["composite_overlap"],
            "all_dimensions": named,
            "already_overlap": named["composite_overlap"] >= 0.5,
            "thesis_overlap_flag": named["thesis_overlap"] >= 0.5,
            "note": "lexical overlap on recorded fields; a human must judge whether the "
                    "argument itself is duplicated",
        })
    rows.sort(key=lambda r: -r["composite_overlap"])
    return rows[:limit]
