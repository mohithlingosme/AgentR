"""Bibliography assembly in OSCOLA order.

Only sources that some claim actually cites reach the list when `only_cited` is set,
and every rendered entry carries the gaps its source record produced, so an
incomplete bibliography is visible rather than papered over.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.citation.styles import format_source, normalise_style, record_from_source
from legalresearch.db import models
from legalresearch.domain.enums import SourceKind, SourceType
from legalresearch.domain.normalise import clean_ws, first_author_surname, normalise_title, normalise_doi

CAT_STATUTES = "Primary legal sources — statutes"
CAT_SUBORDINATE = "Primary legal sources — subordinate legislation"
CAT_REGULATOR = "Primary legal sources — regulator instruments"
CAT_CASES = "Cases"
CAT_SCHOLARLY = "Scholarly works"
CAT_POLICY = "Policy documents"
CAT_OTHER = "Other"

CATEGORY_ORDER = (
    CAT_STATUTES, CAT_SUBORDINATE, CAT_REGULATOR, CAT_CASES, CAT_SCHOLARLY, CAT_POLICY, CAT_OTHER,
)

_STATUTE_TYPES = {str(SourceType.STATUTE), str(SourceType.LEGISLATIVE_HISTORY)}
_SUBORDINATE_TYPES = {str(SourceType.SUBORDINATE_LEGISLATION), str(SourceType.GAZETTE_NOTIFICATION)}
_REGULATOR_TYPES = {str(SourceType.REGULATOR_DIRECTION), str(SourceType.REGULATOR_GUIDANCE)}
_SCHOLARLY_KINDS = {str(SourceKind.SCHOLARLY_PUBLICATION), str(SourceKind.SECONDARY_COMMENTARY)}
_POLICY_KINDS = {str(SourceKind.OFFICIAL_POLICY_DOCUMENT)}
_POLICY_TYPES = {str(SourceType.REPORT), str(SourceType.CONSULTATION_PAPER)}

ENTRY_KEYS = (
    "code", "category", "text", "sort_key", "doi", "url", "has_pinpoint", "verification_status",
)


def category_of(source) -> str:
    """Which OSCOLA bibliography block a source belongs to."""
    stype = str(getattr(source, "source_type", "") or "")
    kind = str(getattr(source, "kind", "") or "")
    if stype == str(SourceType.JUDGMENT):
        return CAT_CASES
    if stype in _STATUTE_TYPES:
        return CAT_STATUTES
    if stype in _SUBORDINATE_TYPES:
        return CAT_SUBORDINATE
    if stype in _REGULATOR_TYPES:
        return CAT_REGULATOR
    if kind == str(SourceKind.PRIMARY_LEGAL_AUTHORITY):
        # An authority row without a usable instrument type: decide from its own citation.
        authority = _rel_source(source, "legal_authority")
        if authority is not None and _rel_source(authority, "case") is not None:
            return CAT_CASES
        return CAT_STATUTES
    if kind in _SCHOLARLY_KINDS:
        return CAT_SCHOLARLY
    if kind in _POLICY_KINDS or stype in _POLICY_TYPES:
        return CAT_POLICY
    return CAT_OTHER


def _rel_source(obj, name):
    try:
        return getattr(obj, name, None)
    except Exception:  # detached / transient instance in unit tests
        return None


def cited_source_map(
    session: Session, project_id: int, claim_codes: list[str] | None = None
) -> dict[str, dict]:
    """source code → {pinpoint, claims, has_pinpoint} for every SUPPORTS evidence link.

    `claim_codes` narrows the map to the claims a manuscript actually cites.
    """
    wanted = {clean_ws(c) for c in (claim_codes or []) if clean_ws(c)}
    stmt = (
        select(models.ClaimEvidence, models.ExtractedClaim)
        .join(models.ExtractedClaim, models.ExtractedClaim.id == models.ClaimEvidence.claim_id)
        .where(models.ExtractedClaim.project_id == project_id)
        .order_by(models.ClaimEvidence.id)
    )
    out: dict[str, dict] = {}
    for ev, claim in session.execute(stmt):
        if wanted and claim.code not in wanted:
            continue
        source = ev.source
        if source is None:
            continue
        entry = out.setdefault(source.code, {"source_id": source.id, "claims": [], "pinpoint": "",
                                             "has_pinpoint": False})
        if claim.code not in entry["claims"]:
            entry["claims"].append(claim.code)
        pinpoint = clean_ws(ev.pinpoint) or clean_ws(ev.locator)
        if pinpoint:
            entry["has_pinpoint"] = True
            if not entry["pinpoint"]:
                entry["pinpoint"] = pinpoint
    return out


def build_bibliography(
    session: Session,
    project_id: int,
    style: str = "OSCOLA",
    only_cited: bool = True,
    cited_codes: list[str] | None = None,
) -> list[dict]:
    """Render the project bibliography, grouped and ordered by OSCOLA convention."""
    style_key = normalise_style(style)
    cited = cited_source_map(session, project_id, cited_codes)
    sources = session.scalars(
        select(models.ResearchSource)
        .where(models.ResearchSource.project_id == project_id)
        .order_by(models.ResearchSource.code)
    ).all()
    entries: list[dict] = []
    for source in sources:
        if only_cited and source.code not in cited:
            continue
        link = cited.get(source.code, {})
        pinpoint = clean_ws(str(link.get("pinpoint") or ""))
        rendered = format_source(source, style_key, pinpoint=pinpoint)
        category = category_of(source)
        entries.append({
            "code": source.code,
            "category": category,
            "text": rendered.text,
            "sort_key": _sort_key(source, category, rendered.text),
            "doi": normalise_doi(source.doi),
            "url": clean_ws(source.landing_url or source.url or ""),
            "has_pinpoint": bool(link.get("has_pinpoint")),
            "verification_status": str(source.verification_status),
            "style": rendered.style,
            "gaps": list(rendered.gaps),
            "claims": list(link.get("claims") or []),
        })
    entries.sort(key=lambda e: (CATEGORY_ORDER.index(e["category"]), e["sort_key"], e["code"]))
    return entries


def _sort_key(source, category: str, text: str) -> str:
    """OSCOLA blocks are alphabetical; statutes and cases by title, scholarship by author."""
    rec = record_from_source(source)
    if category in (CAT_CASES, CAT_STATUTES, CAT_SUBORDINATE, CAT_REGULATOR, CAT_POLICY):
        base = rec.title or text
    else:
        base = first_author_surname(rec.authors) or rec.title or text
    year = re.sub(r"\D", "", str(rec.year or ""))[:4] or "0000"
    return f"{normalise_title(base)} {year}"


def dedupe_bibliography(entries: list[dict]) -> list[dict]:
    """Collapse entries whose rendered text is identical, keeping every source code."""
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for entry in entries:
        key = _text_key(entry.get("text", ""))
        if not key:
            out.append(dict(entry, codes=[entry.get("code", "")]))
            continue
        keeper = seen.get(key)
        if keeper is None:
            keeper = dict(entry)
            keeper["codes"] = [entry.get("code", "")]
            seen[key] = keeper
            out.append(keeper)
            continue
        if entry.get("code") and entry["code"] not in keeper["codes"]:
            keeper["codes"].append(entry["code"])
        keeper["claims"] = sorted(set(keeper.get("claims", [])) | set(entry.get("claims") or []))
        keeper["has_pinpoint"] = bool(keeper.get("has_pinpoint")) or bool(entry.get("has_pinpoint"))
        if not keeper.get("doi") and entry.get("doi"):
            keeper["doi"] = entry["doi"]
        if not keeper.get("url") and entry.get("url"):
            keeper["url"] = entry["url"]
        keeper["gaps"] = sorted(set(keeper.get("gaps", [])) | set(entry.get("gaps") or []))
    for entry in out:
        entry.setdefault("codes", [entry.get("code", "")])
    return out


def _text_key(text: str) -> str:
    flat = re.sub(r"[*_]+", "", clean_ws(text)).lower()
    return re.sub(r"\s+", " ", flat)


def group_bibliography(entries: list[dict]) -> list[tuple[str, list[dict]]]:
    """Category blocks in OSCOLA order, empty blocks dropped."""
    blocks: dict[str, list[dict]] = {}
    for entry in entries:
        blocks.setdefault(entry.get("category", CAT_OTHER), []).append(entry)
    ordered = [(cat, blocks[cat]) for cat in CATEGORY_ORDER if cat in blocks]
    extras = [cat for cat in blocks if cat not in CATEGORY_ORDER]
    ordered.extend((cat, blocks[cat]) for cat in sorted(extras))
    return ordered


def bibliography_stat(entries: list[dict]) -> dict:
    """Counts a manuscript export can state honestly alongside the bibliography."""
    return {
        "entries": len(entries),
        "with_pinpoint": sum(1 for e in entries if e.get("has_pinpoint")),
        "with_gaps": sum(1 for e in entries if e.get("gaps")),
        "unverified": sum(1 for e in entries if str(e.get("verification_status")) != "VERIFIED"),
        "by_category": {cat: len(items) for cat, items in group_bibliography(entries)},
    }
