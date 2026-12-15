"""Judicial decisions: ingestion, court hierarchy, later-treatment signals, matrix.

The rule this module exists to enforce is the brief's: *every case analysis must carry a
source URL and a verification status*. So a `Case` row cannot be created without a
`LegalAuthority` row that has an official URL, and the substantive fields — issues, ratio,
obiter, holdings — are left for `CaseLawAnalyst` to fill **only** from text that was
actually captured. A judgment that was not retrieved keeps `ratio_decidendi = NOT_ANALYSED`.

Nothing here reads a headnote and converts it into a holding. Later-treatment detection is
a lexical signal over text we hold, recorded with the sentence that triggered it, so a
researcher can go and read that paragraph. It is not a citation network, and per the brief,
a Google or news snippet never becomes an authority.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import (
    AuthorityWeight, JudicialTreatment, SourceType, VerificationStatus,
)
from legalresearch.domain.normalise import truncate
from legalresearch.legal import statutes

log = logging.getLogger(__name__)

# Indian court hierarchy. `rank` is only for sorting a matrix: it is not a rule of law, and
# a coordinate bench's view on a point the Supreme Court has decided is not authority at all.
COURT_RULES: tuple[tuple[str, str, str, int], ...] = (
    ("supreme court of india", "Supreme Court of India", "supreme", 4),
    ("supreme court", "Supreme Court of India", "supreme", 4),
    ("sci", "Supreme Court of India", "supreme", 4),
    ("high court", "High Court", "high", 3),
    ("hon'ble bombay", "Bombay High Court", "high", 3),
    ("national company law tribunal", "NCLT", "tribunal", 2),
    ("nclat", "NCLAT", "tribunal", 2),
    ("debt recovery tribunal", "DRT", "tribunal", 2),
    ("sat (financial sector)", "SAT", "tribunal", 2),
    ("appellate tribunal", "Appellate Tribunal", "tribunal", 2),
    ("district court", "District Court", "district", 1),
)

# Phrases that *may* indicate how a later court treated an earlier one. Each match is
# reported with its sentence; the classification itself is a human decision.
TREATMENT_CUES: dict[JudicialTreatment, tuple[str, ...]] = {
    JudicialTreatment.OVERRULED: ("overruled", "over-ruled", "ceases to be a good law",
                                  "does not lay down the law", "reviewed and set aside"),
    JudicialTreatment.PER_INCURIAM: ("per incuriam", "issued in ignorance"),
    JudicialTreatment.DISTINGUISHED: ("distinguished", "distinguishable", "on the facts of"),
    JudicialTreatment.FOLLOWED: ("followed", "relied upon", "approved", "agrees with"),
    JudicialTreatment.REFERRED_TO_LARGER_BENCH: ("referred to a larger bench",
                                                 "placed before a three-judge bench"),
    JudicialTreatment.GOOD_LAW: ("holds good", "remains good law", "not been doubted"),
}

PARAGRAPH_RE = re.compile(r"(?m)^\s*(?:\|\s*)?(\d{1,3})\s*[.)\]]?\s+")
BENCH_RE = re.compile(
    r"(?i)\b(?:coram|bench\s*(?:consist(?:s|ed)? of)|before)\s*[:\-]?\s*(.{5,300})")
JUDGE_COUNT_RE = re.compile(r"(?i)\b(hon'?ble|justice)\b")
CITATION_RE = re.compile(
    r"((?:19|20)\d{2}\s?(?:SCC|SCR|AIR|ILR|CC|ACJ|CLT|MTJ|CPC)\s?\d*|"
    r"(?:19|20)\d{2}\s?INSC\s?\d+|(?:19|20)\d{2}\s?:\s?(?:NC|NG|KH)\d+|"
    r"AIR\s?(?:19|20)\d{2}\s?[A-Z]{0,12}\s?\d+)")


@dataclass
class CaseSignal:
    case_code: str
    treatment: str
    quote: str
    source_code: str
    note: str = ""

    def as_dict(self) -> dict:
        return {"case": self.case_code, "possible_treatment": self.treatment,
                "evidence_quote": self.quote, "found_in": self.source_code,
                "signal_only": True, "needs_human_reading": True, "note": self.note}


# ------------------------------------------------------------------ creation

def ensure_case(session: Session, authority: models.LegalAuthority, *,
                court: str = "", decided_on=None, neutral_citation: str = "",
                docket_no: str = "", case_name: str = "") -> models.Case:
    """Attach the case row to an authority. Analysis fields stay empty on purpose."""
    if authority is None:
        raise ValueError("a case needs a legal authority row carrying the source URL")
    existing = session.scalar(select(models.Case).where(
        models.Case.authority_id == authority.id))
    if existing is not None:
        return existing
    label = case_name or authority.short_citation or (authority.source.title if authority.source else "")
    level, weight, _rank = hierarchy(court)
    row = models.Case(
        authority_id=authority.id, project_id=authority.project_id,
        case_name=truncate(label, 500), neutral_citation=neutral_citation or "",
        court=court or level, court_level=level,
        decided_on=decided_on, docket_no=docket_no,
        sources_urls=[u for u in [authority.official_url] if u],
        binding_weight=weight,
        judicial_treatment=JudicialTreatment.UNKNOWN,
        verification_status=VerificationStatus.NOT_VERIFIED,
        analysis_provenance={"created_by": "legal/cases", "substance_analysed": False},
        notes="metadata only; ratio and holdings require the judgment text",
    )
    session.add(row)
    session.flush()
    return row


def hierarchy(court: str) -> tuple[str, AuthorityWeight, int]:
    """(level label, binding weight, sort rank) for a court name. Unknown courts stay UNKNOWN."""
    name = (court or "").strip().lower()
    for needle, label, level, rank in COURT_RULES:
        if needle in name:
            weight = {
                "supreme": AuthorityWeight.BINDING_SUPREME_COURT,
                "high": AuthorityWeight.BINDING_HIGH_COURT,
                "tribunal": AuthorityWeight.UNKNOWN,
                "district": AuthorityWeight.UNKNOWN,
            }[level]
            return level, weight, rank
    if name:
        return "unrecognised", AuthorityWeight.UNKNOWN, 0
    return "", AuthorityWeight.UNKNOWN, 0


def infer_bench(case_name: str, text: str = "", judges: list[str] | None = None) -> dict:
    """Count judges from the by-line or the captured text. Never guessed from the court name."""
    names = [j.strip() for j in (judges or []) if j.strip()]
    source = "researcher input" if names else ""
    if not names:
        match = BENCH_RE.search(text or "")
        if match:
            segment = match.group(1).split("\n")[0]
            pieces = re.split(r",\s+and\s+|\band\b|,\s(?=[A-Z][a-z])", segment)
            names = [p.strip(" .,") for p in pieces if JUDGE_COUNT_RE.search(p) or len(p.split()) >= 2]
            names = [n for n in names if n and len(n) < 60][:9]
            source = f"parsed from captured text near '{match.group(0)[:40]}'"
    strength = len(names) or None
    return {"bench_strength": strength, "judges": names, "basis": source,
            "confidence": "high" if judges else ("medium" if names else "none")}


# ------------------------------------------------------------------ discovery

def discover(session: Session, project_id: int, queries: list[str], *,
             providers: list[str] | None = None, limit_per_query: int = 20) -> dict:
    """Search judgment sources, then create authority + case shells for each hit.

    Returns what each provider reported, including failures. A hit with no URL is dropped
    rather than stored, because a case without a trail back to the text cannot be verified.
    """
    from legalresearch.providers.http import HttpGateway
    from legalresearch.providers.registry import get_adapter
    from legalresearch.services import ingest

    http = HttpGateway(session, project_id)
    wanted = providers or [p for p in ("supreme_court", "high_court", "courtlistener")
                           if get_adapter(p, http.settings) is not None]
    outcomes: list[dict] = []
    case_codes: list[str] = []
    for provider_id in wanted:
        adapter = get_adapter(provider_id, http.settings)
        if adapter is None or not adapter.is_enabled():
            outcomes.append({"provider": provider_id, "status": "DISABLED",
                             "note": adapter.availability_note() if adapter else "no adapter"})
            continue
        for query in queries:
            request = statutes.SearchRequest(
                query=query, label=f"case discovery: {provider_id}", code=f"CSW-{provider_id[:6].upper()}",
                filters=statutes.SearchFilters(limit=limit_per_query,
                                               jurisdiction="India" if provider_id != "courtlistener" else "United States"),
            )
            try:
                response = adapter.search(http, request)
            except Exception as exc:
                outcomes.append({"provider": provider_id, "query": query, "status": "ERROR",
                                 "error": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            http.note_records(response.count)
            log_entry = ingest.record_search(session, project_id, provider_id, request, response)
            result = ingest.ingest_response(session, project_id, response, request,
                                            search_log_id=log_entry.id)
            stored = statutes._sources_by_ids(session, project_id, result.source_ids)
            for source in stored:
                if not (source.url or source.landing_url):
                    source.notes = statutes._append_note(
                        source.notes, "excluded from case analysis: no source URL recorded")
                    continue
                source.source_type = SourceType.JUDGMENT
                authority = statutes.ensure_authority(session, source)
                if authority is None:
                    continue
                case = ensure_case(
                    session, authority, court=source.venue or "",
                    neutral_citation=source.provider_record_id or "",
                    case_name=source.title)
                case_codes.append(case.case_name)
            outcomes.append({"provider": provider_id, "query": query, "status": response.status,
                             "new_records": result.created, "duplicates": result.exact_duplicates,
                             "cases_recorded": len(stored), "error": response.error,
                             "note": response.access_limitations})
    session.commit()
    return {"providers": outcomes, "case_count": len(case_codes)}


# ------------------------------------------------------------------ text-derived work

def paragraphs(text: str) -> list[dict]:
    """Numbered paragraphs as the judgment prints them, for pinpoint quoting.

    Only the document's own numbers are used. If a judgment is not numbered (many older SC
    reports are not), locators fall back to character offsets and `paragraph` stays None
    rather than inventing a paragraph count.
    """
    marks = [(m.start(), int(m.group(1))) for m in PARAGRAPH_RE.finditer(text or "")]
    if len(marks) < 3:
        return [{"paragraph": None, "locator": "chars 0-%d" % len(text or ""),
                 "text": (text or "")[:4000], "numbering_source": "none"}]
    out = []
    for idx, (start, number) in enumerate(marks):
        end = marks[idx + 1][0] if idx + 1 < len(marks) else len(text)
        body = text[start:end].strip()
        if len(body) < 40:
            continue
        out.append({"paragraph": number, "locator": f"para {number}", "text": body[:8000],
                    "numbering_source": "document"})
    return out[:400]


def treatment_signals(session: Session, project_id: int, text: str, *,
                      source_code: str = "") -> list[dict]:
    """Sentences that *mention* a known case and carry a treatment word.

    Output is a pointer for a human reader. Whether the later court actually overruled the
    earlier one, or merely distinguished it on facts, needs the reasoning read in full.
    """
    if not (text or "").strip():
        return []
    cases_in_project = list(session.scalars(
        select(models.Case).where(models.Case.project_id == project_id)).all())
    citation_index = {compact(token): case for token, case in _citation_index(session, project_id).items()}
    hits: list[dict] = []
    for sentence in re.split(r"(?<=[.;])\s+", text):
        if len(sentence) < 30:
            continue
        low = sentence.lower()
        flat = compact(sentence)
        matched_by: dict[int, str] = {}
        for case in cases_in_project:
            if _names_case(case, low):
                matched_by[case.id] = "case name"
        for token, case in citation_index.items():
            if token and len(token) >= 8 and token in flat:
                matched_by.setdefault(case.id, "citation string")
        if not matched_by:
            continue
        for treatment, cues in TREATMENT_CUES.items():
            cue = next((c for c in cues if c in low), "")
            if not cue:
                continue
            for case_id, how in matched_by.items():
                case = next(c for c in cases_in_project if c.id == case_id)
                tokens = [t.strip() for t in CITATION_RE.findall(sentence)]
                hits.append(CaseSignal(
                    case_code=_case_ref(case), treatment=treatment.value,
                    quote=truncate(sentence, 400), source_code=source_code,
                    note=f"the words '{cue}' appear in a sentence that mentions this case by {how}"
                         + (f"; citation form(s) seen: {', '.join(tokens[:3])}" if tokens else ""),
                ).as_dict())
    return hits[:120]


STOPWORD_PARTIES = {
    "india", "union", "state", "central", "company", "limited", "ltd", "pvt", "private",
    "public", "corporation", "council", "institute", "authority", "bank", "court", "appeal",
    "petition", "versus", "smt", "shri", "or", "and", "the", "of", "for", "no", "others",
}


def _names_case(case: models.Case, low_sentence: str) -> bool:
    """Does this sentence name the case? Uses the petitioner-side words, not the whole title."""
    name = (case.case_name or "").strip()
    if not name:
        return False
    front = re.split(r"\s+v\.?\s+|\s+vs\.?\s+|\s+versus\s+", name)[0]
    tokens = [t for t in re.findall(r"[A-Za-z][A-Za-z'&.-]{4,}", front)
              if t.lower() not in STOPWORD_PARTIES]
    if not tokens:
        return name[:30].lower() in low_sentence
    if len(tokens[0]) >= 8:
        # a distinctive single word ("ArcelorMittal") identifies the case on its own
        return tokens[0].lower() in low_sentence
    return all(t.lower() in low_sentence for t in tokens[:3])


def compact(text: str) -> str:
    """Lowercase, punctuation-free form used for matching citations inside prose."""
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _citation_index(session: Session, project_id: int) -> dict[str, models.Case]:
    """case → each citation string it is known by, so a citation in text resolves back."""
    out: dict[str, models.Case] = {}
    for case in session.scalars(select(models.Case).where(
            models.Case.project_id == project_id)).all():
        for token in [case.neutral_citation, *(case.indian_citations or [])]:
            if token and len(token.strip()) > 5:
                out[token.strip().lower()] = case
    return out


def _conflicting_pairs(session: Session, project_id: int) -> list[dict]:
    """Cases decided differently on the same provision — the matrix's conflict column."""
    by_provision: dict[str, list[models.Case]] = {}
    for case in session.scalars(select(models.Case).where(
            models.Case.project_id == project_id)).all():
        for ref in case.provisions_discussed or []:
            by_provision.setdefault(str(ref).strip().lower(), []).append(case)
    pairs = []
    for ref, cases in by_provision.items():
        outcomes = {(c.outcome or "").strip().lower() for c in cases}
        if len(cases) > 1 and len(outcomes - {""}) > 1:
            pairs.append({
                "provision": ref,
                "cases": [{"case": _case_ref(c), "court": c.court,
                           "outcome": c.outcome, "decided_on": str(c.decided_on or ""),
                           "official_url": c.authority.official_url if c.authority else "",
                           "verification_status": c.verification_status.value} for c in cases],
                "signal": "opposite recorded outcomes on the same provision",
                "needs_human_resolution": True,
                "may_be_stated_as_settled": False,
            })
    return pairs


