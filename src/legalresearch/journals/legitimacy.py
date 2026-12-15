"""Legitimacy checks for a candidate journal, with the verified/unverified line made explicit.

Governing rule for this module
------------------------------
A journal may only be described as indexed in an index after this exact journal's title and
ISSN have been found in that index's **current content list**. Nothing here reaches a paid or
login-gated content list, so the four indexes that matter most in India — Scopus, Web of
Science (ESCI), SSCI and UGC-CARE — are recorded as `NOT_CHECKED`, never as `NOT_INDEXED`
(absence of a check is not evidence of absence) and never as `INDEXED` because the journal's
own website says so.

Which checks are what
---------------------
AUTHORITATIVE (human only, no free machine-readable endpoint):
  * ISSN registration — ISSN International Centre, `https://portal.issn.org/resource/ISSN/...`
    (verified 200 for a real ISSN; `api.issn.org` is 403 token-gated; the portal serves HTML
    only and disallows automated access, so it cannot be checked here — see
    `legalresearch.journals.issn` for the full probe record).
  * Scopus content list, Web of Science Master Journal List, UGC-CARE list, JCR/SSCI —
    all gated behind login or institutional access.

CORROBORATING (automated, implemented here):
  * DOAJ journal record (`issn:` search) — DOAJ is openly queryable, so DOAJ inclusion can be
    honestly verified.
  * Crossref journal record — a DOI-registration record only. Presence is weak evidence:
    probed live, `https://api.crossref.org/journals/1234-5678` returns HTTP 200 with the title
    "Test s Publication" from publisher "Unmaintained records", so a record existing proves
    almost nothing on its own.
  * OpenAlex `sources` record + works count — OpenAlex's own index, and its `listed_in`
    mirror. Neither is any index's content list; `cwts-core` etc. are third-party list labels
    recorded by OpenAlex, used here as signals worth a look, never as verification.

UGC-CARE, and how inclusion must be worded
------------------------------------------
The UGC-CARE list is maintained by the Information for Library and Education Service (ILES)
section of the Human Resource Development Division of the University Grants Commission. It is
a *recognised list of journals for academic assessment purposes*. It is **not** an approval,
accreditation or quality-certification system, and this module never words a note as the UGC
"approving" a journal. Two verified facts are carried into the note text: the CARE search
application at https://ugccare.unipune.ac.in/Apps1 answers HTTP 200 with a **Login** page (so
it is not machine-queryable), and a 24.8 MB PDF snapshot published on the UGC's own site
(`Final_list_of_UGC-CARE_journals.pdf`, verified HTTP 200) is captioned as the list "as on
February 10, 2025" and described as discontinued, so the current status of the list must
itself be confirmed with UGC before reliance.

Nothing in this module submits, pays, or emails anyone.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from legalresearch.db import models
from legalresearch.domain.enums import CostClass, VerificationStatus
from legalresearch.domain.normalise import clean_ws, containment, normalise_title
from legalresearch.domain.timeutils import utc_now
from legalresearch.journals.issn import (
    is_valid_issn, manual_check_instructions, normalise_issn,
)
from legalresearch.services.projects import audit

log = logging.getLogger(__name__)

#: Recorded in `status` when a check could not be performed. Distinct from NOT_INDEXED,
#: which this module never writes.
NOT_CHECKED = "NOT_CHECKED"

DOAJ_JOURNALS_SEARCH = "https://doaj.org/api/v3/search/journals/"
OPENALEX_SOURCES = "https://api.openalex.org/sources"
CROSSREF_JOURNALS = "https://api.crossref.org/journals/"

#: Indexes a machine cannot verify, with the exact official page a human must open.
#: Every URL below was fetched on 2026-12-11 and its status is recorded in `reachable`.
MANUAL_CHECK_TARGETS: dict[str, dict[str, str]] = {
    "Scopus": {
        "list": "Scopus source list (Elsevier)",
        "url": "https://www.elsevier.com/products/scopus/content",
        "reachable": "200 (content description page; the searchable source list at "
                     "https://www.scopus.com/sources returned 403 Cloudflare, i.e. it needs "
                     "institutional access)",
        "how": "In the Scopus Sources list, search by the exact journal title and by the ISSN, "
               "then open the source record and confirm the coverage years include the years "
               "you intend to cite. Active coverage and ceased coverage are different things.",
    },
    "Web of Science (ESCI)": {
        "list": "Web of Science Master Journal List (Clarivate)",
        "url": "https://mjl.clarivate.com/",
        "reachable": "200",
        "how": "Search the Master Journal List by ISSN, open the record and read which Web of "
               "Science editions cover it and from which year. ESCI, AHCI and SCIE are separate "
               "citations indexes; the list does not say a journal is in all of them.",
    },
    "SSCI": {
        "list": "Social Sciences Citation Index, via Journal Citation Reports (Clarivate)",
        "url": "https://mjl.clarivate.com/",
        "secondary_url": "https://jcr.clarivate.com/jcr/home",
        "reachable": "200 and 200",
        "how": "Confirm SSCI membership in the Master Journal List record, then (if a metric is "
               "needed) the journal's JCR edition. JCR answers are subscription-gated.",
    },
    "UGC-CARE": {
        "list": "UGC-CARE list of journals — maintained by the Information for Library and "
                "Education Service (ILES) section of the Human Resource Development Division "
                "of the University Grants Commission",
        "url": "https://ugccare.unipune.ac.in/Apps1",
        "secondary_url": "https://www.ugc.gov.in/",
        "list_document": "https://www.ugc.gov.in/e-book/Final_list_of_UGC-CARE_journals.pdf",
        "reachable": "200 (the application returns a Login page, so it is not machine "
                     "queryable); UGC site 200; the 24.8 MB PDF list 200",
        "how": "Search the CARE journal list by the exact registered title and by ISSN-L, and "
               "check the subject and the inclusion year. Also check on the UGC site whether "
               "the list is still maintained: the PDF published on ugc.gov.in is captioned "
               "'as on February 10, 2025' and described as discontinued.",
    },
}

CARE_WORDING = (
    "UGC-CARE is a recognised list of journals maintained by the Information for Library and "
    "Education Service (ILES) section of the Human Resource Development Division of the UGC, "
    "used for academic assessment purposes. Appearing on it is not an approval, an "
    "accreditation, or a quality certification by the UGC, and must not be described as the "
    "UGC approving the journal."
)

#: Every index `check_indexing` produces a row for, verifiable and non-verifiable alike.
CANDIDATE_INDEXES = (
    "DOAJ", "Crossref", "OpenAlex", "Scopus", "Web of Science (ESCI)", "SSCI", "UGC-CARE",
)


# ------------------------------------------------------------------------------- utilities
def _now_iso() -> str:
    return utc_now().isoformat(timespec="seconds")


def _journal(session: Session, journal_id: int) -> models.Journal:
    journal = session.get(models.Journal, journal_id)
    if journal is None:
        raise ValueError(f"journal {journal_id} not found")
    return journal


def _issns(journal: models.Journal) -> list[str]:
    out: list[str] = []
    for value in (journal.issn_print, journal.issn_electronic, journal.oissn):
        canonical = normalise_issn(value)
        if canonical and canonical not in out:
            out.append(canonical)
    return out


def _first_issn(journal: models.Journal) -> str:
    issns = _issns(journal)
    return issns[0] if issns else ""


def _get_json(http: Any, url: str, provider: str, purpose: str, **params) -> Any:
    return http.get_json(url, provider=provider, params=params or None,
                         cost_class=CostClass.FREE, purpose=purpose)


def _fetch_text(http: Any, url: str, provider: str, purpose: str) -> dict:
    """Fetch a page for quoting. Returns {ok, status, text, error, blocked_reason}."""
    try:
        result = http.get(url, provider=provider, cost_class=CostClass.FREE, purpose=purpose)
    except Exception as exc:
        name = type(exc).__name__
        blocked = name in {"BlockedByBudget"}
        return {"ok": False, "status": None, "text": "", "error": f"{name}: {exc}",
                "blocked_reason": "cost controller or robots.txt refused the request" if blocked else ""}
    body = getattr(result, "body", result if isinstance(result, str) else "")
    status = getattr(result, "status_code", 200)
    if status and status >= 400:
        return {"ok": False, "status": status, "text": "", "error": f"HTTP {status}"}
    return {"ok": True, "status": status, "text": body or "", "error": ""}


def _strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", text or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#39;", "'")
                .replace("&quot;", '"').replace("&gt;", ">").replace("&lt;", "<"))
    return clean_ws(text)


def _merge_checks(existing: list[dict], fresh: list[dict]) -> list[dict]:
    """Replace rows for the same index, keep everything else. Order = first seen."""
    by_index = {str(r.get("index", "")): r for r in (existing or []) if isinstance(r, dict)}
    for row in fresh:
        by_index[str(row.get("index", ""))] = row
    return list(by_index.values())


def _add_flags(journal: models.Journal, flags: list[str]) -> None:
    current = list(journal.red_flags or [])
    for flag in flags:
        if flag and flag not in current:
            current.append(flag)
    journal.red_flags = current


# ------------------------------------------------------------------------ manual check stub
def manual_check_stub(index: str, instructions_url: str = "", *, claimed: bool | None = None,
                      note: str = "", basis: str = "manual") -> dict:
    """A row that records an honest non-check.

    `verified` is False and `status` is NOT_CHECKED by construction: this module has no
    route to the index's current content list, so it records that fact instead of inventing
    coverage or inferring absence.
    """
    known = MANUAL_CHECK_TARGETS.get(index, {})
    url = instructions_url or known.get("url") or ""
    detail = known.get("how") or "Open the official list and search by exact title and by ISSN."
    return {
        "index": index,
        "claimed": claimed,
        "verified": False,
        "status": NOT_CHECKED,
        "basis": basis,
        "checked_at": _now_iso(),
        "evidence_url": url,
        "authoritative_list": known.get("list", index),
        "manual_instructions": (
            f"{detail} Record the coverage years shown, and screenshot or cite the result with "
            f"the date you looked."
        ),
        "note": (
            (note + " ") if note else ""
        ) + (
            "NOT CHECKED BY SOFTWARE: the current content list of this index is not reachable "
            "through any free machine-readable endpoint from this platform, so no claim about "
            "membership in it is being made in either direction. A human researcher must open "
            f"the official page{f' at {url}' if url else ''} and look for this exact title and "
            "ISSN. Absence of a check here is NOT evidence that the journal is unindexed."
        ) + (f" {CARE_WORDING}" if index == "UGC-CARE" else ""),
    }


# -------------------------------------------------------------------- 1. ISSN identity
def check_issn_identity(http: Any, session: Session, journal_id: int) -> dict:
    """Corroborate title↔ISSN across Crossref, OpenAlex and DOAJ.

    Disagreement is reported as the red flag `TITLE_ISSN_MISMATCH` with each source's own
    answer listed. Nothing here picks a "winner": resolving a conflict is a human act at the
    ISSN International Centre portal, because that is the only authoritative register.
    """
    journal = _journal(session, journal_id)
    issn = _first_issn(journal)
    observed: dict[str, str | None] = {}
    sources_checked: list[str] = []
    evidence: dict[str, Any] = {}

    if not issn:
        result = {
            "journal_id": journal.id, "code": journal.code, "issn": "",
            "observed_titles": {}, "agreement": "NO_ISSN",
            "checksum_valid": False, "verified": False, "status": NOT_CHECKED,
            "red_flags": ["NO_ISSN"],
            "authoritative_check": manual_check_instructions("", journal.title),
            "note": "This record has no ISSN at all, so there is nothing to corroborate. An "
                    "ISSN is a precondition for any indexing claim: ask the operator for the "
                    "journal's ISSN and confirm it at the ISSN International Centre portal.",
        }
        _add_flags(journal, ["NO_ISSN"])
        journal.last_checked_at = utc_now()
        session.flush()
        audit(session, journal.project_id, "journal.issn_identity", "journal", journal.id,
              after={"agreement": "NO_ISSN"}, actor="legitimacy_agent", actor_kind="AGENT")
        return result

    # Crossref
    crossref = None
    try:
        payload = _get_json(http, f"{CROSSREF_JOURNALS}{issn}", "crossref",
                            f"corroborate ISSN {issn} title")
        crossref = (payload or {}).get("message") or None
    except Exception as exc:
        evidence["crossref_error"] = f"{type(exc).__name__}: {exc}"
    if isinstance(crossref, dict):
        sources_checked.append("crossref")
        title = clean_ws(str(crossref.get("title") or ""))
        observed["crossref"] = title or None
        mirrored = [normalise_issn(v) for v in (crossref.get("ISSN") or [])]
        evidence["crossref"] = {
            "title": title, "publisher": clean_ws(str(crossref.get("publisher") or "")),
            "mirrored_issns": [m for m in mirrored if m],
            "total_dois": ((crossref.get("counts") or {}).get("total-dois")),
            "url": f"{CROSSREF_JOURNALS}{issn}",
        }

    # OpenAlex
    try:
        payload = _get_json(http, OPENALEX_SOURCES, "openalex",
                            f"corroborate ISSN {issn} title", **{"filter": f"issn:{issn}",
                                                                 "per-page": "5"})
        rows = (payload or {}).get("results") or []
    except Exception as exc:
        rows = []
        evidence["openalex_error"] = f"{type(exc).__name__}: {exc}"
    if rows:
        sources_checked.append("openalex")
        best = rows[0]
        title = clean_ws(str(best.get("display_name") or ""))
        observed["openalex"] = title or None
        evidence["openalex"] = {
            "title": title, "type": best.get("type"),
            "publisher": best.get("host_organization_name"),
            "mirrored_issns": [normalise_issn(v) for v in (best.get("issn") or [])],
            "is_suspected_hijacked": best.get("is_suspected_hijacked"),
            "listed_in": best.get("listed_in") or [],
            "url": best.get("id") or "",
        }
        if best.get("is_suspected_hijacked") is True:
            _add_flags(journal, ["OPENALEX_FLAGS_SUSPECTED_HIJACKED"])

    # DOAJ
    try:
        payload = _get_json(http, DOAJ_JOURNALS_SEARCH + issn, "doaj",
                            f"corroborate ISSN {issn} title (DOAJ)")
        doaj_rows = (payload or {}).get("results") or []
    except Exception as exc:
        doaj_rows = []
        evidence["doaj_error"] = f"{type(exc).__name__}: {exc}"
    if doaj_rows:
        sources_checked.append("doaj")
        bib = (doaj_rows[0] or {}).get("bibjson") or {}
        title = clean_ws(str(bib.get("title") or ""))
        observed["doaj"] = title or None
        evidence["doaj"] = {"title": title, "publisher": (bib.get("publisher") or {}).get("name"),
                            "url": f"{DOAJ_JOURNALS_SEARCH}{issn}"}

    ours = normalise_title(journal.title)
    differing = []
    for provider, title in observed.items():
        if not title:
            continue
        if normalise_title(title) != ours:
            differing.append(f"{provider}={title!r}")
    agree_count = sum(1 for t in observed.values() if t and normalise_title(t) == ours)

    flags: list[str] = []
    if not is_valid_issn(issn):
        flags.append("ISSN_CHECKSUM_INVALID")
    if differing:
        # A mirror that names this ISSN under a different title than the record (or than another
        # mirror) is a disagreement worth surfacing. One dissent is enough: requiring two would
        # hide the case where only a single register answers at all. Nothing here decides which
        # title is right — that is a human act at the ISSN International Centre portal.
        flags.append("TITLE_ISSN_MISMATCH")
    if not sources_checked:
        flags.append("ISSN_UNCORROBORATED")

    _add_flags(journal, flags)
    journal.last_checked_at = utc_now()
    if not journal.issn_print:
        journal.issn_print = issn
    session.flush()

    if not sources_checked:
        agreement, status = "UNCORROBORATED", NOT_CHECKED
    elif differing:
        agreement, status = "DISAGREES", "CONTRADICTED"
    elif agree_count:
        agreement, status = "MATCHES", "CORROBORATED"
    else:
        agreement, status = "NO_OVERLAP", NOT_CHECKED

    result = {
        "journal_id": journal.id, "code": journal.code, "issn": issn,
        "checksum_valid": is_valid_issn(issn),
        "recorded_title": journal.title, "observed_titles": observed,
        "sources_checked": sources_checked, "evidence": evidence,
        "agreement": agreement, "status": status,
        "verified": False,
        "red_flags": flags,
        "authoritative_check": manual_check_instructions(issn, journal.title),
        "note": (
            "Crossref, OpenAlex and DOAJ each maintain their own ISSN mirror; they are "
            "corroborating third parties, not the registering authority. Agreement between "
            "them is not registration and is not a quality signal (Crossref was observed "
            "returning a 200 record titled 'Test s Publication' for ISSN 1234-5678). Only the "
            "ISSN International Centre record settles a title↔ISSN question, and that is a "
            "manual check."
        ),
    }
    audit(session, journal.project_id, "journal.issn_identity", "journal", journal.id,
          after={"agreement": agreement, "issn": issn, "flags": flags,
                 "sources": sources_checked},
          actor="legitimacy_agent", actor_kind="AGENT")
    return result


# ----------------------------------------------------------------------- 2. Indexing
def _openalex_works_count(http: Any, source_id: str, years: int = 3) -> dict:
    """Count OpenAlex works from this venue in the recent window.

    This shows the venue publishes and is harvested by OpenAlex. It is emphatically not a
    Scopus or Web of Science check, and the returned note says so.
    """
    if not source_id:
        return {"count": None, "status": NOT_CHECKED, "note": "no OpenAlex source id"}
    since = date.today().year - years
    try:
        payload = _get_json(http, "https://api.openalex.org/works", "openalex",
                            f"recent works for source {source_id}",
                            **{"filter": f"locations.source.id:{source_id.rsplit('/', 1)[-1]},"
                                         f"from_publication_date:{since}-01-01",
                               "per-page": "1"})
        count = ((payload or {}).get("meta") or {}).get("count")
    except Exception as exc:
        return {"count": None, "status": NOT_CHECKED,
                "note": f"OpenAlex works query failed: {type(exc).__name__}"}
    return {
        "count": count, "window_from": f"{since}-01-01",
        "status": "OBSERVED" if count else NOT_CHECKED,
        "url": "https://api.openalex.org/works",
        "note": (f"{count} OpenAlex work(s) located from this source since {since}. This proves "
                 f"only that OpenAlex harvests the venue and that items carry its source record. "
                 f"It is NOT a Scopus check, NOT a Web of Science check, and NOT evidence of "
                 f"coverage in either. A zero here can mean OpenAlex has not matched the venue, "
                 f"not that the venue publishes nothing."),
    }


def check_indexing(http: Any, session: Session, journal_id: int) -> list[dict]:
    """One row per candidate index: what was checked, how, and what it actually shows.

    Rows are persisted to `Journal.indexing_checks`. `Journal.indexing_claims` is left alone
    here — that field is for the journal's own assertions, and a claim is never upgraded to a
    verification by this function.
    """
    journal = _journal(session, journal_id)
    issn = _first_issn(journal)
    rows: list[dict] = []

    # --- DOAJ: openly queryable, so genuine verification is possible here.
    if issn:
        try:
            payload = _get_json(http, DOAJ_JOURNALS_SEARCH + issn, "doaj",
                                f"DOAJ inclusion check for {issn}")
            results = (payload or {}).get("results") or []
        except Exception as exc:
            results, payload = [], None
            log.info("DOAJ inclusion check failed: %s", exc)
        listing = None
        for record in results:
            bib = (record or {}).get("bibjson") or {}
            mirrored = {normalise_issn(bib.get("eissn"))}
            mirrored |= {normalise_issn(i.get("id"))
                         for i in (bib.get("identifier") or []) if isinstance(i, dict)}
            mirrored.discard("")
            if issn in mirrored or not mirrored:
                listing = record
                break
        ticked = bool(((listing or {}).get("admin") or {}).get("ticked")) if listing else False
        rows.append({
            "index": "DOAJ",
            "claimed": None,
            "verified": bool(listing),
            "status": "FOUND_IN_LIST" if listing else NOT_CHECKED,
            "basis": ("DOAJ v3 journals API record retrieved for this ISSN; the DOAJ record "
                      f"lists the journal (admin.ticked={ticked}), last full review "
                      f"{((listing or {}).get('admin') or {}).get('last_full_review')}"
                      if listing else "no DOAJ record returned for this ISSN"),
            "checked_at": _now_iso(),
            "evidence_url": f"{DOAJ_JOURNALS_SEARCH}{issn}",
            "record_title": clean_ws(str(((listing or {}).get("bibjson") or {}).get("title") or "")),
            "note": ("DOAJ inclusion is verifiable free of charge, so this is a real check of "
                     "the DOAJ list as it stood at check time. No DOAJ record returned means "
                     "this ISSN is not in DOAJ — it says nothing about any other index."
                     if listing else
                     "NOT CHECKED as indexed: no DOAJ record came back for this ISSN. DOAJ "
                     "membership is not a prerequisite for Scopus, WoS, SSCI or UGC-CARE, and "
                     "this result must not be read as bearing on them."),
        })
    else:
        rows.append({**manual_check_stub("DOAJ"),
                     "note": "No ISSN recorded on this row, so DOAJ cannot be queried by "
                             "identifier. Obtain the ISSN first; do not search DOAJ by title "
                             "and treat a title match as this journal."})

    # --- Crossref: registration/DOI record presence, not a citation index.
    if issn:
        try:
            payload = _get_json(http, f"{CROSSREF_JOURNALS}{issn}", "crossref",
                                f"Crossref journal record check for {issn}")
            message = (payload or {}).get("message") or {}
        except Exception as exc:
            message, payload = {}, None
            log.info("Crossref record check failed: %s", exc)
        held = bool(message.get("title"))
        dois = ((message.get("counts") or {}).get("total-dois")) or 0
        rows.append({
            "index": "Crossref",
            "claimed": None,
            "verified": held,
            "status": "RECORD_HELD" if held else NOT_CHECKED,
            "basis": (f"Crossref journal record for {issn}: title "
                      f"{clean_ws(str(message.get('title') or ''))!r}, "
                      f"{dois} DOIs registered" if held else "no Crossref journal record"),
            "checked_at": _now_iso(),
            "evidence_url": f"{CROSSREF_JOURNALS}{issn}",
            "note": ("This is a DOI-registration record, not a bibliometric index. Presence "
                     "carries little weight: Crossref was observed returning a 200 record titled "
                     "'Test s Publication' / publisher 'Unmaintained records' for the placeholder "
                     "ISSN 1234-5678. Do not present a Crossref hit as indexing."),
        })
    else:
        rows.append({**manual_check_stub("Crossref"),
                     "note": "No ISSN recorded; Crossref journal records are keyed by ISSN."})

    # --- OpenAlex: its own source record and harvested-work count.
    oa_row = None
    if issn:
        try:
            payload = _get_json(http, OPENALEX_SOURCES, "openalex",
                                f"OpenAlex source record for {issn}",
                                **{"filter": f"issn:{issn}", "per-page": "3"})
            rows_oa = (payload or {}).get("results") or []
        except Exception as exc:
            rows_oa = []
            log.info("OpenAlex source record check failed: %s", exc)
        oa_row = rows_oa[0] if rows_oa else None
    works = _openalex_works_count(http, (oa_row or {}).get("id") or "")
    rows.append({
        "index": "OpenAlex",
        "claimed": None,
        "verified": bool(oa_row),
        "status": "FOUND_IN_LIST" if oa_row else NOT_CHECKED,
        "basis": (f"OpenAlex sources record {(oa_row or {}).get('id')}: type="
                  f"{(oa_row or {}).get('type')}, is_oa={(oa_row or {}).get('is_oa')}, "
                  f"is_in_doaj={(oa_row or {}).get('is_in_doaj')}, "
                  f"works_count={(oa_row or {}).get('works_count')}, "
                  f"listed_in={(oa_row or {}).get('listed_in') or []}"
                  if oa_row else "no OpenAlex source record for this ISSN"),
        "checked_at": _now_iso(),
        "evidence_url": (oa_row or {}).get("id") or f"{OPENALEX_SOURCES}?filter=issn:{issn}",
        "recent_works": works,
        "mirror_list_labels": (oa_row or {}).get("listed_in") or [],
        "note": (
            "OpenAlex is a free index of its own making. Its `listed_in` field carries labels "
            "for third-party lists that OpenAlex has chosen to mirror; a label there is NOT the "
            "content list of that index and never counts as verification of membership in it. "
            + works["note"]
        ),
    })

    # --- The four that cannot be checked from here: honest stubs, never invented coverage.
    for index in ("Scopus", "Web of Science (ESCI)", "SSCI", "UGC-CARE"):
        claimed = _journal_claim_for(journal, index)
        stub = manual_check_stub(index, claimed=claimed)
        if index == "UGC-CARE":
            journal.ugc_care_note = stub["note"]
        rows.append(stub)

    journal.indexing_checks = _merge_checks(journal.indexing_checks, rows)
    journal.last_checked_at = utc_now()
    session.flush()
    audit(session, journal.project_id, "journal.indexing_checked", "journal", journal.id,
          after={"rows": len(rows),
                 "verified": [r["index"] for r in rows if r.get("verified")],
                 "not_checked": [r["index"] for r in rows if r.get("status") == NOT_CHECKED]},
          actor="legitimacy_agent", actor_kind="AGENT")
    return rows


def _journal_claim_for(journal: models.Journal, index: str) -> bool | None:
    """Did the journal itself claim this index? A claim is recorded, never believed."""
    blob = " ".join([str(x) for x in (journal.scope or "", journal.notes or "",
                                      " ".join(journal.indexing_claims or []))]).lower()
    key = index.lower().split(" (")[0]
    if key in blob:
        return True
    return None


# ---------------------------------------------------------------------------- 3. APC
_CURRENCY_TOKEN = r"(?:₹|Rs\.?|INR|USD|\$|US\$|EUR|€|GBP|£|AUD|CAD|SGD|CHF|JPY)"
_AMOUNT_RE = re.compile(
    rf"(?:{_CURRENCY_TOKEN}\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?{_CURRENCY_TOKEN})", re.I)
_APC_WORDS = re.compile(r"(article[\s\-]?processing[\s\-]?charge|apc\b|publication[\s\-]?charge"
                        r"|publication[\s\-]?fee|submission[\s\-]?fee)", re.I)


def check_apc(http: Any, session: Session, journal_id: int, *, page_url: str = "") -> dict:
    """Read an APC statement, and only mark it verified if the page really states an amount.

    Order of preference for the page: an operator-supplied URL, then a URL that a provider
    record already pointed at. A DOAJ or OpenAlex membership flag is never treated as a fee
    statement, and no amount is inferred from it.
    """
    journal = _journal(session, journal_id)
    candidate = clean_ws(page_url) or _recorded_apc_url(journal)
    result: dict[str, Any] = {
        "journal_id": journal.id, "code": journal.code,
        "apc_url": candidate, "checked_at": _now_iso(),
        "amount_found": False, "quotes": [], "stated_amounts": [],
        "verified": False,
        "status": VerificationStatus.NOT_VERIFIED.value,
    }
    if not candidate:
        result["note"] = (
            "No APC statement URL is recorded and none was supplied, so nothing was fetched. "
            "The fee is unknown — not zero. DOAJ or OpenAlex listing does not imply a fee, and "
            "no fee has been inferred from either: a register entry is not treated as a fee "
            "statement. Supply the journal's own publication-charge page URL, or check manually at "
            f"{journal.homepage or 'the journal homepage (none recorded)'}."
        )
        journal.APC_verified = False
        journal.APC_notes = clean_ws(journal.APC_notes + " | " if journal.APC_notes else "")[:3900] + result["note"]
        session.flush()
        return result

    fetched = _fetch_text(http, candidate, "journal_publisher", f"APC statement for {journal.code}")
    if not fetched["ok"]:
        result["status"] = VerificationStatus.INACCESSIBLE.value
        result["note"] = (
            f"The APC statement page at {candidate} could not be read "
            f"({fetched.get('error') or fetched.get('blocked_reason') or 'no response'}). "
            "Recorded as INACCESSIBLE, not as an absence of charges. Re-run when reachable, or "
            "check by hand. The platform does not pay any APC."
        )
        journal.APC_verified = False
        journal.APC_notes = result["note"]
        session.flush()
        return result

    text = _strip_html(fetched["text"])
    quotes: list[str] = []
    amounts: list[str] = []
    for match in _APC_WORDS.finditer(text):
        window = text[max(0, match.start() - 160): match.end() + 260]
        hit = _AMOUNT_RE.search(window)
        if hit:
            amounts.append(clean_ws(hit.group(0)))
            quotes.append(clean_ws(window)[:420])
    # A currency amount that sits next to a charge phrase counts; a bare number elsewhere on
    # the page (a subscription price, an issue count) does not.
    result["quotes"] = quotes[:4]
    result["stated_amounts"] = sorted(set(amounts))[:6]
    result["amount_found"] = bool(amounts)
    result["page_length"] = len(text)
    if amounts:
        result["verified"] = True
        result["status"] = VerificationStatus.PARTIALLY_VERIFIED.value
        journal.APC_amount = (journal.APC_amount or result["stated_amounts"][0])[:64]
        journal.APC_verified = True
        result["note"] = (
            f"Amount found on the journal's own statement at {candidate} on "
            f"{result['checked_at']}: {', '.join(result['stated_amounts'])}. "
            f"Quoted text: “{quotes[0]}”. Verification covers only that the page states this "
            f"figure near an APC/publication-charge phrase; it does not confirm the figure is "
            f"current, that it applies to your article type, or what waivers exist. The platform "
            f"does not pay this fee — payment is a separate human gate (MAKE_PAYMENT)."
        )[:2000]
        journal.APC_notes = result["note"]
    else:
        result["status"] = VerificationStatus.NOT_VERIFIED.value
        result["note"] = (
            f"The page at {candidate} was read ({len(text)} characters of text) but contains no "
            f"currency amount next to an APC/publication-charge phrase. APC_verified is therefore "
            f"False: a reachable page that does not state a fee is not a page stating a zero fee. "
            f"Check manually at {candidate} or ask the editor. A DOAJ/OpenAlex listing alone was "
            f"not treated as a fee statement. The platform does not pay any APC."
        )[:2000]
        journal.APC_verified = False
        journal.APC_notes = result["note"]
    session.flush()
    audit(session, journal.project_id, "journal.apc_checked", "journal", journal.id,
          after={"url": candidate[:300], "amounts": result["stated_amounts"],
                 "verified": result["verified"], "status": result["status"]},
          actor="legitimacy_agent", actor_kind="AGENT")
    return result


def _recorded_apc_url(journal: models.Journal) -> str:
    """An APC page URL already present on the row (discovered from a provider record)."""
    match = re.search(r'"apc_url"\s*:\s*"([^"]+)"', journal.notes or "")
    if match:
        return match.group(1)
    for url in re.findall(r"https?://[^\s\"'<>]+", journal.APC_notes or ""):
        if re.search(r"(charge|apc|fee|pricing)", url, re.I):
            return url
    for url in re.findall(r"https?://[^\s\"'<>]+", journal.notes or ""):
        if re.search(r"(article[-_]?publication[-_]?charge|apc|charges)", url, re.I):
            return url
    return ""


# --------------------------------------------------------------- 4. Editorial board
_PERSON_HINT = re.compile(
    r"\b(Prof\.?|Professor|Dr\.|Mr\.|Ms\.|Mrs\.|Rev\.|Justice|Adv\.|Fellow|Editor|Chair)\b", re.I)
_AFFILIATION_HINT = re.compile(
    r"\b(University|Universit|Institut|College|School of Law|Faculty|Academy|Council|"
    r"Research Centre|Centre|Foundation|Bar)\b", re.I)


def check_editorial_board(http: Any, session: Session, journal_id: int, *, page_url: str = "") -> dict:
    """Count name-like entries on the board page and report obvious structural problems.

    Deliberate limits, stated in the result: a machine counting markup cannot confirm that a
    listed person exists, holds the stated post, or consents to it, and this function makes no
    claim to detect board-sharing across unrelated titles — that is out of scope here and is a
    human comparison across records.
    """
    journal = _journal(session, journal_id)
    candidate = clean_ws(page_url) or clean_ws(journal.editorial_board_url) or _hint_url(journal, "board")
    result: dict[str, Any] = {
        "journal_id": journal.id, "code": journal.code, "board_url": candidate,
        "checked_at": _now_iso(), "member_count": None, "sample_entries": [],
        "problems": [], "verified": False,
        "status": VerificationStatus.NOT_VERIFIED.value,
    }
    if not candidate:
        result["problems"].append("EDITORIAL_BOARD_URL_ABSENT")
        result["note"] = (
            "No editorial board URL is recorded, so no board was inspected. This is recorded as "
            "not-checked, not as an absent board. A named editorial board is a basic expectation "
            "for a scholarly venue; obtain the page from the journal's own site."
        )
        journal.editorial_board_notes = result["note"]
        _add_flags(journal, ["EDITORIAL_BOARD_ABSENT"])
        session.flush()
        return result

    fetched = _fetch_text(http, candidate, "journal_publisher", f"editorial board for {journal.code}")
    if not fetched["ok"]:
        result["status"] = VerificationStatus.INACCESSIBLE.value
        result["note"] = (
            f"Board page at {candidate} could not be read ({fetched.get('error') or 'no response'}); "
            f"recorded as INACCESSIBLE, which is not a finding against the journal. Retry later or "
            f"check by hand."
        )
        journal.editorial_board_notes = result["note"]
        session.flush()
        return result

    raw = fetched["text"]
    text = _strip_html(raw)
    # Candidate entries: list items / table rows that read like "Name, Affiliation".
    entries: list[str] = []
    for chunk in re.split(r"</li>|</tr>|\n{2,}|(?=<h[1-6][^>]*>)", raw, flags=re.I):
        stripped = _strip_html(chunk)
        if not (8 < len(stripped) < 220):
            continue
        if _PERSON_HINT.search(stripped) or (_AFFILIATION_HINT.search(stripped)
                                            and "," in stripped):
            if stripped not in entries:
                entries.append(stripped)
    # If the markup was unusual, fall back to comma-separated name-like fragments.
    if not entries:
        for chunk in text.split("•"):
            stripped = clean_ws(chunk)
            if 8 < len(stripped) < 220 and _PERSON_HINT.search(stripped):
                entries.append(stripped)
    count = len(entries)
    result["member_count"] = count
    result["sample_entries"] = entries[:8]
    result["verified"] = count > 0
    result["status"] = VerificationStatus.PARTIALLY_VERIFIED.value if count else VerificationStatus.NOT_VERIFIED.value

    if count == 0:
        result["problems"].append("NO_NAME_LIKE_ENTRIES_DETECTED")
    elif count < 3:
        result["problems"].append("VERY_SMALL_BOARD_LISTED")
    if _AFFILIATION_HINT.search(text) is None and count:
        result["problems"].append("AFFILIATIONS_NOT_SHOWN")
    if re.search(r"(editorial board|board of editors|editorial advisory)", text, re.I) is None:
        result["problems"].append("PAGE_NOT_CLEARLY_A_BOARD_PAGE")

    journal.editorial_board_notes = (
        f"Fetched {candidate} on {result['checked_at']}; found {count} entry/entries that a "
        f"machine reads as a named board member (samples: "
        f"{'; '.join(e[:70] for e in entries[:3]) or 'none'}). This is a markup count, not an "
        f"identity check: it does not establish that any listed person exists, holds that post, "
        f"or agreed to be listed, and affiliation links were not followed. Checking whether an "
        f"affiliation is real, or whether the same board appears across unrelated titles, is a "
        f"human task and is out of scope for this function."
    )[:2000]
    if count == 0:
        _add_flags(journal, ["EDITORIAL_BOARD_ABSENT"])
    journal.verification_status = _raise_status(journal.verification_status, result["status"])
    session.flush()
    audit(session, journal.project_id, "journal.board_checked", "journal", journal.id,
          after={"url": candidate[:300], "entries": count, "problems": result["problems"]},
          actor="legitimacy_agent", actor_kind="AGENT")
    return result


def _hint_url(journal: models.Journal, kind: str) -> str:
    """Pull a provider-recorded URL out of the metadata blob discovery stored in `notes`."""
    keys = {"review": ("review_url",),
            "guidelines": ("author_instructions_url", "oa_statement_url"),
            "board": ("board_url", "aims_scope_url"),
            "apc": ("apc_url",)}[kind]
    blob = (journal.notes or "") + " " + (journal.APC_notes or "")
    for key in keys:
        match = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]+)"', blob)
        if match and match.group(1).startswith("http"):
            return match.group(1)
    return ""


# ------------------------------------------------------- 5. Peer review / guidelines
def _policy_check(http: Any, session: Session, journal: models.Journal, url: str,
                  *, kind: str, keywords: re.Pattern, audit_action: str) -> dict:
    result: dict[str, Any] = {
        "journal_id": journal.id, "code": journal.code, "kind": kind, "url": url,
        "checked_at": _now_iso(), "quotes": [], "found": False, "verified": False,
        "status": VerificationStatus.NOT_VERIFIED.value,
    }
    if not url:
        result["note"] = (
            f"No {kind} URL is recorded for this journal, so nothing was fetched. Recorded as "
            f"NOT_VERIFIED — the document may well exist, this platform simply has not looked at "
            f"it. Obtain the URL from the journal's own site."
        )
        return result
    fetched = _fetch_text(http, url, "journal_publisher", f"{kind} for {journal.code}")
    if not fetched["ok"]:
        result["status"] = VerificationStatus.INACCESSIBLE.value
        result["note"] = (
            f"The {kind} page at {url} was not reachable ({fetched.get('error') or 'no response'}). "
            f"Recorded as INACCESSIBLE, which is a statement about our connection, not about the "
            f"journal's policies. It is deliberately NOT recorded as NOT_VERIFIED-on-the-merits."
        )
        return result
    text = _strip_html(fetched["text"])
    quotes = []
    for line in re.split(r"(?<=[.?])\s+", text):
        if keywords.search(line):
            quotes.append(clean_ws(line)[:400])
        if len(quotes) >= 5:
            break
    result["quotes"] = quotes
    result["found"] = bool(quotes)
    result["page_length"] = len(text)
    if quotes:
        result["verified"] = True
        result["status"] = VerificationStatus.PARTIALLY_VERIFIED.value
        result["note"] = (
            f"Quoted verbatim from the page as fetched at {url} on {result['checked_at']}. The "
            f"quotes are the journal's own words; their truth is not established by being printed."
        )
    else:
        result["status"] = VerificationStatus.NOT_VERIFIED.value
        result["note"] = (
            f"The page at {url} was read ({len(text)} characters) but no sentence matching the "
            f"expected {kind} vocabulary appeared. Recorded as NOT_VERIFIED: the page may be a "
            f"landing page, a JavaScript shell, or the wrong page — this function does not "
            f"guess. Check by hand."
        )
    session.flush()
    audit(session, journal.project_id, audit_action, "journal", journal.id,
          after={"url": url[:300], "quotes": len(quotes), "status": result["status"]},
          actor="legitimacy_agent", actor_kind="AGENT")
    return result


_PEER_KEYWORDS = re.compile(
    r"(peer[\s\-]?review|referee|review process|review period|review cycle|double[\s\-]?blind|"
    r"double[\s\-]?anonymous|anonymised review|editorial decision)", re.I)
_GUIDE_KEYWORDS = re.compile(
    r"(author guideline|instructions for authors|submission guideline|word limit|manuscript "
    r"preparation|reference style|formatting|ethical declaration|declaration of interest)", re.I)


def check_peer_review_policy(http: Any, session: Session, journal_id: int, *, page_url: str = "") -> dict:
    """Quote the journal's own review policy. Never summarise it into a claim."""
    journal = _journal(session, journal_id)
    # Operator-supplied URL wins, then the review URL a provider record pointed at, then the
    # submission page, then the homepage. The board page is deliberately not used: it is where
    # names live, not where the review policy does.
    url = (clean_ws(page_url) or _hint_url(journal, "review")
           or clean_ws(journal.submission_url) or clean_ws(journal.homepage))
    result = _policy_check(http, session, journal, url, kind="peer review policy",
                           keywords=_PEER_KEYWORDS, audit_action="journal.peer_review_checked")
    if result["quotes"]:
        journal.peer_review_policy = " | ".join(result["quotes"][:3])[:2000]
        journal.peer_review_basis = (
            f"Verbatim sentences read from {url} on {result['checked_at']} (see quotes). "
            f"Machine-read page text; the journal's own words, not independently confirmed. "
            f"Speed claims were not tested against actual practice."
        )
        speed = _short_cycle_claim(journal.peer_review_policy)
        if speed:
            _add_flags(journal, ["IMPLAUSIBLE_REVIEW_SPEED"])
    elif result["status"] == VerificationStatus.INACCESSIBLE.value:
        journal.peer_review_basis = (
            f"Peer review page at {url} was INACCESSIBLE on {result['checked_at']}: "
            f"{result['note']}"
        )[:1500]
    elif url:
        journal.peer_review_basis = (
            f"Read {url} on {result['checked_at']} and found no peer-review statement in the "
            f"page text. Not verified either way."
        )[:1500]
    journal.verification_status = _raise_status(journal.verification_status, result["status"])
    session.flush()
    return result


