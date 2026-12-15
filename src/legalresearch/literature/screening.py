"""Literature screening and relevance scoring (deterministic, explainable).

Scores are built from matched terms, not a hidden model, so a researcher can see why a
paper was kept or dropped and disagree with it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import MethodologyKind, SourceKind
from legalresearch.domain.normalise import clean_ws, title_similarity
from legalresearch.domain.timeutils import utc_now

METHODOLOGY_SIGNALS: dict[MethodologyKind, tuple[str, ...]] = {
    MethodologyKind.COMPARATIVE: ("comparative", "comparison", "compares", "jurisdictions",
                                  "eu ", "singapore", "united states", "cross-national"),
    MethodologyKind.EMPIRICAL_QUANTITATIVE: ("regression", "dataset", "survey of", "empirical study",
                                             "difference-in-differences", "p-value", "sample of",
                                             "econometric"),
    MethodologyKind.EMPIRICAL_QUALITATIVE: ("interview", "qualitative", "case study",
                                            "thematic analysis", "focus group"),
    MethodologyKind.DOCTRINAL: ("doctrine", "doctrinal", "statutory interpretation",
                                "the act provides", "case law", "legal analysis",
                                "provision of", "legislative"),
    MethodologyKind.SOCIO_LEGAL: ("socio-legal", "socio legal", "law in practice",
                                  "stakeholder", "access to justice", "users of"),
    MethodologyKind.HISTORICAL: ("historical development", "evolution of", "since 19",
                                 "colonial", "amendment history"),
    MethodologyKind.LAW_AND_ECONOMICS: ("incentive", "efficiency", "welfare", "cost-benefit",
                                        "market failure", "externalit"),
    MethodologyKind.THEORETICAL_CONCEPTUAL: ("we argue", "it is argued", "conceptual framework",
                                             "typology", "normative", "theory of"),
}

LEGAL_SIGNALS = (
    "act", "section", "regulation", "directions", "judgment", "court", "liability",
    "liabilities", "accountability", "agency", "contract", "remedy", "remedies",
    "statute", "regulator", "compliance", "negligence", "duty", "attribution",
    "consumer protection", "data protection", "banking", "lending", "credit",
)

FINANCE_AI_SIGNALS = (
    "ai", "artificial intelligence", "machine learning", "algorithm", "automated",
    "autonomous", "agentic", "agent", "model", "fintech", "digital lending",
    "lending service provider", "credit scoring", "robo-advis", "automation",
    "reserve bank", "rbi", "dbp", "dpdp", "outsourc",
)

REMEDIY_SIGNALS = ("explain", "explanation", "contest", "appeal", "redress", "grievance",
                   "remedy", "judicial review", "compensation", "liability regime")


@dataclass
class ScreeningCriteria:
    include_terms: list[str] = field(default_factory=list)
    exclude_terms: list[str] = field(default_factory=list)
    year_from: int | None = 2015
    year_to: int | None = None
    require_abstract: bool = False
    exclude_non_english: bool = True
    jurisdictions_of_interest: list[str] = field(default_factory=list)
    min_score: float = 0.35


@dataclass
class ScreeningOutcome:
    decision: str = "DEFER"
    score: float = 0.0
    matched: list[str] = field(default_factory=list)
    excluded_by: list[str] = field(default_factory=list)
    rationale: str = ""

    def as_dict(self) -> dict:
        return {"decision": self.decision, "score": round(self.score, 3),
                "matched": self.matched[:12], "excluded_by": self.excluded_by[:6],
                "rationale": self.rationale}


def _haystack(source: models.ResearchSource, paper: models.AcademicPaper | None) -> str:
    parts = [source.title, source.abstract, source.venue, source.notes or ""]
    if paper:
        parts += [paper.research_question, paper.findings, paper.contribution_summary,
                  paper.subject_area]
    return clean_ws(" ".join(p for p in parts if p)).lower()


def score_source(source: models.ResearchSource, paper: models.AcademicPaper | None,
                 criteria: ScreeningCriteria,
                 focus_terms: list[str] | None = None) -> ScreeningOutcome:
    hay = _haystack(source, paper)
    matched: list[str] = []
    excluded: list[str] = []
    score = 0.0

    for term in (focus_terms or []):
        needle = clean_ws(term).lower()
        if needle and needle in hay:
            matched.append(needle)
            score += 0.14
    for term in criteria.include_terms:
        needle = clean_ws(term).lower()
        if needle and needle in hay:
            matched.append(needle)
            score += 0.07
    for group in (LEGAL_SIGNALS, FINANCE_AI_SIGNALS, REMEDIY_SIGNALS):
        hits = [t for t in group if t in hay]
        if hits:
            matched.extend(hits[:2])
            score += min(0.12, 0.03 * len(hits))
    for term in criteria.exclude_terms:
        needle = clean_ws(term).lower()
        if needle and needle in hay:
            excluded.append(needle)
            score -= 0.30

    if criteria.year_from and source.year and source.year < criteria.year_from:
        excluded.append(f"year<{criteria.year_from}")
        score -= 0.20
    if criteria.year_to and source.year and source.year > criteria.year_to:
        excluded.append(f"year>{criteria.year_to}")
        score -= 0.10
    if criteria.require_abstract and not (source.abstract or "").strip():
        excluded.append("no abstract")
        score -= 0.25
    if criteria.exclude_non_english and (source.language or "en").lower() not in ("en", ""):
        excluded.append(f"language={source.language}")
        score -= 0.20
    if criteria.jurisdictions_of_interest:
        blob = f"{source.jurisdiction} {hay}"
        if any(j.lower() in blob for j in criteria.jurisdictions_of_interest):
            matched.append("jurisdiction hit")
            score += 0.10

    if (source.year or 0) >= 2024:
        score += 0.05
    if str(source.access) == "FULL_TEXT_OPEN":
        score += 0.05
    if source.citation_count and source.citation_count > 20:
        score += 0.05

    score = max(0.0, min(1.0, round(score, 4)))
    if excluded and score < criteria.min_score:
        decision = "EXCLUDE"
    elif score >= max(criteria.min_score, 0.55):
        decision = "INCLUDE"
    elif score >= criteria.min_score:
        decision = "REVIEW"
    else:
        decision = "DEFER"
    rationale = (
        f"score {score:.2f}; matched {len(set(matched))} signal(s)"
        + (f"; excluded by {', '.join(excluded)}" if excluded else "")
    )
    return ScreeningOutcome(decision, score, sorted(set(matched)), excluded, rationale)


def detect_methodology(source: models.ResearchSource, paper: models.AcademicPaper | None) -> tuple[MethodologyKind, str]:
    hay = _haystack(source, paper)
    best, best_hits = MethodologyKind.UNKNOWN, 0
    for kind, signals in METHODOLOGY_SIGNALS.items():
        hits = sum(1 for s in signals if s in hay)
        if hits > best_hits:
            best, best_hits = kind, hits
    basis = (
        f"deterministic keyword scan ({best_hits} signal(s)); unverified"
        if best_hits else "no methodology signal found in title/abstract"
    )
    return best, basis


def run_screening(session: Session, project_id: int, criteria: ScreeningCriteria | None = None,
                  focus_terms: list[str] | None = None, only_unscreened: bool = False,
                  limit: int = 5000) -> dict:
    """Screen every scholarly source, persisting decisions and reasons."""
    criteria = criteria or ScreeningCriteria()
    if focus_terms is None:
        focus_terms = _project_focus_terms(session, project_id)
    stmt = (
        select(models.AcademicPaper, models.ResearchSource)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id)
    )
    if only_unscreened:
        stmt = stmt.where(models.AcademicPaper.screening_status == "UNSCREENED")
    rows = session.execute(stmt.limit(limit)).all()

    counts = {"INCLUDE": 0, "REVIEW": 0, "DEFER": 0, "EXCLUDE": 0}
    for paper, source in rows:
        outcome = score_source(source, paper, criteria, focus_terms)
        paper.screening_status = outcome.decision
        paper.screening_decision = outcome.decision
        paper.screening_reason = outcome.rationale
        paper.relevance_score = outcome.score
        source.relevance_score = outcome.score
        paper.relevance_rationale = "matched: " + ", ".join(outcome.matched[:10])
        paper.included_in_review = outcome.decision == "INCLUDE"
        if not paper.methodology:
            kind, basis = detect_methodology(source, paper)
            paper.methodology = kind
            paper.methodology_note = basis
            paper.analysis_provenance = {
                **(paper.analysis_provenance or {}),
                "methodology": {"by": "deterministic_keyword_scan", "basis": basis,
                                "author_stated": False, "at": utc_now().isoformat()},
            }
        counts[outcome.decision] = counts.get(outcome.decision, 0) + 1
    session.flush()
    return {"screened": len(rows), "counts": counts, "min_score": criteria.min_score,
            "focus_terms": focus_terms[:16]}


def _project_focus_terms(session: Session, project_id: int) -> list[str]:
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        return []
    terms = list(project.keywords or [])
    for text in [project.title, project.research_problem]:
        terms.extend(_meaningful_words(text))
    for question in session.scalars(
        select(models.ResearchQuestion).where(models.ResearchQuestion.project_id == project_id)
    ):
        terms.extend(_meaningful_words(question.question))
    seen: list[str] = []
    for term in terms:
        low = clean_ws(term).lower()
        if len(low) >= 4 and low not in seen:
            seen.append(low)
    return seen[:40]


_STOP = {
    "with", "that", "this", "what", "how", "does", "were", "have", "shall", "must",
    "about", "into", "their", "there", "them", "when", "whom", "which", "would",
    "could", "should", "being", "such", "other", "from", "under", "over", "within",
    "research", "question", "legal", "law", "the", "and", "for", "are", "why",
}


def _meaningful_words(text: str | None) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z\-']{3,}", text or "")
    return [w.lower() for w in words if w.lower() not in _STOP]


def possible_duplicates(session: Session, project_id: int, threshold: float = 0.86) -> list[dict]:
    """Pairs of distinct records whose titles are near-identical, for human merge review."""
    rows = session.scalars(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.kind == SourceKind.SCHOLARLY_PUBLICATION,
        )
    ).all()
    rows = [r for r in rows if r.title]
    out: list[dict] = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if a.doi and b.doi and a.doi == b.doi:
                out.append({"reason": "same DOI", "a": a.code, "b": b.code,
                            "similarity": 1.0, "title_a": a.title[:120], "title_b": b.title[:120]})
                continue
            if a.year and b.year and a.year != b.year:
                continue
            sim = title_similarity(a.title, b.title)
            if sim >= threshold:
                out.append({"reason": "near-identical title", "a": a.code, "b": b.code,
                            "similarity": round(sim, 3), "title_a": a.title[:120],
                            "title_b": b.title[:120]})
    return out


def merge_duplicates(session: Session, project_id: int, keep_code: str, drop_code: str,
                     *, actor: str = "researcher") -> dict:
    """Merge two library records by hand: evidence, links and citations are re-pointed."""
    keep = session.scalar(select(models.ResearchSource).where(
        models.ResearchSource.project_id == project_id, models.ResearchSource.code == keep_code))
    drop = session.scalar(select(models.ResearchSource).where(
        models.ResearchSource.project_id == project_id, models.ResearchSource.code == drop_code))
    if not keep or not drop:
        raise ValueError("both source codes must exist in this project")
    if keep.id == drop.id:
        raise ValueError("cannot merge a record into itself")
    moved_evidence = 0
    for ev in session.scalars(select(models.ClaimEvidence).where(
            models.ClaimEvidence.source_id == drop.id)):
        clash = session.scalar(select(models.ClaimEvidence).where(
            models.ClaimEvidence.claim_id == ev.claim_id,
            models.ClaimEvidence.source_id == keep.id,
            models.ClaimEvidence.relation == ev.relation,
            models.ClaimEvidence.pinpoint == ev.pinpoint,
        ))
        if clash:
            session.delete(ev)
        else:
            ev.source_id = keep.id
            moved_evidence += 1
    for cit in session.scalars(select(models.Citation).where(
            models.Citation.cited_source_id == drop.id)):
        cit.cited_source_id = keep.id
    for doc in session.scalars(select(models.Document).where(
            models.Document.source_id == drop.id)):
        doc.source_id = keep.id
        for chunk in session.scalars(select(models.DocumentChunk).where(
                models.DocumentChunk.source_id == drop.id)):
            chunk.source_id = keep.id
    keep.raw_metadata = {**(keep.raw_metadata or {}), "merged_from": [drop.code]}
    for attr in ("abstract", "fulltext_url", "landing_url", "venue", "doi"):
        if not getattr(keep, attr) and getattr(drop, attr):
            setattr(keep, attr, getattr(drop, attr))
    if not keep.authors and drop.authors:
        keep.authors = drop.authors
    session.flush()
    dropped_paper = session.scalar(
        select(models.AcademicPaper).where(models.AcademicPaper.source_id == drop.id))
    if dropped_paper:
        session.execute(
            models.paper_theme_links.delete().where(
                models.paper_theme_links.c.paper_id == dropped_paper.id))
        session.delete(dropped_paper)
    session.delete(drop)
    session.add(models.AuditLog(
        project_id=project_id, actor=actor, actor_kind="USER", action="source.merged",
        entity_type="research_source", entity_id=str(keep.id),
        before={"dropped": drop_code}, after={"kept": keep_code, "evidence_moved": moved_evidence},
    ))
    session.flush()
    return {"kept": keep_code, "dropped": drop_code, "evidence_moved": moved_evidence}
