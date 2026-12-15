"""One machine lookup of a citation's identifier, stored beside the human record.

Resolution is deliberately narrow: a DOI (or a DOI-bearing URL) is sent to Crossref, then to
OpenAlex if Crossref has no answer, through the same budgeted, SSRF-guarded HttpGateway every
provider uses. Titles are used only to contradict a resolved identifier, never to produce a
``MATCH`` — a similar title is not evidence that two works are the same work. The lookup never
touches a researcher's verification state; it writes a separate ``citation_verifications`` row.
"""
from __future__ import annotations

import logging
import re

from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.db.models_citation import (
    BLOCKED, INCONCLUSIVE, MATCH, NO_MATCH, CitationVerification,
)
from legalresearch.domain.enums import CostClass
from legalresearch.domain.normalise import clean_ws, doi_url, is_valid_doi, normalise_doi
from legalresearch.domain.timeutils import utc_now
from legalresearch.providers.http import (
    BlockedByBudget, HttpGateway, ProviderUnavailable, UnsafeURLError,
)

log = logging.getLogger(__name__)

CROSSREF_WORKS = "https://api.crossref.org/works/"
OPENALEX_WORK = "https://api.openalex.org/works/https://doi.org/"

_HTTPS_RE = re.compile(r"https://[^\s'\"<>]+", re.I)
_NOT_FOUND_RE = re.compile(r"HTTP 404\b")


def _identifier(citation: models.Citation) -> tuple[str, str]:
    """Return ``(doi, query)`` from explicit fields only; empty DOI means nothing to resolve."""
    doi = normalise_doi(citation.cited_doi)
    if is_valid_doi(doi):
        return doi, doi
    for url in _HTTPS_RE.findall(citation.cited_raw or ""):
        if "doi.org/" not in url.lower():
            continue
        candidate = normalise_doi(url)
        if is_valid_doi(candidate):
            return candidate, url
    return "", ""


def _title_agrees(expected: str, found: str) -> bool:
    """True when the resolved title is the same work; a missing title cannot contradict."""
    exp = clean_ws(expected).lower()
    got = clean_ws(found).lower()
    if not exp or not got:
        return True
    if exp == got or exp in got or got in exp:
        return True
    words_a = {w for w in re.findall(r"[a-z0-9]+", exp) if len(w) > 2}
    words_b = {w for w in re.findall(r"[a-z0-9]+", got) if len(w) > 2}
    if not words_a or not words_b:
        return False
    return len(words_a & words_b) / len(words_a | words_b) >= 0.6


def _crossref_verdict(payload: object, doi: str, expected_title: str
                      ) -> tuple[str, str, str, str]:
    """``(result, record_id, canonical_url, detail)`` from a Crossref single-work payload."""
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict) or not message.get("DOI"):
        return INCONCLUSIVE, "", "", "Crossref returned no usable work record"
    record_doi = normalise_doi(str(message.get("DOI")))
    title = clean_ws(" ".join(message.get("title") or []))
    url = clean_ws(str(message.get("URL") or "")) or doi_url(record_doi)
    if record_doi != doi:
        return (NO_MATCH, record_doi, url,
                f"identifier resolved to {record_doi}, not the cited {doi}")
    if not _title_agrees(expected_title, title):
        return (NO_MATCH, record_doi, url,
                f"identifier resolves to a work titled {title[:160]!r}, which is not the cited title")
    return MATCH, record_doi, url, f"identifier resolves to {title[:160] or record_doi}"


def _openalex_verdict(payload: object, doi: str, expected_title: str
                      ) -> tuple[str, str, str, str]:
    record = payload if isinstance(payload, dict) else None
    if record is None or not (record.get("doi") or record.get("id")):
        return INCONCLUSIVE, "", "", "OpenAlex returned no usable work record"
    record_doi = normalise_doi(str(record.get("doi") or ""))
    title = clean_ws(str(record.get("title") or record.get("display_name") or ""))
    url = clean_ws(str(record.get("doi") or record.get("id") or "")) or doi_url(record_doi)
    if record_doi and record_doi != doi:
        return (NO_MATCH, record_doi, url,
                f"identifier resolved to {record_doi}, not the cited {doi}")
    if not _title_agrees(expected_title, title):
        return (NO_MATCH, record_doi or doi, url,
                f"identifier resolves to a work titled {title[:160]!r}, which is not the cited title")
    return MATCH, record_doi or doi, url, (
        f"identifier resolves to {title[:160] or record_doi or doi}")


def _result(session: Session, citation: models.Citation, project_id: int, provider: str,
            query: str, verdict: tuple[str, str, str, str]) -> CitationVerification:
    result, record_id, canonical_url, detail = verdict
    row = CitationVerification(
        project_id=project_id,
        citation_id=citation.id,
        provider=provider,
        query=query,
        result=result,
        record_id=record_id,
        canonical_url=canonical_url,
        checked_at=utc_now(),
        detail=detail,
    )
    session.add(row)
    session.flush()
    return row


def verify_citation(session: Session, citation: models.Citation, *,
                    project_id: int) -> CitationVerification:
    """Resolve one citation's explicit identifier and persist the machine verdict."""
    if citation.id is None:
        session.flush()
    if citation.project_id != project_id:
        raise ValueError("citation does not belong to this project")
    doi, query = _identifier(citation)
    expected_title = citation.cited_title or ""
    if not doi:
        return _result(session, citation, project_id, "", "",
                       (INCONCLUSIVE, "", "", "no explicit DOI or DOI-bearing https URL to resolve"))

    gateway = HttpGateway(session, project_id)
    try:
        payload = gateway.get_json(
            f"{CROSSREF_WORKS}{doi}", provider="crossref", cost_class=CostClass.FREE,
            purpose=f"citation verification {doi}")
    except BlockedByBudget as exc:
        return _result(session, citation, project_id, "crossref", query,
                       (BLOCKED, "", "", str(exc.reason)))
    except ProviderUnavailable as exc:
        if _NOT_FOUND_RE.search(str(exc.detail or "")):
            return _result(session, citation, project_id, "crossref", query,
                           (NO_MATCH, "", doi_url(doi),
                            "the cited DOI is not registered at Crossref"))
    except UnsafeURLError as exc:
        return _result(session, citation, project_id, "crossref", query,
                       (BLOCKED, "", "", f"address refused by the outbound policy: {exc}"))
    else:
        return _result(session, citation, project_id, "crossref", query,
                       _crossref_verdict(payload, doi, expected_title))

    try:
        payload = gateway.get_json(
            f"{OPENALEX_WORK}{doi}", provider="openalex", cost_class=CostClass.FREE,
            purpose=f"citation verification {doi}")
    except (BlockedByBudget, ProviderUnavailable, UnsafeURLError) as exc:
        reason = getattr(exc, "reason", None) or getattr(exc, "detail", None) or str(exc)
        log.info("citation %s lookup blocked: %s", citation.id, reason)
        return _result(session, citation, project_id, "openalex", query,
                       (BLOCKED, "", "", str(reason)[:500]))
    return _result(session, citation, project_id, "openalex", query,
                   _openalex_verdict(payload, doi, expected_title))