def check_author_guidelines(http: Any, session: Session, journal_id: int, *, page_url: str = "") -> dict:
    """Quote the journal's own author guidelines."""
    journal = _journal(session, journal_id)
    url = (clean_ws(page_url) or clean_ws(journal.author_guidelines_url)
           or _hint_url(journal, "guidelines") or clean_ws(journal.homepage))
    result = _policy_check(http, session, journal, url, kind="author guidelines",
                           keywords=_GUIDE_KEYWORDS, audit_action="journal.guidelines_checked")
    if result["quotes"]:
        journal.author_guidelines_url = url
    journal.verification_status = _raise_status(journal.verification_status, result["status"])
    session.flush()
    return result


# -------------------------------------------------------------------------- red flags
_FAST_CYCLE = re.compile(
    r"(decision|accept|publish|publication|peer[\s\-]?review)[^.]{0,60}?"
    r"\b(\d{1,3})\s*(hours?|hrs?|days?)\b", re.I)
_TOTAL_KNOWLEDGE = re.compile(
    r"(all (fields|subjects|disciplines) of (knowledge|study)|every field of knowledge|"
    r"all branches of (knowledge|learning|science)|multi[\s\-]?disciplinary.*all subjects|"
    r"any subject|all subjects|wide range of subjects|entire range of)", re.I)


