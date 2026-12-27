"""Manuscript publication layer: readiness, venue adaptation, reviewer responses, native footnotes
and the 16-artifact package manifest.

No function here submits anything, emails an editor or pays a fee. ``HUMAN_APPROVED_FINAL`` is set
only by a named human on a package that is already ``SUBMISSION_READY_RECOMMENDED``.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any
from xml.sax.saxutils import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.citation import textparse
from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now

REVIEW_PASSES: tuple[tuple[str, str], ...] = (
    ("legal_correctness", "Legal correctness"),
    ("citation_integrity", "Citation integrity"),
    ("evidence_quality", "Evidence quality"),
    ("literature_coverage", "Literature coverage"),
    ("methodology", "Methodology"),
    ("originality", "Originality"),
    ("adversarial", "Adversarial review"),
    ("editorial", "Editorial quality"),
    ("ethics_authorship", "Ethics and authorship"),
    ("rights_confidentiality", "Rights and confidentiality"),
)
PASS_SEVERITIES = ("CLEAR", "INFORMATION", "WARNING", "BLOCKING")
READINESS_STATES = ("NOT_READY", "MAJOR_REVISION", "MINOR_REVISION",
                    "SUBMISSION_READY_RECOMMENDED", "HUMAN_APPROVED_FINAL")
MANUSCRIPT_STAGES = ("EARLY_LANDSCAPE", "PROVISIONAL_COMPATIBILITY", "FINAL_VENUE")


class PublicationError(ValueError):
    pass


class ApprovalRequired(PermissionError):
    pass


#: The sixteen logical package artifacts. Conditional artifacts record NOT_APPLICABLE with a reason
#: instead of an empty file; an artifact whose text comes from a restricted source is refused.
ARTIFACT_MANIFEST: tuple[dict[str, Any], ...] = (
    {"key": "neutral_master_docx", "label": "Neutral master manuscript (DOCX, editable footnotes)",
     "required": True, "conditional": False},
    {"key": "venue_derivative_docx", "label": "Venue-adapted manuscript (DOCX)",
     "required": False, "conditional": True,
     "condition": "a venue adaptation is approved"},
    {"key": "cover_letter", "label": "Cover letter to the editor", "required": True, "conditional": False},
    {"key": "title_page_anonymised", "label": "Anonymised title page", "required": True, "conditional": False},
    {"key": "abstract", "label": "Abstract", "required": True, "conditional": False},
    {"key": "keywords", "label": "Keywords", "required": True, "conditional": False},
    {"key": "author_contributions", "label": "Author contributions (CRediT)", "required": True, "conditional": False},
    {"key": "conflicts_of_interest", "label": "Conflicts of interest statement", "required": True, "conditional": False},
    {"key": "funding_statement", "label": "Funding statement", "required": True, "conditional": False},
    {"key": "data_availability", "label": "Data availability statement", "required": True, "conditional": False},
    {"key": "ethics_statement", "label": "Ethics / human-subjects statement", "required": False,
     "conditional": True, "condition": "the study involves human participants or sensitive data"},
    {"key": "figures_and_tables", "label": "Figures and tables list", "required": True, "conditional": False},
    {"key": "supplementary_material", "label": "Supplementary material", "required": False,
     "conditional": True, "condition": "supplementary files are supplied"},
    {"key": "reviewer_response", "label": "Response to reviewers", "required": False,
     "conditional": True, "condition": "a revision round exists"},
    {"key": "footnote_map", "label": "Footnote and citation map (JSON)", "required": True, "conditional": False},
    {"key": "package_manifest", "label": "Package manifest (JSON, hashed)", "required": True, "conditional": False},
)
ARTIFACT_KEYS = tuple(a["key"] for a in ARTIFACT_MANIFEST)
assert len(ARTIFACT_MANIFEST) == 16


def compute_readiness(passes: list[dict[str, Any]]) -> dict[str, Any]:
    """Machine readiness from the ten review passes. Never returns HUMAN_APPROVED_FINAL."""
    by_key = {str(p.get("pass") or p.get("key") or ""): p for p in passes}
    missing = [key for key, _ in REVIEW_PASSES if key not in by_key]
    worst = "CLEAR"
    blocking: list[str] = []
    warnings: list[str] = []
    order = {s: i for i, s in enumerate(PASS_SEVERITIES)}
    for key, _label in REVIEW_PASSES:
        entry = by_key.get(key)
        if entry is None:
            continue
        sev = str(entry.get("severity") or "CLEAR").upper()
        if sev not in PASS_SEVERITIES:
            raise PublicationError(f"pass {key!r} has unknown severity {sev!r}")
        if order[sev] > order[worst]:
            worst = sev
        if sev == "BLOCKING":
            blocking.append(key)
        elif sev == "WARNING":
            warnings.append(key)
    if worst == "BLOCKING":
        state = "NOT_READY"
    elif worst == "WARNING":
        state = "MAJOR_REVISION"
    elif worst == "INFORMATION":
        state = "MINOR_REVISION"
    elif missing:
        state = "NOT_READY"
    else:
        state = "SUBMISSION_READY_RECOMMENDED"
    return {
        "state": state, "worst_severity": worst, "blocking_passes": blocking,
        "warning_passes": warnings, "missing_passes": missing,
        "passes": [{"pass": k, "label": label,
                    "severity": str((by_key.get(k) or {}).get("severity") or "NOT_RUN").upper(),
                    "note": str((by_key.get(k) or {}).get("note") or "")}
                   for k, label in REVIEW_PASSES],
        "note": ("machine readiness signal; HUMAN_APPROVED_FINAL is set only by a named human "
                 "on the final package"),
    }


def build_manifest(contents: dict[str, Any] | None = None, *,
                   rights_blocked: list[str] | None = None) -> list[dict[str, Any]]:
    """Turn supplied contents into the versioned 16-entry manifest.

    * a required artifact with no content is ``MISSING``;
    * a conditional artifact with no content is ``NOT_APPLICABLE`` with its condition as reason;
    * any artifact whose content includes text flagged from a rights-restricted source is
      ``REFUSED_RIGHTS`` and is not included.
    """
    contents = contents or {}
    blocked_tokens = [str(t) for t in (rights_blocked or []) if str(t)]
    out: list[dict[str, Any]] = []
    for spec in ARTIFACT_MANIFEST:
        key = spec["key"]
        value = contents.get(key)
        entry: dict[str, Any] = {"key": key, "label": spec["label"],
                                 "required": bool(spec["required"]),
                                 "conditional": bool(spec["conditional"])}
        if value in (None, ""):
            if spec["conditional"]:
                entry.update({"status": "NOT_APPLICABLE",
                              "reason": spec.get("condition") or "not applicable to this submission"})
            else:
                entry.update({"status": "MISSING", "reason": "required artifact not supplied"})
            out.append(entry)
            continue
        serialised = value if isinstance(value, str) else json.dumps(value, sort_keys=True,
                                                                       default=str)
        if any(tok in serialised for tok in blocked_tokens):
            entry.update({"status": "REFUSED_RIGHTS",
                          "reason": "content includes text from a source whose export right is "
                                    "not granted; restricted text is never exported"})
            out.append(entry)
            continue
        entry.update({"status": "INCLUDED", "sha256": hashlib.sha256(
            serialised.encode("utf-8")).hexdigest(), "bytes": len(serialised.encode("utf-8"))})
        out.append(entry)
    return out


def manifest_complete(manifest: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    problems = [f"{m['key']}:{m['status']}" for m in manifest
                if m["status"] in ("MISSING", "REFUSED_RIGHTS")]
    return (not problems), problems


def manifest_view(manifest: list[dict[str, Any]]) -> dict[str, Any]:
    complete, problems = manifest_complete(manifest)
    counts: dict[str, int] = {}
    for m in manifest:
        counts[m["status"]] = counts.get(m["status"], 0) + 1
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, default=str).encode()).hexdigest()
    return {"artifact_count": len(manifest), "artifacts": manifest, "counts": counts,
            "complete": complete, "problems": problems, "manifest_hash": digest}


# --------------------------------------------------------------------------- service


def adaptation_view(row: models.ManuscriptAdaptation) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id, "source_version_id": row.source_version_id,
            "journal_id": row.journal_id, "venue_name": row.venue_name, "stage": row.stage,
            "status": row.status, "changes": row.changes, "word_count": row.word_count,
            "format_notes": row.format_notes, "body": row.body, "created_by": row.created_by,
            "approved_by": row.approved_by, "approved_by_kind": row.approved_by_kind,
            "approved_at": row.approved_at, "created_at": row.created_at}


def create_adaptation(session: Session, project_id: int, payload: dict[str, Any], *,
                      actor: str = "") -> models.ManuscriptAdaptation:
    if session.get(models.ResearchProject, project_id) is None:
        raise PublicationError(f"project {project_id} does not exist")
    stage = str(payload.get("stage") or "FINAL_VENUE").upper()
    if stage not in MANUSCRIPT_STAGES:
        raise PublicationError(f"stage must be one of {', '.join(MANUSCRIPT_STAGES)}")
    body = str(payload.get("body") or "")
    row = models.ManuscriptAdaptation(
        project_id=project_id, source_version_id=payload.get("source_version_id"),
        journal_id=payload.get("journal_id"),
        venue_name=str(payload.get("venue_name") or "")[:256], stage=stage, status="DRAFT",
        changes=list(payload.get("changes") or []), word_count=len(body.split()) if body else None,
        format_notes=str(payload.get("format_notes") or ""), body=body, created_by=actor[:120],
    )
    session.add(row)
    session.flush()
    return row


def approve_adaptation(session: Session, adaptation_id: int, *, actor: str, actor_kind: str
                       ) -> models.ManuscriptAdaptation:
    if str(actor_kind).upper() != "USER" or not str(actor).strip():
        raise ApprovalRequired("approving a venue adaptation needs a named human actor")
    row = session.get(models.ManuscriptAdaptation, adaptation_id)
    if row is None:
        raise PublicationError(f"adaptation {adaptation_id} does not exist")
    row.status = "APPROVED"
    row.approved_by = actor[:120]
    row.approved_by_kind = "USER"
    row.approved_at = utc_now()
    session.flush()
    return row


def reviewer_response_view(row: models.ReviewerResponse) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id,
            "manuscript_version_id": row.manuscript_version_id,
            "reviewer_source": row.reviewer_source, "reviewer_comment": row.reviewer_comment,
            "response_text": row.response_text, "linked_changes": row.linked_changes,
            "status": row.status, "created_by": row.created_by, "created_at": row.created_at}


def create_reviewer_response(session: Session, project_id: int, payload: dict[str, Any], *,
                             actor: str = "") -> models.ReviewerResponse:
    if session.get(models.ResearchProject, project_id) is None:
        raise PublicationError(f"project {project_id} does not exist")
    comment = str(payload.get("reviewer_comment") or "").strip()
    if not comment:
        raise PublicationError("reviewer_comment is required")
    row = models.ReviewerResponse(
        project_id=project_id, manuscript_version_id=payload.get("manuscript_version_id"),
        reviewer_source=str(payload.get("reviewer_source") or "")[:160],
        reviewer_comment=comment, response_text=str(payload.get("response_text") or ""),
        linked_changes=list(payload.get("linked_changes") or []),
        status=str(payload.get("status") or "DRAFT").upper()[:24], created_by=actor[:120],
    )
    session.add(row)
    session.flush()
    return row


def build_footnote_map(
    session: Session, project_id: int, notes: list[dict[str, Any]], *, actor: str = "",
    manuscript_version_id: int | None = None,
) -> models.FootnoteMap:
    """Validate and store a footnote map. Each note: marker, text, optional citation_key/source_id.

    A footnote map is a submitted artifact that asserts *which* recorded source stands behind each
    note, so an identifier it cannot resolve is an invented citation in a different costume. The key
    is therefore normalised and checked against this project's own claims and sources, a numeric
    `source_id` must be a source row in this project, and the two must agree when both are given.
    Notes the exporter marked as unresolved are recorded as unresolved rather than stored as if they
    cited something.
    """
    if session.get(models.ResearchProject, project_id) is None:
        raise PublicationError(f"project {project_id} does not exist")
    source_codes = {s.code: s.id for s in session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project_id))}
    claim_codes = {c.code for c in session.scalars(
        select(models.ExtractedClaim).where(models.ExtractedClaim.project_id == project_id))}
    clean: list[dict[str, Any]] = []
    seen: set[int] = set()
    for index, note in enumerate(notes, start=1):
        marker = int(note.get("marker") or index)
        if marker in seen:
            raise PublicationError(f"duplicate footnote marker {marker}")
        seen.add(marker)
        text = str(note.get("text") or "").strip()
        if not text:
            raise PublicationError(f"footnote {marker} has no text")
        key = _normalise_citation_key(note.get("citation_key"), marker)
        if key.startswith("SRC-") and key not in source_codes:
            raise PublicationError(
                f"footnote {marker} cites {key}, which is not a source in this project")
        if key.startswith("CLM-") and key not in claim_codes:
            raise PublicationError(
                f"footnote {marker} cites {key}, which is not a claim in this project")
        source_id = note.get("source_id")
        if source_id not in (None, ""):
            try:
                source_id = int(source_id)
            except (TypeError, ValueError):
                raise PublicationError(
                    f"footnote {marker}: source_id {source_id!r} is not a source row id") from None
            if source_id not in set(source_codes.values()):
                raise PublicationError(
                    f"footnote {marker} points at source id {source_id}, which is not a source in "
                    "this project — a footnote map may only link citations the project holds")
            if key.startswith("SRC-") and source_codes[key] != source_id:
                raise PublicationError(
                    f"footnote {marker} names {key} and source id {source_id}, which are two "
                    "different sources in this project")
        elif key.startswith("SRC-"):
            source_id = source_codes[key]
        unresolved = bool(note.get("unresolved", False)) or _reads_unresolved(text)
        clean.append({"marker": marker, "text": text, "citation_key": key,
                      "source_id": source_id, "unresolved": unresolved})
    clean.sort(key=lambda n: n["marker"])
    checksum = hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()
    row = models.FootnoteMap(project_id=project_id, manuscript_version_id=manuscript_version_id,
                             notes=clean, rendered_format="docx", checksum=checksum,
                             created_by=actor[:120])
    session.add(row)
    session.flush()
    return row


def _normalise_citation_key(raw: Any, marker: int) -> str:
    """A citation key must name a claim or a source; free text is not an identifier."""
    text = str(raw or "").strip()
    if not text:
        return ""
    code = textparse.normalize_claim_code(text) or textparse.normalize_source_code(text)
    if not code:
        raise PublicationError(
            f"footnote {marker}: citation_key {text!r} is neither a CLM- nor an SRC- code, so the "
            "map could not resolve it against the project's records")
    return code


def _reads_unresolved(text: str) -> bool:
    return "citation unresolved" in text or "no supporting source on record" in text


def footnote_view(row: models.FootnoteMap) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id,
            "manuscript_version_id": row.manuscript_version_id, "notes": row.notes,
            "rendered_format": row.rendered_format, "checksum": row.checksum,
            "created_by": row.created_by, "created_at": row.created_at,
            "unresolved_markers": [n["marker"] for n in row.notes if n.get("unresolved")]}


def footnotes_xml(notes: list[dict[str, Any]]) -> str:
    """WordprocessingML footnotes part (``word/footnotes.xml``) with real, editable footnotes.

    Two separator footnotes (ids -1 and 0) are required by the format; content footnotes follow
    with the marker as their w:id and are referenced from the document body by
    ``<w:footnoteReference w:id="N"/>``.
    """
    def _text(value: str) -> str:
        return escape(" ".join(str(value or "").split()))

    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">',
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>',
        '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r>'
        '<w:continuationSeparator/></w:r></w:p></w:footnote>',
    ]
    for note in sorted(notes, key=lambda n: int(n.get("marker", 0))):
        marker = int(note["marker"])
        parts.append(
            f'<w:footnote w:id="{marker}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>'
            '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>'
            f'<w:r><w:t xml:space="preserve"> {_text(note.get("text", ""))}</w:t></w:r></w:p></w:footnote>'
        )
    parts.append("</w:footnotes>")
    return "".join(parts)


def footnote_reference_xml(marker: int) -> str:
    return ('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
            f'<w:footnoteReference w:id="{int(marker)}"/></w:r>')


# --------------------------------------------------------------------------- packages


def package_view(row: models.SubmissionPackage) -> dict[str, Any]:
    return {"id": row.id, "package_code": row.package_code, "project_id": row.project_id,
            "manuscript_version_id": row.manuscript_version_id, "journal_id": row.journal_id,
            "status": row.status, "manifest": row.manifest,
            "manifest_summary": manifest_view(row.manifest or []),
            "manifest_hash": row.manifest_hash, "readiness_state": row.readiness_state,
            "approved_by": row.approved_by, "approved_by_kind": row.approved_by_kind,
            "approved_at": row.approved_at, "approval_note": row.approval_note,
            "created_by": row.created_by, "created_at": row.created_at,
            "submission": "never automated: no endpoint submits, emails or pays"}


def assemble_package(
    session: Session, project_id: int, payload: dict[str, Any], *, actor: str = ""
) -> models.SubmissionPackage:
    """Create or refresh a draft package. Refuses restricted text, records NOT_APPLICABLE reasons."""
    if session.get(models.ResearchProject, project_id) is None:
        raise PublicationError(f"project {project_id} does not exist")
    contents = dict(payload.get("contents") or {})
    from legalresearch.source_access import lifecycle as rights_lifecycle
    auto_tokens = rights_lifecycle.blocked_tokens_for_project(session, project_id)
    blocked = list(dict.fromkeys(
        [str(t) for t in (payload.get("rights_blocked_tokens") or []) if str(t)] + auto_tokens))
    passes = payload.get("review_passes") or []
    readiness = compute_readiness(passes)["state"] if passes else "NOT_READY"
    if payload.get("readiness_state"):
        requested = str(payload["readiness_state"]).upper()
        if requested not in READINESS_STATES or requested == "HUMAN_APPROVED_FINAL":
            raise PublicationError("readiness_state in an assembly call may only be a machine state")
        readiness = requested
    # Reviewer responses stored for the project can populate the conditional artifact.
    if "reviewer_response" not in contents:
        rows = session.scalars(select(models.ReviewerResponse).where(
            models.ReviewerResponse.project_id == project_id)).all()
        if rows:
            contents["reviewer_response"] = "\n\n".join(
                f"Q: {r.reviewer_comment}\nA: {r.response_text}" for r in rows)
    if "footnote_map" not in contents:
        fmap = session.scalar(select(models.FootnoteMap).where(
            models.FootnoteMap.project_id == project_id)
            .order_by(models.FootnoteMap.id.desc()))
        if fmap is not None:
            contents["footnote_map"] = fmap.notes
    manifest = build_manifest(contents, rights_blocked=blocked)
    safe_contents = {k: v for k, v in contents.items()
                     if k in ARTIFACT_KEYS and k != "package_manifest"
                     and not any(m["key"] == k and m["status"] == "REFUSED_RIGHTS"
                                 for m in manifest)}
    manifest = build_manifest({**contents, "package_manifest": {
        "note": "manifest is completed at the next assembly pass"}}, rights_blocked=blocked)
    summary = manifest_view(manifest)
    status = "READY_FOR_HUMAN_REVIEW" if summary["complete"] else "ASSEMBLY_INCOMPLETE"
    existing = None
    if payload.get("package_id"):
        existing = session.get(models.SubmissionPackage, int(payload["package_id"]))
        if existing is not None and existing.status == "HUMAN_APPROVED_FINAL":
            raise PublicationError("a final-approved package is immutable; create a new package")
    count = len(session.scalars(select(models.SubmissionPackage.id)).all())
    row = existing or models.SubmissionPackage(
        package_code=f"PKG-{count + 1:04d}", project_id=project_id, created_by=actor[:120])
    row.manuscript_version_id = payload.get("manuscript_version_id")
    row.journal_id = payload.get("journal_id")
    row.manifest = manifest
    row.manifest_hash = summary["manifest_hash"]
    row.readiness_state = readiness
    row.status = status
    row.contents = safe_contents
    session.add(row)
    session.flush()
    return row


def approve_package(session: Session, package_id: int, *, actor: str, actor_kind: str,
                    confirm_code: str, note: str = "") -> models.SubmissionPackage:
    """Human final approval. Refuses machine actors, incomplete packages and unsupported readiness."""
    if str(actor_kind).upper() != "USER" or not str(actor).strip():
        raise ApprovalRequired("human final approval needs a named person; a machine cannot sign it")
    row = session.get(models.SubmissionPackage, package_id)
    if row is None:
        raise PublicationError(f"package {package_id} does not exist")
    if row.status == "HUMAN_APPROVED_FINAL":
        return row
    if str(confirm_code or "").strip() != row.package_code:
        raise PublicationError("confirm_code must repeat the package code")
    from legalresearch.manuscript import rights_refresh
    rights_refresh.refresh_project_packages(session, row.project_id)
    session.flush()
    if row.status == "INVALIDATED_RIGHTS":
        raise PublicationError(
            "package rights were invalidated by a later SARRE restriction change; "
            "it cannot be approved")
    complete, problems = manifest_complete(row.manifest or [])
    if not complete:
        raise PublicationError(f"package is incomplete: {', '.join(problems)}")
    if row.readiness_state != "SUBMISSION_READY_RECOMMENDED":
        raise PublicationError(
            f"package readiness is {row.readiness_state}; only SUBMISSION_READY_RECOMMENDED can "
            "be approved as final")
    row.status = "HUMAN_APPROVED_FINAL"
    row.readiness_state = "HUMAN_APPROVED_FINAL"
    row.approved_by = actor[:120]
    row.approved_by_kind = "USER"
    row.approved_at = utc_now()
    row.approval_note = note[:2000]
    session.flush()
    return row
