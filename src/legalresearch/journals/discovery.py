"""Journal discovery from OpenAlex `sources` and DOAJ, plus manuscript matching.

Every query shape in this module was checked live on 2026-12-11 against the endpoints it
uses; the corrections versus the original design notes are recorded here so nobody re-
introduces a filter that does not exist.

Verified working (HTTP 200 with non-empty results)
-------------------------------------------------
  OpenAlex  GET https://api.openalex.org/sources
              ?filter=type:journal,has_issn:true,default.search:"law and technology"
              ?filter=...,display_name.search:law            -> 200
              ?filter=...,country_code:in / is_oa:true / is_in_doaj:true
                                                              -> 200
              ?filter=...,works_count:>100 / first_publication_year:<2000
                                                              -> 200
              ?filter=...,topics.field.id:F278 / topics.subfield.id:T13364
                                                              -> 200 (valid fields)
              &sort=works_count:desc|cited_by_count:desc|display_name:asc
                                                              -> 200
              &select=<see _OA_SELECT>                        -> 200
  DOAJ      GET https://doaj.org/api/v3/search/journals/<lucene>
              issn:2045-8827                                  -> 200, total=1
              "law and technology"                            -> 200, total=3
              "constitutional law"                            -> 200, total=121
              "law" AND "technology"                          -> 200, total=51
              title:"law" / bibjson.title:"law"               -> 200

Verified NOT to work — do not use
---------------------------------
  OpenAlex sources `filter=topics:...`          -> HTTP 400
      "topics is not a valid field" (the API's own message enumerates the valid fields;
      only topics.id / topics.domain.id / topics.field.id / topics.subfield.id exist).
  OpenAlex sources `filter=publication_topics...` -> HTTP 400, same reason.
  OpenAlex sources `default.topic:` / `topic_search:` -> HTTP 400.
  DOAJ `https://doaj.org/api/journals/{query}`   -> HTTP 404
      ("No endpoint at journals"). The versioned path `/api/v3/search/journals/` is required.
  DOAJ `issn:...` with the bare field `pissn:`/`eissn:`/`snp:` -> 200 but total=0 always;
      only `issn:` resolves. `snp` is not a field on a v3 journal record.
  DOAJ bare multi-word text (`law technology india`) -> 200 but total=0; the default operator
      behaves as AND across a single analysed field, so phrases must be quoted.

Query shaping and failure reporting
-----------------------------------
`topic_query_forms` tries the whole topic as a quoted phrase, then a distinctive word pair,
then one distinctive word, and stops at the first form that returns anything. Domain nouns
("law", "india") are NOT treated as filler — dropping them silently turns a legal topic into
a technology query. `_describe_failure` separates a provider's own refusal
(`ProviderUnavailable`, `BlockedByBudget`) from a fault in the fetch path: the first is logged
at INFO and discovery continues, the second is logged at WARNING, recorded in the
`journals.discovered` audit payload and never presented as "this provider has nothing".

Known blocker in the shared gateway (observed 2026-12-11, outside this package to fix)
-------------------------------------------------------------------------------------
`HttpGateway.get()` calls `self._record(..., retried=attempts - 1)` at
`src/legalresearch/providers/http.py:193`, but `_record()` (same file, line 327) has no `retried`
parameter. Every *uncached* GET through a session-backed gateway therefore raises
`TypeError: HttpGateway._record() got an unexpected keyword argument 'retried'` after the
response has already arrived; only cache hits get through. Live discovery from this package
cannot return rows until that one keyword is removed or accepted. The endpoint/filters above
were verified with direct requests outside the gateway, and `tests/test_journals.py` exercises
this module against a fake gateway.

Honesty of the persisted rows
-----------------------------
Discovery fills only identifier/metadata that a provider actually returned. It never fills
`indexing_claims` (that field is for a journal's own assertions, which discovery does not
read), never sets `APC_verified`, never sets `verification_status` above NOT_VERIFIED, and
leaves `legitimacy_state="DISCOVERED"`. Provider-declared facts that are useful but not
confirmed against the journal's own site — DOAJ's declared review process, an APC figure
from a DOAJ or OpenAlex record — are stored with their source named inside the value and
carried forward as unverified until `legitimacy.py` reads the journal's own page.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import logging
import re
import urllib.parse
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import CostClass, VerificationStatus
from legalresearch.domain.normalise import clean_ws, normalise_title, strip_accents
from legalresearch.domain.timeutils import utc_now
from legalresearch.journals.issn import is_valid_issn, normalise_issn
from legalresearch.services import profile as profile_service
from legalresearch.services.projects import audit, next_code

log = logging.getLogger(__name__)

DOAJ_JOURNALS_SEARCH = "https://doaj.org/api/v3/search/journals/"
OPENALEX_SOURCES = "https://api.openalex.org/sources"

#: Only fields confirmed present in the sources `select` allowlist.
_OA_SELECT = ",".join([
    "id", "display_name", "alternate_titles", "issn", "issn_l", "type", "country_code",
    "homepage_url", "host_organization_name", "societies", "is_oa", "is_in_doaj",
    "listed_in", "is_suspected_hijacked", "works_count", "oa_works_count",
    "first_publication_year", "last_publication_year", "summary_stats",
    "apc_prices", "apc_usd", "topics",
])

# Structural words only. "law", "legal", "india" and friends are deliberately NOT here: this is
# a legal-research platform, so treating "law" as filler would turn the topic
# "law and technology India" into a search for technology journals and quietly return the wrong
# venues. (That exact degradation was caught by the live probe and is the reason the entry used
# to exist.)
_STOPWORD_TOKENS = {
    "and", "the", "of", "in", "on", "for", "a", "an", "to", "with", "as", "at", "by", "or",
    "journal", "journals", "review", "reviews", "studies", "quarterly", "bulletin",
    "annals", "proceedings", "transactions", "magazine", "newsletter",
}

#: Currency → INR. These are deliberately crude, labelled estimates, not market rates.
_INR_PER_UNIT = {"INR": 1.0, "USD": 85.0, "EUR": 92.0, "GBP": 108.0, "CAD": 62.0,
                 "AUD": 56.0, "SGD": 63.0, "CHF": 95.0, "JPY": 0.55, "ZAR": 4.6,
                 "NGN": 0.055, "BRL": 15.5, "MYR": 18.0, "TRY": 2.1, "CNY": 11.8}
RATE_BASIS = (
    "indicative INR figure derived from a static in-code rate table, not a live exchange "
    "rate; confirm the actual fee and today's rate on the journal's own page before relying "
    "on it"
)

#: Provider `country_code` values are ISO-ish; jurisdiction names arrive from the project.
_JURISDICTION_CODES = {
    "india": "in", "republic of india": "in", "uk": "gb", "united kingdom": "gb",
    "great britain": "gb", "england": "gb", "usa": "us", "united states": "us",
    "european union": "eu", "south africa": "za", "nigeria": "ng", "pakistan": "pk",
    "bangladesh": "bd", "sri lanka": "lk", "canada": "ca", "australia": "au",
    "singapore": "sg", "malaysia": "my", "germany": "de", "france": "fr", "italy": "it",
    "spain": "es", "netherlands": "nl", "brazil": "br", "china": "cn", "japan": "jp",
}


# --------------------------------------------------------------------------- query shaping
def significant_words(topic: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z'&\-]+", strip_accents(topic or "").lower())
    return [w for w in words if w not in _STOPWORD_TOKENS and len(w) > 2]


def topic_query_forms(topic: str) -> list[str]:
    """Progressively looser query shapes, ordered most specific first.

    Needed because the verified behaviour is the opposite of intuition: an unquoted
    multi-word DOAJ query returns 0 hits, and an over-narrow AND chain
    (`"law" AND "technology" AND "india"`) also returns 0. The whole topic is tried as a
    phrase first, then distinctive word pairs, then a single distinctive word.
    """
    cleaned = clean_ws(topic)
    if not cleaned:
        return []
    forms: list[str] = [f'"{cleaned}"']
    words = significant_words(cleaned)
    if len(words) >= 2:
        forms.append(f'"{words[0]}" AND "{words[1]}"')
    if words:
        forms.append(f'"{words[0]}"')
        forms.append(words[0])
    out: list[str] = []
    for form in forms:
        if form not in out:
            out.append(form)
    return out


# ---------------------------------------------------------------------------------- fetch
_EXPECTED_REFUSALS = ("ProviderUnavailable", "BlockedByBudget")


def _describe_failure(exc: Exception) -> str:
    """Name a fetch failure honestly, separating provider policy from a broken fetch path.

    A provider refusal (HTTP error, budget block, robots opt-out) is a normal outcome and
    belongs at INFO. Anything else — TypeError, AttributeError, a bad URL — is a fault in the
    software, and silently treating it as "this provider had nothing" would hide the fact that
    no journal could ever be discovered.
    """
    kind = type(exc).__name__
    if kind in _EXPECTED_REFUSALS:
        return f"{kind}: {exc}"
    return (f"UNEXPECTED {kind}: {exc} — not a provider refusal; the fetch path itself failed, "
            f"so this provider contributed nothing and no candidate list should be trusted")


def doaj_search_url(form: str) -> str:
    """Percent-encode a DOAJ v3 query *path segment*.

    DOAJ takes the Lucene-style query in the URL path, and a raw space or quote there is an
    invalid URL, not a quoting detail: `.../search/journals/"law" AND "technology"` fails before
    it reaches the server. `:` and `"` are kept readable because DOAJ's own query language needs
    them (`issn:"2045-8827"`, quoted phrases); everything unsafe becomes %XX.
    """
    return DOAJ_JOURNALS_SEARCH + urllib.parse.quote(form, safe=':"!|()>')


def _openalex_sources(http: Any, topics: Iterable[str],
                      per_topic: int) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    errors: list[str] = []
    for topic in topics:
        before = len(rows)
        for form in topic_query_forms(topic):
            quoted = form if '"' in form else f'"{form}"' if " " in form else form
            flt = f'type:journal,has_issn:true,default.search:{quoted}'
            try:
                payload = http.get_json(
                    OPENALEX_SOURCES,
                    provider="openalex",
                    params={"filter": flt, "per-page": str(max(1, min(per_topic, 25))),
                            "select": _OA_SELECT, "sort": "cited_by_count:desc"},
                    cost_class=CostClass.FREE,
                    purpose=f"journal discovery for topic {topic!r}",
                )
            except Exception as exc:  # keep discovering; the failure is reported, not swallowed
                detail = _describe_failure(exc)
                (log.info if type(exc).__name__ in _EXPECTED_REFUSALS else log.warning)(
                    "openalex sources skipped for %r: %s", form, detail)
                errors.append(f"openalex[{form}] {detail[:200]}")
                continue
            results = (payload or {}).get("results") or []
            for row in results:
                row["_matched_topic"] = topic
                row["_query_form"] = form
                rows.append(row)
            if results:
                break  # this form worked; no need for the looser fallbacks
        if len(rows) == before:
            errors.append(f"openalex topic {topic!r}: every query form returned 0 sources — "
                          f"OpenAlex may not have a venue matching that phrase")
    return rows, errors


def _doaj_journals(http: Any, topics: Iterable[str],
                   per_topic: int) -> tuple[list[dict], list[str]]:
    out: list[dict] = []
    errors: list[str] = []
    for topic in topics:
        forms = topic_query_forms(topic)
        before = len(out)
        for form in forms:
            try:
                payload = http.get_json(
                    doaj_search_url(form),
                    provider="doaj",
                    params={"pageSize": str(max(1, min(per_topic, 50)))},
                    cost_class=CostClass.FREE,
                    purpose=f"DOAJ journal discovery for topic {topic!r}",
                )
            except Exception as exc:
                detail = _describe_failure(exc)
                (log.info if type(exc).__name__ in _EXPECTED_REFUSALS else log.warning)(
                    "doaj skipped for %r: %s", form, detail)
                errors.append(f"doaj[{form}] {detail[:200]}")
                continue
            results = (payload or {}).get("results") or []
            for row in results:
                row["_matched_topic"] = topic
                out.append(row)
            if results:
                break
        if len(out) == before:
            # Zero hits is a finding of its own, not a failure: say which is true.
            errors.append(f"doaj topic {topic!r}: every query form returned 0 journals "
                          f"(tried {forms}) — DOAJ may simply not index an outlet for this topic")
    return out, errors


# ------------------------------------------------------------------- candidate normalisation
def _issns_of_openalex(row: dict) -> tuple[str, str]:
    values = [normalise_issn(v) for v in (row.get("issn") or [])]
    values = [v for v in values if v]
    linking = normalise_issn(row.get("issn_l"))
    print_elec = [v for v in values if v != linking]
    return (linking or (values[0] if values else "")), (print_elec[0] if print_elec else "")


def _candidate_from_openalex(row: dict) -> dict:
    issn_l, issn_other = _issns_of_openalex(row)
    topics = [t.get("display_name") for t in (row.get("topics") or []) if t.get("display_name")]
    prices = row.get("apc_prices") or []
    apc_amount = ""
    if prices:
        first = prices[0]
        apc_amount = f"{first.get('price')} {first.get('currency')}".strip()
    elif row.get("apc_usd"):
        apc_amount = f"{row['apc_usd']} USD"
    return {
        "title": clean_ws(row.get("display_name") or ""),
        "publisher": clean_ws(row.get("host_organization_name") or ""),
        "issn_linking": issn_l,
        "issn_other": issn_other,
        "homepage": clean_ws(row.get("homepage_url") or ""),
        "subjects": topics[:12],
        "jurisdiction_focus": [row.get("country_code") or ""],
        "scope": "",
        "is_open_access": bool(row.get("is_oa")) if row.get("is_oa") is not None else None,
        "apc_amount": apc_amount,
        "apc_basis": "apc_prices/apc_usd field on the OpenAlex sources record (provider-"
                     "declared figure, not read from the journal's own page)",
        "submission_url": "",
        "author_guidelines_url": "",
        "editorial_board_url": "",
        "peer_review_policy": "",
        "peer_review_basis": "",
        "provider": "openalex",
        "provider_id": row.get("id") or "",
        "frequency": "",
        "extra": {
            "works_count": row.get("works_count"),
            "oa_works_count": row.get("oa_works_count"),
            "listed_in": row.get("listed_in") or [],
            "is_in_doaj_flag": row.get("is_in_doaj"),
            "is_suspected_hijacked": row.get("is_suspected_hijacked"),
            "summary_stats": row.get("summary_stats") or {},
            "first_publication_year": row.get("first_publication_year"),
            "last_publication_year": row.get("last_publication_year"),
            "matched_topic": row.get("_matched_topic"),
            "query_form": row.get("_query_form"),
        },
    }


def _candidate_from_doaj(record: dict) -> dict:
    bib = record.get("bibjson") or {}
    # Kept for tolerance: a real DOAJ v3 record (checked live 2026-12-11) has no `identifier`
    # array and no `pissn` — only `bibjson.eissn` — so the print ISSN is simply unavailable
    # from DOAJ and is never guessed.
    identifiers = bib.get("identifier") or []
    issns = [normalise_issn(i.get("id")) for i in identifiers if i.get("type") in ("pissn", "eissn")]
    issns = [i for i in issns if i]
    eissn = normalise_issn(bib.get("eissn"))
    all_of = [i for i in ([eissn] + issns) if i]
    apc = bib.get("apc") or {}
    apc_amount = ""
    if apc.get("has_apc"):
        prices = apc.get("max") or apc.get("min") or []
        if prices:
            apc_amount = f"{prices[0].get('price')} {prices[0].get('currency')}".strip()
        else:
            apc_amount = "stated to charge an APC (amount not given)"
    elif apc.get("has_apc") is False:
        apc_amount = "0"
    review = bib.get("editorial") or {}
    ref = bib.get("ref") or {}
    subjects = [s.get("term") for s in (bib.get("subject") or []) if s.get("term")]
    publisher = bib.get("publisher") or {}
    if isinstance(publisher, str):
        publisher = {"name": publisher}
    return {
        "title": clean_ws(bib.get("title") or ""),
        "publisher": clean_ws(str(publisher.get("name") or "")),
        "issn_linking": all_of[0] if all_of else "",
        "issn_other": all_of[1] if len(all_of) > 1 else "",
        # DOAJ journal records frequently omit home_url outright; ref.journal is the
        # provider's own pointer to the journal page and is used as the fallback.
        "homepage": clean_ws(str(bib.get("home_url") or "")) or clean_ws(str(ref.get("journal") or "")),
        "subjects": (subjects or [k for k in (bib.get("keywords") or []) if k])[:12],
        "jurisdiction_focus": [publisher.get("country") or ""] if publisher else [],
        "scope": "",
        "is_open_access": True if record.get("admin", {}).get("ticked") else None,
        "apc_amount": apc_amount,
        "apc_basis": "bibjson.apc on the DOAJ journal record (publisher-declared figure "
                     "recorded by DOAJ, not read from the journal's own page)",
        "submission_url": "",
        "author_guidelines_url": clean_ws(str(ref.get("author_instructions") or "")),
        "editorial_board_url": clean_ws(str(review.get("board_url") or "")),
        "peer_review_policy": ("Declared in the DOAJ record as: "
                               + ", ".join(review.get("review_process") or []))
                              if review.get("review_process") else "",
        "peer_review_basis": "DOAJ journal record bibjson.editorial.review_process — a third-"
                             "party declaration; the journal's own review page has not been read",
        "provider": "doaj",
        "provider_id": record.get("id") or "",
        "frequency": "",
        "extra": {
            "doaj_ticked": record.get("admin", {}).get("ticked"),
            "doaj_last_full_review": record.get("admin", {}).get("last_full_review"),
            "publication_time_weeks": bib.get("publication_time_weeks"),
            "apc_url": (bib.get("apc") or {}).get("url") or "",
            "oa_statement_url": ref.get("oa_statement") or "",
            "aims_scope_url": ref.get("aims_scope") or "",
            "review_url": review.get("review_url") or "",
            "preservation": (bib.get("preservation") or {}).get("service") or [],
            "matched_topic": record.get("_matched_topic"),
            "other_charges": (bib.get("other_charges") or {}).get("has_other_charges"),
            "waiver": bool(bib.get("waiver")),
        },
    }


# -------------------------------------------------------------------------------- writing
def _dedupe_key(cand: dict) -> str:
    for value in (cand.get("issn_linking"), cand.get("issn_other")):
        if value and is_valid_issn(value):
            return f"issn:{value}"
    return "title:" + normalise_title(cand.get("title"))


def _apc_fields(cand: dict) -> tuple[str, str]:
    """APC string + honest notes. Never sets APC_verified — only check_apc() may do that."""
    amount = cand.get("apc_amount") or ""
    if not amount:
        return "", ""
    notes = (f"Reported APC: {amount}. Source: {cand.get('apc_basis')}. NOT verified against "
             f"the journal's own APC statement, so APC_verified is False. {RATE_BASIS}. "
             f"The platform does not pay this fee and cannot submit on anyone's behalf.")
    return amount[:64], notes[:2000]


def _existing_journal(session: Session, project_id: int, key: str) -> models.Journal | None:
    """Match an already-discovered row by valid ISSN first, then canonical title."""
    rows = session.scalars(
        select(models.Journal).where(models.Journal.project_id == project_id)
    ).all()
    if key.startswith("issn:"):
        wanted = key.split(":", 1)[1]
        for row in rows:
            if wanted in {normalise_issn(row.issn_print), normalise_issn(row.issn_electronic)}:
                return row
    wanted_title = key.split(":", 1)[1]
    for row in rows:
        if normalise_title(row.title) == wanted_title:
            return row
    return None


def discover_journals(
    http: Any,
    session: Session,
    project_id: int,
    *,
    topics: list[str],
    jurisdiction_focus: str = "India",
    limit: int = 40,
) -> list[models.Journal]:
    """Pull candidate outlets from OpenAlex `sources` and the DOAJ journals API.

    Persists (or enriches) `Journal` rows as `legitimacy_state="DISCOVERED"`,
    `verification_status=NOT_VERIFIED`, `indexing_claims=[]`, `APC_verified=False`.
    Returns the rows touched, most-substantive first. Providers that fail or return
    nothing simply contribute nothing — a failure here is never recorded as "no journals
    exist for this topic".
    """
    topics = [clean_ws(t) for t in (topics or []) if clean_ws(t)]
    if not topics:
        return []
    per_topic = max(3, min(limit, 25))
    candidates: list[dict] = []
    oa_rows, oa_errors = _openalex_sources(http, topics, per_topic)
    doaj_rows, doaj_errors = _doaj_journals(http, topics, per_topic)
    oa_cands = [_candidate_from_openalex(r) for r in oa_rows]
    doaj_cands = [_candidate_from_doaj(r) for r in doaj_rows]
    # Interleaved rather than concatenated: with a hard `limit`, appending DOAJ second would let
    # OpenAlex fill every slot and quietly leave the second provider unrepresented.
    for pair in itertools.zip_longest(oa_cands, doaj_cands):
        candidates.extend(c for c in pair if c)
    provider_errors = oa_errors + doaj_errors

    seen: set[str] = set()
    ordered: list[dict] = []
    for cand in candidates:
        if not cand.get("title"):
            continue
        key = _dedupe_key(cand)
        if key in seen:
            # Second provider confirming the same venue: merge the extra URLs it knows.
            for existing in ordered:
                if _dedupe_key(existing) == key:
                    for field in ("homepage", "author_guidelines_url", "editorial_board_url",
                                  "submission_url", "apc_amount"):
                        if not existing.get(field) and cand.get(field):
                            existing[field] = cand[field]
                    existing["providers"] = sorted(set(existing.get("providers", [])) | {cand["provider"]})
                    break
            continue
        seen.add(key)
        cand["providers"] = [cand["provider"]]
        ordered.append(cand)
        if len(ordered) >= limit:
            break

    touched: list[models.Journal] = []
    for cand in ordered[:limit]:
        row = _existing_journal(session, project_id, _dedupe_key(cand))
        apc_amount, apc_notes = _apc_fields(cand)
        providers = "+".join(cand.get("providers") or [cand["provider"]])
        if row is None:
            row = models.Journal(
                project_id=project_id,
                code=next_code(session, models.Journal, project_id, "journal"),
                title=cand["title"][:512],
                legitimacy_state="DISCOVERED",
                verification_status=VerificationStatus.NOT_VERIFIED,
                source_provider=providers[:48],
                indexing_claims=[],
                indexing_checks=[],
                red_flags=[],
                weaknesses=[],
                is_sample_data=False,
            )
            session.add(row)
        else:
            # An existing row may already have been assessed; discovery never downgrades it.
            if row.legitimacy_state in ("", "UNCHECKED"):
                row.legitimacy_state = "DISCOVERED"
        row.title = row.title or cand["title"][:512]
        row.publisher = row.publisher or cand["publisher"][:256]
        if cand.get("issn_linking") and not row.issn_print:
            row.issn_print = cand["issn_linking"]
        if cand.get("issn_other") and not row.issn_electronic:
            row.issn_electronic = cand["issn_other"]
        row.homepage = row.homepage or cand["homepage"]
        row.submission_url = row.submission_url or cand["submission_url"]
        row.author_guidelines_url = row.author_guidelines_url or cand["author_guidelines_url"]
        row.editorial_board_url = row.editorial_board_url or cand["editorial_board_url"]
        row.subjects = row.subjects or cand["subjects"]
        row.jurisdiction_focus = row.jurisdiction_focus or [
            j for j in cand["jurisdiction_focus"] if j
        ]
        row.is_open_access = row.is_open_access if row.is_open_access is not None else cand["is_open_access"]
        row.APC_amount = row.APC_amount or apc_amount
        row.APC_notes = row.APC_notes or apc_notes
        row.peer_review_policy = row.peer_review_policy or cand["peer_review_policy"]
        row.peer_review_basis = row.peer_review_basis or cand["peer_review_basis"]
        row.source_provider = (providers or cand["provider"])[:48]
        marker = f"discovered via {cand['provider']}"
        if marker not in (row.notes or ""):
            row.notes = clean_ws(
                (row.notes + " | " if row.notes else "")
                + f"{marker}; {json.dumps(cand['extra'], ensure_ascii=False, default=str)[:1200]}"
                + (f"; jurisdiction of interest: {jurisdiction_focus}" if jurisdiction_focus else "")
            )[:4000]
        session.flush()
        touched.append(row)

    if not candidates:
        log.warning("journal discovery found no candidate outlets for %s; provider reports: %s",
                    topics, provider_errors or ["both providers answered with nothing"])
    audit(session, project_id, "journals.discovered", "journal", "",
          after={"topics": topics, "created_or_enriched": len(touched),
                 "providers": ["openalex", "doaj"],
                 "provider_reports": provider_errors[:12],
                 "note": "rows carry no verified claims; legitimacy checks are a later stage"},
          actor="journal_discovery_agent", actor_kind="AGENT")
    return touched


# ------------------------------------------------------------------------- APC → INR
def parse_apc_amount(raw: str | None) -> tuple[float | None, str]:
    """`"3720 USD" -> (3720.0, "USD")`, `"0" -> (0.0, "INR")`.

    Returns `(None, "")` for prose such as "stated to charge an APC (amount not given)" —
    an unknown fee must stay unknown rather than be coerced into a number.
    """
    text = clean_ws(raw or "")
    if not text:
        return None, ""
    lowered = text.lower()
    if any(k in lowered for k in ("no apc", "no charge", "no fee", "does not charge",
                                  "free of charge")):
        return 0.0, "INR"
    digits = re.search(r"(\d[\d,]*(?:\.\d+)?)", text)
    if not digits:
        return None, ""
    currency_match = re.search(r"\b([A-Z]{3})\b", text)
    currency = currency_match.group(1) if currency_match else "INR"
    number = digits.group(1).replace(",", "")
    if number.strip("0.") == "":
        return 0.0, currency
    return float(number), currency


def apc_inr_estimate(journal: models.Journal) -> dict:
    """Indicative INR figure for a reported APC, with its honesty caveats attached."""
    amount, currency = parse_apc_amount(journal.APC_amount)
    if amount is None:
        return {"amount": None, "currency": "", "amount_inr": None,
                "verified": bool(journal.APC_verified),
                "note": "no numeric APC figure recorded; the fee is unknown, not zero"}
    currency = currency or "INR"
    rate = _INR_PER_UNIT.get(currency.upper())
    if rate is None:
        return {"amount": amount, "currency": currency, "amount_inr": None,
                "verified": bool(journal.APC_verified),
                "note": f"currency {currency} is not in the static rate table; cannot be "
                        f"compared with an INR budget without a manual conversion"}
    return {"amount": amount, "currency": currency, "amount_inr": round(amount * rate, 2),
            "verified": bool(journal.APC_verified),
            "note": f"{currency} {amount} -> approx INR {amount * rate:,.0f}. {RATE_BASIS}."}


def remaining_budget_inr(session: Session, project_id: int) -> float:
    """Spend headroom from the cost ledger, falling back to the project envelope."""
    try:
        from legalresearch.cost.ledger import CostController

        return float(CostController(session, project_id).summary().remaining_inr)
    except Exception as exc:
        log.debug("cost controller unavailable (%s); using project envelope", exc)
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        return 0.0
    try:
        return float(project.budget_remaining_inr)
    except Exception:
        return float(project.budget_max_inr or 0.0)


# ------------------------------------------------------------------------- the matcher
_APPLICABLE_DOC_TYPES = ("LAW_REVIEW_ARTICLE", "REVIEW_ARTICLE", "DOCTRINAL")


def _doc_type_fit(manuscript_kind: str, journal: models.Journal, text_blob: str) -> dict:
    """Reward venues whose recorded scope matches the kind of piece being sent.

    Nothing here can know a venue's editorial preference beyond the scope/subject words
    actually recorded on the row, so the signal is kept weak and stated as weak.
    """
    blob = " ".join([journal.title or "", journal.scope or "",
                     " ".join(journal.subjects or [])]).lower()
    empirical = any(k in text_blob.lower() for k in ("empirical", "survey data", "quantitative",
                                                     "interview study", "dataset", "regression"))
    doctrinal = any(k in text_blob.lower() for k in ("doctrinal", "case law", "statutory",
                                                     "jurisprudence", "comparative analysis"))
    venue_takes_empirical = any(k in blob for k in ("empirical", "socio-legal", "sociology",
                                                    "interdisciplinary", "economics", "studies"))
    kind = (manuscript_kind or "LAW_REVIEW_ARTICLE").upper()
    if empirical and not venue_takes_empirical:
        score, note = 0.6, ("manuscript carries an empirical component but no empirical/"
                            "interdisciplinary scope is recorded for this venue — confirm it "
                            "publishes such pieces")
    elif empirical and venue_takes_empirical:
        score, note = 1.0, "empirical manuscript and the venue records empirical/interdisciplinary scope"
    elif doctrinal:
        score, note = 0.9, "doctrinal manuscript; venue scope recorded as legal"
    else:
        score, note = 0.75, f"manuscript kind {kind} recorded; no strong doc-type signal either way"
    return {"score": round(score, 3), "note": note, "manuscript_kind": kind,
            "empirical_signal": empirical, "doctrinal_signal": doctrinal,
            "venue_records_empirical_scope": venue_takes_empirical}


def _length_tolerance(journal: models.Journal, word_count: int) -> dict:
    """Journals rarely expose a limit in machine-readable metadata, so say so honestly."""
    stated = None
    match = re.search(r"(\d{3,5})\s*(?:\+/-\s*)?(?:words|word)", (journal.notes or "").lower())
    if match:
        stated = int(match.group(1))
    if not stated:
        return {"score": 0.7, "note": "no word limit recorded for this journal; confirm "
                                      "against the author guidelines before relying on fit",
                "limit": None, "manuscript_words": word_count}
    if word_count <= stated:
        return {"score": 1.0, "note": f"{word_count} words is within the recorded {stated}-word limit",
                "limit": stated, "manuscript_words": word_count}
    overshoot = (word_count - stated) / max(stated, 1)
    score = 1.0 if overshoot <= 0.1 else (0.6 if overshoot <= 0.25 else 0.25)
    return {"score": score, "limit": stated, "manuscript_words": word_count,
            "note": f"{word_count} words exceeds the recorded {stated}-word limit "
                    f"by {overshoot:.0%}"}


#: Transparent weights required by the publication-recommendation contract. Python computes
#: the number; any model only explains it. Weights sum to 1.0 and every factor is reported
#: with its own score and an honest note, including "not assessable" where the record is bare.
MATCH_WEIGHTS = {
    "scope_fit": 0.25,
    "topic_contribution_fit": 0.20,
    "method_type_fit": 0.15,
    "audience_fit": 0.10,
    "jurisdiction_fit": 0.10,
    "recent_comparables": 0.10,
    "compliance_fit": 0.05,
    "preferences_fit": 0.05,
}


def scorer_version() -> str:
    """Fingerprint of the weighting in force: the same string means the same eight weights.

    Stamped on every archived assessment so a ranking made under an older weighting can be told apart
    from a new one instead of being quietly rescored into agreement. It detects a weight change only —
    a change to how one factor is computed leaves it alone — which is why the weights themselves are
    also asserted in `services/evaluation.py`.
    """
    payload = json.dumps(sorted(MATCH_WEIGHTS.items()))
    return f"vw1-{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:12]}"


def assessment_text_hash(text: str) -> str:
    """Fingerprint of the manuscript text a venue was scored against.

    A caller that already holds a ranking passes this digest along instead of hashing its own copy of
    the prose, so every stage of one run archives the same input and an archived score ties back to it.
    """
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def manuscript_reference(manuscript: Any) -> str:
    """How an archived assessment names what it scored: a stored draft, or the text it was handed."""
    if manuscript is None:
        return "text"
    if isinstance(manuscript, str):
        return manuscript[:64]
    return f"manuscript:{manuscript.id} v{int(manuscript.version or 0)}"


def score_journal(
    journal: models.Journal,
    *,
    subjects: list[str],
    jurisdictions: list[str],
    text: str,
    word_count: int,
    kind: str,
    style_hint: str = "",
    venue_signal: list[str] | None = None,
    preferences: dict | None = None,
    remaining: float = 0.0,
    research_areas: list[dict] | None = None,
    avoid_areas: list[str] | None = None,
) -> dict:
    """The single deterministic 8-factor scorer used by every caller, 0–100.

    Integrity pens (REJECTED, QUESTIONABLE, suspected hijack) are applied after the weighted
    sum and cannot be overridden by a model. APC affordability is not one of the eight
    weights; it is reported as a supporting component and feeds the compliance and
    preference factors, because an unaffordable fee is a project constraint, not a
    scholarly-quality signal. Saved research areas are likewise a supporting component: they
    feed ``preferences_fit`` and are reported, never added as a ninth weight.
    """
    flags: list[str] = []
    notes: list[str] = []

    scope = _topical_fit(journal, subjects, text)
    topic_contribution = _topic_contribution_fit(journal, scope, text)
    method_type = _doc_type_fit(kind, journal, text)
    audience = _audience_fit(journal, text)
    jurisdictional = _jurisdictional_fit(journal, jurisdictions)
    comparables = _recent_comparables(journal, venue_signal or [])
    length = _length_tolerance(journal, word_count)
    access = _open_access_fit(journal, style_hint)
    affordability = _affordability(journal, remaining)
    compliance = _compliance_fit(journal, length, affordability)
    area_fit = _research_area_fit(journal, research_areas, avoid_areas)
    preference = _preferences_fit(journal, style_hint, preferences or {}, access, affordability,
                                  area_fit)
    if affordability["flag"]:
        flags.append(affordability["flag"])
        notes.append(affordability["note"])

    components = {
        "scope_fit": scope,
        "topic_contribution_fit": topic_contribution,
        "method_type_fit": method_type,
        "audience_fit": audience,
        "jurisdiction_fit": jurisdictional,
        "recent_comparables": comparables,
        "compliance_fit": compliance,
        "preferences_fit": preference,
        # Supporting evidence, not an eighth weight; kept for callers that inspect the fee.
        "apc_affordability": affordability,
        "length_tolerance": length,
        "open_access_policy": access,
        "research_area_fit": area_fit,
    }
    weighted = sum(MATCH_WEIGHTS[name] * components[name]["score"] for name in MATCH_WEIGHTS)

    penalty = 1.0
    state = str(journal.legitimacy_state or "").upper()
    if state == "QUESTIONABLE":
        penalty = 0.4
        flags.append("LEGITIMACY_QUESTIONABLE")
    if state == "REJECTED":
        penalty = 0.0
        flags.append("LEGITIMACY_REJECTED")
    if _suspected_hijack(journal):
        penalty = min(penalty, 0.5)
        flags.append("SUSPECTED_HIJACKED_IN_OPENALEX")
    if state in ("", "UNCHECKED", "DISCOVERED"):
        flags.append("LEGITIMACY_NOT_YET_CHECKED")

    score = round(max(0.0, min(100.0, weighted * 100 * penalty)), 1)
    return {
        "score": score,
        "components": components,
        "flags": flags,
        "notes": notes,
        "penalty": penalty,
        "rationale": _rationale(score, components, flags, notes),
    }


def match_to_manuscript(
    session: Session,
    project_id: int,
    manuscript_or_text: Any = "",
    subjects: list[str] | None = None,
    jurisdictions: list[str] | None = None,
    style_hint: str = "",
    *,
    min_score: float = 0.0,
    persist: bool = True,
    actor: str = "journal_match",
    actor_kind: str = "SYSTEM",
) -> list[dict]:
    """Score every Journal row for this project, 0–100, and return ranked dicts.

    The eight transparent factors and their weights are in `MATCH_WEIGHTS`. A journal whose
    indicative APC exceeds the remaining project budget is scored down and carries the flag
    `APC_EXCEEDS_REMAINING_BUDGET`, with a note that the platform neither pays the fee nor
    submits the manuscript.

    ``persist=False`` scores without writing ``match_score``/``match_rationale`` back to the
    journal rows. Read-only callers use it so a GET cannot collide with the single SQLite
    writer while an autonomous run is mid-step. Because it writes nothing, it also archives
    nothing: the history below exists to keep what a persisting call would otherwise overwrite.
    """
    journals = session.scalars(
        select(models.Journal).where(models.Journal.project_id == project_id)
    ).all()
    manuscript, text, word_count, kind = _manuscript_profile(manuscript_or_text)
    project = session.get(models.ResearchProject, project_id)
    wanted_subjects = [clean_ws(s) for s in (subjects or []) if clean_ws(s)]
    if not wanted_subjects:
        wanted_subjects = [clean_ws(t) for t in ((manuscript.keywords if manuscript else []) or []) if t]
    wanted_subjects += [t for t in _title_phrases(text) if t not in wanted_subjects]
    wanted_juris = [clean_ws(j) for j in (jurisdictions or []) if clean_ws(j)]
    if not wanted_juris and project is not None and project.jurisdiction:
        wanted_juris = [project.jurisdiction]
    overrides = dict(project.settings_overrides or {}) if project is not None else {}
    preferences = dict(overrides.get("journal_preferences") or {})
    if not preferences:
        # The researcher sets outlet defaults once in their saved profile; a project override,
        # when present, is the narrower statement and wins.
        preferences = profile_service.journal_preferences(session)
    venue_signal = [v for v in session.scalars(
        select(models.ResearchSource.venue).where(
            models.ResearchSource.project_id == project_id)
    ).all() if v]
    remaining = remaining_budget_inr(session, project_id)
    intelligence = profile_service.research_intelligence(session)
    profile_ceiling = float(intelligence.get("budget_inr") or 0.0)
    if profile_ceiling > 0:
        remaining = min(remaining, profile_ceiling)

    results: list[dict] = []
    input_digest = assessment_text_hash(text)
    for journal in journals:
        scored = score_journal(
            journal,
            subjects=wanted_subjects,
            jurisdictions=wanted_juris,
            text=text,
            word_count=word_count,
            kind=kind,
            style_hint=style_hint,
            venue_signal=venue_signal,
            preferences=preferences,
            remaining=remaining,
            research_areas=intelligence["research_areas"],
            avoid_areas=intelligence["avoid_areas"],
        )
        if persist:
            record_assessment(
                session, journal, scored, project_id=project_id, stage="scored",
                text_hash=input_digest, manuscript=manuscript,
                actor=actor, actor_kind=actor_kind)
            journal.match_score = scored["score"]
            journal.match_rationale = scored["rationale"][:4000]
        results.append({
            "journal_id": journal.id,
            "code": journal.code,
            "title": journal.title,
            "publisher": journal.publisher,
            "issn": journal.issn_print or journal.issn_electronic,
            "score": scored["score"],
            "legitimacy_state": journal.legitimacy_state,
            # Carried so weight sensitivity can re-rank the reading without undoing an integrity pen.
            "penalty": scored["penalty"],
            "components": scored["components"],
            "weights": dict(MATCH_WEIGHTS),
            "flags": scored["flags"],
            "notes": scored["notes"],
            "rationale": scored["rationale"],
            # Carried so a later stage recording the same reading archives the same input.
            "text_hash": input_digest,
        })

    if persist:
        session.flush()
    results.sort(key=lambda r: (-r["score"], r["title"].lower()))
    return [r for r in results if r["score"] >= min_score]


# ------------------------------------------------------------------- assessment history
#: The three writers of ``Journal.match_score``/``match_rationale``, and the stage each records.
#: A row here is what the live journal row said at the moment it was written, kept after the next
#: caller replaces it — the columns are a current view, this table is the sequence.
ASSESSMENT_STAGES = ("scored", "shortlisted", "agent_ranked")


def record_assessment(
    session: Session,
    journal: models.Journal,
    scored: dict,
    *,
    project_id: int,
    stage: str,
    text: str = "",
    text_hash: str = "",
    manuscript: Any = None,
    position: int | None = None,
    actor: str = "",
    actor_kind: str = "",
) -> models.VenueAssessment:
    """Append the fit reading a caller is about to write over, then return the archived row.

    ``scored`` is a `score_journal` result, or any dict carrying the same ``score``/``rationale``/
    ``components``/``weights``/``flags`` keys. The stored row is never edited afterwards, so ``stage``
    and ``scorer_version`` are what separate an eight-factor ranking from one made under a different
    weighting. ``text_hash`` lets a later reader see whether the same manuscript genuinely scored
    differently, rather than being shown a number whose input is gone; a caller that already has the
    hash from the ranking it is recording passes that instead of the text.
    """
    score = scored.get("score")
    if score is None:
        # The journal_discovery agent hands over its own row shape, where the number is `match_score`.
        score = scored.get("match_score")
    digest = text_hash or assessment_text_hash(text)
    row = models.VenueAssessment(
        project_id=project_id, journal_id=journal.id, journal_code=journal.code,
        stage=str(stage or "scored")[:24], scorer_version=scorer_version(),
        score=round(float(score or 0.0), 1),
        position=int(position) if position else None,
        rationale=str(scored.get("rationale") or "")[:4000],
        components=dict(scored.get("components") or {}),
        weights={k: float(v) for k, v in dict(scored.get("weights") or MATCH_WEIGHTS).items()},
        flags=[str(f) for f in (scored.get("flags") or [])],
        manuscript_ref=manuscript_reference(manuscript),
        text_hash=digest,
        actor=str(actor or "journal_match")[:120],
        actor_kind=str(actor_kind or "SYSTEM").upper()[:16],
        assessed_at=utc_now(),
    )
    session.add(row)
    session.flush()
    return row


def assessment_view(row: models.VenueAssessment) -> dict:
    """One archived assessment, readable as it was scored."""
    return {
        "id": row.id,
        "journal": row.journal_code,
        "stage": row.stage,
        "scorer_version": row.scorer_version,
        "score": row.score,
        "position": row.position,
        "rationale": row.rationale,
        "components": dict(row.components or {}),
        "weights": dict(row.weights or {}),
        "flags": list(row.flags or []),
        "manuscript": row.manuscript_ref,
        "text_hash": row.text_hash,
        "actor": row.actor,
        "actor_kind": row.actor_kind,
        "assessed_at": row.assessed_at.isoformat() if row.assessed_at else "",
    }


def assessment_history(session: Session, project_id: int, code: str) -> list[dict]:
    """Every recorded fit reading for one venue code, oldest first.

    Looked up by ``journal_code`` rather than the journal's primary key so the sequence survives the
    venue row being deleted: the assessment was made about that call sign, and it stays readable.
    """
    rows = session.scalars(
        select(models.VenueAssessment)
        .where(models.VenueAssessment.project_id == project_id,
               models.VenueAssessment.journal_code == str(code or "").strip().upper())
        .order_by(models.VenueAssessment.id)
    ).all()
    return [assessment_view(r) for r in rows]


# ------------------------------------------------------------------- weight sensitivity
#: How far each fit weight is nudged when a ranking is stress-tested.
SENSITIVITY_DELTA = 0.05


def _factor_readings(components: Any) -> dict[str, float]:
    """The eight factor scores as plain numbers, from either row shape this module emits."""
    out: dict[str, float] = {}
    for name in MATCH_WEIGHTS:
        raw = (components or {}).get(name)
        value = raw.get("score") if isinstance(raw, dict) else raw
        try:
            out[name] = float(value or 0.0)
        except (TypeError, ValueError):
            out[name] = 0.0
    return out


def _perturb_weight(name: str, direction: int, weights: dict[str, float],
                    delta: float) -> dict[str, float]:
    """Move one weight by ``direction * delta`` and rescale the rest so they still sum to 1.

    The other factors keep their proportions to each other, so the perturbation asks one question only:
    what if this factor mattered slightly more, or slightly less, than the rubric currently says.
    """
    out = dict(weights)
    current = float(out.get(name, 0.0))
    moved = max(0.0, min(1.0, current + direction * delta))
    remainder = 1.0 - current
    out[name] = moved
    if remainder <= 0:
        return {k: (1.0 if k == name else 0.0) for k in out}
    scale = (1.0 - moved) / remainder
    for key in out:
        if key != name:
            out[key] = float(out[key]) * scale
    return out


def weight_sensitivity(rows: list[dict], *, delta: float = SENSITIVITY_DELTA,
                       weights: dict[str, float] | None = None) -> dict:
    """Re-rank the same readings after nudging each fit weight, and report what moved.

    The eight weights are a judgement, not a measurement, so a shortlist that survives a small change to
    them carries a different kind of authority from one that only holds at the exact numbers in
    ``MATCH_WEIGHTS``. Nothing here is rescored from source text: the factor readings each row already
    carries are recombined, so this is arithmetic on the ranking a researcher was shown rather than a
    second opinion about the venues.

    ``rows`` is any list carrying ``components`` plus a ``score`` and something to name the row by
    (``code``, then the archived ``journal``, then ``title``, then the row's position). A recorded
    ``penalty`` is used as given; otherwise it is divided back out of the score, because legitimacy pens
    are applied after the weighted sum and re-weighting must not silently undo them.
    """
    base = dict(weights or MATCH_WEIGHTS)
    named: list[tuple[str, dict, dict[str, float], float]] = []
    for index, row in enumerate(rows or []):
        factors = _factor_readings(row.get("components"))
        label = str(row.get("code") or row.get("journal") or row.get("title") or f"row-{index}")
        named.append((label, row, factors,
                      _row_penalty(row, factors, base)))
    empty = {"delta": delta, "weights": dict(base), "scorer_version": scorer_version(),
            "venues": len(named), "tests": 0, "stable": True, "sensitive_factors": [],
            "results": []}
    if len(named) < 2:
        return dict(empty, verdict="not tested",
                    note="weight sensitivity needs at least two ranked venues to compare")

    def order_of(weight_set: dict[str, float]) -> list[str]:
        scored = [(label, _rescore(factors, weight_set, penalty),
                   str((row.get("title") or label).lower()))
                  for label, row, factors, penalty in named]
        scored.sort(key=lambda t: (-t[1], t[2]))
        return [t[0] for t in scored]

    baseline = order_of(base)

    def name_of(label: str) -> str:
        for lab, row, _f, _p in named:
            if lab == label:
                return str(row.get("title") or label)
        return label

    results: list[dict] = []
    for factor in MATCH_WEIGHTS:
        for direction, word in ((1, "up"), (-1, "down")):
            weight_set = _perturb_weight(factor, direction, base, delta)
            ranking = order_of(weight_set)
            shifts = [abs(ranking.index(label) - baseline.index(label)) for label in baseline]
            results.append({
                "factor": factor,
                "direction": word,
                "weight_before": round(float(base.get(factor, 0.0)), 4),
                "weight_after": round(float(weight_set[factor]), 4),
                "order_changed": ranking != baseline,
                "venues_moved": sum(1 for s in shifts if s),
                "max_positions_moved": max(shifts) if shifts else 0,
                "leader": ranking[0],
                "leader_title": name_of(ranking[0]),
                "leader_changed": ranking[0] != baseline[0],
            })
    sensitive = sorted({r["factor"] for r in results if r["order_changed"]})
    flips = sorted({r["factor"] for r in results if r["leader_changed"]})
    stable = not sensitive
    verdict = ("stable" if stable else
               "leader-sensitive" if flips else "order-sensitive")
    return {
        "delta": delta,
        "weights": dict(base),
        "scorer_version": scorer_version(),
        "venues": len(named),
        "baseline_order": baseline,
        "tests": len(results),
        "stable": stable,
        "sensitive_factors": sensitive,
        "leader_flip_factors": flips,
        "results": results,
        "verdict": verdict,
        "note": (f"each row re-ranks the same {len(named)} readings with one weight moved by "
                 f"{delta:g}; 'stable' means no such nudge changed the order, which is a statement "
                 "about the weighting, not a reason to treat a rank as an endorsement"),
    }


def _row_penalty(row: dict, factors: dict[str, float], weights: dict[str, float]) -> float:
    """The integrity multiplier behind a recorded score, taken as given or divided back out of it."""
    if row.get("penalty") is not None:
        return max(0.0, min(1.0, float(row["penalty"])))
    base = sum(weights.get(n, 0.0) * factors.get(n, 0.0) for n in MATCH_WEIGHTS) * 100
    if base <= 0:
        return 1.0
    return max(0.0, min(1.0, float(row.get("score") or 0.0) / base))


def _rescore(factors: dict[str, float], weights: dict[str, float], penalty: float) -> float:
    weighted = sum(weights.get(name, 0.0) * factors.get(name, 0.0) for name in MATCH_WEIGHTS)
    return round(max(0.0, min(100.0, weighted * 100 * penalty)), 1)


# --------------------------------------------------------------------- matcher internals
def _manuscript_profile(manuscript_or_text: Any) -> tuple[Any, str, int, str]:
    if manuscript_or_text is None:
        return None, "", 0, "LAW_REVIEW_ARTICLE"
    if isinstance(manuscript_or_text, models.ManuscriptVersion):
        body = manuscript_or_text.body_markdown or manuscript_or_text.abstract or ""
        return manuscript_or_text, body, (manuscript_or_text.word_count
                                          or len(body.split())), manuscript_or_text.kind
    if isinstance(manuscript_or_text, dict):
        body = str(manuscript_or_text.get("body_markdown") or manuscript_or_text.get("text") or "")
        return None, body, int(manuscript_or_text.get("word_count") or len(body.split())), str(
            manuscript_or_text.get("kind") or "LAW_REVIEW_ARTICLE")
    body = str(manuscript_or_text)
    return None, body, len(body.split()), "LAW_REVIEW_ARTICLE"


def _title_phrases(text: str) -> list[str]:
    headings = re.findall(r"^#{1,3}\s*(.+)$", text or "", flags=re.M)
    out: list[str] = []
    for heading in headings[:8]:
        cleaned = clean_ws(heading)
        if 3 < len(cleaned) <= 90 and cleaned.lower() not in [o.lower() for o in out]:
            out.append(cleaned)
    if not out:
        first_line = clean_ws((text or "").split("\n")[0]) if text else ""
        if 3 < len(first_line) <= 90:
            out.append(first_line)
    return out


def _topical_fit(journal: models.Journal, subjects: list[str], text: str) -> dict:
    if not subjects:
        return {"score": 0.5, "note": "no manuscript subject terms supplied; topical fit "
                                      "cannot be assessed", "matched": []}
    journal_blob = " ".join([journal.title or "", journal.scope or "",
                             " ".join(journal.subjects or []), journal.notes or ""]).lower()
    matched = []
    for subject in subjects:
        words = significant_words(subject) or [subject.lower()]
        phrase_hits = clean_ws(subject).lower() in journal_blob
        word_hits = sum(1 for w in words if w in journal_blob) / max(len(words), 1)
        if phrase_hits or word_hits >= 0.5:
            matched.append(subject)
    ratio = len(matched) / max(len(subjects), 1)
    return {"score": round(min(1.0, 0.35 + 0.65 * ratio), 3),
            "matched": matched[:8],
            "note": f"{len(matched)}/{len(subjects)} manuscript subject terms appear in the "
                    f"journal's recorded title/scope/subjects"}


def _jurisdictional_fit(journal: models.Journal, wanted: list[str]) -> dict:
    if not wanted:
        return {"score": 0.5, "note": "no jurisdiction preference supplied", "matched": []}
    recorded = [j for j in (journal.jurisdiction_focus or []) if j]
    blob = " ".join(recorded + [journal.title or "", journal.scope or "",
                                journal.publisher or ""]).lower()
    matched = []
    for jurisdiction in wanted:
        key = clean_ws(jurisdiction).lower()
        code = _JURISDICTION_CODES.get(key, "")
        # The 2-letter code is compared only against the structured jurisdiction_focus
        # field, never against free text, so a stray "in" in a title cannot fake a match.
        name_hit = key in blob
        code_hit = bool(code) and any((c or "").strip().upper() == code.upper() for c in recorded)
        if name_hit or code_hit:
            matched.append(jurisdiction)
    if not recorded and not matched:
        return {"score": 0.6, "note": "journal records no jurisdiction focus; treated as "
                                      "territorially neutral rather than as a mismatch",
                "matched": []}
    ratio = len(matched) / max(len(wanted), 1)
    return {"score": round(min(1.0, 0.4 + 0.6 * ratio), 3), "matched": matched,
            "note": f"{len(matched)}/{len(wanted)} wanted jurisdictions reflected in the record"}


def _open_access_fit(journal: models.Journal, style_hint: str) -> dict:
    hint = (style_hint or "").lower()
    wants_oa = "open" in hint or "oa" in hint
    if journal.is_open_access is True:
        return {"score": 1.0 if not wants_oa else 1.0,
                "note": "listed as open access by the discovering provider; licence terms "
                        "still to be read from the journal's own page"}
    if journal.is_open_access is False:
        return {"score": 0.35 if wants_oa else 0.8,
                "note": "recorded as subscription/hybrid; a fully OA route may not exist"}
    return {"score": 0.5, "note": "access status not recorded; treat as unknown", }


def _affordability(journal: models.Journal, remaining: float) -> dict:
    estimate = apc_inr_estimate(journal)
    if estimate["amount"] is None:
        if journal.is_open_access is True and not (journal.APC_amount or ""):
            return {"score": 0.9, "flag": "APC_UNDISCLOSED",
                    "amount_inr": None,
                    "note": "listed as open access with no APC recorded. OA does not mean free "
                            "— confirm whether a charge applies on the journal's own page."}
        return {"score": 0.6, "flag": "APC_UNDISCLOSED", "amount_inr": None,
                "note": "no APC figure recorded, so affordability cannot be assessed; the fee "
                        "is unknown, not zero. Confirm on the journal's own APC page."}
    if estimate["amount"] == 0:
        return {"score": 1.0, "flag": "", "amount_inr": 0.0,
                "note": "recorded as charging no APC "
                        + ("" if estimate["verified"] else "(not yet verified on the journal's page)")}
    inr = estimate["amount_inr"]
    if inr is None:
        return {"score": 0.5, "flag": "APC_CURRENCY_UNCONVERTIBLE", "amount_inr": None,
                "note": estimate["note"]}
    if inr > remaining:
        return {"score": 0.0, "flag": "APC_EXCEEDS_REMAINING_BUDGET", "amount_inr": inr,
                "note": (f"reported APC ≈ INR {inr:,.0f} against a remaining project budget of "
                         f"INR {remaining:,.0f}. {estimate['note']}. The platform does not pay "
                         f"this fee and does not submit the manuscript — any payment decision "
                         f"is a separate human gate (MAKE_PAYMENT).")}
    headroom = 1.0 if inr <= remaining * 0.25 else 0.7
    return {"score": headroom, "flag": "", "amount_inr": inr,
            "note": (f"reported APC ≈ INR {inr:,.0f} fits within the remaining budget of "
                     f"INR {remaining:,.0f}. {estimate['note']}. The platform does not pay this fee.")}


def _suspected_hijack(journal: models.Journal) -> bool:
    return "is_suspected_hijacked\": true" in (journal.notes or "").replace(" ", "")


def _topic_contribution_fit(journal: models.Journal, topical: dict, text: str) -> dict:
    """How far the venue's recorded remit covers this topic and its contribution claim.

    This is a metadata question, not a judgement of the manuscript's originality. The record
    can show that scope words match and that the manuscript states a thesis/contribution;
    nothing here can verify that the claimed contribution is actually new.
    """
    matched = list(topical.get("matched") or [])
    terms = ("contribution", "thesis", "argue", "argument", "framework", "proposal",
             "original", "novel", "findings", "analysis", "gap", "reform")
    text_l = (text or "").lower()
    signals = sum(1 for term in terms if term in text_l)
    blob = " ".join([journal.title or "", journal.scope or "",
                     " ".join(journal.subjects or [])]).lower()
    records_scholarly_remit = any(k in blob for k in (
        "research", "scholarly", "scholarship", "articles", "theory", "advance",
        "original", "contribution"))
    if matched:
        score = 0.35 + 0.40 * min(1.0, len(matched) / 3) + (0.15 if records_scholarly_remit else 0.0)
    else:
        score = 0.30 if records_scholarly_remit else 0.20
    score = min(1.0, score + min(0.10, signals * 0.02))
    return {
        "score": round(score, 3),
        "matched_topics": matched[:8],
        "contribution_terms_in_manuscript": signals,
        "venue_records_scholarly_remit": records_scholarly_remit,
        "note": (f"{len(matched)} topic term(s) matched; manuscript mentions {signals} "
                 f"contribution/thesis marker(s); venue scope "
                 f"{'records' if records_scholarly_remit else 'does not record'} a scholarly remit. "
                 "This does not verify that the contribution is original."),
    }


_AUDIENCE_GROUPS = {
    "academic": ("academic", "scholarly", "scholarship", "research", "theory", "university",
                 "universities", "peer-reviewed"),
    "practitioner": ("practitioner", "bar", "lawyer", "lawyers", "judge", "judges",
                     "professional", "advocacy", "practising", "practicing"),
    "policy": ("policy", "policymaker", "policymakers", "government", "regulator",
               "regulatory", "reform", "legislator", "legislature"),
}
_AUDIENCE_MANUSCRIPT_HINTS = {
    "academic": ("thesis", "literature", "methodology", "jurisprudence", "scholarship"),
    "practitioner": ("practitioner", "drafting", "compliance", "litigation", "court practice"),
    "policy": ("policy", "regulator", "reform", "legislative", "recommendation"),
}


def _audience_fit(journal: models.Journal, text: str) -> dict:
    blob = " ".join([journal.title or "", journal.scope or "", journal.notes or "",
                     journal.peer_review_policy or "",
                     " ".join(journal.subjects or [])]).lower()
    venue_groups = [name for name, terms in _AUDIENCE_GROUPS.items()
                    if any(term in blob for term in terms)]
    if not venue_groups:
        return {"score": 0.5, "venue_audiences": [], "manuscript_audiences": [],
                "note": "the record names no intended readership; audience fit cannot be "
                        "assessed from metadata alone"}
    text_l = (text or "").lower()
    manuscript_groups = [name for name, terms in _AUDIENCE_MANUSCRIPT_HINTS.items()
                         if any(term in text_l for term in terms)]
    if not manuscript_groups:
        return {"score": 0.6, "venue_audiences": venue_groups, "manuscript_audiences": [],
                "note": (f"venue records readership {', '.join(venue_groups)}; the manuscript "
                         "does not state an audience, so fit is treated as neutral")}
    overlap = sorted(set(venue_groups) & set(manuscript_groups))
    ratio = len(overlap) / max(len(set(venue_groups) | set(manuscript_groups)), 1)
    score = 0.45 + 0.55 * ratio
    return {"score": round(score, 3), "venue_audiences": venue_groups,
            "manuscript_audiences": manuscript_groups,
            "note": (f"venue readership {', '.join(venue_groups)}; manuscript framing "
                     f"{', '.join(manuscript_groups)}; overlap "
                     f"{', '.join(overlap) if overlap else 'none'}")}


def _recent_comparables(journal: models.Journal, venue_signal: list[str]) -> dict:
    """Whether the project's own source ledger cites work in this venue.

    There is no field carrying a journal's recent table of contents, so this uses recorded
    source venues only. It is evidence of comparability in the literature the project has
    actually collected, not evidence of recency, quality or acceptance probability.
    """
    venues = [clean_ws(v) for v in venue_signal if clean_ws(v)]
    if not venues:
        return {"score": 0.5, "recorded_venues": 0, "matching_venues": [],
                "note": "the project's source ledger records no publication venues; recent "
                        "comparables cannot be assessed"}
    target = normalise_title(journal.title or "")
    title_tokens = {t for t in target.split() if len(t) > 3 and t not in _STOPWORD_TOKENS}
    matching: list[str] = []
    for venue in venues:
        normalised = normalise_title(venue)
        if not normalised:
            continue
        if target and (target in normalised or normalised in target):
            matching.append(venue)
            continue
        tokens = set(normalised.split())
        if title_tokens and len(title_tokens & tokens) / len(title_tokens) >= 0.6:
            matching.append(venue)
    if not matching:
        return {"score": 0.2, "recorded_venues": len(venues), "matching_venues": [],
                "note": (f"none of the {len(venues)} venue(s) recorded in the project's source "
                         "ledger matches this journal; no comparable piece is recorded here")}
    ratio = len(matching) / len(venues)
    return {"score": round(min(1.0, 0.5 + 0.5 * ratio), 3),
            "recorded_venues": len(venues), "matching_venues": matching[:8],
            "note": (f"{len(matching)} of {len(venues)} recorded source venue(s) match this "
                     "journal — comparable work appears in the project's own literature")}


def _compliance_fit(journal: models.Journal, length: dict, affordability: dict) -> dict:
    """Whether the author-facing requirements needed to comply are actually recorded."""
    checks = [
        ("author guidelines recorded", bool(journal.author_guidelines_url), 0.25),
        ("submission route recorded", bool(journal.submission_url), 0.15),
        ("peer-review policy recorded", bool(journal.peer_review_policy), 0.20),
        ("APC position recorded", bool(journal.APC_amount or journal.APC_notes
                                        or journal.is_open_access is True), 0.20),
        ("word limit within tolerance", length.get("score", 0.0) >= 0.9, 0.20),
    ]
    score = sum(weight for _, ok, weight in checks if ok)
    satisfied = [name for name, ok, _ in checks if ok]
    missing = [name for name, ok, _ in checks if not ok]
    if affordability.get("flag") == "APC_EXCEEDS_REMAINING_BUDGET":
        score = min(score, 0.2)
        missing.append("fee within the remaining project budget")
    return {
        "score": round(score, 3),
        "satisfied": satisfied,
        "missing": missing,
        "note": ("recorded requirements: " + (", ".join(satisfied) if satisfied else "none")
                 + ("; missing/unverified: " + ", ".join(missing) if missing else "")),
    }


def _area_phrase_in(blob: str, phrase: str) -> bool:
    needle = clean_ws(phrase).lower()
    if not needle:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", blob) is not None


def _research_area_fit(journal: models.Journal, research_areas: list[dict] | None,
                       avoid_areas: list[str] | None) -> dict:
    """Supporting fit between a venue's recorded metadata and the profile's research areas.

    It is not a ninth weight. It feeds ``preferences_fit`` and is reported beside APC
    affordability so a reader sees why a venue was ranked up or down. Metadata only: the
    function never fetches a page or claims a journal publishes in an area because it says so.
    """
    areas = [a for a in (research_areas or []) if isinstance(a, dict)]
    avoid = [str(t) for t in (avoid_areas or []) if clean_ws(str(t))]
    blob = " ".join([journal.title or "", journal.scope or "",
                     " ".join(journal.subjects or []), journal.notes or ""]).lower()
    avoided_hits = [t for t in avoid if _area_phrase_in(blob, t)]
    if avoided_hits:
        return {"score": 0.0, "configured": bool(areas), "matched": [], "avoided": avoided_hits[:4],
                "note": ("journal metadata matches an area the saved profile asks to "
                         "deprioritise: " + ", ".join(avoided_hits[:4]))}
    if not areas:
        return {"score": 0.5, "configured": False, "matched": [], "avoided": [],
                "note": ("no research areas are configured in the profile; this supporting "
                         "factor is neutral")}
    matched: list[dict] = []
    best = 0.0
    for area in areas:
        name = clean_ws(str(area.get("name") or ""))
        try:
            weight = max(0.0, min(10.0, float(area.get("weight", 5.0))))
        except (TypeError, ValueError):
            weight = 5.0
        subs = [clean_ws(str(s)) for s in (area.get("sub_interests") or []) if clean_ws(str(s))]
        sub_hits = [s for s in subs if _area_phrase_in(blob, s)]
        name_hit = bool(name) and _area_phrase_in(blob, name)
        if not sub_hits and not name_hit:
            continue
        factor = 1.0 if sub_hits else 0.8
        matched.append({"area": name or str(area.get("key") or "area"), "weight": weight,
                        "basis": "sub_interest" if sub_hits else "area_name",
                        "terms": sub_hits[:4] or [name]})
        best = max(best, (weight / 10.0) * factor)
    if not matched:
        return {"score": 0.25, "configured": True, "matched": [], "avoided": [],
                "note": ("no configured research area appears in the journal's recorded "
                         "title/scope/subjects; this is a low mismatch signal, not a judgement")}
    return {"score": round(best, 3), "configured": True, "matched": matched[:4], "avoided": [],
            "note": ("matches saved profile area(s) on recorded metadata: "
                     + "; ".join(f"{m['area']} (weight {m['weight']:g}/10 via "
                                 f"{', '.join(m['terms'])})" for m in matched[:4]))}


def _preferences_fit(journal: models.Journal, style_hint: str, prefs: dict,
                     access: dict, affordability: dict, area_fit: dict | None = None) -> dict:
    """The researcher's explicit outlet preferences, where any are recorded."""
    checks: list[tuple[str, bool]] = []
    wants_oa = prefs.get("open_access")
    if wants_oa is not None:
        ok = journal.is_open_access is True if wants_oa else journal.is_open_access is not None
        checks.append(("open-access preference", bool(ok)))
    max_apc = prefs.get("max_apc_inr")
    if max_apc is not None:
        amount = affordability.get("amount_inr")
        checks.append(("APC ceiling", amount is not None and float(amount) <= float(max_apc)))
    publishers = [str(p).lower() for p in (prefs.get("preferred_publishers") or []) if str(p).strip()]
    if publishers:
        checks.append(("preferred publisher",
                       any(p in (journal.publisher or "").lower() for p in publishers)))
    indexes = [str(i).lower() for i in (prefs.get("required_indexes") or []) if str(i).strip()]
    if indexes:
        verified = {str(c.get("index", "")).lower() for c in (journal.indexing_checks or [])
                    if c.get("verified")}
        checks.append(("required indexing verified", all(i in verified for i in indexes)))
    area = area_fit or {}
    area_configured = bool(area.get("configured"))
    area_score = float(area.get("score") or 0.0)
    area_note = str(area.get("note") or "")
    if not checks:
        if area_configured:
            blended = round(0.4 * access.get("score", 0.5)
                            + 0.4 * affordability.get("score", 0.5)
                            + 0.2 * area_score, 3)
            note = ("no explicit journal preferences are recorded; this factor blends access "
                    "policy (40%), budget fit (40%) and saved research-area fit (20%), not a "
                    "preference" + (f"; the style hint {style_hint!r} is scored in the "
                                    "access-policy factor" if style_hint else "")
                    + (f"; research areas: {area_note}" if area_note else ""))
            return {"score": blended, "checks": [], "note": note}
        blended = round(0.5 * access.get("score", 0.5) + 0.5 * affordability.get("score", 0.5), 3)
        return {"score": blended, "checks": [],
                "note": ("no explicit journal preferences are recorded; this factor is a "
                         "neutral blend of access policy and budget fit, not a preference"
                         + (f"; the style hint {style_hint!r} is scored in the access-policy "
                            "factor" if style_hint else ""))}
    satisfied = [name for name, ok in checks if ok]
    unmet = [name for name, ok in checks if not ok]
    base = len(satisfied) / len(checks)
    score = round(0.75 * base + 0.25 * area_score, 3) if area_configured else round(base, 3)
    note = ("satisfied: " + (", ".join(satisfied) if satisfied else "none")
            + ("; unmet: " + ", ".join(unmet) if unmet else ""))
    if area_configured:
        note += ("; saved research-area fit is 25% of this factor (supporting): "
                 + (area_note or "no area matched"))
    return {"score": score,
            "checks": [{"check": name, "satisfied": ok} for name, ok in checks],
            "note": note}


def _rationale(score: float, components: dict, flags: list[str], notes: list[str]) -> str:
    weight_text = ", ".join(f"{name} {int(weight * 100)}%" for name, weight in MATCH_WEIGHTS.items())
    lines = [f"Match {score:.1f}/100 (weights: {weight_text})."]
    for name in MATCH_WEIGHTS:
        lines.append(f"{name}: {components[name]['note']}")
    affordability = components.get("apc_affordability") or {}
    if affordability:
        lines.append(f"APC (supporting, not weighted): {affordability.get('note', '')}")
    area_fit = components.get("research_area_fit") or {}
    if area_fit:
        lines.append(f"Research areas (supporting, not weighted): {area_fit.get('note', '')}")
    if flags:
        lines.append("Flags: " + ", ".join(flags))
    for note in notes:
        if note and note not in "\n".join(lines):
            lines.append(note)
    lines.append("Scores reflect metadata recorded by OpenAlex/DOAJ and this project's own "
                 "record; they are not a quality judgement and no indexing or legitimacy "
                 "claim has been verified by this function.")
    return "\n".join(lines)


__all__ = [
    "DOAJ_JOURNALS_SEARCH",
    "MATCH_WEIGHTS",
    "OPENALEX_SOURCES",
    "RATE_BASIS",
    "apc_inr_estimate",
    "discover_journals",
    "match_to_manuscript",
    "parse_apc_amount",
    "remaining_budget_inr",
    "score_journal",
    "significant_words",
    "topic_query_forms",
]