def _case_ref(case: models.Case) -> str:
    authority = case.authority
    return authority.code if authority else (case.case_name or f"case {case.id}")


def matrix(session: Session, project_id: int) -> list[dict]:
    """The case-law matrix the brief asks for: one row per case, always with URL + status."""
    rows = []
    for case in session.scalars(select(models.Case).where(
            models.Case.project_id == project_id).order_by(models.Case.id)).all():
        authority = case.authority
        source = authority.source if authority else None
        text_available = bool(source and (source.full_text_status or "").upper()
                              in statutes.CAPTURED_STATES)
        rows.append({
            "code": _case_ref(case),
            "case_name": case.case_name,
            "neutral_citation": case.neutral_citation,
            "indian_citations": case.indian_citations or [],
            "court": case.court,
            "court_level": case.court_level,
            "bench_strength": case.bench_strength,
            "decided_on": str(case.decided_on or ""),
            "issues": case.issues or [],
            "ratio_decidendi": case.ratio_decidendi or "NOT_ANALYSED",
            "obiter_dicta": case.obiter_dicta or [],
            "holdings": case.holdings or [],
            "outcome": case.outcome,
            "provisions_discussed": case.provisions_discussed or [],
            "judicial_treatment": case.judicial_treatment.value if case.judicial_treatment else "UNKNOWN",
            "binding_weight": case.binding_weight.value if case.binding_weight else "UNKNOWN",
            "source_url": (authority.official_url if authority else "") or (source.url if source else ""),
            "full_text_available": text_available,
            "verification_status": case.verification_status.value,
            "authority_verification_status": (
                authority.verification_status.value if authority else VerificationStatus.NOT_VERIFIED.value),
            "analysis_source": "text" if text_available else "metadata_only",
            "is_sample_data": bool(case.is_sample_data),
            "conflict_note": case.conflict_note,
        })
    return rows


