"""Comparator-jurisdiction work: justified selection, foreign primary law, depth checks.

The brief's constraint is that *a comparator must be justified, not chosen because the
jurisdiction has interesting legislation*. Two things follow in code:

  * `record_analysis` refuses to write a row without a stated rationale and a named Indian
    counterpart — the columns that make the comparison answerable.
  * `depth_check` grades each recorded comparison against what a real comparative section
    needs (primary instrument, institutional design, enforcement, remedies, divergence,
    transferability). A comparison that only restates foreign law comes back as superficial,
    which is the honest reading rather than a flattering one.

Foreign law here is *foreign*: nothing in this module suggests that a foreign rule binds an
Indian court, and every row leaves `verification_status = NOT_VERIFIED` until a person has
read the instrument in its own language and on its own official site.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import (
    AuthorityWeight, SourceKind, VerificationStatus,
)
from legalresearch.domain.normalise import title_similarity, truncate
from legalresearch.legal import statutes
from legalresearch.services.projects import next_code

log = logging.getLogger(__name__)

# Which adapter reaches primary law in each jurisdiction, and what a reader must remember
# about it. `caveat` is stored on every row so a comparison cannot be read without it.
JURISDICTION_PROFILES: dict[str, dict] = {
    "United Kingdom": {
        "legal_system": "common law",
        "providers": ["eur_lex", "sso_legislation", "manual"],
        "primary_sources": ["legislation.gov.uk"],
        "shared_with_india": ["common-law method", "statutory interpretation", "many inherited statutes"],
        "caveat": "Post-Brexit UK law diverges from EU sources it once shared; UK statutes are not "
                  "persuasive in India merely because of the colonial inheritance.",
    },
    "European Union": {
        "legal_system": "civil law / supranational",
        "providers": ["eur_lex"],
        "primary_sources": ["eur-lex.europa.eu"],
        "shared_with_india": ["data-protection instrument design", "regulatory architecture"],
        "caveat": "EU law rests on treaty obligations and a supranational court; an Indian transplant "
                  "needs a domestic enforcement body with comparable powers.",
    },
    "Singapore": {
        "legal_system": "common law, statutory-heavy",
        "providers": ["sso_legislation", "mas"],
        "primary_sources": ["sso.agc.gov.sg", "mas.gov.sg"],
        "shared_with_india": ["common-law method", "company and insolvency statute lineage"],
        "caveat": "A small city-state with different administrative capacity; institutional feasibility "
                  "is the usual limit on transfer, not the drafting.",
    },
    "United States": {
        "legal_system": "common law, federal",
        "providers": ["courtlistener"],
        "primary_sources": ["uscourts.gov", "congress.gov"],
        "shared_with_india": ["constitutional adjudication technique"],
        "caveat": "Federal structure, jury system, litigation funding and constitutional rights "
                  "differ sharply; US outcomes rarely travel without an enforcement analogue.",
    },
    "South Africa": {
        "legal_system": "mixed common law / civil law",
        "providers": ["manual"],
        "primary_sources": ["governmentgazette.gov.za"],
        "shared_with_india": ["socio-economic rights adjudication", "insolvency reorganisation"],
        "caveat": "Post-apartheid constitutional commitments differ in purpose; similarity of text does "
                  "not imply similarity of function.",
    },
    "Germany": {
        "legal_system": "civil law",
        "providers": ["eur_lex", "manual"],
        "primary_sources": ["gesetze-im-internet.de"],
        "shared_with_india": ["codified private law structure"],
        "caveat": "Codified system with different judicial method; concepts may have no Indian analogue.",
    },
    "Canada": {
        "legal_system": "common law plus civil law (Quebec)",
        "providers": ["manual"],
        "primary_sources": ["laws-lois.justice.gc.ca"],
        "shared_with_india": ["proportionality review", "federal structure with residual power"],
        "caveat": "Comparative federalism differs; the Charter's reasonable-limits analysis assumes "
                  "a different court structure.",
    },
}

# A comparison is graded on these components. Weights sum to 1.0 and every score states the
# field it read, so the number can be checked rather than argued with.
DEPTH_COMPONENTS: dict[str, float] = {
    "primary_instrument": 0.20,
    "rationale": 0.15,
    "indian_counterpart": 0.15,
    "institutional_structure": 0.12,
    "enforceability": 0.12,
    "remedies": 0.10,
    "divergences": 0.08,
    "transferability": 0.08,
}

MIN_LEN = 40  # a field with fewer characters than this is present but not substantive


@dataclass
class DepthReport:
    code: str
    jurisdiction: str
    score: float
    components: dict
    verdict: str
    gaps: list[str]

    def as_dict(self) -> dict:
        return {"code": self.code, "jurisdiction": self.jurisdiction,
                "depth_score": round(self.score, 3), "components": self.components,
                "verdict": self.verdict, "gaps": self.gaps,
                "assessment": "mechanical completeness check, not a judgment of legal quality"}


def profile(jurisdiction: str) -> dict:
    key = (jurisdiction or "").strip()
    for name, data in JURISDICTION_PROFILES.items():
        if name.lower() == key.lower():
            return {"jurisdiction": name, **data}
    known = ", ".join(JURISDICTION_PROFILES)
    return {"jurisdiction": key, "legal_system": "not recorded", "providers": [],
            "primary_sources": [], "shared_with_india": [],
            "caveat": f"no profile is configured for {key or 'this jurisdiction'}; known: {known}. "
                      f"A comparator without a documented legal-system note should not be relied on."}


def candidate_jurisdictions(session: Session, project_id: int, topic: str,
                            *, limit: int = 5) -> list[dict]:
    """Rank jurisdictions by shared legal method and by what this project already holds.

    This is a shortlist of *defensible* comparators, not a recommendation to use one: the
    researcher still has to state why the foreign rule addresses the Indian problem.
    """
    held = _foreign_instruments(session, project_id)
    rows = []
    for name in JURISDICTIONS_ORDER:
        prof = profile(name)
        existing = [r for r in held if (r["jurisdiction"] or "").lower() == name.lower()]
        overlap = max((title_similarity(topic, r["title"]) for r in existing), default=0.0)
        reasons, blockers = [], []
        if prof["legal_system"].startswith("common law"):
            reasons.append("shares the common-law method Indian courts use")
        for shared in prof["shared_with_india"]:
            if _word_overlap(topic, shared) >= 0.3:
                reasons.append(f"stated functional similarity: {shared}")
        if existing:
            reasons.append(f"{len(existing)} primary instrument(s) already in this project")
        else:
            blockers.append("no primary instrument for this topic has been fetched from this jurisdiction")
        if not prof["providers"]:
            blockers.append("no official-source adapter is configured; material must be uploaded or pasted")
        score = round(min(1.0, 0.4 * overlap + 0.3 * bool(existing) + 0.2 * bool(reasons)
                          + 0.1 * ("common law" in prof["legal_system"])), 3)
        rows.append({"jurisdiction": name, "legal_system": prof["legal_system"],
                     "score": score, "topic_overlap": round(overlap, 3),
                     "reasons": reasons, "blockers": blockers,
                     "caveat": prof["caveat"], "requires_justification": True})
    rows.sort(key=lambda r: -r["score"])
    return rows[:limit]


JURISDICTIONS_ORDER = ("United Kingdom", "European Union", "Singapore", "United States",
                       "South Africa", "Germany", "Canada")


def fetch_foreign_instruments(session: Session, project_id: int, topic: str,
                              jurisdictions: list[str], *, limit_per_query: int = 12) -> list[dict]:
    """Ask each jurisdiction's official-source adapter for primary instruments on the topic.

    Only instruments the adapter actually returned are stored. Where a source is unreachable
    the result says so — a comparison cannot be built out of recollection.
    """
    outcomes: list[dict] = []
    for jurisdiction in jurisdictions:
        prof = profile(jurisdiction)
        providers = [p for p in prof["providers"] if p in statutes.LEGAL_PROVIDER_IDS]
        if not providers:
            outcomes.append({"jurisdiction": jurisdiction, "status": "NO_ADAPTER",
                             "note": "no official-source adapter configured for this jurisdiction;"
                                     " supply the instrument text by upload or paste"})
            continue
        results = statutes.discover(session, project_id, [topic], providers=providers,
                                    limit_per_query=limit_per_query, jurisdiction=jurisdiction)
        for item in results:
            if item.status in ("DISABLED", "NOT_REGISTERED", "ERROR", "EMPTY"):
                outcomes.append({"jurisdiction": jurisdiction, "provider": item.provider,
                                 "status": item.status, "query": item.query,
                                 "note": item.error or item.note})
                continue
            for code in item.authority_codes:
                authority = session.scalar(select(models.LegalAuthority).where(
                    models.LegalAuthority.project_id == project_id,
                    models.LegalAuthority.code == code))
                if authority is None:
                    continue
                if not authority.jurisdiction:
                    authority.jurisdiction = jurisdiction
                if authority.binding_weight == AuthorityWeight.UNKNOWN:
                    # foreign law never binds an Indian court; it is persuasive at most, and
                    # even that is a claim a researcher has to make and defend
                    authority.binding_weight = AuthorityWeight.FOREIGN_PERSUASIVE
                outcomes.append({"jurisdiction": jurisdiction, "provider": item.provider,
                                 "query": item.query, "status": "OK", "code": code,
                                 "instrument": authority.short_citation,
                                 "official_url": authority.official_url,
                                 "verification_status": authority.verification_status.value,
                                 "binding_in_india": False,
                                 "caveat": prof["caveat"]})
    session.commit()
    return outcomes


def record_analysis(session: Session, project_id: int, *, jurisdiction: str,
                    instrument: str, rationale: str, indian_counterpart: str,
                    topic: str = "", authority: models.LegalAuthority | None = None,
                    research_question_code: str = "", is_sample_data: bool = False) -> models.ComparativeAnalysis:
    """Write a comparison row. Rationale and Indian counterpart are mandatory, not advisory."""
    missing = [label for label, value in (("selection rationale", rationale),
                                          ("Indian counterpart", indian_counterpart),
                                          ("foreign instrument", instrument),
                                          ("jurisdiction", jurisdiction)) if not (value or "").strip()]
    if missing:
        raise ValueError(
            "comparative analysis refused: " + ", ".join(missing) +
            " must be stated. A comparator chosen because its law is interesting is not a comparator.")
    existing = session.scalar(select(models.ComparativeAnalysis).where(
        models.ComparativeAnalysis.project_id == project_id,
        models.ComparativeAnalysis.jurisdiction == jurisdiction,
        models.ComparativeAnalysis.instrument == truncate(instrument, 500)))
    row = existing or models.ComparativeAnalysis(
        project_id=project_id,
        code=next_code(session, models.ComparativeAnalysis, project_id, "CMP"),
        jurisdiction=jurisdiction, instrument=truncate(instrument, 500),
    )
    prof = profile(jurisdiction)
    row.topic = truncate(topic, 500) or row.topic
    row.selection_rationale = rationale.strip()[:4000]
    row.functional_equivalent = indian_counterpart.strip()[:500]
    row.research_question_code = research_question_code or row.research_question_code
    row.authority_id = authority.id if authority is not None else row.authority_id
    row.caveats = prof["caveat"]
    row.legal_principles = row.legal_principles or []
    row.verification_status = VerificationStatus.NOT_VERIFIED
    row.is_sample_data = bool(is_sample_data)
    row.notes = statutes._append_note(
        row.notes, f"legal system: {prof['legal_system']}; adapters: {', '.join(prof['providers']) or 'none'}")
    session.add(row)
    session.flush()
    return row


def depth_check(session: Session, project_id: int, *, persist: bool = True) -> list[dict]:
    """Grade every recorded comparison for the components a real one needs.

    The grade is stored on the row (`superficial_check`) so the UI and the Critical Review
    agent read the same numbers rather than recomputing them differently.
    """
    reports = []
    for row in session.scalars(select(models.ComparativeAnalysis).where(
            models.ComparativeAnalysis.project_id == project_id)
            .order_by(models.ComparativeAnalysis.code)).all():
        report = grade(row)
        if persist:
            row.superficial_check = report.as_dict()
        reports.append(report.as_dict())
    if persist:
        session.flush()
    return reports


def grade(row: models.ComparativeAnalysis) -> DepthReport:
    authority = row.authority
    source = authority.source if authority is not None else None
    primary = bool(authority is not None and authority.official_url
                   and (authority.is_primary or source is not None
                        and source.kind == SourceKind.PRIMARY_LEGAL_AUTHORITY))
    components = {
        "primary_instrument": _score(primary, "official URL on a primary instrument"),
        "rationale": _score(bool((row.selection_rationale or "").strip()), "selection rationale recorded"),
        "indian_counterpart": _score(bool((row.functional_equivalent or "").strip()),
                                     "functional equivalent in Indian law named"),
        "institutional_structure": _score(len(row.institutional_structure or "") >= MIN_LEN,
                                          f"{len(row.institutional_structure or '')} chars on institutions"),
        "enforceability": _score(len(row.enforceability or "") >= MIN_LEN,
                                 f"{len(row.enforceability or '')} chars on enforcement"),
        "remedies": _score(len(row.remedies or "") >= MIN_LEN, f"{len(row.remedies or '')} chars on remedies"),
        "divergences": _score(bool(row.divergences), f"{len(row.divergences or [])} divergence(s) listed"),
        "transferability": _score(len(row.transferability_rationale or "") >= MIN_LEN
                                  and 0.0 < row.transferability_score <= 1.0,
                                  "transferability score with stated rationale"),
    }
    total = sum(DEPTH_COMPONENTS[k] * v["value"] for k, v in components.items())
    gaps = [k for k, v in components.items() if v["value"] < 1.0]
    verdict = ("substantive" if total >= 0.75 else
               "partial" if total >= 0.45 else
               "superficial — restates foreign law without comparing it")
    return DepthReport(code=row.code, jurisdiction=row.jurisdiction, score=total,
                       components=components, verdict=verdict, gaps=gaps)


def _score(condition: bool, basis: str) -> dict:
    return {"value": 1.0 if condition else 0.0, "read": basis}


def matrix(session: Session, project_id: int) -> list[dict]:
    rows = []
    graded = {r["code"]: r for r in depth_check(session, project_id)}
    for row in session.scalars(select(models.ComparativeAnalysis).where(
            models.ComparativeAnalysis.project_id == project_id)
            .order_by(models.ComparativeAnalysis.jurisdiction,
                      models.ComparativeAnalysis.code)).all():
        authority = row.authority
        rows.append({
            "code": row.code, "jurisdiction": row.jurisdiction,
            "instrument": row.instrument, "topic": row.topic,
            "functional_equivalent": row.functional_equivalent,
            "selection_rationale": row.selection_rationale,
            "legal_principles": row.legal_principles or [],
            "divergences": row.divergences or [], "convergences": row.convergences or [],
            "remedies": row.remedies, "enforceability": row.enforceability,
            "institutional_structure": row.institutional_structure,
            "transferability_score": row.transferability_score,
            "transferability_rationale": row.transferability_rationale,
            "transplant_risks": row.transplant_risks,
            "official_url": authority.official_url if authority else "",
            "caveat": row.caveats,
            "depth": graded.get(row.code, {}),
            "verification_status": row.verification_status.value,
            "binding_in_india": False,
            "is_sample_data": bool(row.is_sample_data),
        })
    return rows


def _foreign_instruments(session: Session, project_id: int) -> list[dict]:
    out = []
    for a in session.scalars(select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == project_id)).all():
        jurisdiction = (a.jurisdiction or "").strip()
        if not jurisdiction or jurisdiction.lower() in ("india", "in"):
            continue
        out.append({"code": a.code, "title": a.short_citation or a.full_citation,
                    "jurisdiction": jurisdiction, "official_url": a.official_url,
                    "verification_status": a.verification_status.value})
    return out


def _word_overlap(a: str, b: str) -> float:
    ta = {w for w in re.findall(r"[a-z]{4,}", (a or "").lower())}
    tb = {w for w in re.findall(r"[a-z]{4,}", (b or "").lower())}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)
