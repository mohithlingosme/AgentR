"""The manuscript as the platform holds it: assembled body, citation integrity, exports.

Three rules run through this module.

* **Assembly joins, it never writes.** ``manuscript.assembly.assemble`` is the only thing that
  touches ``body_markdown``: it concatenates the section rows in ordinal order and reports the
  word count and marker count that resulted. No text is added, reordered or smoothed here.
* **Integrity findings are machine findings.** The marker scan, the note plan and
  ``citation.checks.check_manuscript`` are structural checks over stored text. Every block in
  ``/manuscript/integrity`` is labelled ``derived_by: "machine"``, and nothing in this module
  marks a claim, a source or a manuscript verified, approved or settled — those live behind the
  named-human routes in ``/evidence`` and ``/approvals``.
* **An export is a draft with its caveats attached.** The banner from ``manuscript.export.BANNER``
  is carried in every format, and each response states that this system issues **no originality
  certificate**. ``.docx`` comes back as real bytes; the text formats come back as JSON with the
  text inline.

File writes happen in exactly one place: ``POST /manuscript/export-bundle``, and only inside
``settings.export_dir``. A requested directory that resolves outside that root is refused with
**400** before anything is created, because an export endpoint that will write anywhere the
caller points is a file-drop endpoint with a research name on it.
"""
from __future__ import annotations

import csv
import io
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.citation import textparse
from legalresearch.citation import checks as citation_checks
from legalresearch.citation.bibliography import (
    bibliography_stat, build_bibliography, dedupe_bibliography, group_bibliography,
)
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, VerificationStatus
from legalresearch.evidence import ledger
from legalresearch.extraction import bibtex as bibtex_extract
from legalresearch.extraction import ris as ris_extract
from legalresearch.graph import citations as graph
from legalresearch.manuscript import assembly
from legalresearch.manuscript import docx_export
from legalresearch.manuscript import export as manuscript_export
from legalresearch.manuscript import mdparse, references
from legalresearch.services import projects as project_service
from legalresearch.source_access.sarrie import RightsRefused

router = APIRouter(tags=["manuscript"])

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEXT_MEDIA_TYPE = "text/plain; charset=utf-8"

#: The answer to "does this export certify anything?", worded the same way in every format.
NO_CERTIFICATE_TEXT = (
    "This export carries no originality certificate and no verification statement of its own. "
    "It is a working draft: the verification posture printed inside it is a count of what a "
    "human has confirmed so far, and the platform does not certify originality in any format."
)

#: Formats served by ``GET /manuscript/export`` — the same set the bundle writes.
EXPORT_FORMATS = tuple(manuscript_export.FORMATS)

#: Prose that presents a claim as settled. Matched only against text whose citation resolves to
#: an unverified claim, and reported as a phrase match — a reading prompt, not a finding.
SETTLED_LANGUAGE_RE = re.compile(
    r"\b(it is settled|settled law|well[- ]established|undoubtedly|clearly|manifestly|"
    r"it is obvious|plainly|no doubt|trite|black[- ]letter)\b", re.IGNORECASE)

#: Extension each served format would carry if it were a file on disk.
FILE_SUFFIX = {"markdown": "md", "docx": "docx", "bibliography": "md", "ris": "ris",
               "bibtex": "bib", "ledger": "csv", "network": "json"}


class AssembleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manuscript_id: int | None = Field(default=None,
                                     description="defaults to the highest version for the project")
    actor: str = Field(default="api-client", max_length=120)


class BundleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    directory: str = Field(
        default="", max_length=300,
        description="sub-path under settings.export_dir; '' means export_dir itself. Absolute "
                    "paths and any path resolving outside export_dir are refused with 400.")
    formats: list[str] | None = Field(
        default=None, description=f"subset of {' | '.join(EXPORT_FORMATS)}; default all")
    style: str = Field(default="OSCOLA", max_length=32)
    manuscript_id: int | None = None
    actor: str = Field(default="api-client", max_length=120)


# --------------------------------------------------------------------- serialisation