def _short_cycle_claim(text: str | None) -> str:
    for match in _FAST_CYCLE.finditer(text or ""):
        number = int(match.group(2))
        unit = match.group(3).lower()
        if (unit.startswith("hour") and number <= 72) or (unit.startswith("day") and number <= 3):
            return clean_ws(match.group(0))[:200]
    return ""


def _ethics_policy_present(journal: models.Journal) -> bool:
    blob = " ".join([journal.scope or "", journal.notes or "", journal.peer_review_basis or "",
                     " ".join(str(x) for x in (journal.weaknesses or []))]).lower()
    return any(k in blob for k in ("publication ethics", "COPE", "committee on publication ethics",
                                   "ethics policy", "plagiarism", "acceptable use",
                                   "research integrity", "ethical guidelines"))


def red_flags(journal: models.Journal, peers: Any = None) -> list[str]:
    """Every flag a machine can honestly raise from the stored record alone.

    Each one is a *recorded absence* or a *stated claim worth suspicion* — never a verdict on
    the journal. Two things are deliberately NOT attempted here because a machine cannot
    honestly do them from this data: judging whether a board member is real, and detecting a
    title squatting on a reputable journal's identity across journals outside this database.
    """
    flags: list[str] = []
    issns = _issns(journal)

    if not issns:
        flags.append("NO_ISSN")
    elif not any(is_valid_issn(v) for v in issns):
        flags.append("ISSN_CHECKSUM_INVALID")

    if not clean_ws(journal.homepage):
        flags.append("HOMEPAGE_MISSING")
    if not clean_ws(journal.editorial_board_url):
        flags.append("EDITORIAL_BOARD_ABSENT")
    if not _ethics_policy_present(journal):
        flags.append("PUBLICATION_ETHICS_POLICY_ABSENT")

    solicits = bool(clean_ws(journal.submission_url)) or re.search(
        r"(call for papers|call for papers|submit your|submission)",
        " ".join([journal.scope or "", journal.notes or ""]), re.I)
    if solicits and not clean_ws(journal.APC_amount) and not journal.APC_verified:
        flags.append("APC_UNDISCLOSED_WHILE_SOLICITING")

    for text in (journal.peer_review_policy, journal.scope, journal.notes, journal.peer_review_basis):
        claim = _short_cycle_claim(str(text or ""))
        if claim:
            if "IMPLAUSIBLE_REVIEW_SPEED" not in flags:
                flags.append("IMPLAUSIBLE_REVIEW_SPEED")
            break

    scope_blob = " ".join([journal.scope or "", " ".join(journal.subjects or [])])
    if _TOTAL_KNOWLEDGE.search(scope_blob):
        flags.append("SCOPE_COVERS_EVERY_FIELD")
    elif len([s for s in (journal.subjects or []) if s]) >= 12:
        flags.append("VERY_BROAD_SUBJECT_LIST")

    # Title confusion: a near-identical title on a different ISSN *within this database*.
    for other in _peer_rows(journal, peers):
        if other is None or other.id == journal.id:
            continue
        if containment(journal.title, other.title) >= 0.8 and normalise_title(journal.title):
            mine = set(issns)
            theirs = {normalise_issn(v) for v in (other.issn_print, other.issn_electronic,
                                                  other.oissn)}
            theirs.discard("")
            if theirs and mine and not (mine & theirs):
                flags.append("NEAR_DUPLICATE_TITLE_DIFFERENT_ISSN")
                break

    # Flags raised by the checks themselves are kept; nothing is silently dropped.
    for existing in (journal.red_flags or []):
        if existing not in flags:
            flags.append(existing)
    return flags


