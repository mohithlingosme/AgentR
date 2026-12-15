"""Legal research views: authorities, provisions, case law, treatment, comparators.

Every endpoint here projects the service-layer matrices, which already carry the honesty
fields — this module adds no inference of its own:

* ``binding_weight`` and ``legal_status`` come from the stored authority row, and
  ``may_be_cited_as_binding`` is ``False`` for anything unconfirmed
  (``legal.statutes.unconfirmed_authorities``);
* a case whose text was never read reports ``ratio_decidendi = "NOT_ANALYSED"`` rather than a
  paraphrase the platform did not earn;
* comparative rows always say ``binding_in_india: False``;
* provisions expose the *captured* text plus its locator, and the provenance enum that says
  whether the text came from an official source or from a researcher upload.

A human may record a legal-status or weight decision; that is an audited annotation, never a
silent re-classification of what is binding.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import (
    AuthorityWeight, JudicialTreatment, LegalStatus, ProvenanceKind, VerificationStatus,
)
from legalresearch.legal import cases as case_service
from legalresearch.legal import comparative as comparative_service
from legalresearch.legal import statutes as statute_service
from legalresearch.services import documents as document_service
from legalresearch.services import projects as project_service

router = APIRouter(tags=["legal"])


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def authority_row(a: models.LegalAuthority, provision_count: int = -1) -> dict:
    return {
        "id": a.id,
        "code": a.code,
        "source_id": a.source_id,
        "citation": a.short_citation or a.full_citation,
        "full_citation": a.full_citation,
        "jurisdiction": a.jurisdiction,
        "issuer": a.issuer,
        "instrument_year": a.instrument_year,
        "act_no": a.act_no,
        "kind": str(a.source.kind if a.source else "") or "",
        "source_type": str(a.source.source_type if a.source else "") or "",
        "is_primary": bool(a.is_primary),
        "is_voluntary_guidance": bool(a.is_voluntary_guidance),
        "binding_weight": str(a.binding_weight or ""),
        "legal_status": str(a.legal_status or ""),
        "enacted_on": _iso(a.enacted_on),
        "notified_on": _iso(a.notified_on),
        "commencement_date": _iso(a.commencement_date),
        "effective_from": _iso(a.effective_from),
        "repealed_on": _iso(a.repealed_on),
        "commencement_note": a.commencement_note,
        "version_note": a.version_note,
        "official_url": a.official_url,
        "source_url": (a.source.landing_url or a.source.url) if a.source else "",
        "gazette_ref": a.gazette_ref,
        "proposition_supported": a.proposition_supported,
        "interpretation_notes": a.interpretation_notes,
        "subsequent_treatment": a.subsequent_treatment,
        "disputed_interpretation": bool(a.disputed_interpretation),
        "disputed_note": a.disputed_note,
        "conflict_ids": list(a.conflicting_authority_ids or []),
        "verification_status": str(a.verification_status or ""),
        "verified_by": a.verified_by,
        "verification_basis": a.verification_basis,
        "may_be_cited_as_binding": (
            bool(a.is_primary) and not bool(a.is_voluntary_guidance)
            and str(a.verification_status) == VerificationStatus.VERIFIED.value
            and str(a.legal_status) in (LegalStatus.IN_FORCE.value, LegalStatus.AMENDED.value)),
        "is_sample_data": bool(a.is_sample_data),
        "notes": a.notes,
    }


def provision_row(p: models.StatutoryProvision, *, with_text: bool = True) -> dict:
    row = {
        "id": p.id,
        "authority_id": p.authority_id,
        "provision_ref": p.provision_ref,
        "heading": p.heading,
        "locator": p.locator or (f"section {p.provision_ref}" if p.provision_ref else ""),
        "page": p.page,
        "paragraph_no": p.paragraph_no,
        "url": p.url,
        "is_current": bool(p.is_current),
        "repealed": bool(p.repealed),
        "replaced_by": p.replaced_by,
        "equivalent_provision": p.equivalent_provision,
        "amendment_note": p.amendment_note,
        "interpretation": p.interpretation,
        "provenance": str(p.provenance or ""),
        "machine_derived": str(p.provenance or "") in (ProvenanceKind.AI_EXTRACTION.value,
                                                      ProvenanceKind.AI_INFERENCE.value),
        "verification_status": str(p.verification_status or ""),
        "text_captured": bool((p.text or "").strip()),
        "char_count": len(p.text or ""),
        "is_sample_data": bool(p.is_sample_data),
    }
    if with_text:
        row["text"] = p.text
    return row


def case_row(case: models.Case, authority: models.LegalAuthority | None) -> dict:
    text_read = bool((case.ratio_decidendi or "").strip())
    return {
        "id": case.id,
        "authority_id": case.authority_id,
        "code": authority.code if authority else "",
        "case_name": case.case_name,
        "neutral_citation": case.neutral_citation,
        "indian_citations": list(case.indian_citations or []),
        "docket_no": case.docket_no,
        "court": case.court,
        "court_level": case.court_level,
        "bench_strength": case.bench_strength,
        "judges": list(case.judges or []),
        "decided_on": _iso(case.decided_on),
        "appeal_from": case.appeal_from,
        "issues": deps.redact(list(case.issues or [])),
        "facts_summary": case.facts_summary,
        "arguments_summary": case.arguments_summary,
        "ratio_decidendi": case.ratio_decidendi or "NOT_ANALYSED",
        "ratio_analysed": text_read,
        "obiter_dicta": deps.redact(list(case.obiter_dicta or [])),
        "holdings": deps.redact(list(case.holdings or [])),
        "outcome": case.outcome,
        "statutes_considered": list(case.statutes_considered or []),
        "provisions_discussed": list(case.provisions_discussed or []),
        "key_paragraphs": deps.redact(list(case.key_paragraphs or [])),
        "judicial_treatment": str(case.judicial_treatment or ""),
        "followed_by": list(case.followed_by or []),
        "distinguished_by": list(case.distinguished_by or []),
        "overruled_by": list(case.overruled_by or []),
        "treated_as_good_law": case.treated_as_good_law,
        "conflict_candidates": deps.redact(list(case.conflict_candidates or [])),
        "conflict_note": case.conflict_note,
        "binding_weight": str(case.binding_weight or ""),
        "hierarchy_rank": case_service.hierarchy(case.court)[2] if case.court else None,
        "analysis_provenance": deps.redact(dict(case.analysis_provenance or {})),
        "verification_status": str(case.verification_status or ""),
        "verified_by": case.verified_by,
        "authority_verification_status": str(authority.verification_status or "") if authority else "",
        "source_url": (authority.source.landing_url or authority.source.url)
        if (authority and authority.source) else "",
        "full_text_available": bool(authority and authority.source and any(
            d.extraction_status in statute_service.CAPTURED_STATES
            for d in (authority.source.documents or []))),
        "is_sample_data": bool(case.is_sample_data),
        "notes": case.notes,
    }


def comparative_row(row: models.ComparativeAnalysis) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "jurisdiction": row.jurisdiction,
        "instrument": row.instrument,
        "authority_id": row.authority_id,
        "research_question_code": row.research_question_code,
        "topic": row.topic,
        "selection_rationale": row.selection_rationale,
        "functional_equivalent": row.functional_equivalent,
        "summary": row.summary,
        "legal_principles": deps.redact(list(row.legal_principles or [])),
        "institutional_structure": row.institutional_structure,
        "enforceability": row.enforceability,
        "remedies": row.remedies,
        "divergences": deps.redact(list(row.divergences or [])),
        "convergences": deps.redact(list(row.convergences or [])),
        "transferability_score": float(row.transferability_score or 0),
        "transferability_rationale": row.transferability_rationale,
        "transplant_risks": row.transplant_risks,
        "caveats": row.caveats,
        "superficial_check": deps.redact(dict(row.superficial_check or {})),
        "official_url": (row.authority.official_url if row.authority else "") or
                        ((row.authority.source.landing_url or row.authority.source.url)
                         if (row.authority and row.authority.source) else ""),
        "verification_status": str(row.verification_status or ""),
        "binding_in_india": False,
        "is_sample_data": bool(row.is_sample_data),
        "notes": row.notes,
    }


def _case_ref_of(case: models.Case) -> str:
    """Same reference the case matrix uses, so rows from both views line up."""
    authority = case.authority
    return authority.code if authority else (case.case_name or f"case {case.id}")


def _authority_by_code(session: Session, project_id: int, code: str) -> models.LegalAuthority | None:
    if str(code).isdigit():
        row = session.get(models.LegalAuthority, int(code))
        if row and row.project_id == project_id:
            return row
    return session.scalar(select(models.LegalAuthority).where(
        models.LegalAuthority.project_id == project_id,
        models.LegalAuthority.code == str(code)))


# ------------------------------------------------------------- authorities


@router.get("/projects/{ident}/legal/authorities", summary="Legal status / binding weight matrix")
def authorities(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    verified_only: bool = Query(default=False),
) -> dict:
    """``statutes.authority_matrix`` — one row per authority with its text/verification state."""
    rows = statute_service.authority_matrix(session, project.id, verified_only=verified_only)
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "legal_statuses": LegalStatus.values(), "binding_weights": AuthorityWeight.values(),
        "note": "voluntary guidance and unverified instruments are marked; they cannot carry a "
                "binding proposition however useful they are",
        "authorities": rows,
    }


@router.get("/projects/{ident}/legal/authorities/{code}", summary="One authority with its provisions")
def authority_detail(
    code: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    max_provision_chars: int = Query(default=4000, ge=0, le=20000),
) -> dict:
    authority = deps.row_or_404(_authority_by_code(session, project.id, code), "authority", code)
    provisions = list(session.scalars(
        select(models.StatutoryProvision)
        .where(models.StatutoryProvision.authority_id == authority.id)
        .order_by(models.StatutoryProvision.id)
    ).all())
    row = authority_row(authority)
    row["source"] = {
        "code": authority.source.code, "provider": authority.source.provider,
        "full_text_status": authority.source.full_text_status,
        "verification_status": str(authority.source.verification_status or ""),
        "url": authority.source.landing_url or authority.source.url,
    } if authority.source else None
    row["provisions"] = [{**provision_row(p, with_text=False),
                          "text": (p.text or "")[:max_provision_chars]} for p in provisions]
    row["case"] = case_row(authority.case, authority) if authority.case else None
    return {"status": "ok", "project": project.code, "authority": row}


@router.get("/projects/{ident}/legal/provisions", summary="Captured provision text with locators")
def provisions(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    ref: str | None = Query(default=None, max_length=96),
    authority_code: str | None = Query(default=None, max_length=32),
    with_text: bool = Query(default=True),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    stmt = (select(models.StatutoryProvision, models.LegalAuthority)
            .join(models.LegalAuthority, models.LegalAuthority.id ==
                  models.StatutoryProvision.authority_id)
            .where(models.LegalAuthority.project_id == project.id)
            .order_by(models.LegalAuthority.code, models.StatutoryProvision.id))
    if ref:
        stmt = stmt.where(models.StatutoryProvision.provision_ref == ref.strip())
    if authority_code:
        stmt = stmt.where(models.LegalAuthority.code == authority_code.strip())
    pairs = list(session.execute(stmt.limit(limit)).all())
    return {
        "status": "ok", "project": project.code, "count": len(pairs),
        "note": "provision text is stored as captured; a section number is only present when it "
                "appears literally in the retrieved text",
        "provisions": [{**provision_row(p, with_text=with_text),
                        "authority_code": a.code, "citation": a.short_citation or a.full_citation,
                        "legal_status": str(a.legal_status or ""),
                        "binding_weight": str(a.binding_weight or "")} for p, a in pairs],
    }


class StatusNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=2)
    note: str = Field(min_length=5)
    legal_status: str | None = None
    binding_weight: str | None = None
    commencement_date: str | None = None
    official_url: str | None = None
    disputed_interpretation: bool | None = None


@router.post("/projects/{ident}/legal/authorities/{code}/note",
            summary="Record a human status/weight decision against an authority")
def annotate_authority(
    code: str,
    body: StatusNote,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Annotation only. It cannot mark an authority verified — that is ``/evidence`` territory."""
    authority = deps.row_or_404(_authority_by_code(session, project.id, code), "authority", code)
    actor, actor_kind = deps.human_signature(body.actor, request)
    before: dict[str, Any] = {"legal_status": str(authority.legal_status),
                              "binding_weight": str(authority.binding_weight),
                              "disputed_interpretation": bool(authority.disputed_interpretation)}
    changed: dict[str, Any] = {}
    if body.legal_status:
        member = deps.coerce_or_400(body.legal_status, LegalStatus, "legal_status")
        authority.legal_status = member
        changed["legal_status"] = str(member)
    if body.binding_weight:
        member = deps.coerce_or_400(body.binding_weight, AuthorityWeight, "binding_weight")
        authority.binding_weight = member
        changed["binding_weight"] = str(member)
    if body.commencement_date:
        try:
            from datetime import date as _date

            authority.commencement_date = _date.fromisoformat(body.commencement_date)
            changed["commencement_date"] = body.commencement_date
        except ValueError:
            return deps.refuse(400, "bad_date", "commencement_date must be ISO (YYYY-MM-DD)")
    if body.official_url:
        if not body.official_url.lower().startswith(("http://", "https://")):
            return deps.refuse(400, "bad_url", "official_url must be an http(s) URL")
        authority.official_url = body.official_url.strip()[:2000]
        changed["official_url"] = authority.official_url
    if body.disputed_interpretation is not None:
        authority.disputed_interpretation = bool(body.disputed_interpretation)
        changed["disputed_interpretation"] = authority.disputed_interpretation
    authority.notes = (str(authority.notes or "") + ("\n" if authority.notes else "")
                       + f"[{actor}] {body.note.strip()}")[:4000]
    session.flush()
    project_service.audit(session, project.id, "api.authority_annotated", "legal_authority",
                         authority.id, before=before, after=changed,
                         note=body.note.strip()[:500], actor=actor, actor_kind=actor_kind)
    return {"status": "recorded", "changed": sorted(changed), "actor": actor,
            "actor_kind": actor_kind, "authority": authority_row(authority),
            "note": "a status note is a documented human judgement; verification_status is "
                    "unchanged by this endpoint"}