def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def section_row(section: models.ManuscriptSection) -> dict:
    text = section.content_markdown or ""
    return {
        "id": section.id,
        "ordinal": int(section.ordinal or 0),
        "heading": section.heading,
        "purpose": section.purpose,
        "words": mdparse.count_words(text),
        "chars": len(text),
        "status": str(section.status or ""),
        "claim_codes": list(section.claim_codes or []),
        "source_ids": list(section.source_ids or []),
        "markers": sorted({m.group(0).upper() for m in assembly.MARKER_RE.finditer(text)}),
        "needs_author_input": len(assembly.NEEDS_INPUT_RE.findall(text)),
        "generated_by": section.generated_by,
        "model_used": section.model_used,
        "is_sample_data": bool(section.is_sample_data),
        "reviewer_notes": section.reviewer_notes,
    }


def manuscript_row(ms: models.ManuscriptVersion, *, body: bool = False) -> dict:
    row = {
        "id": ms.id,
        "project_id": ms.project_id,
        "version": int(ms.version or 0),
        "label": ms.label,
        "kind": str(ms.kind or ""),
        "title": ms.title,
        "abstract": ms.abstract,
        "keywords": list(ms.keywords or []),
        "word_count": int(ms.word_count or 0),
        "citation_style": ms.citation_style,
        "status": str(ms.status or ""),
        "approval_state": str(ms.approval_state or ""),
        "approved_by": ms.approved_by,
        "approved_at": _iso(ms.approved_at),
        "generated_by": ms.generated_by,
        "model_used": ms.model_used,
        "style_profile_used": ms.style_profile_used,
        "is_sample_data": bool(ms.is_sample_data),
        "outline": deps.redact(list(ms.outline or [])),
        "bibliography_entries": len(list(ms.bibliography or [])),
        "stored_integrity_report": deps.redact(dict(ms.integrity_report or {})),
        "section_count": len(list(ms.sections or [])),
        "markers_in_body": len([m.group(0) for m in
                                assembly.MARKER_RE.finditer(ms.body_markdown or "")]),
        "notes": ms.notes,
        "created_at": _iso(ms.created_at),
        "updated_at": _iso(getattr(ms, "updated_at", None)),
    }
    if body:
        row["body_markdown"] = ms.body_markdown or ""
    else:
        row["body_chars"] = len(ms.body_markdown or "")
        row["body_preview"] = (ms.body_markdown or "")[:600]
    return row


def resolve_export_directory(settings: Settings, raw: str) -> tuple[Path | None, str]:
    """``(path, refusal_reason)`` for a requested output directory.

    The requested value is treated as relative to ``settings.export_dir``. Absolute paths,
    ``..`` segments and anything that still resolves outside the export root are refused —
    this is the only route family in the API that creates files, so it gets the one check that
    matters.
    """
    root = Path(settings.export_dir).expanduser().resolve()
    text = str(raw or "").strip()
    if text and Path(text).is_absolute():
        return None, (f"directory must be relative to the export root ({root}); got the absolute "
                      f"path {text!r}")
    if any(part in {"..", "~"} for part in Path(text).parts):
        return None, f"directory may not climb out of export_dir with '..': {text!r}"
    target = (root / text).resolve() if text else root
    if target != root and root not in target.parents:
        return None, (f"{text!r} resolves to {target}, which is outside the configured export "
                      f"root {root}; exports are written only under settings.export_dir")
    return target, ""


def marker_scan(body: str, claims: dict, sources: dict) -> dict:
    """Every citation marker in the body, split into resolved and unresolved.

    Unresolved means the code the manuscript cites does not exist in this project, so the note
    that a reader gets says ``[citation unresolved: CLM-nnnn]``. That is a defect in the draft,
    not a judgement on the law, and it is reported as such.
    """
    rows: list[dict] = []
    counts = {"inline": 0, "footnote": 0, "bare": 0}
    for marker in textparse.extract_markers(body):
        counts[marker.marker] = counts.get(marker.marker, 0) + 1
        target = str(marker.target or "")
        if not target:
            rows.append({"code": "", "kind": marker.kind, "form": marker.marker,
                         "footnote_label": marker.footnote_label, "location": marker.location,
                         "pinpoint": marker.pinpoint, "resolved": False,
                         "reason": "footnote has no definition, or its definition names no "
                                   "CLM-/SRC- code",
                         "context": marker.context[:220], "derived_by": "machine"})
            continue
        known = target in claims if marker.kind == "claim" else target in sources
        row = {"code": target, "kind": marker.kind, "form": marker.marker,
               "footnote_label": marker.footnote_label, "location": marker.location,
               "pinpoint": marker.pinpoint, "resolved": bool(known),
               "context": marker.context[:220], "derived_by": "machine"}
        if not known:
            row["reason"] = (f"{target} is cited but is not a "
                             f"{'claim' if marker.kind == 'claim' else 'library source'} in this project")
        rows.append(row)
    unresolved = [r for r in rows if not r["resolved"]]
    return {
        "markers": rows,
        "total": len(rows),
        "by_form": counts,
        "unresolved": unresolved,
        "unresolved_codes": sorted({str(r.get("code") or f"[^{r.get('footnote_label')}]")
                                    for r in unresolved}),
    }