def _peer_rows(journal: models.Journal, peers: Any) -> list[models.Journal]:
    """Other journal rows to compare titles against.

    Explicit `peers` wins; otherwise the journal's own session is used so the near-duplicate
    check actually runs inside `assess_legitimacy` instead of silently doing nothing.
    """
    if peers is not None:
        return [p for p in peers if p is not None]
    try:
        session = object_session(journal)
    except Exception:
        return []
    if session is None:
        return []
    try:
        return list(session.scalars(
            select(models.Journal).where(models.Journal.project_id == journal.project_id)
        ).all())
    except Exception as exc:  # pragma: no cover - detached or broken unit of work
        log.debug("could not load peer journals for title-confusion check: %s", exc)
        return []


# --------------------------------------------------------------------------- assessment
#: Verdicts a machine may reach on its own. VERIFIED_LEGITIMATE and REJECTED are human calls.
AUTOMATED_STATES = ("DISCOVERED", "UNVERIFIED", "PARTIALLY_VERIFIED", "QUESTIONABLE")
HUMAN_ONLY_STATES = ("VERIFIED_LEGITIMATE", "REJECTED")

_STATE_TO_STATUS = {
    "VERIFIED_LEGITIMATE": VerificationStatus.VERIFIED,
    "PARTIALLY_VERIFIED": VerificationStatus.PARTIALLY_VERIFIED,
    "QUESTIONABLE": VerificationStatus.CONTRADICTED,
    "REJECTED": VerificationStatus.CONTRADICTED,
    "UNVERIFIED": VerificationStatus.NOT_VERIFIED,
    "DISCOVERED": VerificationStatus.NOT_VERIFIED,
}


