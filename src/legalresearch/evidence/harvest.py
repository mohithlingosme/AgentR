"""Machine extraction of ledger claims from material this platform actually holds.

Four paths, each with its own honesty rule:

  * **provisions** already recorded from an official source → evidence is `OFFICIAL_TEXT`
    and carries the section locator;
  * **sentences inside captured full text** → evidence is `AI_EXTRACTION` with the sentence
    quoted verbatim plus the chunk locator, so a human can re-read the paragraph;
  * **analysis fields on an `AcademicPaper`** (findings, gap, limitations written by an agent)
    → evidence states which field it came from and deliberately has *no* pinpoint, because a
    field summary is not a located passage;
  * **case holdings** written by `CaseLawAnalyst` from judgment text → same treatment.

Nothing here verifies anything. `ledger.create_claim` opens every claim as NOT_VERIFIED and
only a named human action in `legalresearch.evidence.ledger` can raise it. Extraction rules are
deterministic phrase matching, not a model, so the output is reproducible and auditable; the
rule that fired is stored on each claim.
"""
from __future__ import annotations

import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ProvenanceKind, SourceKind
from legalresearch.domain.normalise import clean_ws
from legalresearch.domain.timeutils import utc_now
from legalresearch.evidence import ledger

log = logging.getLogger(__name__)

AGENT = "literature_agent"

# (regex, claim_type, importance) — a sentence only becomes a claim if one of these fires.
SIGNALS: tuple[tuple[str, str, str], ...] = (
    (r"\b(?:we|this paper|the paper|the article|this article|the author|the authors)\s+"
     r"(?:argue|contend|maintain|submit|posit|advance the view)\b",
     "scholarly_claim", "SUPPORTING"),
    (r"\b(?:we|this study|the study|this paper|the research|our analysis)\s+"
     r"(?:find|found|show|shows|demonstrate|conclude|concluded|observe)\b",
     "empirical_finding", "CORE"),
    (r"\b(?:the court|the bench|the judgment|this court)\b[^.]{0,120}\b"
     r"(?:held|holds|observed|struck down|upheld|set aside|declined)\b",
     "holding_summary", "CORE"),
    (r"\b(?:it is|was) held\b", "holding_summary", "CORE"),
    (r"\b(?:this paper|the paper|this article|we)\s+(?:propose|proposes|advance|develop|introduce)\b",
     "proposal", "SUPPORTING"),
    (r"\b(?:research gap|remains under[- ]explor|little (?:attention|scholarly)|scarce literature|"
     r"no systematic (?:study|analysis)|has not (?:been )?(?:examined|studied|analysed))\b",
     "gap_statement", "CORE"),
    (r"\b(?:by contrast|unlike|whereas|in the (?:European Union|United Kingdom|United States|"
     r"EU|UK|US|Germany|Singapore|Australia|Canada))\b[^.]{0,200}\b(?:requir|provid|permit|prohibit)\b",
     "comparative_claim", "SUPPORTING"),
    (r"\b(?:section|article|rule)\s+\d+[A-Za-z]?\b[^.]{0,160}\b(?:require|prohibit|permit|mandate|provide)\b",
     "statutory_proposition", "CORE"),
)
_SIGNALS = [(re.compile(p, re.I), t, imp) for p, t, imp in SIGNALS]

_SENT_SPLIT = re.compile(r"(?<=[.!?\u201D])\s+(?=[\u201C\"(A-Z0-9])")
_EDGE = " \t-\u2013\u2014\u201c\u201d\"'`()[]{};,:"
_NOISE = re.compile(r"https?://|doi\.org|\[[A-Z]{2,10}|\bReferences?\b\s*$|^\s*[\d.]+\s*$", re.I)

MIN_CHARS = 72
MAX_CHARS = 340
MIN_WORDS = 12


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", clean_ws(text).lower())[:180]