def footnote_audit(body: str) -> dict:
    """``[^label]`` references against ``[^label]:`` definitions, in both directions."""
    defs = textparse.footnote_definitions(body)
    refs = [str(m.group(1)).strip() for m in textparse.FOOTNOTE_REF_RE.finditer(body or "")]
    missing_definition = []
    seen: set[str] = set()
    for label in refs:
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        if not (defs.get(label) or defs.get(key)):
            missing_definition.append(label)
    defined_but_uncited = [label for label in defs
                           if str(label).lower() not in {r.lower() for r in refs}]
    bare = []
    for label, text in defs.items():
        codes = textparse.CLAIM_CODE_RE.search(text or "") or textparse.SOURCE_CODE_RE.search(text or "")
        if not codes:
            bare.append({"label": label, "definition": (text or "")[:220],
                         "why": "the footnote body carries no CLM-/SRC- code, so it resolves to "
                                "nothing in the evidence ledger"})
    return {
        "references": len(refs),
        "definitions": len(defs),
        "referenced_without_definition": missing_definition,
        "defined_but_never_referenced": sorted(defined_but_uncited),
        "definitions_without_a_code": bare,
        "derived_by": "machine",
    }


def settled_language(body: str, claims: dict) -> list[dict]:
    """Cited claims that are *not* verified and whose surrounding text reads as settled.

    A phrase match over the manuscript's own words, offered as something to reread. It is not a
    finding of misconduct and it never changes a claim's status.
    """
    hits: list[dict] = []
    for marker in textparse.extract_markers(body):
        if marker.kind != "claim" or not marker.target:
            continue
        claim = claims.get(marker.target)
        if claim is None or str(claim.verification_status) == VerificationStatus.VERIFIED.value:
            continue
        window = marker.context or ""
        match = SETTLED_LANGUAGE_RE.search(window)
        if match is None:
            continue
        hits.append({
            "code": marker.target,
            "claim_verification_status": str(claim.verification_status),
            "claim_text": (claim.claim_text or "")[:220],
            "phrase": match.group(0),
            "location": marker.location,
            "context": window[:240],
            "importance": str(claim.importance or ""),
            "derived_by": "machine",
            "note": "phrase match against the manuscript's own text; the claim's "
                    "verification_status is what the ledger holds, and only a named reviewer "
                    "can change it",
        })
    return hits[:40]


# ------------------------------------------------------------------------------- routes

@router.get("/projects/{ident}/manuscript", summary="Latest draft, its sections, coverage and posture")
def get_manuscript(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    manuscript_id: int | None = Query(default=None),
    body: bool = Query(default=False, description="include the full assembled body text"),
) -> dict:
    """``assembly.latest`` + ``assembly.coverage`` + ``export.posture`` in one view.

    ``posture`` is the honesty block: how many sources a person has verified, how many
    authorities await confirmation, the thesis state, and the standing statement that no
    originality certificate is issued here.
    """
    deps.stamp_project(request, project.id)
    ms = assembly.latest(session, project.id, manuscript_id)
    if ms is None:
        return deps.refuse(
            404, "manuscript_not_found",
            f"project {project.code} has no manuscript version yet. Drafting happens in the "
            "workflow: run POST /api/v1/projects/"
            + project.code
            + "/pipeline/run through the drafting stages, then POST /manuscript/assemble once "
            "section rows exist.",
            gate=ApprovalGate.FINAL_MANUSCRIPT.value,
            hint="a manuscript version is created by the writing step, not by this read")
    rows = assembly.ordered_sections(session, ms)
    versions = session.scalars(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == project.id)
        .order_by(models.ManuscriptVersion.version.desc())
    ).all()
    return {
        "status": "ok", "project": project.code,
        "manuscript": manuscript_row(ms, body=body),
        "sections": [section_row(s) for s in rows],
        "coverage": assembly.coverage(session, ms),
        "posture": manuscript_export.posture(session, project.id),
        "versions": [{"id": v.id, "version": int(v.version or 0), "label": v.label,
                      "kind": str(v.kind or ""), "words": int(v.word_count or 0),
                      "status": str(v.status or ""), "approval_state": str(v.approval_state or ""),
                      "is_sample_data": bool(v.is_sample_data),
                      "updated_at": _iso(getattr(v, "updated_at", None))} for v in versions],
        "sample_data": bool(ms.is_sample_data),
        "guarantee": NO_CERTIFICATE_TEXT,
        "note": "reads only: this endpoint writes no row and changes no status. Editing a "
                "manuscript means creating a new version, never rewriting one",
    }


