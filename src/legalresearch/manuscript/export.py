"""Manuscript export: the same text in Markdown, .docx, and reference-manager formats.

Exports are honest artefacts, not polished lies. Every file states the pipeline's
verification posture — how many cited authorities a human has confirmed, whether the
thesis and manuscript have been signed off, and that no originality certificate exists —
because a draft leaving this platform must be unreadable *as a finished paper* by accident.

Citation markers in the body (`[[CLM-0007]]`, `[[SRC-0001: §14]]`, `[^label]` footnotes) are
resolved through `manuscript.references`, which emits numbered notes. An unresolved marker
produces a note that says it is unresolved; no export silently drops a citation.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.citation.bibliography import (
    bibliography_stat, build_bibliography, dedupe_bibliography, group_bibliography,
)
from legalresearch.db import models
from legalresearch.domain.enums import SourceKind
from legalresearch.domain.normalise import clean_ws
from legalresearch.domain.timeutils import utc_now
from legalresearch.evidence import ledger
from legalresearch.extraction import bibtex, ris
from legalresearch.graph import citations as graph
from legalresearch.manuscript import docx_export, mdparse, references
from legalresearch.services import projects as project_service

FORMATS = ("markdown", "docx", "bibliography", "ris", "bibtex", "ledger", "network")

BANNER = (
    "> Working draft from the research platform. This file is **not** an approved final "
    "manuscript unless the FINAL_MANUSCRIPT gate is recorded as approved below. Citations "
    "resolve to the evidence ledger; where a citation could not be resolved the note says so "
    "instead of guessing. No originality certificate is issued by this system."
)


@dataclass
class ExportResult:
    directory: str = ""
    files: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    manifest: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"directory": self.directory, "files": self.files,
                "warnings": self.warnings[:20], "manifest": self.manifest}


def latest_manuscript(session: Session, project_id: int,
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


def posture(session: Session, project_id: int) -> dict:
    """The verification picture a reader is entitled to see on page one."""
    from legalresearch.legal import statutes

    counts = dict(session.execute(
        select(models.ResearchSource.verification_status, func.count(models.ResearchSource.id))
        .where(models.ResearchSource.project_id == project_id)
        .group_by(models.ResearchSource.verification_status)
    ).all())
    unconfirmed = statutes.unconfirmed_authorities(session, project_id)
    verdicts = dict(session.execute(
        select(models.CitationVerification.result, func.count(models.CitationVerification.id))
        .where(models.CitationVerification.project_id == project_id)
        .group_by(models.CitationVerification.result)
    ).all())
    last_checked = session.scalar(
        select(func.max(models.CitationVerification.checked_at))
        .where(models.CitationVerification.project_id == project_id)
    )
    checked_citations = int(session.scalar(
        select(func.count(func.distinct(models.CitationVerification.citation_id)))
        .where(models.CitationVerification.project_id == project_id)
    ) or 0)
    total_citations = int(session.scalar(
        select(func.count(models.Citation.id))
        .where(models.Citation.project_id == project_id)
    ) or 0)
    return {
        "sources": sum(counts.values()),
        "sources_verified": int(counts.get("VERIFIED", 0) or 0),
        "sources_by_verification": {str(k): int(v) for k, v in counts.items()},
        "authorities_unconfirmed": len(unconfirmed),
        "citation_lookups": sum(int(v) for v in verdicts.values()),
        "citation_verdicts": {str(k): int(v) for k, v in verdicts.items()},
        "citation_checked_at": last_checked.isoformat() if last_checked else None,
        "citations_total": total_citations,
        "citations_unchecked": max(0, total_citations - checked_citations),
        "thesis_state": str(session.get(models.ResearchProject, project_id).thesis_state),
        "generated_at": utc_now().isoformat(),
        "originality_certificate": "not issued — this platform does not certify originality",
    }


def manuscript_document(session: Session, project_id: int,
                        manuscript: models.ManuscriptVersion,
                        style: str = "OSCOLA") -> tuple[str, references.NotePlan, dict]:
    """Body + numbered notes + bibliography as one Markdown document."""
    plan = references.build_note_plan(session, project_id, manuscript.body_markdown or "", style)
    state = posture(session, project_id)
    entries = dedupe_bibliography(build_bibliography(session, project_id, style))
    flat = {code for n in plan.notes for code in (n.get("codes") or [])}
    used = [e for e in entries if e.get("code") in flat] or entries
    stat = bibliography_stat(used)

    out: list[str] = [f"# {manuscript.title or 'Untitled draft'}", ""]
    out += [BANNER, ""]
    out += [f"**Style:** {style} · **Version:** v{manuscript.version} "
            f"({manuscript.status}) · **Approval:** {manuscript.approval_state}",
            f"**Sources:** {state['sources']} recorded, {state['sources_verified']} verified by "
            f"a person · **Authorities awaiting confirmation:** "
            f"{state['authorities_unconfirmed']}", ""]
    if state["citation_lookups"]:
        verdicts = state["citation_verdicts"]
        out += [
            f"**Citation lookups:** {state['citation_lookups']} machine check(s) "
            f"({verdicts.get('MATCH', 0)} identifier matched, "
            f"{verdicts.get('NO_MATCH', 0)} no match, "
            f"{verdicts.get('INCONCLUSIVE', 0)} inconclusive, "
            f"{verdicts.get('BLOCKED', 0)} blocked) as of "
            f"{(state['citation_checked_at'] or '')[:10] or 'an unrecorded date'}; a machine "
            f"match is not human verification, and {state['citations_unchecked']} citation(s) "
            "remain unchecked.", "",
        ]
    else:
        out += ["**Citation lookups:** none recorded — citations are shown unchecked, never as "
                "verified.", ""]
    if manuscript.abstract:
        out += ["## Abstract", "", manuscript.abstract, ""]
    if manuscript.keywords:
        out += ["**Keywords:** " + ", ".join(manuscript.keywords), ""]
    out += [plan.body.strip(), ""]
    if plan.notes:
        out += ["## Notes", "", references.notes_markdown(plan.notes), ""]
    out += ["## Bibliography", ""]
    for category, items in group_bibliography(used):
        out += [f"### {category}", ""]
        out += [f"- {item['text']}" for item in items]
        out += [""]
    out += [f"_{stat['entries']} bibliographic entries; {stat['unverified']} not yet verified "
            "by a person; "
            f"{stat['with_gaps']} carry bracketed placeholders where metadata is missing._"]
    text = "\n".join(out)
    from legalresearch.source_access import lifecycle as rights_lifecycle

    rights_lifecycle.assert_text_action(
        session, project_id, text, "export_document", context="manuscript export")
    return text, plan, stat


def export_bundle(session: Session, project_id: int, out_dir: str | Path, *,
                  manuscript_id: int | None = None, style: str = "OSCOLA",
                  formats: Iterable[str] | None = None) -> dict:
    """Write the requested artefacts; return paths, counts and the warnings they carry."""
    chosen = [f for f in (formats or FORMATS) if f in FORMATS]
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    target = Path(out_dir) / f"{project.code}-export"
    target.mkdir(parents=True, exist_ok=True)
    result = ExportResult(directory=str(target))
    manuscript = latest_manuscript(session, project_id, manuscript_id)

    plan = None
    if manuscript is not None and ("markdown" in chosen or "docx" in chosen):
        document, plan, stat = manuscript_document(session, project_id, manuscript, style)
        if "markdown" in chosen:
            path = target / "manuscript.md"
            path.write_text(document, encoding="utf-8")
            result.files.append({"kind": "markdown", "path": str(path),
                                 "words": mdparse.count_words(document)})
        if "docx" in chosen:
            path = target / "manuscript.docx"
            entries = dedupe_bibliography(build_bibliography(session, project_id, style))
            warnings = docx_export.write_docx(
                path, title=manuscript.title, abstract=manuscript.abstract,
                keywords=list(manuscript.keywords or []),
                body_markdown=plan.body, notes=list(plan.notes),
                bibliography=group_bibliography(entries),
                closing_note=("Draft export. Notes are numbered citations resolved from the "
                              "evidence ledger; unresolved markers are labelled in the note."))
            result.files.append({"kind": "docx", "path": str(path), "words": plan and
                                 mdparse.count_words(plan.body)})
            result.warnings += list(warnings)
    elif manuscript is None:
        result.warnings.append("no manuscript version exists yet — nothing to render")

    if "bibliography" in chosen:
        entries = dedupe_bibliography(build_bibliography(session, project_id, style,
                                                         only_cited=False))
        lines = [f"# Bibliography ({style})", "", BANNER, ""]
        for category, items in group_bibliography(entries):
            lines += [f"## {category}", ""]
            lines += [f"- {item['text']}" for item in items]
            lines += [""]
        path = target / "bibliography.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        result.files.append({"kind": "bibliography", "path": str(path),
                             "entries": len(entries),
                             "unverified": bibliography_stat(entries)["unverified"]})

    if {"ris", "bibtex"} & set(chosen):
        records = library_records(session, project_id)
        if "ris" in chosen:
            path = target / "library.ris"
            path.write_text(ris.write_ris(records), encoding="utf-8")
            result.files.append({"kind": "ris", "path": str(path), "records": len(records)})
        if "bibtex" in chosen:
            path = target / "library.bib"
            path.write_text(bibtex.write_bibtex(
                [bib_entry(r) for r in records]), encoding="utf-8")
            result.files.append({"kind": "bibtex", "path": str(path), "records": len(records)})

    if "ledger" in chosen:
        rows = ledger.ledger_rows(session, project_id)
        path = target / "evidence_ledger.csv"
        path.write_text(_ledger_csv(rows), encoding="utf-8")
        result.files.append({"kind": "ledger", "path": str(path), "claims": len(rows),
                             "claims_without_support": sum(
                                 1 for r in rows if not r.get("supporting_count"))})

    if "network" in chosen:
        outcome = graph.export_network(session, project_id, target, fmt="json")
        result.files.append({"kind": "network", "path": outcome.get("path", ""),
                             "written": bool(outcome.get("written")),
                             "error": outcome.get("error", "")})

    result.manifest = {
        "project": project.code, "style": style, "at": utc_now().isoformat(),
        "posture": posture(session, project_id),
        "citation_warnings": list(plan.warnings) if plan else [],
        "note_count": plan.note_count if plan else 0,
    }
    (target / "manifest.json").write_text(
        json.dumps(_jsonable(result.as_dict()), ensure_ascii=False, indent=2),
        encoding="utf-8")
    project_service.audit(session, project_id, "manuscript.export", "manuscript_versions",
                          getattr(manuscript, "id", "") or "",
                          after={"files": len(result.files), "dir": str(target)},
                          actor="orchestrator")
    return result.as_dict()


def library_records(session: Session, project_id: int) -> list[dict]:
    """RIS-shaped rows for the whole library, with the verification state in the notes.

    The `N1` note is deliberate: a reference manager should carry the caveat with the
    record, so a source that was never opened does not quietly become a citation.
    """
    rows = session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project_id)
        .order_by(models.ResearchSource.code)
    ).all()
    out: list[dict] = []
    for source in rows:
        paper = source.paper
        note_bits = [f"provider: {source.provider}", f"access: {source.access}",
                     f"verification: {source.verification_status}",
                     f"library code: {source.code}", f"class: {source.kind}"]
        if source.full_text_status not in ("FULL_TEXT_AVAILABLE", "EXTRACTED", ""):
            note_bits.append("full text not read by this platform")
        if source.is_sample_data:
            note_bits.append("SAMPLE DATA — not a real retrieved record")
        out.append({
            "type": _ris_type(source),
            "authors": list(source.authors or []),
            "title": source.title,
            "journal": source.venue,
            "year": source.year,
            "doi": source.doi,
            "url": source.landing_url or source.url,
            "abstract": source.abstract,
            "volume": getattr(paper, "volume", "") or "",
            "issue": getattr(paper, "issue", "") or "",
            "start_page": getattr(paper, "first_page", "") or "",
            "end_page": getattr(paper, "last_page", "") or "",
            "publisher": getattr(paper, "publisher", "") or "",
            "language": source.language or "en",
            "keywords": [f"kind:{source.kind}", f"type:{source.source_type}"],
            "notes": note_bits,
        })
    return out


def _ris_type(source: models.ResearchSource) -> str:
    if source.kind == SourceKind.PRIMARY_LEGAL_AUTHORITY:
        return "JOUR" if source.source_type.value == "judgment" else "RPRT"
    if source.source_type.value in ("book", "book_chapter"):
        return "BOOK"
    if source.source_type.value in ("preprint", "report", "working_paper"):
        return "RPRT"
    return "JOUR"


def bib_entry(record: dict) -> dict:
    """A statute has no BibTeX type, so it becomes `misc` with the class stated in `note`."""
    entry = dict(record)
    legal = any(str(k).startswith("kind:PRIMARY_LEGAL") or
                str(k).startswith("kind:OFFICIAL_POLICY")
                for k in (record.get("keywords") or []))
    entry["type"] = ("misc" if (legal or record["type"] == "RPRT")
                     else "book" if record["type"] == "BOOK" else "article")
    slug = clean_ws(str(record.get("url") or record.get("doi") or record.get("title", "")))
    entry["key"] = (slug[:40].replace(" ", "-") or "entry").replace("/", "-")
    entry["note"] = "; ".join(record.get("notes") or [])
    return entry


def _ledger_csv(rows: list[dict]) -> str:
    """One row per claim/evidence link, in the ledger's own column order."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(ledger.LEDGER_COLUMNS)
    for row in rows:
        writer.writerow([row.get(col, "") for col in ledger.LEDGER_COLUMNS])
    return buffer.getvalue()


def _jsonable(value):
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return value