def _existing_keys(session: Session, project_id: int) -> set[str]:
    rows = session.scalars(
        select(models.ExtractedClaim.claim_text).where(models.ExtractedClaim.project_id == project_id)
    ).all()
    return {_key(r) for r in rows}


def _sentences(text: str) -> list[str]:
    out = []
    for raw in _SENT_SPLIT.split(clean_ws(text)):
        s = clean_ws(raw).strip(_EDGE)
        if not s or len(s) < MIN_CHARS or len(s) > MAX_CHARS:
            continue
        if len(s.split()) < MIN_WORDS:
            continue
        if _NOISE.search(s):
            continue
        if s.count("%") > 2:  # numeric tables are not propositions
            continue
        out.append(s)
    return out


def _match(sentence: str):
    for rx, claim_type, importance in _SIGNALS:
        if rx.search(sentence):
            return claim_type, importance
    return "", ""


def _paper_rows(session: Session, project_id: int, decisions: tuple[str, ...]):
    return session.execute(
        select(models.ResearchSource, models.AcademicPaper)
        .join(models.AcademicPaper, models.AcademicPaper.source_id == models.ResearchSource.id)
        .where(models.ResearchSource.project_id == project_id,
               models.AcademicPaper.screening_decision.in_(decisions))
        .order_by(models.ResearchSource.relevance_score.desc(), models.ResearchSource.id)
    ).all()


def _chunks_for(session: Session, source_id: int) -> list[models.DocumentChunk]:
    chunks = session.scalars(
        select(models.DocumentChunk).where(models.DocumentChunk.source_id == source_id)
        .order_by(models.DocumentChunk.ordinal)
    ).all()
    if chunks:
        return list(chunks)
    docs = session.scalars(
        select(models.Document).where(
            models.Document.source_id == source_id,
            models.Document.extraction_status.in_(["EXTRACTED", "EXTRACTED_PARTIAL"]),
        )
    ).all()
    out: list[models.DocumentChunk] = []
    for doc in docs:
        out.extend(session.scalars(
            select(models.DocumentChunk).where(models.DocumentChunk.document_id == doc.id)
            .order_by(models.DocumentChunk.ordinal)
        ).all())
    return out


def harvest_text_claims(session: Session, project_id: int, *, limit: int = 30,
                        max_per_source: int = 3, decisions: tuple[str, ...] = ("INCLUDE", "REVIEW"),
                        seen: set[str] | None = None) -> dict:
    """Claims from argumentative sentences in text this platform actually downloaded."""
    taken = seen if seen is not None else _existing_keys(session, project_id)
    created = skipped_no_text = skipped_dup = 0
    per_source: dict[int, int] = {}
    for source, _paper in _paper_rows(session, project_id, decisions):
        if created >= limit:
            break
        if per_source.get(source.id, 0) >= max_per_source:
            continue
        chunks = _chunks_for(session, source.id)
        if not chunks:
            skipped_no_text += 1
            continue
        for chunk in chunks:
            if created >= limit or per_source.get(source.id, 0) >= max_per_source:
                break
            for sentence in _sentences(chunk.text):
                claim_type, importance = _match(sentence)
                if not claim_type:
                    continue
                k = _key(sentence)
                if k in taken:
                    skipped_dup += 1
                    continue
                taken.add(k)
                claim = ledger.create_claim(
                    session, project_id, sentence,
                    claim_type=claim_type,
                    expected_source_kind=source.kind,
                    jurisdiction=source.jurisdiction or "",
                    importance=importance,
                    created_by=AGENT,
                    provenance=ProvenanceKind.AI_EXTRACTION,
                    is_sample_data=bool(source.is_sample_data),
                    notes=(f"machine-extracted from the captured text of {source.code}; "
                           f"rule: {claim_type}. The platform did not confirm the author "
                           "intended this sentence as the paper's central claim."),
                )
                ledger.attach_evidence(
                    session, claim.id, source.id,
                    relation="SUPPORTS",
                    pinpoint=chunk.locator or (f"p. {chunk.page}" if chunk.page else ""),
                    quote_text=sentence,
                    quote_provenance=ProvenanceKind.AI_EXTRACTION,
                    page=chunk.page,
                    section_ref=chunk.section or chunk.heading or "",
                    confidence=0.55,
                    added_by=AGENT,
                    is_sample_data=bool(source.is_sample_data),
                    note="verbatim sentence from the stored chunk; locator points at the passage",
                )
                created += 1
                per_source[source.id] = per_source.get(source.id, 0) + 1
                if created >= limit or per_source[source.id] >= max_per_source:
                    break
    return {"path": "full_text", "created": created,
            "sources_without_captured_text": skipped_no_text,
            "duplicate_sentences": skipped_dup}