def _raise_status(current: Any, target_value: str) -> VerificationStatus:
    """Never downgrade; only move forward, and only to statuses the caller may set."""
    target = VerificationStatus.coerce(target_value, None)
    if target is None:
        return current if isinstance(current, VerificationStatus) else VerificationStatus.NOT_VERIFIED
    rank = {VerificationStatus.NOT_VERIFIED: 0, VerificationStatus.INACCESSIBLE: 1,
            VerificationStatus.CONTRADICTED: 2, VerificationStatus.PARTIALLY_VERIFIED: 3,
            VerificationStatus.VERIFIED: 4}
    if not isinstance(current, VerificationStatus):
        current = VerificationStatus.coerce(current, VerificationStatus.NOT_VERIFIED)
    return target if rank.get(target, 0) >= rank.get(current, 0) else current


def assess_legitimacy(
    session: Session,
    journal_id: int,
    *,
    http: Any = None,
    actor: str = "legitimacy_agent",
    actor_kind: str = "AGENT",
    run_checks: bool = True,
) -> models.Journal:
    """Aggregate the checks into `legitimacy_state`.

    A machine may conclude `PARTIALLY_VERIFIED`, `UNVERIFIED` or `QUESTIONABLE` — never
    `VERIFIED_LEGITIMATE`, and never `REJECTED`. Those two are human verdicts, so an automated
    caller whose evidence would otherwise support one gets a `PermissionError` instead, which
    mirrors the enforcement in `legalresearch.evidence.ledger.set_claim_verification`. The refusal
    happens before the row is written, so a rejected promotion leaves the record untouched.
    """
    journal = _journal(session, journal_id)
    if run_checks and http is not None:
        check_issn_identity(http, session, journal.id)
        check_indexing(http, session, journal.id)
        check_apc(http, session, journal.id)
        check_editorial_board(http, session, journal.id)
        check_peer_review_policy(http, session, journal.id)
        check_author_guidelines(http, session, journal.id)

    checks = [c for c in (journal.indexing_checks or []) if isinstance(c, dict)]
    verified_indexes = [c["index"] for c in checks if c.get("verified")]
    not_checked = [c["index"] for c in checks if c.get("status") == NOT_CHECKED]
    flags = red_flags(journal)
    journal.red_flags = flags

    identity_resolved = bool(verified_indexes) and "TITLE_ISSN_MISMATCH" not in flags
    has_issn = bool(_issns(journal)) and any(is_valid_issn(v) for v in _issns(journal))
    read_policy = bool(clean_ws(journal.peer_review_policy))
    read_board = bool(journal.editorial_board_notes) and "found 0 entry" not in journal.editorial_board_notes
    # "Disclosed" means this platform actually read a figure off the journal's own statement.
    # A DOAJ/OpenAlex-reported number is not disclosure by the journal, so it does not qualify.
    fee_disclosed = bool(journal.APC_verified)

    hard_flags = {"TITLE_ISSN_MISMATCH", "ISSN_CHECKSUM_INVALID", "NO_ISSN",
                  "OPENALEX_FLAGS_SUSPECTED_HIJACKED", "IMPLAUSIBLE_REVIEW_SPEED",
                  "SCOPE_COVERS_EVERY_FIELD", "NEAR_DUPLICATE_TITLE_DIFFERENT_ISSN"}
    soft_flags = {"HOMEPAGE_MISSING", "EDITORIAL_BOARD_ABSENT", "PUBLICATION_ETHICS_POLICY_ABSENT",
                  "APC_UNDISCLOSED_WHILE_SOLICITING", "VERY_BROAD_SUBJECT_LIST",
                  "ISSN_UNCORROBORATED"}
    hard = [f for f in flags if f in hard_flags]
    soft = [f for f in flags if f in soft_flags]

    would_be = "VERIFIED_LEGITIMATE" if (
        has_issn and identity_resolved and read_policy and read_board and fee_disclosed
        and not hard and len(soft) <= 1
    ) else None

    if would_be == "VERIFIED_LEGITIMATE" and str(actor_kind).upper() != "USER":
        raise PermissionError(
            f"{journal.code} has cleared every machine-checkable stage (ISSN valid and "
            f"corroborated by {', '.join(verified_indexes) or 'at least one register'}, peer "
            f"review statement read from the journal's own page, board present, fee disclosed, "
            f"no hard red flags). VERIFIED_LEGITIMATE is a human verdict and cannot be issued by "
            f"an automated actor (actor_kind={actor_kind!r}). A named reviewer must call "
            f"assess_legitimacy(..., actor_kind='USER', actor='<name>') after personally "
            f"checking the ISSN International Centre record and the content lists of every index "
            f"listed as {', '.join(not_checked) or 'not checked'}."
        )

    if would_be:
        state = "VERIFIED_LEGITIMATE"
    elif hard:
        state = "QUESTIONABLE"
    elif verified_indexes or identity_resolved:
        state = "PARTIALLY_VERIFIED"
    elif has_issn:
        state = "UNVERIFIED"
    else:
        state = "UNVERIFIED"

    before = {"legitimacy_state": journal.legitimacy_state,
              "verification_status": str(journal.verification_status)}
    journal.legitimacy_state = state
    status = _STATE_TO_STATUS[state]
    # A machine may not raise the guarded enum to a HUMAN_ONLY_STATUS; legitimacy_state keeps
    # the machine's conclusion, and the enum stays honest about who signed it off.
    if str(actor_kind).upper() != "USER" and status in (VerificationStatus.VERIFIED,
                                                        VerificationStatus.PARTIALLY_VERIFIED):
        journal.verification_status = VerificationStatus.CONTRADICTED if hard else \
            VerificationStatus.NOT_VERIFIED
    else:
        journal.verification_status = status
    journal.last_checked_at = utc_now()
    journal.weaknesses = _weaknesses(journal, verified_indexes, not_checked, soft)
    session.flush()
    audit(session, journal.project_id, "journal.legitimacy_assessed", "journal", journal.id,
          before=before,
          after={"legitimacy_state": state, "verification_status": str(journal.verification_status),
                 "verified_indexes": verified_indexes, "not_checked": not_checked,
                 "hard_flags": hard, "soft_flags": soft},
          actor=actor, actor_kind="AGENT" if str(actor_kind).upper() != "USER" else "USER")
    return journal


