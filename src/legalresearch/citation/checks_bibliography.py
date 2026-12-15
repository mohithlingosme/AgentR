"""Bibliography-facing integrity rules: duplicates, DOI problems, style mixing.

Style detection is deliberately conservative: an entry is only classified when it
carries a distinctive marker of that style, so a plain entry never triggers a false
alarm. The fix hint always asks a human to confirm.
"""
from __future__ import annotations

import re

from legalresearch.domain.normalise import (
    clean_ws, is_valid_doi, normalise_doi, normalise_title,
)

STYLE_SIGNALS: dict[str, list[tuple[str, int]]] = {
    "OSCOLA": [
        (r"<https?://", 1),
        (r"'[^']{5,}'", 2),
        (r"(?<![A-Za-z])s{1,2}\.?\s+[0-9]", 2),
        (r"\bIbid\b", 1),
        (r"\(\d{4}\)\s+[0-9]+\(*", 1),
    ],
    "BLUEBOOK": [
        (r"§", 2),
        (r"\bet al\.", 2),
        (r"\bv\.\s", 1),
        (r"\(India\)\.$", 1),
        (r"\bat ¶", 1),
        (r"\(\d{4}\)\.$", 1),
        (r"\bId\.", 2),
    ],
    "APA7": [
        # Author initials immediately before a parenthetical year: "Sharma, M. (2024)."
        (r"(?:[A-Z]\.){1,3}[^,]{0,10}\((?:1[89]|20)\d{2}[a-z]?\)\.", 2),
        (r"(?:[A-Z]\.){1,3}[^,]{0,10}\(n\.d\.\)", 2),
        (r",\s*&\s+[A-Z][^\s]+,\s*[A-Z]\.", 2),
        (r"\bRetrieved from\b", 1),
    ],
}

DOI_URL_RE = re.compile(r"doi\.org/([^\s>)\]\"',;]+)", re.IGNORECASE)


def classify_style(text: str, threshold: int = 2) -> str:
    """Best-guess style of a rendered citation, or '' when nothing distinctive appears."""
    scores = {
        style: sum(weight for pattern, weight in signals if re.search(pattern, text or ""))
        for style, signals in STYLE_SIGNALS.items()
    }
    best = max(scores, key=lambda s: scores[s])
    if scores[best] < threshold:
        return ""
    runners = [s for s in scores if s != best and scores[s] >= threshold]
    return best if not runners else ""


def duplicate_issues(ctx) -> None:
    """Same DOI, same normalised title, or identical rendered text.

    Entries are read after `dedupe_bibliography`, so an entry may stand for several
    source codes; a merged entry whose `codes` list has two members is itself an
    identical-text duplicate and is reported as one.
    """
    entries = ctx.bibliography
    by_doi: dict[str, list[str]] = {}
    by_title: dict[str, list[str]] = {}
    by_text: dict[str, list[str]] = {}
    for entry in entries:
        codes = sorted(set(entry.get("codes") or [entry["code"]]))
        doi = normalise_doi(entry.get("doi") or "")
        if doi and is_valid_doi(doi):
            by_doi.setdefault(doi, []).extend(codes)
        text_key = re.sub(r"[*_\s]+", " ", clean_ws(entry.get("text", ""))).lower()
        for code in codes:
            source = ctx.sources.get(code)
            title = normalise_title(getattr(source, "title", "") or entry.get("text", "")) if source else ""
            if title:
                by_title.setdefault(title, []).append(code)
            if text_key:
                by_text.setdefault(text_key, []).append(code)

    for kind, buckets, severity in (
        ("DOI", by_doi, "high"), ("normalised title", by_title, "medium"),
        ("identical rendered text", by_text, "medium"),
    ):
        for key, codes in buckets.items():
            unique = sorted(set(codes))
            if len(unique) < 2:
                continue
            ctx.add(
                "DUPLICATE_BIBLIOGRAPHY", severity,
                f"{len(unique)} bibliography entries share the same {kind} "
                f"({', '.join(unique)}; {key[:60]})",
                location=f"bibliography: {' / '.join(unique)}",
                fix_hint=(
                    "Keep one entry and merge the claim links, or record why these are "
                    "genuinely different works (edition, version, translated title)."
                ),
            )