def harvest_paper_field_claims(session: Session, project_id: int, *, limit: int = 25,
                               decisions: tuple[str, ...] = ("INCLUDE", "REVIEW"),
                               seen: set[str] | None = None) -> dict:
    """Claims from the analysis fields already stored on paper rows.

    These are summaries written by an agent or entered by the researcher, so the evidence
    carries no pinpoint and the claim stays unverifiable until a human locates the passage.
    """
    taken = seen if seen is not None else _existing_keys(session, project_id)
    created = 0
    fields = (("findings", "empirical_finding", "CORE"),
              ("contribution_summary", "scholarly_claim", "CORE"),
              ("research_gap_stated", "gap_statement", "CORE"),
              ("limitations", "limitation", "SUPPORTING"))
    for source, paper in _paper_rows(session, project_id, decisions):
        if created >= limit:
            break
        for attr, claim_type, importance in fields:
            text = clean_ws(getattr(paper, attr, "") or "")
            if len(text) < 40:
                continue
            sentence = next(iter(_sentences(text)), text[:MAX_CHARS])
            k = _key(sentence)
            if k in taken or created >= limit:
                continue
            taken.add(k)
            claim = ledger.create_claim(
                session, project_id, sentence,
                claim_type=claim_type,
                expected_source_kind=source.kind,
                jurisdiction=source.jurisdiction or "",
                importance=importance,
                created_by=AGENT,
                provenance=ProvenanceKind.AI_EXTRACTION,
                is_sample_data=bool(source.is_sample_data),
                notes=(f"taken from the 'paper.{attr}' field, which is machine-derived unless the "
                       "researcher edited it. Not a located passage in the paper."),
            )
            ledger.attach_evidence(
                session, claim.id, source.id,
                relation="SUPPORTS", quote_text=sentence,
                quote_provenance=ProvenanceKind.AI_EXTRACTION,
                confidence=0.45, added_by=AGENT, is_sample_data=bool(source.is_sample_data),
                note=f"field paper.{attr}; no pinpoint because the field is a summary, not a quotation",
            )
            created += 1
        for arg in list(paper.main_arguments or [])[:2]:
            text = clean_ws(arg.get("statement", "") if isinstance(arg, dict) else str(arg))
            if len(text) < 40:
                continue
            k = _key(text)
            if k in taken or created >= limit:
                continue
            taken.add(k)
            claim = ledger.create_claim(
                session, project_id, text[:MAX_CHARS],
                claim_type="scholarly_claim", expected_source_kind=source.kind,
                jurisdiction=source.jurisdiction or "", importance="SUPPORTING",
                created_by=AGENT, provenance=ProvenanceKind.AI_EXTRACTION,
                is_sample_data=bool(source.is_sample_data),
                notes="listed under paper.main_arguments; attribution to the author is unconfirmed",
            )
            ledger.attach_evidence(
                session, claim.id, source.id, relation="CONTEXTUALISES",
                quote_text=text[:MAX_CHARS], quote_provenance=ProvenanceKind.AI_EXTRACTION,
                confidence=0.4, added_by=AGENT, is_sample_data=bool(source.is_sample_data),
                note="argument list entry, not a quotation from the text",
            )
            created += 1
    return {"path": "paper_fields", "created": created}