def _weaknesses(journal: models.Journal, verified: list[str], not_checked: list[str],
                soft: list[str]) -> list[str]:
    """What is still missing, phrased so nobody reads it as a finding of misconduct."""
    out = []
    if not_checked:
        out.append("Index membership unverified in: " + ", ".join(not_checked)
                   + ". These are checks a researcher must perform on the official lists; "
                     "no claim of indexing or of non-indexing is being made for them.")
    for flag in soft:
        out.append(f"{flag}: {FLAG_MEANING.get(flag, 'recorded absence worth resolving')}")
    if not journal.APC_verified:
        out.append("APC figure not confirmed from the journal's own statement, so the fee "
                   "cannot be relied on for budgeting yet.")
    if not clean_ws(journal.scope):
        out.append("No journal scope text captured; topical fit is being inferred from the "
                   "title and provider subjects only.")
    if journal.is_open_access and not journal.APC_verified:
        out.append("Recorded as open access without a verified fee statement: 'open access' "
                   "does not mean free of charge.")
    return out[:12]


FLAG_MEANING = {
    "NO_ISSN": "no ISSN recorded, so no index can be checked by identifier",
    "ISSN_CHECKSUM_INVALID": "the recorded ISSN fails the mod-11 checksum, so it cannot be a "
                             "valid registration",
    "HOMEPAGE_MISSING": "no homepage recorded, so nothing on the venue has been read first-hand",
    "EDITORIAL_BOARD_ABSENT": "no editorial board URL recorded; a named board is a basic "
                              "expectation for a scholarly venue",
    "PUBLICATION_ETHICS_POLICY_ABSENT": "no publication-ethics/plagiarism/acceptable-use policy "
                                        "found in the stored record",
    "APC_UNDISCLOSED_WHILE_SOLICITING": "the venue solicits submissions but no fee figure is "
                                        "recorded; an undisclosed fee is a risk, not a proof of one",
    "IMPLAUSIBLE_REVIEW_SPEED": "a very short review/decision cycle is claimed in the record; "
                                "speed on that order is inconsistent with real peer review",
    "SCOPE_COVERS_EVERY_FIELD": "the stated scope covers every field of knowledge",
    "VERY_BROAD_SUBJECT_LIST": "an unusually long subject list is recorded",
    "NEAR_DUPLICATE_TITLE_DIFFERENT_ISSN": "another record in this database has an almost "
                                           "identical title under a different ISSN, which is "
                                           "worth resolving before submission",
    "ISSN_UNCORROBORATED": "no third-party mirror returned this ISSN at all",
    "TITLE_ISSN_MISMATCH": "the mirrors name this ISSN differently",
}


__all__ = [
    "AUTOMATED_STATES",
    "CANDIDATE_INDEXES",
    "CARE_WORDING",
    "FLAG_MEANING",
    "HUMAN_ONLY_STATES",
    "MANUAL_CHECK_TARGETS",
    "NOT_CHECKED",
    "assess_legitimacy",
    "check_apc",
    "check_author_guidelines",
    "check_editorial_board",
    "check_indexing",
    "check_issn_identity",
    "check_peer_review_policy",
    "manual_check_stub",
    "red_flags",
]