@router.post("/projects/{ident}/manuscript/assemble", summary="Join section rows into the body")
def assemble_manuscript(
    body: AssembleBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """``manuscript.assembly.assemble`` — the same call the orchestrator's write step makes.

    The report is the service's own: ``assembled``, ``sections``, ``blocks``, ``words``,
    ``markers``, ``needs_author_input``, ``changed``. Assembling a body does not approve it: the
    ``FINAL_MANUSCRIPT`` gate is untouched and is decided only by a named human.
    """
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    report = assembly.assemble(session, project.id, body.manuscript_id,
                              actor=actor or "api-client")
    ms = assembly.latest(session, project.id, report.get("manuscript_id"))
    project_service.audit(session, project.id, "api.manuscript_assembled", "manuscript_versions",
                          report.get("manuscript_id") or "", after={
                              "assembled": report.get("assembled"),
                              "words": report.get("words"),
                              "markers": report.get("markers"),
                              "changed": report.get("changed")},
                          actor=actor, actor_kind=actor_kind)
    return {
        "status": "ok" if report.get("assembled") else "nothing_assembled",
        "project": project.code,
        "assembly_report": report,
        "manuscript": None if ms is None else manuscript_row(ms),
        "coverage": None if ms is None else assembly.coverage(session, ms),
        "posture": manuscript_export.posture(session, project.id),
        "approval_state": None if ms is None else str(ms.approval_state or ""),
        "gate": ApprovalGate.FINAL_MANUSCRIPT.value,
        "gate_moved": False,
        "note": "text was joined from the stored section rows in ordinal order; nothing was "
                "written, reordered or reworded, and the manuscript is not approved by this call",
    }


def readiness(scan: dict, notes: dict, unverified_cited: list[dict],
              settled: list[dict], checker: dict | None) -> dict:
    """A BLOCKING / WARNING / INFORMATION report over the machine findings above.

    The levels describe the draft's structural state, not the law: BLOCKING means a marker or a
    note points at nothing recorded, so the text cannot honestly be called ready; WARNING means a
    person should read something before signing; INFORMATION is the checker's low-severity tail.
    Nothing here approves the manuscript — that stays a named human act.
    """
    blocking: list[dict] = []
    warnings: list[dict] = []
    information: list[dict] = []

    for row in scan.get("unresolved") or []:
        code = str(row.get("code") or f"[^{row.get('footnote_label')}]")
        blocking.append({"code": "UNRESOLVED_MARKER",
                         "message": f"{code} is cited but does not resolve in this project"})
    for label in notes.get("referenced_without_definition") or []:
        blocking.append({"code": "FOOTNOTE_WITHOUT_DEFINITION",
                         "message": f"[^{label}] is referenced but has no definition"})
    for row in notes.get("definitions_without_a_code") or []:
        warnings.append({"code": "FOOTNOTE_WITHOUT_CODE",
                         "message": f"[^{row.get('label')}] names no CLM-/SRC- code"})
    for issue in (checker or {}).get("issues") or []:
        entry = {"code": str(issue.get("code") or ""),
                 "message": str(issue.get("message") or "")[:400],
                 "location": str(issue.get("location") or "")[:200]}
        severity = str(issue.get("severity") or "").lower()
        if severity in ("critical", "high"):
            blocking.append(entry)
        elif severity == "medium":
            warnings.append(entry)
        else:
            information.append(entry)
    if unverified_cited:
        warnings.append({
            "code": "CITED_CLAIMS_NOT_VERIFIED",
            "message": f"{len(unverified_cited)} cited claim(s) are not recorded as VERIFIED; each "
                       f"keeps its own verification_status, and a PARTIALLY_VERIFIED one is a "
                       f"human judgement that stops short of the whole proposition"})
    if settled:
        warnings.append({
            "code": "SETTLED_LANGUAGE_OVER_UNVERIFIED",
            "message": f"{len(settled)} cited proposition(s) read as settled while the underlying "
                       f"claim is not recorded as VERIFIED; the exported note carries the "
                       f"qualification, the sentence in the body does not"})

    level = ("BLOCKING" if blocking else "WARNING" if warnings
             else "INFORMATION" if information else "CLEAR")
    return {
        "level": level,
        "blocking": blocking,
        "warnings": warnings,
        "information": information,
        "note": ("machine findings over stored text; BLOCKING means the draft points at "
                 "something it cannot show, not that the law is wrong; the manuscript still "
                 "needs a named human's approval"),
    }


@router.get("/projects/{ident}/manuscript/integrity",
            summary="Unresolved markers, empty footnotes, unverified claims (machine findings)")
def manuscript_integrity(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    manuscript_id: int | None = Query(default=None),
    style: str | None = Query(default=None, max_length=32),
    include_checker: bool = Query(default=True,
                                 description="also run citation.checks.check_manuscript"),
) -> dict:
    """Three separate passes over the draft, each labelled as machine-derived.

    1. The marker scan (``[[CLM-*]]`` / ``[[SRC-*]]``) against the project's own claim and
       source codes, plus the footnote reference/definition audit.
    2. ``references.build_note_plan`` warnings — what a reader would actually see in the notes,
       including the literal text ``[citation unresolved: …]``.
    3. ``citation.checks.check_manuscript`` — the platform's structural checker, whose issue
       codes are ``MISSING_REFERENCE``, ``UNSUPPORTED_CLAIM``, ``MISSING_PINPOINT``,
       ``UNVERIFIED_AUTHORITY`` and the rest of ``ISSUE_CODES``.

    Nothing here is written back to ``integrity_report``: a read stays a read.
    """
    deps.stamp_project(request, project.id)
    ms = assembly.latest(session, project.id, manuscript_id)
    if ms is None:
        return deps.refuse(404, "manuscript_not_found",
                           f"project {project.code} has no manuscript version to check")
    text = ms.body_markdown or ""
    style_key = (style or ms.citation_style or "OSCOLA").strip() or "OSCOLA"
    claims = references.project_claims(session, project.id)
    sources = references.project_sources(session, project.id)

    scan = marker_scan(text, claims, sources)
    notes = footnote_audit(text)
    plan = references.build_note_plan(session, project.id, text, style_key)
    sidebar = list(plan.claims or [])
    unverified_cited = [c for c in sidebar
                        if str(c.get("verification_status")) != VerificationStatus.VERIFIED.value]
    settled = settled_language(text, claims)
    checker = (citation_checks.check_manuscript(session, project.id, None, ms.id, style_key)
               .as_dict() if include_checker else None)

    counts = {
        "unresolved_markers": len(scan["unresolved"]),
        "footnotes_without_definition": len(notes["referenced_without_definition"]),
        "footnote_bodies_without_a_code": len(notes["definitions_without_a_code"]),
        "cited_claims_not_verified": len(unverified_cited),
        "library_sources_not_verified": sum(
            1 for s in sources.values() if str(s.verification_status) != VerificationStatus.VERIFIED.value),
        "checker_issues": 0 if checker is None else len(checker.get("issues") or []),
    }
    return {
        "status": "ok", "project": project.code,
        "manuscript": {"id": ms.id, "version": int(ms.version or 0), "label": ms.label,
                       "words": int(ms.word_count or 0), "style": style_key,
                       "approval_state": str(ms.approval_state or ""),
                       "is_sample_data": bool(ms.is_sample_data)},
        "derived_by": "machine",
        "counts": counts,
        "unresolved_markers": scan["unresolved"],
        "marker_scan": {"total": scan["total"], "by_form": scan["by_form"],
                        "unresolved_codes": scan["unresolved_codes"]},
        "footnotes": notes,
        "cited_claims": sidebar,
        "unverified_claims_cited": unverified_cited,
        "settled_language_over_unverified": settled,
        "readiness": readiness(scan, notes, unverified_cited, settled, checker),
        "note_plan": {"note_count": plan.note_count, "warnings": list(plan.warnings),
                      "unresolved_note_text": [n["text"] for n in plan.notes
                                               if "citation unresolved" in str(n.get("text"))]},
        "citation_checker": checker,
        "posture": manuscript_export.posture(session, project.id),
        "limits": [
            "These are structural checks over the text stored in this database. No network "
            "lookup was performed, so no citation was confirmed against a publisher's page.",
            "An unresolved marker means the code is not in this project; it does not mean the "
            "underlying proposition is wrong.",
            "A claim reported as not VERIFIED is a statement about the ledger, not about the law. "
            "Only a named human reviewer may change a verification_status.",
            "Nothing here marks the manuscript, a claim or a source as verified, approved or "
            "original. No originality certificate is issued by this platform.",
        ],
        "guarantee": NO_CERTIFICATE_TEXT,
    }


@router.get("/projects/{ident}/manuscript/notes", summary="The numbered note plan for the draft")
def manuscript_notes(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    manuscript_id: int | None = Query(default=None),
    style: str | None = Query(default=None, max_length=32),
    include_body: bool = Query(default=False, description="return the body with [[NOTE:n]] tokens"),
) -> dict:
    """``references.build_note_plan`` — the notes a reader of the export would actually get.

    Each note carries the codes it resolved through and the claim it was raised for. A note
    whose citation could not be resolved says so in its own text instead of guessing at one.
    """
    deps.stamp_project(request, project.id)
    ms = assembly.latest(session, project.id, manuscript_id)
    if ms is None:
        return deps.refuse(404, "manuscript_not_found",
                           f"project {project.code} has no manuscript version to render notes for")
    style_key = (style or ms.citation_style or "OSCOLA").strip() or "OSCOLA"
    plan = references.build_note_plan(session, project.id, ms.body_markdown or "", style_key)
    entries = dedupe_bibliography(build_bibliography(session, project.id, style_key))
    return {
        "status": "ok", "project": project.code,
        "manuscript": {"id": ms.id, "version": int(ms.version or 0), "style": style_key},
        "derived_by": "machine",
        "note_count": plan.note_count,
        "notes": [{"n": n.get("n"), "text": n.get("text"), "codes": list(n.get("codes") or []),
                   "claim": n.get("claim") or ""} for n in plan.notes],
        "notes_plain": references.notes_plain(plan.notes),
        "notes_markdown": references.notes_markdown(plan.notes),
        "claims_sidebar": list(plan.claims or []),
        "warnings": list(plan.warnings),
        "bibliography_stat": bibliography_stat(entries),
        "docx_note": docx_export.FORMATTING_NOTE,
        **({"body_with_note_tokens": plan.body} if include_body else {}),
        "note": "notes are numbered in order of first appearance; the DOCX writer emits them as "
                "endnotes because it cannot create real Word footnotes",
    }


@router.get("/projects/{ident}/manuscript/export", summary="One export format: text as JSON, .docx as bytes")
def manuscript_export_file(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
    format: str = Query(default="markdown", description=" | ".join(EXPORT_FORMATS)),
    manuscript_id: int | None = Query(default=None),
    style: str | None = Query(default=None, max_length=32),
) -> Any:
    """Serves the same artefacts ``export_bundle`` writes, without writing a bundle directory.

    ``docx`` comes back as ``application/vnd.openxmlformats-officedocument.wordprocessingml``
    bytes with a filename; every other format comes back as JSON with the text inline. In both
    cases the payload states that no originality certificate accompanies the file. Nothing is
    written outside a temporary directory, and nothing is transmitted anywhere.
    """
    deps.stamp_project(request, project.id)
    key = str(format or "").strip().lower()
    if key not in EXPORT_FORMATS:
        return deps.refuse(400, "unknown_format",
                           f"format must be one of: {', '.join(EXPORT_FORMATS)}; got {format!r}",
                           allowed=list(EXPORT_FORMATS))
    ms = assembly.latest(session, project.id, manuscript_id)
    style_key = (style or (ms.citation_style if ms else None) or "OSCOLA").strip() or "OSCOLA"
    stem = f"{project.code}-manuscript-v{int(ms.version or 0)}" if ms else f"{project.code}-library"
    posture = manuscript_export.posture(session, project.id)

    needs_manuscript = key in {"markdown", "docx"}
    if ms is None and needs_manuscript:
        return deps.refuse(404, "manuscript_not_found",
                           f"project {project.code} has no manuscript version to export as "
                           f"{key}. The library and ledger formats do not need one.")

    if key == "docx":
        assert ms is not None
        try:
            _document, plan, _stat = manuscript_export.manuscript_document(
                session, project.id, ms, style_key)
        except RightsRefused as exc:
            return deps.refuse(403, "rights_refused", str(exc), action=exc.action,
                               dimension=exc.dimension, state=exc.state)
        entries = dedupe_bibliography(build_bibliography(session, project.id, style_key))
        with tempfile.TemporaryDirectory(prefix="legalresearch-export-") as tmp:
            path = Path(tmp) / f"{stem}.docx"
            warnings = list(docx_export.write_docx(
                path, title=ms.title, abstract=ms.abstract, keywords=list(ms.keywords or []),
                body_markdown=plan.body, notes=list(plan.notes),
                bibliography=group_bibliography(entries),
                closing_note=("Draft export from LexResearch AI. Notes are numbered citations resolved "
                              "from the evidence ledger; unresolved markers are labelled in the "
                              "note. No originality certificate is issued.")))
            data = path.read_bytes()
        return Response(
            content=data, media_type=DOCX_MEDIA_TYPE,
            headers={"Content-Disposition": f'attachment; filename="{stem}.docx"',
                     "X-LexResearch-Originality-Certificate": "not-issued",
                     "X-LexResearch-Citation-Warnings": str(len(warnings)),
                     "X-LexResearch-Notes-Are-Endnotes": "true"})

    text: str = ""
    filename = f"{stem}.{FILE_SUFFIX[key]}"
    meta: dict[str, Any] = {}

    if key == "markdown":
        assert ms is not None
        try:
            text, plan, stat = manuscript_export.manuscript_document(session, project.id, ms, style_key)
        except RightsRefused as exc:
            return deps.refuse(403, "rights_refused", str(exc), action=exc.action,
                               dimension=exc.dimension, state=exc.state)
        meta = {"words": mdparse.count_words(text), "notes": plan.note_count,
                "citation_warnings": list(plan.warnings)[:20], "bibliography_stat": stat,
                "markers_in_source_body": len([m.group(0) for m in
                                               assembly.MARKER_RE.finditer(ms.body_markdown or "")])}
    elif key == "bibliography":
        entries = dedupe_bibliography(build_bibliography(session, project.id, style_key,
                                                        only_cited=False))
        lines = [f"# Bibliography ({style_key})", "", manuscript_export.BANNER, ""]
        for category, items in group_bibliography(entries):
            lines += [f"## {category}", ""]
            lines += [f"- {item['text']}" for item in items]
            lines += [""]
        text = "\n".join(lines)
        meta = {"entries": len(entries), "stat": bibliography_stat(entries)}
    elif key in {"ris", "bibtex"}:
        records = manuscript_export.library_records(session, project.id)
        if key == "ris":
            text = ris_extract.write_ris(records)
            meta = {"records": len(records)}
        else:
            text = bibtex_extract.write_bibtex(
                [manuscript_export.bib_entry(r) for r in records])
            meta = {"records": len(records),
                    "note": "a statute has no BibTeX type, so it is emitted as @misc with the "
                            "class stated in the note field"}
    elif key == "ledger":
        rows = ledger.ledger_rows(session, project.id)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=list(ledger.LEDGER_COLUMNS),
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
        text = buffer.getvalue()
        meta = {"rows": len(rows), "columns": list(ledger.LEDGER_COLUMNS)}
    else:  # network
        with tempfile.TemporaryDirectory(prefix="legalresearch-network-") as tmp:
            outcome = graph.export_network(session, project.id, Path(tmp), fmt="json")
            produced = Path(str(outcome.get("path") or ""))
            if not outcome.get("written") or not produced.exists():
                return deps.refuse(
                    500, "network_export_failed",
                    f"the citation network could not be serialised: {outcome.get('error') or 'no file written'}",
                    kind="server_error")
            text = produced.read_text(encoding="utf-8")
        payload = json.loads(text)
        meta = {"nodes": len(payload.get("nodes") or []), "edges": len(payload.get("edges") or []),
                "format": "json"}

    return {
        "status": "ok", "project": project.code, "format": key,
        "filename": filename, "media_type": TEXT_MEDIA_TYPE,
        "chars": len(text), "written_to_disk": False,
        "text": text,
        "banner": manuscript_export.BANNER,
        "originality_certificate": "not issued — this platform does not certify originality",
        "guarantee": NO_CERTIFICATE_TEXT,
        "posture": posture,
        "export_metadata": deps.redact(meta),
        "note": "the text is served inline; no file was created in export_dir and nothing was "
                "transmitted. For files on disk use POST /manuscript/export-bundle",
    }


@router.post("/projects/{ident}/manuscript/export-bundle", summary="Write the export bundle under export_dir")
def create_export_bundle(
    body: BundleBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``manuscript.export.export_bundle`` into ``<settings.export_dir>/<directory>/``.

    The service creates ``<PROJECT-CODE>-export/`` inside the target and writes the requested
    formats plus ``manifest.json``, and records a ``manuscript.export`` audit row. The directory
    is checked before the call: outside the export root, nothing is created.
    """
    deps.stamp_project(request, project.id)
    chosen = [str(f).strip().lower() for f in (body.formats or list(EXPORT_FORMATS))
              if str(f).strip()]
    unknown = [f for f in chosen if f not in EXPORT_FORMATS]
    if unknown:
        return deps.refuse(400, "unknown_format",
                           f"these formats are not produced by this platform: {unknown}",
                           allowed=list(EXPORT_FORMATS))
    if not chosen:
        chosen = list(EXPORT_FORMATS)
    target, refusal = resolve_export_directory(settings, body.directory)
    if target is None:
        return deps.refuse(400, "path_outside_export_dir", refusal,
                           export_root=str(Path(settings.export_dir).expanduser().resolve()),
                           requested=body.directory,
                           note="exports are written only under settings.export_dir; pass a "
                                "relative sub-path or leave it empty")
    if body.manuscript_id:
        ms = session.get(models.ManuscriptVersion, body.manuscript_id)
        if ms is None or ms.project_id != project.id:
            return deps.refuse(
                404, "manuscript_not_found",
                f"manuscript version {body.manuscript_id} is not a draft of project {project.code}",
                requested=body.manuscript_id, project=project.code)
    actor, actor_kind = deps.actor_identity(body.actor, request)

    try:
        result = manuscript_export.export_bundle(session, project.id, target,
                                                manuscript_id=body.manuscript_id,
                                                style=body.style or "OSCOLA", formats=chosen)
    except RightsRefused as exc:
        return deps.refuse(403, "rights_refused", str(exc), action=exc.action,
                           dimension=exc.dimension, state=exc.state)
    except ValueError as exc:
        return deps.refuse(400, "bundle_failed", str(exc),
                           note="the export service refused to build the bundle")
    files = [{"path": str(f.get("path") or ""), "kind": str(f.get("kind") or ""),
              "name": Path(str(f.get("path") or "manifest.json")).name,
              "exists": bool(Path(str(f.get("path") or "")).exists()),
              "bytes": (Path(str(f.get("path"))).stat().st_size
                        if f.get("path") and Path(str(f.get("path"))).exists() else 0),
              **{k: v for k, v in f.items() if k not in {"path", "kind"}}}
             for f in result.get("files") or []]
    directory = Path(str(result.get("directory") or (target / f"{project.code}-export")))
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        files.append({"path": str(manifest_path), "kind": "manifest", "name": "manifest.json",
                      "exists": True, "bytes": manifest_path.stat().st_size})
    project_service.audit(session, project.id, "api.manuscript_bundle", "manuscript_versions",
                          body.manuscript_id or "",
                          after={"directory": str(directory), "files": len(files),
                                 "formats": chosen, "transmitted": False},
                          actor=actor, actor_kind=actor_kind)
    return {
        "status": "ok", "project": project.code,
        "export_root": str(Path(settings.export_dir).expanduser().resolve()),
        "directory": str(directory),
        "files": files, "file_count": len(files),
        "warnings": list(result.get("warnings") or []),
        "manifest": deps.redact(dict(result.get("manifest") or {})),
        "formats_requested": chosen,
        "written": True,
        "transmitted": False,
        "originality_certificate": "not issued — this platform does not certify originality",
        "guarantee": NO_CERTIFICATE_TEXT,
        "note": "files were written on this machine and nothing was uploaded, emailed or posted "
                "anywhere; the .docx carries numbered endnotes rather than Word footnotes",
    }
