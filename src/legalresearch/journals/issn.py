"""ISSN validation and the corroborating (non-authoritative) registration lookups.

Authoritative versus corroborating — this distinction is the whole point of the module
--------------------------------------------------------------------------------------------
The **authoritative** record for an ISSN is the register held by the
*ISSN International Centre* (Centre international de l'ISSN, Sevres), not any of the
adapters in this file.

Every candidate free machine-readable route to that register was probed live on
2026-12-11 from this workstation before this module was written. Results:

    https://issn.ie-online.com/                 -> DNS NXDOMAIN. The host does not exist.
                                                   It is not an ISSN IC service of any kind.
    https://api.issn.org/                       -> HTTP 403, "Forbidden Access. Please
                                                   provide your personnal token in your
                                                   request." Subscription/token-gated, so
                                                   NOT free and NOT usable here.
    https://portal.issn.org/resource/ISSN/0028-0836   -> HTTP 200, but text/html only.
                                                   `Accept: application/json` is ignored and
                                                   still returns HTML; `.json` returns
                                                   HTTP 400 "Invalid linked data mode".
    https://portal.issn.org/resource/ISSN/9999-9999   -> HTTP 400 Bad Request, i.e. the
                                                   portal does not distinguish "unknown
                                                   ISSN" from "malformed request" by status.
    https://www.issn.org/                       -> HTTP 200 (the organisation's site, which
                                                   points at the same portal).

Consequence, per the honesty rules for this product: **there is no verified free official
ISSN lookup endpoint, so this module deliberately implements no `issn_lookup_online`.**
Silently HTML-scraping the portal would also be wrong on its own terms — the portal's
robots.txt carries `Disallow: /resource/ISSN/*?` (query strings blocked), a
`Crawl-delay: 1`, and explicit `User-agent: GPTBot / ClaudeBot / ChatGPT-User
Disallow: /` blocks, i.e. the ISSN IC has opted out of automated agent harvesting.

The authoritative check is therefore a **human** check at this exact verified URL:

    https://portal.issn.org/resource/ISSN/<NNNN-NNNX>

(e.g. https://portal.issn.org/resource/ISSN/0028-0836 for Nature). Use
`issn_portal_url()` to build it. `manual_check_instructions()` returns the wording the
researcher should be shown.

What the implemented lookups ARE good for
-----------------------------------------
`crossref_journal_record()` and `openalex_source_record()` are **corroborating** only.
They are third-party registers that each maintain their own ISSN mirror. They can show
that some publisher/index body associates an ISSN with a title, which is useful for
cross-checking a title↔ISSN pairing. They cannot establish registration, and a hit in
either one is not evidence of quality or of legitimacy. Two live examples of why:

  * `https://api.crossref.org/journals/1234-5678` returns HTTP **200** with the title
    "Test s Publication" and publisher "Unmaintained records". A Crossref journal record
    therefore exists for a placeholder ISSN — presence proves nothing.
  * `https://api.crossref.org/journals/0000-0000` returns HTTP **404**.

Only `is_valid_issn()` is authoritative about anything, and it is authoritative only
about the *checksum*: a well-formed ISSN is not evidence of a real journal.
"""
from __future__ import annotations

import re
from typing import Any

from legalresearch.domain.normalise import clean_ws

# --------------------------------------------------------------------------------- syntax

ISSN_DIGITS = 7  # the first seven characters are always digits; the eighth is the check char
_CHECK_CHARS = "0123456789X"
_NON_ISSN_CHARS = re.compile(r"[^0-9Xx]")
_ISSN_IN_TEXT = re.compile(r"\b\d{4}-?\d{3}[\dXx]\b")

#: ISSN values that pass the arithmetic but are structurally meaningless.
JUNK_ISSNS = frozenset({"0000-0000", "1111-1111", "2222-2222", "3333-3333", "4444-4444",
                        "5555-5555", "6666-6666", "7777-7777", "8888-8888", "9999-9999",
                        "0000-0001", "ISSN-0000"})

#: The verified human route to the authoritative register.
ISSN_PORTAL_RESOURCE = "https://portal.issn.org/resource/ISSN/"
ISSN_ORG_SITE = "https://www.issn.org/"