def doi_issues(ctx) -> None:
    """DOIs that fail structural validation, and doi.org links that disagree with the record."""
    checked: set[tuple[str, str]] = set()
    for code, source in ctx.sources.items():
        raw_doi = clean_ws(getattr(source, "doi", "") or "")
        doi = normalise_doi(raw_doi)
        if raw_doi and not is_valid_doi(raw_doi):
            ctx.add(
                "BAD_DOI", "high",
                f"{code} carries a DOI that fails structural validation: {raw_doi[:80]!r}",
                location=f"source {code}",
                fix_hint="Re-read the DOI from the article's own page; a malformed DOI resolves to nothing.",
            )
        urls = [getattr(source, attr, "") or "" for attr in ("url", "landing_url", "fulltext_url")]
        authority = ctx.authorities_by_source.get(source.id)
        if authority is not None:
            urls.append(getattr(authority, "official_url", "") or "")
        for url in urls:
            if "doi.org/" not in url.lower():
                continue
            match = DOI_URL_RE.search(url)
            linked = normalise_doi(match.group(1)) if match else ""
            if not linked or not is_valid_doi(linked):
                continue
            if (code, linked) in checked:
                continue
            checked.add((code, linked))
            if doi and linked != doi:
                ctx.add(
                    "BAD_DOI", "high",
                    f"{code} links to doi.org/{linked} but the record's DOI is {doi}",
                    location=f"source {code}",
                    fix_hint="Make the link and the recorded DOI agree; cite the one you verified.",
                )
    for entry in ctx.bibliography:
        for match in DOI_URL_RE.finditer(entry.get("text", "") or ""):
            linked = normalise_doi(match.group(1))
            record = normalise_doi(getattr(ctx.sources.get(entry["code"]), "doi", "") or "")
            if is_valid_doi(linked) and record and linked != record:
                ctx.add("BAD_DOI", "high",
                        f"bibliography entry {entry['code']} links doi.org/{linked} but records {record}",
                        location=f"bibliography: {entry['code']}",
                        fix_hint="Regenerate the bibliography after correcting the source record.")


def style_issues(ctx, stored: list | None = None) -> None:
    """Entries (or manuscript note text) that do not follow the declared style."""
    verdicts: dict[str, str] = {}
    for entry in ctx.bibliography:
        guess = classify_style(entry.get("text", ""))
        if guess and guess != ctx.style:
            verdicts[entry["code"]] = guess
    for item in stored or []:
        text = item.get("text") if isinstance(item, dict) else str(item)
        code = item.get("code", "stored") if isinstance(item, dict) else "stored"
        guess = classify_style(clean_ws(str(text or "")))
        if guess and guess != ctx.style:
            verdicts[str(code)] = guess

    if verdicts:
        sample = ", ".join(f"{code} as {style}" for code, style in list(verdicts.items())[:6])
        ctx.add(
            "STYLE_INCONSISTENCY", "medium",
            f"bibliography mixes citation styles: declared {ctx.style}, but {sample}",
            location="bibliography",
            fix_hint=f"Re-render every entry in {ctx.style}, or set the manuscript's citation_style "
                     "to the style actually used. Mixed styles in one bibliography read as unfinished.",
        )
    styles = {s for s in verdicts.values()}
    if len(styles) > 1:
        ctx.add("STYLE_INCONSISTENCY", "medium",
                f"entries follow more than one foreign style at once ({', '.join(sorted(styles))})",
                location="bibliography",
                fix_hint="Pick one style for the whole manuscript before submission.")
    body_marks = {
        "BLUEBOOK": "\u00a7",       # section sign
        "APA7": "(n.d.).",
    }
    if ctx.style == "OSCOLA":
        for marker, style in body_marks.items():
            if marker in (ctx.text or ""):
                ctx.add("STYLE_INCONSISTENCY", "low",
                        f"the manuscript body contains the {style} marker {marker!r} while the "
                        f"declared style is OSCOLA",
                        location="manuscript body",
                        fix_hint=f"Convert {marker!r} to OSCOLA form, or change citation_style to {style}.")
