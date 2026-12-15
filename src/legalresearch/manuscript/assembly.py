"""Assembling drafted sections into one manuscript body.

The writing agent produces sections; exports, citation checks and journal packages all read
`body_markdown`. This module is the only place that joins them, so the body a reviewer sees
is exactly the body the section rows contain — no hidden edits, no re-ordering, no prose
added to make the document flow.

Citation markers survive assembly untouched. A marker that cannot be resolved is a finding
for `citation.checks`, not something to smooth over here.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.normalise import clean_ws
from legalresearch.manuscript import mdparse
from legalresearch.services.projects import audit

MARKER_RE = re.compile(r"\[\[\s*(CLM|SRC)-[0-9A-Za-z]+\s*(?::[^\]]*)?\]\]", re.I)
NEEDS_INPUT_RE = re.compile(r"\[(?:AUTHOR INPUT NEEDED|UNVERIFIED|INFERENCE)[^\]]*\]", re.I)


def ordered_sections(session: Session, manuscript: models.ManuscriptVersion) -> list:
    return sorted(manuscript.sections or [], key=lambda s: (s.ordinal, s.id))


def assemble(session: Session, project_id: int,
             manuscript_id: int | None = None, *, actor: str = "orchestrator") -> dict:
    """Join section rows into `body_markdown` and report what the body contains."""
    manuscript = latest(session, project_id, manuscript_id)
    if manuscript is None:
        return {"assembled": False, "reason": "no manuscript version exists", "words": 0}
    sections = ordered_sections(session, manuscript)
    blocks: list[str] = []
    outline: list[dict] = []
    for section in sections:
        body = (section.content_markdown or "").strip()
        if not body:
            continue
        heading = clean_ws(section.heading) or f"Section {section.ordinal + 1}"
        blocks.append(f"## {heading}\n\n{body}")
        outline.append({"heading": heading, "ordinal": section.ordinal,
                        "words": mdparse.count_words(body),
                        "status": str(section.status),
                        "claim_codes": list(section.claim_codes or [])})
    body_text = "\n\n".join(blocks).strip()
    before = manuscript.body_markdown or ""
    manuscript.body_markdown = body_text
    manuscript.word_count = mdparse.count_words(body_text)
    manuscript.outline = outline
    if not manuscript.title:
        project = session.get(models.ResearchProject, project_id)
        manuscript.title = (project.title if project else "")[:1000]
    session.flush()
    markers = [m.group(0) for m in MARKER_RE.finditer(body_text)]
    report = {
        "assembled": bool(body_text), "manuscript_id": manuscript.id,
        "version": manuscript.version, "sections": len(sections),
        "blocks": len(blocks), "words": manuscript.word_count,
        "markers": len(markers), "marker_codes": sorted({c.upper() for c in markers}),
        "needs_author_input": len(NEEDS_INPUT_RE.findall(body_text)),
        "changed": before != body_text,
        "note": ("body assembled from section rows only; no text was added, reordered or "
                 "rewritten" if body_text else "every section is empty — nothing to assemble"),
    }
    audit(session, project_id, "manuscript.assembled", "manuscript_versions", manuscript.id,
          before={"words": mdparse.count_words(before)}, after={"words": report["words"],
                                                               "sections": report["blocks"]},
          actor=actor)
    return report


def latest(session: Session, project_id: int,
           manuscript_id: int | None = None) -> models.ManuscriptVersion | None:
    if manuscript_id:
        row = session.get(models.ManuscriptVersion, manuscript_id)
        if row is not None:
            return row
    return session.scalars(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == project_id)
        .order_by(models.ManuscriptVersion.version.desc(), models.ManuscriptVersion.id.desc())
    ).first()


def coverage(session: Session, manuscript: models.ManuscriptVersion) -> dict:
    """Which sections cite anything, and which are assertion without a marked source.

    A section with no marker is not wrong — introductions and conclusions legitimately have
    none — so this is reported as a distribution, and `citation.checks` decides what is a
    defect against the claims the researcher registered.
    """
    sections = ordered_sections(session, manuscript)
    rows, uncited = [], []
    for section in sections:
        text = section.content_markdown or ""
        found = sorted({m.group(0).upper() for m in MARKER_RE.finditer(text)})
        rows.append({"ordinal": section.ordinal, "heading": clean_ws(section.heading),
                     "words": mdparse.count_words(text), "markers": found,
                     "needs_input": len(NEEDS_INPUT_RE.findall(text))})
        if not found and mdparse.count_words(text) >= 40:
            uncited.append(clean_ws(section.heading))
    return {"sections": rows, "substantive_without_marker": uncited,
            "total_markers": sum(len(r["markers"]) for r in rows)}
