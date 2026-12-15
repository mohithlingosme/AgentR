"""Legal-accuracy rules: case-name consistency and statutory citation correctness.

These are the checks that protect a legal manuscript from the two most damaging
citation errors — naming a case wrongly, and citing a provision that either does not
exist in the instrument or has never been brought into force.
"""
from __future__ import annotations

import difflib
import re

from legalresearch.citation.legal_refs import (
    NOT_CURRENT_STATUSES, SUPERSEDED_STATUSES, provision_number, section_refs_in,
)
from legalresearch.citation.textparse import FORCE_HEDGES, REPEAL_HEDGES, case_name_candidates
from legalresearch.domain.normalise import clean_ws, normalise_text

CASE_TOKEN_RE = re.compile(
    r"\[?\d{4}\]?\s+(?:INSC|SCC\s?ONLINE|SCC|AIR|ILR|CIT|CLT|LT|AD|SC)\b[^\s,;)\]]*"
    r"|\(\d{4}\)\s+\d+\s+[A-Z][A-Za-z.]{1,12}\s+\d+[A-Za-z]?"
)
NAME_CHARS = re.compile(r"[^a-z0-9 ]+")
NAME_SIMILARITY = 0.82


def _name_key(name: str) -> str:
    """Comparable form of a case name: lower, unpunctuated, words spaced."""
    text = normalise_text(clean_ws(name)).replace("\u2019", "'")
    return " ".join(NAME_CHARS.sub(" ", text).split())


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _citation_key(text: str) -> str:
    return re.sub(r"[\s\[\]().,]+", "", normalise_text(text))


def build_case_index(ctx) -> list[dict]:
    """Case rows joined to their authority/source codes for comparison."""
    rows = []
    for case in ctx.cases:
        authority = ctx.authorities.get(getattr(case, "authority_id", -1))
        source = ctx.sources_by_id.get(getattr(authority, "source_id", -1)) if authority else None
        rows.append({
            "case": case,
            "name": clean_ws(case.case_name),
            "key": _name_key(case.case_name),
            "neutral": _citation_key(getattr(case, "neutral_citation", "") or ""),
            "reports": {_citation_key(c) for c in (case.indian_citations or []) if clean_ws(c)},
            "code": getattr(source, "code", "") or getattr(authority, "code", ""),
        })
    return rows


def case_name_issues(ctx) -> None:
    """One case under two spellings, or one name carrying two neutral citations."""
    canonical = build_case_index(ctx)
    if not canonical:
        return

    for i, row in enumerate(canonical):
        for other in canonical[i + 1:]:
            same_name = row["key"] == other["key"]
            ratio = _similarity(row["key"], other["key"])
            shares_citation = bool(
                (row["neutral"] and row["neutral"] == other["neutral"]) or (row["reports"] & other["reports"])
            )
            if same_name and row["neutral"] and other["neutral"] and row["neutral"] != other["neutral"]:
                ctx.add("INCONSISTENT_CASE_NAME", "high",
                        f"the case name {row['name'][:60]!r} is recorded with two different neutral "
                        f"citations ({row['code']} and {other['code']})",
                        location=f"cases {row['code']} / {other['code']}",
                        fix_hint="Confirm which decision each record describes: an identical name with a "
                                 "different citation usually means one record is wrong or duplicated.")
            elif shares_citation and not same_name and ratio >= 0.85:
                ctx.add("INCONSISTENT_CASE_NAME", "high",
                        f"one judgment appears under two spellings: {row['name'][:60]!r} vs "
                        f"{other['name'][:60]!r} (similarity {ratio:.2f}, same reported citation)",
                        location=f"cases {row['code']} / {other['code']}",
                        fix_hint="Adopt the spelling on the cover page of the report and correct every "
                                 "citation of it.")
            elif not same_name and ratio >= 0.93:
                ctx.add("INCONSISTENT_CASE_NAME", "medium",
                        f"case names are near-identical but not the same: {row['name'][:60]!r} vs "
                        f"{other['name'][:60]!r}",
                        location=f"cases {row['code']} / {other['code']}",
                        fix_hint="Confirm these are genuinely different disputes before keeping both spellings.")

    _manuscript_name_issues(ctx, canonical)