def harvest_provision_claims(session: Session, project_id: int, *, limit: int = 40,
                             seen: set[str] | None = None) -> dict:
    """Claims that an official instrument says what its recorded text says it says."""
    taken = seen if seen is not None else _existing_keys(session, project_id)
    created = 0
    authorities = session.scalars(
        select(models.LegalAuthority).where(models.LegalAuthority.project_id == project_id)
        .order_by(models.LegalAuthority.id)
    ).all()
    for authority in authorities:
        if created >= limit:
            break
        source = authority.source
        if source is None:
            continue
        for prov in list(authority.provisions or []):
            text = clean_ws(prov.text or "")
            if len(text) < 40:
                continue
            sentence = next(iter(_sentences(text)), text[:MAX_CHARS])
            ref = clean_ws(prov.provision_ref or "provision")
            citation = clean_ws(authority.short_citation or authority.full_citation or source.title)
            statement = f"{citation}, {ref}: {sentence}"
            k = _key(statement)
            if k in taken or created >= limit:
                continue
            taken.add(k)
            claim = ledger.create_claim(
                session, project_id, statement[:1500],
                claim_type="statutory_proposition",
                expected_source_kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                jurisdiction=authority.jurisdiction or "India",
                statute_ref=citation, importance="CORE",
                created_by=AGENT,
                provenance=ProvenanceKind.OFFICIAL_TEXT if prov.provenance == ProvenanceKind.OFFICIAL_TEXT
                else ProvenanceKind.AI_EXTRACTION,
                is_sample_data=bool(authority.is_sample_data or source.is_sample_data),
                notes=(f"provision text as recorded from {source.provider}; "
                       f"authority legal status at extraction: {authority.legal_status.value}. "
                       "Amendment and commencement position must be checked by the researcher."),
            )
            ledger.attach_evidence(
                session, claim.id, source.id,
                relation="SUPPORTS",
                pinpoint=prov.locator or ref,
                quote_text=sentence,
                quote_provenance=prov.provenance or ProvenanceKind.OFFICIAL_TEXT,
                page=prov.page, paragraph=prov.paragraph_no, section_ref=ref,
                confidence=0.6 if prov.provenance == ProvenanceKind.OFFICIAL_TEXT else 0.45,
                added_by=AGENT, is_sample_data=bool(source.is_sample_data),
                note="quoted from the provision text stored against this authority",
            )
            created += 1
    return {"path": "provisions", "created": created}


