"""Thematic classification and deterministic literature synthesis skeletons.

Classification is transparent keyword assignment (optionally refined by a local model,
which is always recorded as AI_INFERENCE). Synthesis here produces a structured outline
with explicit source markers — it never writes prose that reads like the author's words
unless a model produced it and that is labelled.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.normalise import clean_ws

THEME_TAXONOMY: list[dict] = [
    {"code": "THY-01", "name": "AI agency and legal attribution",
     "keywords": ["electronic agent", "agency", "attribution", "autonomous agents",
                  "legal personality", "capacity", "authority", "agent", "principal"]},
    {"code": "THY-02", "name": "Algorithmic accountability and liability",
     "keywords": ["accountability", "liability", "negligence", "responsibility", "strict liability",
                  "fault", "tort", "remedy", "allocation of risk"]},
    {"code": "THY-03", "name": "Digital lending, consumer credit and borrower protection",
     "keywords": ["digital lending", "consumer credit", "borrower", "lending", "credit",
                  "debt collection", "predatory", "over-indebtedness", "loan"]},
    {"code": "THY-04", "name": "Banking regulation and outsourcing",
     "keywords": ["outsourcing", "third party", "banking regulation", "prudential",
                  "reserve bank", "rbi", "vendor", "concentration risk", "delegation"]},
    {"code": "THY-05", "name": "AI governance frameworks and standards",
     "keywords": ["governance", "framework", "guidance", "principles", "risk management",
                  "model risk", "audit", "assurance", "standards", "iso", "nist"]},
    {"code": "THY-06", "name": "Explainability, transparency and contestability",
     "keywords": ["explainab", "transparen", "contest", "right to explanation", "disclosure",
                  "interpretability", "information duty", "reason giving"]},
    {"code": "THY-07", "name": "Data protection and privacy in financial AI",
     "keywords": ["data protection", "privacy", "personal data", "consent", "dpdp",
                  "gdpr", "profiling", "surveillance", "purpose limitation"]},
    {"code": "THY-08", "name": "Electronic evidence and procedure",
     "keywords": ["evidence", "admissibility", "electronic record", "signature", "proof",
                  "authentication", "sakshya", "bsa", "information technology act"]},
    {"code": "THY-09", "name": "Comparative and EU/Singapore AI regulation",
     "keywords": ["ai act", "european union", "singapore", "comparative", "regulation 2024",
                  "mas", "feat", "high-risk", "conformity", "eu law"]},
    {"code": "THY-10", "name": "Fairness, discrimination and credit scoring",
     "keywords": ["fairness", "bias", "discrimination", "credit scoring", "proxy",
                  "protected class", "disparate", "exclusion"]},
    {"code": "THY-11", "name": "Corporate governance and director duties",
     "keywords": ["director", "board", "corporate governance", "duty of care", "companies act",
                  "oversight", "fiduciary", "management responsibility"]},
    {"code": "THY-12", "name": "Method and theory of legal AI research",
     "keywords": ["taxonomy", "conceptual", "we propose", "framework", "theoretical",
                  "interdisciplinary", "law and technology"]},
]


@dataclass
class ThemeAssignment:
    paper_id: int
    source_code: str
    themes: list[tuple[str, float]] = field(default_factory=list)


def classify_themes(session: Session, project_id: int, max_themes: int = 3,
                    min_score: float = 0.34, reclassify: bool = False) -> dict:
    """Attach papers to themes with a visible score per assignment."""
    theme_rows = ensure_taxonomy(session, project_id)
    by_keyword = {t.code: _compiled(t.keywords) for t in theme_rows}
    name_by_code = {t.code: t.name for t in theme_rows}

    stmt = (
        select(models.AcademicPaper, models.ResearchSource)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id)
    )
    counts: Counter[str] = Counter()
    assigned = 0
    unclassified: list[str] = []
    for paper, source in session.execute(stmt):
        existing = list(paper.themes)
        if existing and not reclassify:
            for theme in existing:
                counts[theme.name] += 1
            continue
        hay = _text(source, paper)
        scores = []
        for theme in theme_rows:
            score = _theme_score(hay, by_keyword[theme.code], name_by_code[theme.code])
            if score >= min_score:
                scores.append((theme, round(min(1.0, score), 3)))
        scores.sort(key=lambda x: -x[1])
        chosen = scores[:max_themes]
        paper.themes = [t for t, _ in chosen]
        source.relevance_score = max(source.relevance_score or 0.0,
                                    chosen[0][1] if chosen else 0.0)
        paper.analysis_provenance = {
            **(paper.analysis_provenance or {}),
            "themes": {"by": "deterministic_taxonomy_keyword", "scores":
                       {t.code: s for t, s in chosen}, "author_stated": False},
        }
        if chosen:
            assigned += 1
            for theme, _s in chosen:
                counts[theme.name] += 1
        else:
            unclassified.append(source.code)
        session.flush()
    for theme in theme_rows:
        theme.synthesis = theme.synthesis or ""
    return {
        "themes": [{"code": t.code, "name": t.name, "papers": counts[t.name]} for t in theme_rows],
        "assigned": assigned,
        "unclassified": len(unclassified),
        "unclassified_codes": unclassified[:40],
    }


def _compiled(keywords: list[str]) -> list[str]:
    return [clean_ws(k).lower() for k in (keywords or []) if k]


def _text(source: models.ResearchSource, paper: models.AcademicPaper | None) -> str:
    bits = [source.title, source.abstract, source.venue]
    if paper:
        bits += [paper.findings, paper.research_question, paper.contribution_summary]
    return clean_ws(" ".join(b for b in bits if b)).lower()


def _theme_score(hay: str, keywords: list[str], name: str) -> float:
    hits = 0
    for kw in keywords:
        if kw and kw in hay:
            hits += 1
    words = [w for w in re.findall(r"[a-z]{5,}", name.lower())]
    title_hits = sum(1 for w in words if w in hay)
    if not hits and not title_hits:
        return 0.0
    keyword_component = min(1.0, hits / max(2, len(keywords) * 0.30))
    name_component = min(0.45, title_hits * 0.15)
    return keyword_component * (0.72 if hits else 0.0) + name_component


def ensure_taxonomy(session: Session, project_id: int) -> list[models.LiteratureTheme]:
    existing = {t.code for t in session.scalars(
        select(models.LiteratureTheme).where(models.LiteratureTheme.project_id == project_id))}
    created: list[models.LiteratureTheme] = []
    for spec in THEME_TAXONOMY:
        if spec["code"] in existing:
            continue
        theme = models.LiteratureTheme(
            project_id=project_id, code=spec["code"], name=spec["name"],
            description=f"Automatic taxonomy bucket: {', '.join(spec['keywords'][:6])}…",
            keywords=list(spec["keywords"]), created_by="taxonomy",
        )
        session.add(theme)
        created.append(theme)
    session.flush()
    return list(session.scalars(
        select(models.LiteratureTheme).where(models.LiteratureTheme.project_id == project_id)
        .order_by(models.LiteratureTheme.code)
    ))


@dataclass
class SynthesisSection:
    heading: str
    body: str
    source_codes: list[str] = field(default_factory=list)
    claim_markers: list[str] = field(default_factory=list)


def claim_verification(session: Session, project_id: int) -> dict[str, int]:
    """How many of this project's claims sit at each verification state.

    The synthesis skeleton is arithmetic over stored metadata, and a reader who sees a tidy thematic
    structure can mistake it for a verified argument. The propositions live in the evidence ledger,
    each with a verification state only a named human can raise, so the outline is shown beside that
    count rather than alone. `LRAI-PRD-003`: AI confidence never becomes human verification.
    """
    counts: Counter[str] = Counter()
    for (status,) in session.execute(
        select(models.ExtractedClaim.verification_status)
        .where(models.ExtractedClaim.project_id == project_id)
    ):
        counts[str(status) or "UNRECORDED"] += 1
    return dict(counts)


def synthesize(session: Session, project_id: int) -> dict:
    """Structured literature review skeleton: coverage, debates, gaps, markers."""
    rows = session.execute(
        select(models.AcademicPaper, models.ResearchSource)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id)
    ).all()
    included = [(p, s) for p, s in rows if p.screening_decision in ("INCLUDE", "REVIEW", "")]
    themes = session.scalars(
        select(models.LiteratureTheme).where(models.LiteratureTheme.project_id == project_id)
        .order_by(models.LiteratureTheme.code)
    ).all()

    theme_blocks: list[dict] = []
    for theme in themes:
        members = [(p, s) for p, s in rows if theme in (p.themes or [])]
        if not members:
            continue
        members.sort(key=lambda pair: (-(pair[1].citation_count or 0), -(pair[1].year or 0)))
        methods = Counter(str(paper.methodology) for paper, _src in members
                          if paper.methodology is not None)
        years = [src.year for _paper, src in members if src.year]
        theme_blocks.append({
            "code": theme.code,
            "name": theme.name,
            "papers": len(members),
            "year_span": [min(years), max(years)] if years else None,
            "methodologies": dict(methods),
            "seminal": [
                {"code": s.code, "title": s.title[:150], "year": s.year,
                 "citations": s.citation_count}
                for _p, s in members[:3]
            ],
            "recent": [
                {"code": s.code, "title": s.title[:150], "year": s.year}
                for _p, s in sorted(members, key=lambda x: -(x[1].year or 0))[:3]
            ],
            "codes": [s.code for _, s in members],
            "notes": _theme_note(members, methods),
        })

    unclassified = [(paper, src) for paper, src in included if not (paper.themes or [])]
    method_coverage = Counter(
        str(p.methodology or "UNKNOWN") for p, _ in rows
    )
    jurisdiction_coverage = Counter(
        (s.jurisdiction or "unspecified") for _, s in rows
    )
    oldest = min((s.year for _, s in rows if s.year), default=None)
    newest = max((s.year for _, s in rows if s.year), default=None)

    gaps = []
    for block in theme_blocks:
        if block["papers"] <= 2:
            gaps.append({
                "kind": "thin_theme", "theme": block["name"], "papers": block["papers"],
                "detail": f"only {block['papers']} record(s) mapped to {block['name']}",
            })
    for theme in themes:
        if theme.code not in {b["code"] for b in theme_blocks}:
            gaps.append({"kind": "absent_theme", "theme": theme.name, "papers": 0,
                         "detail": "no collected literature addresses this bucket"})
    if method_coverage.get("DOCTRINAL", 0) and not method_coverage.get("EMPIRICAL_QUANTITATIVE", 0):
        gaps.append({"kind": "method_gap", "theme": "empirical validation", "papers": 0,
                     "detail": "collected work is doctrinal; no empirical/quantitative study found"})
    if not jurisdiction_coverage.get("India"):
        gaps.append({"kind": "jurisdiction_gap", "theme": "India", "papers": 0,
                     "detail": "no collected study is India-focused"})

    return {
        "total_records": len(rows),
        "included": len(included),
        "year_span": [oldest, newest],
        "themes": theme_blocks,
        "unclassified": [s.code for _, s in unclassified][:40],
        "methodology_coverage": dict(method_coverage),
        "jurisdiction_coverage": dict(jurisdiction_coverage),
        "coverage_gaps": gaps,
        "claim_verification": claim_verification(session, project_id),
        "provenance": "deterministic synthesis skeleton; no model-generated prose",
    }


def _theme_note(members: list, methods: Counter) -> str:
    parts = [f"{len(members)} record(s)."]
    if methods:
        dominant = methods.most_common(1)[0]
        parts.append(f"Predominant method: {dominant[0]} ({dominant[1]}).")
    empirical = sum(v for k, v in methods.items() if k.startswith("EMPIRICAL"))
    if empirical == 0:
        parts.append("No empirical study in this bucket — doctrinal claims here are untested.")
    return " ".join(parts)


def synthesis_markdown(summary: dict) -> str:
    """Render the synthesis skeleton as reviewable markdown."""
    lines = [
        "# Literature synthesis (structured skeleton)",
        "",
        f"- Records considered: **{summary.get('total_records', 0)}**; "
        f"included after screening: **{summary.get('included', 0)}**",
        f"- Year span: {summary.get('year_span')}",
        f"- Methodology coverage: `{summary.get('methodology_coverage')}`",
        f"- Claims by verification state: `{summary.get('claim_verification') or 'none recorded'}`",
        "",
        "> This skeleton is generated deterministically from stored metadata. Source codes "
        "in brackets are library references, not verified quotations. Grouping records into a "
        "theme verifies nothing: a proposition is verified one claim at a time, by a named "
        "reviewer, in the evidence ledger.",
        "",
    ]
    for block in summary.get("themes", []):
        lines.append(f"## {block['name']}  ({block['papers']} records)")
        if block.get("year_span"):
            lines.append(f"- Span: {block['year_span'][0]}–{block['year_span'][1]}")
        lines.append(f"- Methods: {block.get('methodologies')}")
        for item in block.get("seminal", []):
            lines.append(f"  - Most-cited: `{item['code']}` {item['title']} "
                         f"({item['year']}, citations {item['citations']})")
        for item in block.get("recent", []):
            lines.append(f"  - Recent: `{item['code']}` {item['title']} ({item['year']})")
        if block.get("notes"):
            lines.append(f"- Note: {block['notes']}")
        lines.append("")
    if summary.get("coverage_gaps"):
        lines.append("## Coverage gaps detected")
        for gap in summary["coverage_gaps"]:
            lines.append(f"- **{gap['kind']}** — {gap['detail']}")
        lines.append("")
    if summary.get("unclassified"):
        lines.append("## Records not yet classified")
        lines.append(", ".join(f"`{c}`" for c in summary["unclassified"][:30]))
    return "\n".join(lines)