def _manuscript_name_issues(ctx, canonical: list[dict]) -> None:
    """Names and citations as written in the manuscript, compared to the register."""
    from legalresearch.citation.textparse import blocks as split_blocks

    for block in split_blocks(ctx.text):
        if block.kind == "heading":
            continue
        cited = _owned_citations(block.text, canonical)
        for raw_name, _loc in case_name_candidates(block.text):
            key = _name_key(raw_name)
            # The register's own spelling (or the reverse) is not an inconsistency.
            if any(c["key"] == key or c["key"] in key or key in c["key"] for c in canonical):
                continue
            scored = [(c, _similarity(key, c["key"])) for c in canonical]
            scored = [pair for pair in scored if pair[1] >= NAME_SIMILARITY]
            if not scored:
                continue
            best, score = max(scored, key=lambda x: x[1])
            conflict = [c for c, _ in cited if c["code"] != best["code"]]
            detail = (
                f", and the same passage cites {conflict[0]['name'][:50]!r}'s citation"
                if conflict else ""
            )
            ctx.add("INCONSISTENT_CASE_NAME", "high" if conflict else "medium",
                    f"{block.location}: the manuscript writes {raw_name[:60]!r}, which matches the "
                    f"recorded case {best['name'][:60]!r} only at {score:.2f}{detail}",
                    location=block.location,
                    fix_hint="Copy the party names exactly as reported; a variant spelling breaks "
                             "pinpoint verification and any later citation audit.")


def _owned_citations(text: str, canonical: list[dict]) -> list[tuple[dict, str]]:
    out = []
    for match in CASE_TOKEN_RE.finditer(text or ""):
        key = _citation_key(match.group(0))
        for row in canonical:
            if key and (key == row["neutral"] or key in row["reports"]):
                out.append((row, match.group(0)))
                break
    return out


def _is_case_authority(authority) -> bool:
    """True when this register row is a judgment rather than a legislative instrument."""
    try:
        return getattr(authority, "case", None) is not None
    except Exception:  # unattached/detached row: fall back to the citation text
        return bool(re.search(r"\bv(?:s?|ersus)?\.?\s", str(getattr(authority, "full_citation", "") or "")))


def statutory_issues(ctx) -> None:
    """Section references, currency and commencement, checked block by block."""
    for authority in ctx.authorities.values():
        if _is_case_authority(authority):
            continue           # judgments are checked by case_name_issues, not as statutes
        status = clean_ws(str(getattr(authority, "legal_status", "") or "")).upper()
        names = _authority_names(ctx, authority)
        if not names:
            continue
        known = {
            provision_number(getattr(p, "provision_ref", ""))
            for p in (getattr(authority, "provisions", []) or [])
        }
        known.discard("")
        for block in ctx.blocks:
            if block.kind == "heading" or not _mentions(block.text, names):
                continue
            _check_sections(ctx, authority, block, known, names)
            _check_currency(ctx, authority, status, block, ctx.today)
        _check_record_dates(ctx, authority, status, ctx.today)


def _authority_names(ctx, authority) -> list[str]:
    source = ctx.sources_by_id.get(getattr(authority, "source_id", -1))
    raw_names = [
        getattr(authority, "full_citation", ""), getattr(authority, "short_citation", ""),
        getattr(source, "title", "") if source else "",
    ]
    names: list[str] = []
    for raw in raw_names:
        key = _name_key(str(raw or ""))
        if len(key) >= 6 and key not in names:
            names.append(key)
    return names


def _mentions(text: str, names: list[str]) -> bool:
    hay = _name_key(text)
    return any(name in hay for name in names)