#: Machine-readable status of every ISSN route this product could have used.
ADAPTER_STATUS: dict[str, dict[str, str]] = {
    "issn_international_centre_register": {
        "role": "AUTHORITATIVE",
        "transport": "human portal check",
        "url": "https://portal.issn.org/resource/ISSN/<NNNN-NNNX>",
        "verified_http": "200 (HTML) for a real ISSN; 400 for a bogus one",
        "automated": "no — no free machine-readable API; api.issn.org is 403 token-gated",
    },
    "issn_ie_online_com": {
        "role": "NONE — not an ISSN IC service",
        "transport": "n/a",
        "url": "https://issn.ie-online.com/",
        "verified_http": "DNS NXDOMAIN (host does not resolve)",
        "automated": "no — not implemented",
    },
    "crossref_journals": {
        "role": "CORROBORATING",
        "transport": "GET https://api.crossref.org/journals/{issn}",
        "url": "https://api.crossref.org/journals/0028-0836",
        "verified_http": "200 JSON; 404 unknown; 200-with-placeholder-title for 1234-5678",
        "automated": "yes",
    },
    "openalex_sources": {
        "role": "CORROBORATING",
        "transport": "GET https://api.openalex.org/sources?filter=issn:{issn}",
        "url": "https://api.openalex.org/sources?filter=issn:0028-0836",
        "verified_http": "200 JSON, results[] empty when unknown",
        "automated": "yes",
    },
    "issn_checksum": {
        "role": "SYNTACTIC ONLY",
        "transport": "local mod-11 arithmetic, no network",
        "url": "",
        "verified_http": "n/a",
        "automated": "yes",
    },
}


# ------------------------------------------------------------------------------ validation
def normalise_issn(raw: object) -> str:
    """Return the canonical `NNNN-NNNX` uppercase form, or `''` if not ISSN-shaped.

    Accepts the forms that actually appear in scraped metadata: `00280836`, `0028-0836`,
    `0028 0836`, `ISSN 0028-0836`, lowercase `x` check digits.
    """
    if raw is None:
        return ""
    text = _NON_ISSN_CHARS.sub("", str(raw).strip().upper())
    if len(text) != 8:
        return ""
    if not text[:ISSN_DIGITS].isdigit():
        return ""
    if text[7] not in _CHECK_CHARS:
        return ""
    return f"{text[:4]}-{text[4:]}"


def is_valid_issn(raw: object) -> bool:
    """True only for a structurally correct ISSN with a correct mod-11 check character.

    This validates the *identifier*, never the journal. It rejects `0000-0000` and other
    all-identical-digit junk explicitly, because those satisfy the checksum arithmetic
    (for `0000-0000` the computed check digit is 0) and would otherwise pass.
    """
    canonical = normalise_issn(raw)
    if not canonical:
        return False
    compact = canonical.replace("-", "")
    body, check = compact[:ISSN_DIGITS], compact[7]
    if body == "0000000":
        return False
    if len(set(body + check)) == 1:          # 1111-1111 style junk
        return False
    if canonical in JUNK_ISSNS:
        return False
    weighted = sum(int(d) * weight for d, weight in zip(body, range(8, 1, -1)))
    expected = (11 - (weighted % 11)) % 11
    return check == ("X" if expected == 10 else str(expected))


def issn_check_digit(body7: str) -> str:
    """The check character ("0"-"9" or "X") for a 7-digit ISSN body.

    Provided so tests and fixtures can build a real, checksum-valid ISSN from any body
    instead of hard-coding one.
    """
    digits = _NON_ISSN_CHARS.sub("", str(body7)).upper()
    if len(digits) != ISSN_DIGITS or not digits.isdigit():
        raise ValueError("issn_check_digit needs exactly 7 digits")
    weighted = sum(int(d) * weight for d, weight in zip(digits, range(8, 1, -1)))
    expected = (11 - (weighted % 11)) % 11
    return "X" if expected == 10 else str(expected)


def extract_issns(text: str | None) -> list[str]:
    """Every checksum-valid ISSN appearing in free text, canonicalised and de-duplicated."""
    out: list[str] = []
    for match in _ISSN_IN_TEXT.finditer(text or ""):
        issn = normalise_issn(match.group(0))
        if issn and is_valid_issn(issn) and issn not in out:
            out.append(issn)
    return out


def issns_agree(*raws: object) -> bool:
    """True when every supplied value canonicalises to the same ISSN (ignoring blanks)."""
    seen = {n for n in (normalise_issn(r) for r in raws) if n}
    return len(seen) <= 1


# ---------------------------------------------------------------------------- manual route
def issn_portal_url(issn: object) -> str:
    """The verified authoritative URL a human must open for this ISSN ("" if no ISSN)."""
    canonical = normalise_issn(issn)
    return f"{ISSN_PORTAL_RESOURCE}{canonical}" if canonical else ""


def manual_check_instructions(issn: object = "", title: object = "") -> str:
    """Wording for the operator. Deliberately states what a machine cannot establish."""
    target = issn_portal_url(issn) or (
        f"{ISSN_PORTAL_RESOURCE}<the journal's ISSN>"
    )
    who = f" for {clean_ws(str(title))!r}" if title else ""
    return (
        f"Open the ISSN International Centre record{who} at {target} and compare the "
        f"registered title, publisher, medium (print/electronic) and ISSN-L against this "
        f"record. The ISSN International Centre register is the authoritative source for "
        f"ISSN assignment; the Crossref and OpenAlex records stored on this row are "
        f"third-party mirrors and are corroborating only. The portal has no free "
        f"machine-readable endpoint (api.issn.org requires a subscription token and "
        f"portal.issn.org serves HTML only, with automated access disallowed), so this "
        f"cannot be checked by software."
    )