def conflict_report(session: Session, project_id: int) -> dict:
    """Both conflict kinds: opposite outcomes, and cases flagged as overruled in our records."""
    overruled = []
    for case in session.scalars(select(models.Case).where(
            models.Case.project_id == project_id)).all():
        if case.judicial_treatment in (JudicialTreatment.OVERRULED, JudicialTreatment.PER_INCURIAM):
            overruled.append({
                "case": _case_ref(case), "case_name": case.case_name,
                "treatment": case.judicial_treatment.value,
                "overruled_by": case.overruled_by or [],
                "official_url": case.authority.official_url if case.authority else "",
                "verification_status": case.verification_status.value,
            })
    return {"provision_conflicts": _conflicting_pairs(session, project_id),
            "recorded_negative_treatment": overruled,
            "reading": ("Detected from the fields this project holds. Absence of a conflict "
                        "here does not mean the law is settled; it means no opposing pair has "
                        "been recorded and read."),
            "requires_human_resolution": True}


def _flatten(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def captured_text(session: Session, source_id: int, *, max_chunks: int = 80) -> str:
    """Concatenated chunks for a source, in document order. Empty means genuinely not fetched."""
    chunks = list(session.scalars(
        select(models.DocumentChunk).where(models.DocumentChunk.source_id == source_id)
        .order_by(models.DocumentChunk.ordinal).limit(max_chunks)).all())
    return "\n".join(c.text for c in chunks)