# ---------------------------------------------------------------- case law


@router.get("/projects/{ident}/legal/cases", summary="Case law rows with verification and source URL")
def case_matrix(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = case_service.matrix(session, project.id)
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "note": "ratio is reported as NOT_ANALYSED when the judgment text was never read; "
                "holdings are only what the captured text supports",
        "cases": rows,
    }


@router.get("/projects/{ident}/legal/cases/{code}/text", summary="Captured judgment text")
def case_text(
    code: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    max_chars: int = Query(default=20000, ge=0, le=200000),
) -> dict:
    authority = deps.row_or_404(_authority_by_code(session, project.id, code), "authority", code)
    if authority.case is None:
        return deps.refuse(409, "not_a_case", f"{authority.code} has no case record attached")
    source_id = authority.source_id
    text = case_service.captured_text(session, source_id) or ""
    return {"status": "ok", "project": project.code, "code": authority.code,
            "case_name": authority.case.case_name, "chars": len(text),
            "text": text[:max_chars],
            "note": "this is the text the platform captured, with its locators; nothing here is "
                    "a paraphrase of a judgment it could not read"}


@router.get("/projects/{ident}/legal/treatment", summary="Judicial treatment matrix")
def treatment_matrix(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Court hierarchy plus how each recorded authority has been treated since."""
    rows = case_service.matrix(session, project.id)
    stored = list(session.scalars(
        select(models.Case).where(models.Case.project_id == project.id).order_by(models.Case.id)
    ).all())
    by_ref = {_case_ref_of(c): c for c in stored}
    tally: dict[str, int] = {}
    for row in rows:
        key = str(row.get("judicial_treatment") or "UNKNOWN")
        tally[key] = tally.get(key, 0) + 1
    hierarchies = sorted({str(r.get("court") or "") for r in rows if r.get("court")})
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "treatments": JudicialTreatment.values(),
        "treatment_tally": tally,
        "court_hierarchy": {c: {"level": case_service.hierarchy(c)[0],
                               "weight": str(case_service.hierarchy(c)[1]),
                               "rank": case_service.hierarchy(c)[2]} for c in hierarchies},
        "cases": [{**{k: r.get(k) for k in (
                       "code", "case_name", "court", "bench_strength", "decided_on",
                       "judicial_treatment", "binding_weight", "verification_status",
                       "source_url", "analysis_source")},
                   "followed_by": list(getattr(by_ref.get(str(r.get("code"))), "followed_by", []) or []),
                   "distinguished_by": list(getattr(by_ref.get(str(r.get("code"))),
                                                    "distinguished_by", []) or []),
                   "overruled_by": list(getattr(by_ref.get(str(r.get("code"))), "overruled_by", []) or []),
                   "treated_as_good_law": getattr(by_ref.get(str(r.get("code"))),
                                                  "treated_as_good_law", None)}
                  for r in rows],
        "note": "treatment lists are what this project has recorded; an empty list means no "
                "later treatment was captured here, not that none exists",
    }


@router.get("/projects/{ident}/legal/conflicts", summary="Authority conflicts and disputed readings")
def conflicts(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    return {
        "status": "ok", "project": project.code,
        "statutory_conflicts": statute_service.find_conflicts(session, project.id),
        "disputed_authorities": statute_service.disputed_authorities(session, project.id),
        "case_conflicts": case_service.conflict_report(session, project.id),
        "note": "a conflict is reported, not resolved: settling one is the "
                "DISPUTED_INTERPRETATION_SETTLED human gate",
    }


# ------------------------------------------------------------- comparators


@router.get("/projects/{ident}/legal/comparative", summary="Comparative-analysis rows")
def comparative_matrix(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = comparative_service.matrix(session, project.id)
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "note": "every comparator row states its selection rationale and its transplant risks; "
                "foreign material is persuasive, never binding in India",
        "analyses": rows,
    }


@router.get("/projects/{ident}/legal/comparative/depth", summary="Depth audit of each comparison")
def comparative_depth(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = comparative_service.depth_check(session, project.id)
    return {"status": "ok", "project": project.code, "count": len(rows), "depth": rows,
            "note": "a superficial comparison is flagged as superficial rather than rounded up"}


# ------------------------------------------------------------- unconfirmed


@router.get("/legal/unconfirmed", summary="Authorities that may not be cited as binding yet")
def unconfirmed(
    request: Request,
    session: Session = Depends(deps.db_session),
    project: str = Query(min_length=1, description="project code or id"),
) -> dict:
    """``statutes.unconfirmed_authorities`` plus the reason list per row."""
    resolved = deps.project_by_ident(session, project)
    deps.stamp_project(request, resolved.id)
    rows = statute_service.unconfirmed_authorities(session, resolved.id)
    return {
        "status": "ok", "project": resolved.code, "count": len(rows),
        "note": "may_be_cited_as_binding is False by construction: the platform reports what it "
                "could not confirm instead of quietly promoting the record",
        "unconfirmed": rows,
    }


@router.get("/projects/{ident}/legal/provision-text", summary="One provision's stored text by ref")
def provision_text(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    authority_code: str = Query(min_length=1, max_length=32),
    ref: str = Query(min_length=1, max_length=96),
) -> dict:
    authority = deps.row_or_404(_authority_by_code(session, project.id, authority_code),
                                "authority", authority_code)
    text = statute_service.provision_text(session, authority.id, ref.strip())
    return {"status": "ok", "project": project.code, "authority": authority.code,
            "provision_ref": ref.strip(), "found": bool(text),
            "text": text, "locator": f"{authority.short_citation} s {ref.strip()}",
            "official_url": authority.official_url,
            "note": "empty text means the provision was never captured — it does not mean the "
                    "provision says nothing"}


@router.get("/projects/{ident}/legal/documents", summary="Legal texts on file and what needs attention")
def legal_documents(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    return {"status": "ok", "project": project.code,
            "document_stats": document_service.document_stats(session, project.id),
            "needs_attention": document_service.needs_attention(session, project.id)}