def harvest_case_claims(session: Session, project_id: int, *, limit: int = 25,
                        seen: set[str] | None = None) -> dict:
    """Claims from case analyses that an agent filled from captured judgment text."""
    taken = seen if seen is not None else _existing_keys(session, project_id)
    created = 0
    cases = session.scalars(
        select(models.Case).where(models.Case.project_id == project_id).order_by(models.Case.id)
    ).all()
    for case in cases:
        if created >= limit:
            break
        authority = case.authority
        source = authority.source if authority else None
        if source is None:
            continue
        citation = clean_ws(case.neutral_citation or case.case_name or source.title)
        candidates: list[tuple[str, str]] = []
        ratio = clean_ws(case.ratio_decidendi or "")
        if ratio and ratio.upper() != "NOT_ANALYSED":
            candidates.append((ratio, "ratio_decidendi"))
        for h in list(case.holdings or [])[:4]:
            text = clean_ws(h.get("statement", "") if isinstance(h, dict) else str(h))
            if len(text) >= 40:
                candidates.append((text, "holding"))
        for text, origin in candidates:
            sentence = next(iter(_sentences(text)), text[:MAX_CHARS])
            ref = ""
            paragraph = ""
            if isinstance(case.key_paragraphs, list):
                for kp in case.key_paragraphs:
                    if isinstance(kp, dict) and _key(str(kp.get("text", "")))[:60] == _key(sentence)[:60]:
                        ref = clean_ws(str(kp.get("paragraph", "") or kp.get("locator", "")))
                        paragraph = ref
                        break
            statement = f"{citation}: {sentence}"
            k = _key(statement)
            if k in taken or created >= limit:
                continue
            taken.add(k)
            claim = ledger.create_claim(
                session, project_id, statement[:1500],
                claim_type="holding_summary",
                expected_source_kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                jurisdiction=authority.jurisdiction or "India",
                case_ref=citation, importance="CORE",
                created_by=AGENT, provenance=ProvenanceKind.AI_EXTRACTION,
                is_sample_data=bool(case.is_sample_data or source.is_sample_data),
                notes=(f"paraphrase from case.{origin}; this is the platform's reading of the "
                       "judgment, not the court's wording unless a paragraph quote is attached. "
                       f"Court hierarchy recorded as {authority.binding_weight.value}."),
            )
            ledger.attach_evidence(
                session, claim.id, source.id,
                relation="SUPPORTS", pinpoint=ref, paragraph=paragraph,
                quote_text=sentence, quote_provenance=ProvenanceKind.AI_EXTRACTION,
                confidence=0.4 if not ref else 0.55,
                added_by=AGENT, is_sample_data=bool(source.is_sample_data),
                note=(f"case.{origin} field; paragraph located" if ref
                      else "case analysis field; paragraph number not recorded"),
            )
            created += 1
    return {"path": "case_holdings", "created": created}


def harvest_claims(session: Session, project_id: int, *, limits: dict | None = None,
                   commit: bool = True) -> dict:
    """Run every extraction path once and report what the ledger now holds."""
    limits = limits or {}
    seen = _existing_keys(session, project_id)
    paths = [
        harvest_provision_claims(session, project_id,
                                 limit=int(limits.get("provisions", 40)), seen=seen),
        harvest_text_claims(session, project_id,
                            limit=int(limits.get("full_text", 30)), seen=seen),
        harvest_case_claims(session, project_id,
                            limit=int(limits.get("cases", 25)), seen=seen),
        harvest_paper_field_claims(session, project_id,
                                   limit=int(limits.get("paper_fields", 25)), seen=seen),
    ]
    rows = ledger.ledger_rows(session, project_id)
    claim_count = session.scalar(
        select(func.count(models.ExtractedClaim.id)).where(
            models.ExtractedClaim.project_id == project_id)
    ) or 0
    stats = {
        "status": "OK",
        "paths": paths,
        "created": sum(p["created"] for p in paths),
        "ledger_rows": len(rows),
        "claims_total": claim_count,
        "verified_by_machine": 0,
        "at": utc_now().isoformat(),
        "note": ("claims are machine-derived and open as NOT_VERIFIED; verification is a human "
                 "action in legalresearch.evidence.ledger"),
    }
    if commit:
        session.commit()
    return stats


def claim_gaps(session: Session, project_id: int) -> dict:
    """Where the argument rests on commentary alone, or on nothing at all."""
    rows = ledger.ledger_rows(session, project_id)
    claims: dict[str, dict] = {}
    for row in rows:
        claims.setdefault(row["claim_id"], row)
    no_support, no_locator, commentary_only = [], [], []
    for code, row in claims.items():
        if int(row.get("supporting_count") or 0) == 0:
            no_support.append(code)
        if not clean_ws(str(row.get("pinpoint") or row.get("locator") or "")):
            no_locator.append(code)
        if str(row.get("source_kind") or "") == SourceKind.SECONDARY_COMMENTARY.value:
            commentary_only.append(code)
    return {"claims": len(claims), "ledger_rows": len(rows),
            "without_supporting_evidence": sorted(no_support),
            "without_locator": sorted(no_locator),
            "commentary_backed_only": sorted(commentary_only)}