def _check_sections(ctx, authority, block, known: set[str], names: list[str]) -> None:
    """Attribute section refs only when the block names exactly one instrument."""
    hits = [a for a in ctx.authorities.values() if _mentions(block.text, _authority_names(ctx, a))]
    if len(hits) > 1:
        ctx.add("INCORRECT_STATUTORY_CITATION", "low",
                f"{block.location}: this passage cites {len(hits)} instruments at once, so the section "
                "references could not be attributed automatically",
                location=block.location,
                fix_hint="Name the instrument next to each section reference so the check can attribute it.")
        return
    if len(hits) == 0 or not known:
        if names and not known:
            ctx.add("INCORRECT_STATUTORY_CITATION", "low",
                    f"{block.location}: {authority.code} is cited but no provisions of it are recorded, "
                    "so the section reference could not be checked",
                    location=f"{block.location} ({authority.code})",
                    fix_hint="Record the provisions relied on in statutory_provisions to make the citation checkable.")
        return
    primary = min(names, key=len)
    for raw in section_refs_in(block.text):
        if raw in known:
            continue
        labels = ", ".join(sorted(ctx.provision_labels.get(authority.id, []))[:8]) or "none recorded"
        ctx.add("INCORRECT_STATUTORY_CITATION", "high",
                f"{block.location}: the manuscript cites section {raw} of {primary!r}, but the provisions "
                f"recorded for {authority.code} are {labels}",
                location=f"{block.location} ({authority.code})",
                fix_hint="Verify the provision against the current official text, or add it to the "
                         "instrument's provisions so the citation can be checked.")


def _check_currency(ctx, authority, status: str, block, today: str) -> None:
    lowered = normalise_text(block.text)
    if status in SUPERSEDED_STATUSES and not any(h in lowered for h in REPEAL_HEDGES):
        ctx.add("INCORRECT_STATUTORY_CITATION", "high",
                f"{block.location}: {authority.code} is recorded as {status.lower()} but is cited as "
                "though it were still operative",
                location=block.location,
                fix_hint="Say that the instrument was repealed/superseded and cite the replacing law.")
    if status in NOT_CURRENT_STATUSES and not any(h in lowered for h in FORCE_HEDGES):
        ctx.add("INCORRECT_STATUTORY_CITATION", "high",
                f"{block.location}: {authority.code} is recorded as {status.lower()} yet the passage "
                "reads as though it is in force",
                location=block.location,
                fix_hint="State the commencement position (notified but uncommenced, or partially "
                         "notified), or cite an instrument that is actually operative.")
    commenced = getattr(authority, "commencement_date", None)
    if commenced and today and str(commenced) > today and not any(h in lowered for h in FORCE_HEDGES):
        ctx.add("INCORRECT_STATUTORY_CITATION", "high",
                f"{block.location}: {authority.code} commences only on {commenced}, later than the "
                "date the manuscript writes from",
                location=block.location,
                fix_hint="Put the provision in the conditional, or state the commencement date.")
    if status == "UNDER_CHALLENGE" and "challeng" not in lowered:
        ctx.add("INCORRECT_STATUTORY_CITATION", "medium",
                f"{block.location}: {authority.code} is recorded as under challenge; the passage does "
                "not say so",
                location=block.location,
                fix_hint="Note the pending challenge and its current status.")


def _check_record_dates(ctx, authority, status: str, today: str) -> None:
    """A record whose own dates contradict its legal_status is itself a finding."""
    commenced = getattr(authority, "commencement_date", None)
    if status in NOT_CURRENT_STATUSES and commenced and today and str(commenced) <= today:
        ctx.add("INCORRECT_STATUTORY_CITATION", "medium",
                f"{authority.code}: legal_status says {status.lower()} but a commencement date of "
                f"{commenced} is recorded",
                location=f"authority {authority.code}",
                fix_hint="Re-check the commencement notification and align the status with the dates.")
    if status in SUPERSEDED_STATUSES and not getattr(authority, "repealed_on", None):
        ctx.add("INCORRECT_STATUTORY_CITATION", "low",
                f"{authority.code}: marked {status.lower()} with no repeal date recorded",
                location=f"authority {authority.code}",
                fix_hint="Record the repeal date and the instrument that replaced it.")