# ---------------------------------------------------------------- corroborating lookups
def _provider_error_types() -> tuple[type[BaseException], ...]:
    from legalresearch.providers.http import ProviderUnavailable

    return (ProviderUnavailable,)


def crossref_journal_record(http: Any, issn: object) -> dict[str, Any] | None:
    """`message` from https://api.crossref.org/journals/{issn}, or None if not held there.

    Corroborating only. A record can exist for a placeholder title, and Crossref will
    happily answer 200 for a journal that has no DOIs.
    """
    canonical = normalise_issn(issn)
    if not canonical:
        return None
    try:
        payload = http.get_json(
            f"https://api.crossref.org/journals/{canonical}",
            provider="crossref",
            cost_class=_cost_class(),
            purpose=f"corroborating ISSN/title record for {canonical}",
        )
    except _provider_error_types():
        return None
    if not isinstance(payload, dict):
        return None
    message = payload.get("message")
    return message if isinstance(message, dict) else None


def openalex_source_record(http: Any, issn: object) -> dict[str, Any] | None:
    """First OpenAlex `sources` row whose mirrored ISSN list contains `issn`, else None.

    Corroborating only. OpenAlex maintains its own ISSN mirror and can lag or disagree
    with the ISSN International Centre.
    """
    canonical = normalise_issn(issn)
    if not canonical:
        return None
    try:
        payload = http.get_json(
            "https://api.openalex.org/sources",
            provider="openalex",
            params={"filter": f"issn:{canonical}", "per-page": "5"},
            cost_class=_cost_class(),
            purpose=f"corroborating ISSN/title record for {canonical}",
        )
    except _provider_error_types():
        return None
    results = (payload or {}).get("results") or []
    for row in results:
        mirrored = {_NON_ISSN_CHARS.sub("", str(v).upper()) for v in (row.get("issn") or [])}
        if canonical.replace("-", "") in mirrored or not mirrored:
            return row
    return results[0] if results else None


def issn_lookup_corroborating(http: Any, issn: object) -> dict[str, Any]:
    """Checksum + both mirrors in one dict. Never claims authority over the ISSN IC.

    `authoritative` is always False and `authoritative_check` always points a human at
    the ISSN International Centre portal — that is the honest shape of this result.
    """
    canonical = normalise_issn(issn)
    crossref = crossref_journal_record(http, canonical) if canonical else None
    openalex = openalex_source_record(http, canonical) if canonical else None
    titles = {"crossref": clean_ws(str((crossref or {}).get("title") or "")) or None}
    titles["openalex"] = clean_ws(str((openalex or {}).get("display_name") or "")) or None
    return {
        "issn": canonical,
        "checksum_valid": is_valid_issn(canonical) if canonical else False,
        "authoritative": False,
        "authoritative_source": "ISSN International Centre (manual portal check)",
        "authoritative_check": manual_check_instructions(canonical),
        "corroborating": {
            "crossref": {
                "found": bool(crossref),
                "title": titles["crossref"],
                "publisher": clean_ws(str((crossref or {}).get("publisher") or "")) or None,
                "reported_issns": [normalise_issn(v) for v in ((crossref or {}).get("ISSN") or [])],
                "total_dois": ((crossref or {}).get("counts") or {}).get("total-dois"),
                "url": f"https://api.crossref.org/journals/{canonical}" if canonical else "",
            },
            "openalex": {
                "found": bool(openalex),
                "title": titles["openalex"],
                "type": (openalex or {}).get("type"),
                "country_code": (openalex or {}).get("country_code"),
                "reported_issns": [normalise_issn(v) for v in ((openalex or {}).get("issn") or [])],
                "url": (openalex or {}).get("id") or "",
            },
        },
        "note": (
            "Crossref and OpenAlex hold their own ISSN mirrors; agreement between them is "
            "corroboration, not registration. Presence in either register is not evidence of "
            "quality, peer review, or indexing. Registration must be confirmed by a human in "
            "the ISSN International Centre portal."
        ),
    }


def _cost_class():
    from legalresearch.domain.enums import CostClass

    return CostClass.FREE


__all__ = [
    "ADAPTER_STATUS",
    "ISSN_ORG_SITE",
    "ISSN_PORTAL_RESOURCE",
    "JUNK_ISSNS",
    "crossref_journal_record",
    "extract_issns",
    "issn_check_digit",
    "issn_lookup_corroborating",
    "issn_portal_url",
    "issns_agree",
    "is_valid_issn",
    "manual_check_instructions",
    "normalise_issn",
    "openalex_source_record",
]
