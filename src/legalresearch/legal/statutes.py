"""Statutory and regulatory authority work: discovery, classification, provisions.

This module is the *deterministic* half of legal research. It fetches candidate
authorities from official-source adapters, stores them, and slices captured text into
sections. It never decides what a provision means and never marks anything verified:

  * `classify()` proposes a binding weight from the instrument's own type and title. The
    proposal is recorded with the words that produced it, so a human can see why — and
    because a circular can be mandatory in practice and a statute permissive on its face,
    `binding_weight_proposed` is not the same thing as a settled legal conclusion.
  * provisions are literal substrings of text that was actually retrieved. `extract_
    provisions` only cuts at section headings; it paraphrases nothing.
  * every row leaves the module with `verification_status = NOT_VERIFIED`.

Fetch failures are returned as data, not raised, because a source being unreachable is a
finding the researcher needs to see in the run report.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import (
    AuthorityWeight, LegalStatus, ProvenanceKind, SourceKind, SourceType,
    VerificationStatus,
)
from legalresearch.domain.normalise import normalise_year, truncate
from legalresearch.providers.base import SearchFilters, SearchRequest, NormalizedRecord
from legalresearch.providers.http import HttpGateway
from legalresearch.services import ingest
from legalresearch.services.projects import next_code

log = logging.getLogger(__name__)

# Adapters that return legal material rather than scholarly literature. The registry is
# the only place adapters are enumerated, so a source added there appears here for free.
LEGAL_PROVIDER_IDS = (
    "india_code", "e_gazette", "rbi", "sebi", "ibbi", "mca", "meity",
    "supreme_court", "high_court", "courtlistener", "eur_lex", "sso_legislation", "mas",
)

# Title cues that a document is not law at all. Kept explicit so the reason is auditable.
VOLUNTARY_CUES = (
    "guideline", "guidance note", "master direction", "faq", "f.a.q", "press release",
    "speech", "circular on voluntary", "voluntary", "best practice", "model rule",
    "advisory", "newsletter", "brief note", "toolkit", "code of practice",
)
COMMENTARY_CUES = (
    "commentary", "analysis", "note on", "blog", "article", "opinion", "review of",
    "explainer", "summary of", "overview", "law firm", "white paper", "working paper",
)
PRIMARY_CUES = (
    "act", "ordinance", "regulation", "rules", "order", "notification", "direction",
    "directions", "amendment act", "bill", "judgment", "judgement", "decree", "resolution",
    "circular",
)

# A heading line is a line that *is* the heading: "Section 14A – Disqualification",
# "ARTICLE 21: Protection of life", "Schedule III". Requiring end-of-line after the title
# stops sub-clauses like "(1)" from being mistaken for provisions.
WORD_HEAD_RE = re.compile(
    r"(?im)^\s*(section|sec\.?|article|art\.?|rule|regulation|chapter|schedule|para(?:graph)?\.?"
    r"|clause)\s+([0-9]{1,4}[A-Za-z]{0,3}(?:\([0-9a-zA-Z]+\))?|[IVXLCDM]{1,8})"
    r"\s*(?:[-–—:.]+\s*([^\n]{0,120}))?\s*$"
)
SYMBOL_HEAD_RE = re.compile(
    r"(?m)^\s*§\s*([0-9]{1,4}[A-Za-z]{0,3})\s*(?:[-–—:.]+\s*([^\n]{0,120}))?\s*$")
BARE_HEAD_RE = re.compile(
    r"(?m)^\s*([0-9]{1,4}[A-Za-z]{0,3})\s*[-–—:.]\s*([A-Z][^\n]{1,110})\s*$")


@dataclass
class ClassifyResult:
    kind: SourceKind
    weight: AuthorityWeight
    is_primary: bool
    is_voluntary: bool
    reasons: list[str] = field(default_factory=list)
    needs_human: bool = True


@dataclass
class FetchOutcome:
    provider: str
    query: str
    status: str
    created: int = 0
    duplicates: int = 0
    flagged: int = 0
    error: str = ""
    note: str = ""
    authority_codes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "provider": self.provider, "query": self.query, "status": self.status,
            "new_records": self.created, "duplicates": self.duplicates,
            "possible_duplicates": self.flagged, "error": self.error, "note": self.note,
            "authorities": self.authority_codes,
        }


# ------------------------------------------------------------------ classification

CAPTURED_STATES = ("EXTRACTED", "FULL_TEXT_AVAILABLE", "DOWNLOADED", "CAPTURED")


def classify(record: NormalizedRecord | models.ResearchSource) -> ClassifyResult:
    """Propose authority class from the instrument's own type and title words.

    A proposal, never a conclusion: `needs_human` is always True because whether a
    regulator's circular binds a bank is a legal question this platform is not allowed to
    settle by keyword matching.
    """
    title = (getattr(record, "title", "") or "").lower()
    stype = getattr(record, "source_type", None)
    stype_value = getattr(stype, "value", stype) or ""
    kind_value = getattr(getattr(record, "kind", None), "value", "") or ""
    provider = (getattr(record, "provider", "") or "").lower()
    reasons: list[str] = []

    hit_vol = [cue for cue in VOLUNTARY_CUES if cue in title]
    hit_com = [cue for cue in COMMENTARY_CUES if cue in title]
    hit_pri = [cue for cue in PRIMARY_CUES if cue in title]

    if kind_value == SourceKind.SECONDARY_COMMENTARY.value or (
            stype_value == SourceType.COMMENTARY.value) or (hit_com and not hit_pri):
        reasons.append(f"title/record marked commentary ({', '.join(hit_com) or stype_value})")
        return ClassifyResult(SourceKind.SECONDARY_COMMENTARY, AuthorityWeight.COMMENTARY_ONLY,
                              False, False, reasons)
    if stype_value == SourceType.JUDGMENT.value:
        reasons.append("record typed as a judgment")
        return ClassifyResult(SourceKind.PRIMARY_LEGAL_AUTHORITY, AuthorityWeight.UNKNOWN,
                              True, False, reasons + ["bench strength and court hierarchy set by case analysis"])
    if stype_value in (SourceType.REGULATOR_GUIDANCE.value, SourceType.CONSULTATION_PAPER.value) or (
            hit_vol and not hit_pri):
        reasons.append(f"non-binding document type or title cue ({', '.join(hit_vol) or stype_value})")
        return ClassifyResult(SourceKind.OFFICIAL_POLICY_DOCUMENT, AuthorityWeight.VOLUNTARY_GUIDANCE,
                              False, True, reasons)
    if stype_value in (SourceType.STATUTE.value, SourceType.SUBORDINATE_LEGISLATION.value,
                       SourceType.GAZETTE_NOTIFICATION.value,
                       SourceType.REGULATOR_DIRECTION.value, SourceType.LEGISLATIVE_HISTORY.value):
        reasons.append(f"official instrument type ({stype_value})")
        weight = (AuthorityWeight.FOREIGN_BINDING if _is_foreign(record) else AuthorityWeight.UNKNOWN)
        return ClassifyResult(SourceKind.PRIMARY_LEGAL_AUTHORITY, weight, True, False,
                              reasons + ["binding weight within India requires a human check"
                                         if _is_foreign(record) else "statutory weight confirmed by reading the text"])
    if hit_pri:
        reasons.append(f"title contains instrument words ({', '.join(hit_pri)})")
        weight = AuthorityWeight.FOREIGN_BINDING if _is_foreign(record) else AuthorityWeight.UNKNOWN
        return ClassifyResult(SourceKind.PRIMARY_LEGAL_AUTHORITY, weight, True, False, reasons)
    if provider in ("india_code", "e_gazette", "rbi", "sebi", "ibbi", "mca", "meity",
                    "eur_lex", "sso_legislation", "mas"):
        reasons.append(f"published by an official source ({provider}) but the instrument type is unclear")
    else:
        reasons.append("no official instrument marker found; treated as unconfirmed until a human reads it")
    return ClassifyResult(SourceKind.OFFICIAL_POLICY_DOCUMENT, AuthorityWeight.UNKNOWN,
                          False, False, reasons)


def _is_foreign(record) -> bool:
    jurisdiction = (getattr(record, "jurisdiction", "") or "").strip().lower()
    return bool(jurisdiction) and jurisdiction not in ("india", "in", " indian ")


# ------------------------------------------------------------------ discovery

def legal_adapters(settings=None):
    from legalresearch.providers.registry import all_adapters

    return [a for a in all_adapters(settings) if a.id in LEGAL_PROVIDER_IDS]


def discover(session: Session, project_id: int, queries: list[str], *,
             providers: list[str] | None = None, limit_per_query: int = 20,
             jurisdiction: str = "") -> list[FetchOutcome]:
    """Run each query against every enabled legal adapter and store what answers.

    Unreachable sources are reported with their own status text. Nothing here infers a
    citation from memory: if an adapter returns nothing, nothing is written.
    """
    from legalresearch.providers.registry import get_adapter

    http = HttpGateway(session, project_id)
    wanted = providers or [a.id for a in legal_adapters(http.settings)]
    outcomes: list[FetchOutcome] = []

    for provider_id in wanted:
        adapter = get_adapter(provider_id, http.settings)
        if adapter is None:
            outcomes.append(FetchOutcome(provider_id, "", "NOT_REGISTERED",
                                         error="no adapter with that id"))
            continue
        if not adapter.is_enabled():
            outcomes.append(FetchOutcome(provider_id, "", "DISABLED",
                                         note=adapter.availability_note()))
            continue
        for query in queries:
            request = SearchRequest(
                query=query, label=f"legal discovery: {provider_id}",
                code=f"LGW-{provider_id[:6].upper()}",
                filters=SearchFilters(limit=limit_per_query,
                                      jurisdiction=jurisdiction or "",
                                      sort="relevance"),
            )
            try:
                response = adapter.search(http, request)
            except Exception as exc:  # an adapter that raises still must not lose the record of the attempt
                log.exception("legal adapter %s failed", provider_id)
                outcomes.append(FetchOutcome(provider_id, query, "ERROR",
                                             error=f"{type(exc).__name__}: {exc}"[:400]))
                continue
            http.note_records(response.count)
            log_entry = ingest.record_search(session, project_id, provider_id, request, response)
            result = ingest.ingest_response(session, project_id, response, request,
                                            search_log_id=log_entry.id)
            rows = _sources_by_ids(session, project_id, result.paper_ids)
            authorities = [ensure_authority(session, s) for s in rows]
            outcomes.append(FetchOutcome(
                provider_id, query, response.status, created=result.created,
                duplicates=result.exact_duplicates, flagged=result.possible_duplicates,
                error=response.error, note=response.access_limitations,
                authority_codes=[a.code for a in authorities if a],
            ))
    session.commit()
    return outcomes


def _sources_by_ids(session: Session, project_id: int, ids: list[int]) -> list[models.ResearchSource]:
    if not ids:
        return []
    return list(session.scalars(select(models.ResearchSource).where(
        models.ResearchSource.project_id == project_id,
        models.ResearchSource.id.in_(ids))).all())


def ensure_authority(session: Session, source: models.ResearchSource) -> models.LegalAuthority | None:
    """Attach (once) the legal-authority row that carries citation and status fields."""
    if source is None or source.kind == SourceKind.SCHOLARLY_PUBLICATION:
        return None
    existing = session.scalar(select(models.LegalAuthority).where(
        models.LegalAuthority.source_id == source.id))
    if existing is not None:
        return existing
    cls = classify(source)
    authority = models.LegalAuthority(
        project_id=source.project_id, source_id=source.id,
        code=next_code(session, models.LegalAuthority, source.project_id, "LEG"),
        full_citation=_citation_of(source), short_citation=truncate(source.title, 200),
        jurisdiction=source.jurisdiction or "",
        issuer=source.venue or (source.raw_metadata or {}).get("publisher", "") or "",
        instrument_year=source.year, official_url=source.landing_url or source.url or "",
        is_primary=cls.is_primary, binding_weight=cls.weight,
        is_voluntary_guidance=cls.is_voluntary,
        legal_status=LegalStatus.UNKNOWN,
        verification_status=VerificationStatus.NOT_VERIFIED,
        notes="; ".join(cls.reasons)[:1000],
        raw={"classification": {"kind": cls.kind.value, "weight": cls.weight.value,
                                "reasons": cls.reasons, "needs_human": True},
             "provider": source.provider},
        is_sample_data=bool(source.is_sample_data),
    )
    session.add(authority)
    session.flush()
    if cls.kind != source.kind:
        # the source hub and the authority row must not disagree about what class of
        # record this is; the change is recorded so the UI can show it was machine-made
        source.kind = cls.kind
        source.notes = _append_note(source.notes, "classified by legal/statutes: " + cls.reasons[0])
        session.flush()
    return authority



# ------------------------------------------------------------------ provisions

def extract_provisions(session: Session, authority_id: int, text: str, *,
                       url: str = "", provenance: ProvenanceKind = ProvenanceKind.OFFICIAL_TEXT,
                       is_sample_data: bool = False) -> list[models.StatutoryProvision]:
    """Slice retrieved text into numbered provisions. Purely mechanical: no rewording.

    A provision is stored only when its reference is literally present in the text, so a
    section number can never enter the database through inference.
    """
    authority = session.get(models.LegalAuthority, authority_id)
    if authority is None or not (text or "").strip():
        return []
    chunks = _split_sections(text)
    stored: list[models.StatutoryProvision] = []
    for ref, heading, body, page in chunks:
        existing = session.scalar(select(models.StatutoryProvision).where(
            models.StatutoryProvision.authority_id == authority_id,
            models.StatutoryProvision.provision_ref == ref))
        row = existing or models.StatutoryProvision(
            authority_id=authority_id, provision_ref=ref,
            provenance=provenance, verification_status=VerificationStatus.NOT_VERIFIED,
            is_sample_data=is_sample_data)
        row.heading = truncate(heading, 500)
        row.text = body.strip()
        row.page = page
        row.locator = f"{authority.short_citation} s {ref}" if existing is None else row.locator
        row.url = url or authority.official_url or ""
        session.add(row)
        session.flush()
        stored.append(row)
    return stored


def _split_sections(text: str) -> list[tuple[str, str, str, int | None]]:
    """Locate provision headings and take each block up to the next heading.

    Reference numbers are copied from the heading line as it appears in the retrieved text,
    so a section that is not in the document cannot enter the database.
    """
    marks = _heading_marks(text)
    out: list[tuple[str, str, str, int | None]] = []
    for idx, (start, ref, heading) in enumerate(marks):
        end = marks[idx + 1][0] if idx + 1 < len(marks) else len(text)
        body = text[start:end].strip()
        if len(body) < 40:
            continue
        out.append((ref, heading, body[:20000], _page_of(text[:start])))
    return out[:200]


def _heading_marks(text: str) -> list[tuple[int, str, str]]:
    """Heading positions, worded form preferred, `§` and bare-number forms as fallbacks."""
    found: list[tuple[int, int, str, str]] = []  # (priority, position, ref, heading)
    for match in WORD_HEAD_RE.finditer(text):
        token = (match.group(2) or "").strip()
        if token and len(token) <= 24:
            found.append((0, match.start(), f"{match.group(1).title()} {token}",
                          (match.group(3) or "").strip()))
    for match in SYMBOL_HEAD_RE.finditer(text):
        token = (match.group(1) or "").strip()
        if token:
            found.append((1, match.start(), f"Section {token}", (match.group(2) or "").strip()))
    for match in BARE_HEAD_RE.finditer(text):
        token = (match.group(1) or "").strip()
        if token:
            found.append((2, match.start(), f"Section {token}", (match.group(2) or "").strip()))

    found.sort(key=lambda f: (f[0], f[1]))
    marks: list[tuple[int, str, str]] = []
    for _priority, position, ref, heading in found:
        if any(position == taken or ref == taken_ref for taken, _, taken_ref in marks):
            continue
        marks.append((position, ref, heading))
    marks.sort(key=lambda m: m[0])
    return marks


def _page_of(prefix: str) -> int | None:
    pages = re.findall(r"(?i)\bpage\s*(\d{1,4})\b", prefix[-4000:])
    return int(pages[-1]) if pages else None


def provision_text(session: Session, authority_id: int, ref: str) -> str:
    row = session.scalar(select(models.StatutoryProvision).where(
        models.StatutoryProvision.authority_id == authority_id,
        models.StatutoryProvision.provision_ref == ref))
    return row.text if row else ""


# ------------------------------------------------------------------ views

def authority_matrix(session: Session, project_id: int, *, verified_only: bool = False) -> list[dict]:
    """One row per authority: what it is, whether text was captured, whether it is verified."""
    stmt = select(models.LegalAuthority).where(
        models.LegalAuthority.project_id == project_id).order_by(models.LegalAuthority.code)
    rows = []
    for a in session.scalars(stmt).all():
        if verified_only and a.verification_status != VerificationStatus.VERIFIED:
            continue
        provisions = list(session.scalars(select(models.StatutoryProvision).where(
            models.StatutoryProvision.authority_id == a.id)).all())
        source = a.source
        rows.append({
            "code": a.code,
            "citation": a.full_citation or a.short_citation,
            "jurisdiction": a.jurisdiction,
            "issuer": a.issuer,
            "year": a.instrument_year,
            "kind": source.kind.value if source else "",
            "source_type": getattr(source.source_type, "value", "") if source else "",
            "is_primary": bool(a.is_primary),
            "is_voluntary_guidance": bool(a.is_voluntary_guidance),
            "binding_weight": a.binding_weight.value if a.binding_weight else "UNKNOWN",
            "legal_status": a.legal_status.value if a.legal_status else "UNKNOWN",
            "official_url": a.official_url,
            "provider": source.provider if source else "",
            "provision_count": len(provisions),
            "provisions": [p.provision_ref for p in provisions][:40],
            "text_captured": bool(source and (source.full_text_status or "").upper()
                                   in CAPTURED_STATES),
            "verification_status": a.verification_status.value,
            "disputed_interpretation": bool(a.disputed_interpretation),
            "conflict_ids": a.conflicting_authority_ids or [],
            "is_sample_data": bool(a.is_sample_data),
            "classification_note": a.notes,
        })
    return rows


def unconfirmed_authorities(session: Session, project_id: int) -> list[dict]:
    """Authorities whose legal class is not established — they may not carry a conclusion."""
    out = []
    for row in authority_matrix(session, project_id):
        if (row["binding_weight"] == "UNKNOWN" or not row["official_url"]
                or row["legal_status"] == "UNKNOWN"):
            out.append({
                "code": row["code"], "citation": row["citation"],
                "why": [w for w, ok in (
                    ("binding weight not established", row["binding_weight"] == "UNKNOWN"),
                    ("no official URL recorded", not row["official_url"]),
                    ("in-force status not established", row["legal_status"] == "UNKNOWN"),
                ) if ok],
                "may_be_cited_as_binding": False,
            })
    return out


def find_conflicts(session: Session, project_id: int) -> list[dict]:
    """Same provision of the same instrument, different recorded positions.

    Two authority rows can describe one section — a Code and its amendment Act, or the Act
    and a regulation made under it — and a researcher may have noted a different reading
    against each. Those are grouped by instrument family plus provision reference.

    The comparison is between what each authority *says it supports* (`proposition_supported`),
    matched lexically. Absence of a detected conflict means nothing: two readings of one
    section can be irreconcilable while sharing most of their words.
    """
    by_provision: dict[tuple[str, str], list[dict]] = {}
    for a in session.scalars(select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == project_id)).all():
        if not (a.proposition_supported or "").strip():
            continue
        family = _instrument_family(a.short_citation or a.full_citation)
        for p in session.scalars(select(models.StatutoryProvision).where(
                models.StatutoryProvision.authority_id == a.id)).all():
            by_provision.setdefault((family, p.provision_ref.strip().lower()), []).append({
                "authority": a.code, "instrument": a.short_citation,
                "provision": p.provision_ref,
                "position": a.proposition_supported[:400],
                "verification_status": a.verification_status.value,
            })
    flagged = []
    for (family, ref), entries in by_provision.items():
        distinct = {e["position"].lower().rstrip(".") for e in entries}
        if len(entries) > 1 and len(distinct) > 1:
            flagged.append({
                "instrument_family": family, "provision": ref,
                "positions": entries,
                "signal": f"{len(distinct)} different propositions recorded for {ref} of {family}",
                "needs_human_resolution": True,
                "may_be_stated_as_settled": False,
            })
    return flagged


_FAMILY_STOP = {
    "the", "and", "of", "in", "for", "to", "act", "no", "amendment", "second", "first",
    "third", "regulations", "rules", "order", "notification", "section", "part", "chapter",
}


def _instrument_family(title: str) -> str:
    """First three significant words of an instrument name, so a Code and its amendment Act
    group together while two different Acts do not."""
    words = [w for w in re.findall(r"[a-z]{3,}", (title or "").lower())
             if w not in _FAMILY_STOP]
    return " ".join(words[:3]) or (title or "").strip()[:40]


def disputed_authorities(session: Session, project_id: int) -> list[dict]:
    """Authorities whose interpretation is flagged as contested — the gate the brief requires.

    A disputed reading may be reported as disputed, never as settled law, and the
    `DISPUTED_INTERPRETATION_SETTLED` approval gate is the only thing that changes that.
    """
    out = []
    for a in session.scalars(select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == project_id,
            models.LegalAuthority.disputed_interpretation.is_(True))).all():
        out.append({
            "code": a.code, "instrument": a.short_citation,
            "jurisdiction": a.jurisdiction,
            "official_url": a.official_url,
            "disputed_note": a.disputed_note,
            "conflicting_authority_ids": a.conflicting_authority_ids or [],
            "may_be_stated_as_settled": False,
            "approval_gate": "DISPUTED_INTERPRETATION_SETTLED",
        })
    return out


def _citation_of(source: models.ResearchSource) -> str:
    bits = [source.title]
    if source.year:
        bits.append(f"({source.year})")
    if source.venue:
        bits.append(source.venue)
    if source.url:
        bits.append(source.url)
    return " ".join(str(b) for b in bits if b).strip()


def _append_note(existing: str, addition: str) -> str:
    base = existing or ""
    if not addition or addition in base:
        return base
    return f"{base}; {addition}"[:2000] if base else addition[:2000]


def normalise_instrument_year(value) -> int | None:
    return normalise_year(value)
