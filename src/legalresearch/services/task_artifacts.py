"""What a finished manifest task actually produced, written down where it can be checked.

The manifest gives every task an ``output_contract`` -- an artifact name, a format, a list of required
fields -- and the platform needs a record that says whether the finished task honoured it. Two tables
carry that record, and neither is new:

``checkpoints``  holds the artifact *body* as JSON, under scope ``task:<TASK-xxx>`` and key
``<artifact_type>``. Versioned history comes free: a re-run writes version 2 and the engine's own
``checkpoint_keep_versions`` prunes the rest, so "what did TASK-003 produce the second time" is a
question the existing table already answers.

``export_artifacts``  holds the provenance row: content hash, byte count, where the bytes live
(``storage`` + ``ref``), which task and which declared artifact type, and the contract verdict that
applied to it. The table was already content-addressed per project; before this module nothing in the
application inserted into it, which is why ``services/readiness.py`` could only ever count a step
status for ``exports_delivered``.

Collectors are the reason this file exists. A handler returns its own summary keys (``queries``,
``library``, ``overlaps``), so the declared field names are filled by reading the rows the step wrote
-- and every value carries the place it was read from, because a contract report that cannot say where
a number came from is an assertion, not evidence. A field nobody can point at is left *absent* in the
report (and blocks, unless ``manifest.PARTIAL_COVERAGE`` already published it as unavailable); a field
whose empty list means "we looked and found nothing" is vouched with ``empty_ok`` so the report calls
it a result.

Nothing here approves, publishes or transmits anything. The only file work is hashing package files
that an existing step already wrote to the local export directory, and a file named by a stored row is
hashed *if it is there* -- if it is not, the artifact row says so rather than claiming a deliverable.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import get_settings
from legalresearch.db import models
from legalresearch.extraction.safe_files import sha256_bytes, sha256_file
from legalresearch.orchestration import contract as contract_service

log = logging.getLogger(__name__)

#: ``checkpoints.scope`` prefix for a task artifact body. The engine already uses bare step codes for
#: its own progress checkpoints, so the prefix keeps the two apart in one table.
SCOPE_PREFIX = "task:"
#: ``export_artifacts.kind`` for a body stored as JSON. ``kind`` is 16 characters; the manifest's own
#: name for the deliverable is far longer, and lives in ``artifact_type`` instead.
KIND_JSON = "task-json"
STORAGE_CHECKPOINT = "checkpoint"
STORAGE_FILE = "file"
#: Rows one collected field may carry. The full row set stays in its own table; an artifact body is a
#: summary with a pointer, and a 4,000-row list is neither.
ROW_LIMIT = 60


# ------------------------------------------------------------------------ small readers


def _text(value: Any, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


def _field_text(field: Any) -> str:
    """The prose of one ``ResearchProtocol.fields`` entry, newlines kept.

    ``planning/protocol._field`` writes ``{"label", "value", "basis", "state", "why_empty"}`` and its
    ``value`` is a bullet list joined with newlines, which the callers below re-split into the list a
    contract asks for — so collapsing whitespace here would fuse the criteria into one string. A bare
    string is accepted because that is what a protocol row carries when somebody wrote the field by
    hand, and ``text`` is kept as a secondary key for a caller that stores its prose under it.
    """
    raw = field.get("value", field.get("text")) if isinstance(field, dict) else field
    return "\n".join(line.strip() for line in str(raw or "").splitlines() if line.strip())[:4000]


def _bullets(text: str, limit: int = 24) -> list[str]:
    """Protocol prose is a bullet list; the contract wants a list, not a paragraph.

    ``planning/protocol.py`` writes ``(none recorded yet)`` for an empty field, so that string is
    treated as no value -- a placeholder is not a criterion.
    """
    lines = [_text(line.lstrip("-• ").strip(), 400) for line in str(text or "").splitlines()]
    kept = [line for line in lines if line and "none recorded yet" not in line.lower()]
    return kept[:limit]


def _iso(value: Any) -> str:
    if value is None:
        return ""
    return str(getattr(value, "isoformat", lambda: str(value))())[:32]


def _project(session: Session, project_id: int):
    return session.get(models.ResearchProject, project_id)


def _protocol(session: Session, project_id: int):
    return session.scalars(
        select(models.ResearchProtocol).where(
            models.ResearchProtocol.project_id == project_id,
            models.ResearchProtocol.is_current.is_(True))
        .order_by(models.ResearchProtocol.version.desc()).limit(1)
    ).first()


def _rows(session: Session, *columns, where: list, order: Any = None, limit: int = ROW_LIMIT) -> list:
    stmt = select(*columns).where(*where)
    if order is not None:
        stmt = stmt.order_by(order)
    return list(session.scalars(stmt.limit(limit)).all())


class Collected:
    """Field values, the place each one was read from, and which empties are findings."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.sources: dict[str, str] = {}
        self.empty_ok: list[str] = []

    def add(self, name: str, value: Any, source: str, *, empty_ok: bool = False) -> "Collected":
        if value is None:
            return self  # nothing to read: leave the field absent rather than handing over a blank
        self.values[name] = value
        self.sources[name] = _text(source, 400) or "collected by the service layer"
        if empty_ok:
            self.empty_ok.append(name)
        return self


# ------------------------------------------------------------------------- the collectors


def _search_strategy(session: Session, pid: int, payload: dict, out: Collected) -> None:
    proto = _protocol(session, pid)
    pfields = dict((proto.fields or {}) if proto else {})
    project = _project(session, pid)
    logs = _rows(session, models.SearchQueryLog,
                 where=[models.SearchQueryLog.project_id == pid],
                 order=models.SearchQueryLog.id.desc())
    queries = payload.get("queries")
    if isinstance(queries, list) and queries:
        out.add("query_sets", queries,
                "output_payload['queries'] written by the compiled step (S06-search-plan)")
    elif logs:
        out.add("query_sets", [{"query": _text(row.query_text, 400), "provider": _text(row.provider, 60),
                                "label": _text(row.label, 120)} for row in logs],
                f"search_query_logs.query_text/provider ({len(logs)} row(s) read back, newest first)")
    enabled = payload.get("providers_enabled") or payload.get("providers")
    if enabled:
        out.add("target_sources", enabled,
                "output_payload['providers_enabled'] -- the adapters this build has, not a wish list")
    elif logs:
        out.add("target_sources", sorted({_text(row.database_label or row.provider, 80) for row in logs
                                          if (row.database_label or row.provider)}),
                "distinct search_query_logs.database_label for this project")
    jurisdictions = []
    if proto is not None:
        jurisdictions = _bullets(_field_text(pfields.get("jurisdictions_and_comparators")))
    if not jurisdictions and project is not None:
        jurisdictions = [_text(project.jurisdiction, 80)] + [
            _text(c, 80) for c in (project.comparator_jurisdictions or [])]
        jurisdictions = [j for j in jurisdictions if j]
        out.add("jurisdictions", jurisdictions or None,
                "research_projects.jurisdiction + comparator_jurisdictions (no protocol field of that "
                "name is recorded, so this is the project record itself, not a planned scope)")
    else:
        out.add("jurisdictions", jurisdictions or None,
                f"research_protocols[id={getattr(proto, 'id', 0)}].fields"
                "['jurisdictions_and_comparators']")
    out.add("inclusion_criteria",
            _bullets(_field_text(pfields.get("screening_criteria"))) or None,
            f"research_protocols[id={getattr(proto, 'id', 0)}].fields['screening_criteria'] "
            "(the protocol keeps inclusion and exclusion criteria in one labelled field)")
    out.add("exclusion_criteria",
            _bullets(_field_text(pfields.get("scope_and_exclusions"))) or None,
            f"research_protocols[id={getattr(proto, 'id', 0)}].fields['scope_and_exclusions']")
    limits = []
    if isinstance(payload.get("providers_disabled"), list) and payload["providers_disabled"]:
        limits.append(f"providers not enabled this run: {', '.join(_text(p, 40) for p in payload['providers_disabled'][:12])}")
    if payload.get("request_ceiling") is not None:
        limits.append(f"external request ceiling for this run: {payload['request_ceiling']}")
    if proto is not None:
        limits.extend(_bullets(_field_text(pfields.get("risks_and_limitations"))))
        for line in list(proto.limitations or [])[:8]:
            text = _text(line if isinstance(line, str) else line.get("text", line), 300)
            if text and text not in limits:
                limits.append(text)
    out.add("limitations", limits or None,
            "output_payload['providers_disabled'/'request_ceiling'] plus "
            "research_protocols.limitations and fields['risks_and_limitations']")


def _literature_collection(session: Session, pid: int, payload: dict, out: Collected) -> None:
    sources = _rows(session, models.ResearchSource,
                    where=[models.ResearchSource.project_id == pid],
                    order=models.ResearchSource.id.asc())
    papers = _rows(session, models.AcademicPaper,
                   where=[models.AcademicPaper.project_id == pid],
                   order=models.AcademicPaper.id.asc())
    logs = _rows(session, models.SearchQueryLog,
                 where=[models.SearchQueryLog.project_id == pid],
                 order=models.SearchQueryLog.id.asc())
    out.add("source_records", [{"code": _text(s.code, 40), "title": _text(s.title, 240),
                                "year": s.year, "venue": _text(s.venue, 160), "doi": _text(s.doi, 160),
                                "provider": _text(s.provider, 60),
                                "verification_status": _text(s.verification_status, 40),
                                "is_sample_data": bool(s.is_sample_data)} for s in sources] or None,
            f"research_sources rows for this project ({len(sources)} read, "
            f"{sum(1 for s in sources if s.is_sample_data)} flagged sample data)")
    ids: list[str] = []
    for s in sources:
        for value in (s.doi, s.url, s.landing_url):
            if value and _text(value, 200) not in ids:
                ids.append(_text(value, 200))
    for p in papers:
        for value in (p.openalex_id, p.crossref_id, p.sem_scholar_id, p.doaj_article_id, p.arxiv_id,
                      p.ssrn_id, p.pubmed_id, p.isbn):
            if value and _text(value, 120) not in ids:
                ids.append(_text(value, 120))
    out.add("normalised_publication_ids", ids or None,
            "research_sources.doi/url/landing_url and academic_papers.<provider>_id columns "
            "(the identifiers the harvesters returned, normalised only by de-duplication of this list)")
    dupes = payload.get("possible_duplicates")
    grouped: dict[str, list[str]] = {}
    for s in sources:
        if s.dedupe_key:
            grouped.setdefault(_text(s.dedupe_key, 120), []).append(_text(s.code, 40))
    decisions = dupes if isinstance(dupes, list) and dupes else [
        {"dedupe_key": key, "codes": codes} for key, codes in list(grouped.items())[:ROW_LIMIT]
        if len(codes) > 1]
    out.add("duplicate_decisions",
            decisions or (payload.get("duplicates") if payload.get("duplicates") is not None else None) or None,
            "output_payload['possible_duplicates'] / research_sources.dedupe_key groups "
            "(a shared dedupe_key is the decision the harvester took; the reason for it is not stored)",
            empty_ok=True)
    out.add("retrieval_log", [{"query": _text(r.query_text, 200), "provider": _text(r.provider, 60),
                               "returned": r.results_returned, "screened": r.results_screened,
                               "new_records": r.new_records, "duplicates": r.duplicate_records,
                               "status": _text(r.status, 40), "error": _text(r.error, 200),
                               "cost_inr": r.cost_inr, "cache_hit": bool(r.cache_hit),
                               "searched_at": _iso(r.searched_at)} for r in logs] or None,
            f"search_query_logs rows ({len(logs)} read) -- one per query the pipeline ran")
    if logs or sources:
        failed = [r for r in logs if str(r.status or "").upper() not in ("", "OK", "SUCCESS", "DONE")]
        out.add("coverage_report", {
            "queries_logged": len(logs),
            "providers": sorted({_text(r.provider or r.database_label, 60) for r in logs if r.provider or r.database_label}),
            "results_returned": sum(int(r.results_returned or 0) for r in logs),
            "new_records": sum(int(r.new_records or 0) for r in logs),
            "duplicates": sum(int(r.duplicate_records or 0) for r in logs),
            "sources_stored": len(sources),
            "papers_analysed": len(papers),
            "sample_data_rows": sum(1 for s in sources if s.is_sample_data),
            "queries_with_errors": len(failed),
            "access_limitations": sorted({_text(r.access_limitations, 200) for r in logs if r.access_limitations}),
        }, "derived here from search_query_logs + research_sources + academic_papers counts "
           "(the pipeline stores no coverage row, so this is an aggregation over the logs, not a plan check)")
    unresolved = [{"code": _text(s.code, 40), "title": _text(s.title, 160),
                   "why": _text(f"full_text_status={s.full_text_status or 'unset'}; "
                                f"verification={s.verification_status or 'unconfirmed'}; "
                                f"licence={s.license_note or 'none recorded'}", 240)}
                  for s in sources
                  if str(s.full_text_status or "").upper() in ("", "NONE", "FAILED", "NOT_FOUND",
                                                               "PAYWALLED", "UNRETRIEVED")
                  or str(s.verification_status or "").upper() in ("", "UNCONFIRMED", "PENDING")]
    out.add("unresolved_records", unresolved,
            "research_sources rows whose full_text_status or verification_status is still open "
            "(empty means every stored source has a full text state and a verification decision)",
            empty_ok=True)


def _legal_authority_register(session: Session, pid: int, payload: dict, out: Collected) -> None:
    authorities = _rows(session, models.LegalAuthority,
                        where=[models.LegalAuthority.project_id == pid],
                        order=models.LegalAuthority.id.asc())
    ids = [a.id for a in authorities]
    provisions = _rows(session, models.StatutoryProvision,
                       where=[models.StatutoryProvision.authority_id.in_(ids)],
                       order=models.StatutoryProvision.id.asc()) if ids else []
    snapshots = _rows(session, models.LegalSnapshot,
                      where=[models.LegalSnapshot.project_id == pid],
                      order=models.LegalSnapshot.id.desc())
    snap_by_title: dict[str, list[models.LegalSnapshot]] = {}
    for snap in snapshots:
        snap_by_title.setdefault(_text(snap.instrument_title, 200).lower(), []).append(snap)
    out.add("authorities", [{"code": _text(a.code, 40), "citation": _text(a.full_citation, 300),
                             "jurisdiction": _text(a.jurisdiction, 60),
                             "legal_status": _text(a.legal_status, 60),
                             "verification_status": _text(a.verification_status, 40),
                             "is_primary": bool(a.is_primary),
                             "is_sample_data": bool(a.is_sample_data)} for a in authorities] or None,
            f"legal_authorities rows for this project ({len(authorities)} read, "
            f"{sum(1 for a in authorities if a.is_sample_data)} flagged sample data)")
    out.add("jurisdiction", sorted({_text(a.jurisdiction, 60) for a in authorities if a.jurisdiction}) or None,
            "distinct legal_authorities.jurisdiction across the authority rows this step created")
    official = [{"code": _text(a.code, 40), "official_url": _text(a.official_url, 300),
                 "gazette_ref": _text(a.gazette_ref, 200),
                 "alternative_urls": [_text(u, 300) for u in (a.alternative_urls or [])][:4]}
                for a in authorities if a.official_url or a.gazette_ref or a.alternative_urls]
    out.add("official_source", official or None,
            "legal_authorities.official_url / gazette_ref / alternative_urls (an authority with no "
            "official source is listed under verification_gaps instead of being given a guess)")
    by_authority: dict[int, list[str]] = {}
    for prov in provisions:
        by_authority.setdefault(int(prov.authority_id), []).append(
            _text(prov.locator or prov.provision_ref or f"p.{prov.page}", 200))
    locators = [{"authority_code": _text(next((a.code for a in authorities if a.id == key), ""), 40),
                 "locators": value[:20]} for key, value in list(by_authority.items())[:ROW_LIMIT]]
    out.add("pinpoint_locator", locators or None,
            f"statutory_provisions.locator/provision_ref for the {len(provisions)} provision row(s) "
            "attached to these authorities (a judgment pinpoint lives in claim_evidence.pinpoint, "
            "which this register does not restate)")
    dated = []
    for a in authorities:
        snaps = snap_by_title.get(_text(a.full_citation, 200).lower(), [])
        date = next((_iso(s.commencement_date or s.as_of_date) for s in snaps
                     if (s.commencement_date or s.as_of_date)), "")
        stamp = _iso(a.commencement_date) or _iso(a.effective_from) or _iso(a.enacted_on) or date
        if stamp:
            dated.append({"authority_code": _text(a.code, 40), "date": stamp,
                          "kind": ("commencement" if a.commencement_date else
                                   "effective" if a.effective_from else
                                   "enacted" if a.enacted_on else "as-of snapshot")})
    out.add("decision_or_commencement_date", dated or None,
            "legal_authorities.commencement_date/effective_from/enacted_on, falling back to "
            "legal_snapshots.commencement_date matched on instrument title -- so a date here is only "
            "as current as the as-of snapshot behind it")
    out.add("status", [{"authority_code": _text(a.code, 40), "legal_status": _text(a.legal_status, 60),
                        "version_note": _text(a.version_note, 200),
                        "last_amended_on": _iso(a.last_amended_on),
                        "repealed_on": _iso(a.repealed_on)} for a in authorities] or None,
            "legal_authorities.legal_status / version_note / last_amended_on / repealed_on")
    gaps = [_text(a.short_citation or a.full_citation, 200) for a in authorities
            if str(a.verification_status or "").upper() in ("", "UNCONFIRMED", "PENDING", "DISPUTED")
            or a.disputed_interpretation]
    if not authorities:
        gaps = gaps or None
    out.add("verification_gaps", gaps,
            "legal_authorities whose verification_status is unconfirmed or whose interpretation is "
            "marked disputed"
            + (f"; payload reported {payload.get('authorities_created')} created"
               if payload.get("authorities_created") is not None else ""),
            empty_ok=bool(authorities))


def _evidence_map(session: Session, pid: int, payload: dict, out: Collected) -> None:
    papers = _rows(session, models.AcademicPaper,
                   where=[models.AcademicPaper.project_id == pid],
                   order=models.AcademicPaper.id.asc())
    source_by_id = {s.id: s for s in _rows(session, models.ResearchSource,
                                           where=[models.ResearchSource.project_id == pid])}
    claims = _rows(session, models.ExtractedClaim,
                   where=[models.ExtractedClaim.project_id == pid],
                   order=models.ExtractedClaim.id.asc())
    claim_ids = [c.id for c in claims]
    links = _rows(session, models.ClaimEvidence,
                  where=[models.ClaimEvidence.claim_id.in_(claim_ids)],
                  order=models.ClaimEvidence.id.asc()) if claim_ids else []
    def _paper_source(p):
        return source_by_id.get(p.source_id)

    out.add("literature_matrix", [{
        "source_code": _text(getattr(_paper_source(p), "code", "") or "", 40),
        "title": _text(getattr(_paper_source(p), "title", "") or "", 200),
        "year": getattr(_paper_source(p), "year", None),
        "research_question": _text(p.research_question, 240),
        "methodology": _text(p.methodology or p.methodology_note, 240),
        "main_arguments": _text(p.main_arguments, 300),
        "findings": _text(p.findings, 300),
        "limitations": _text(p.limitations, 300),
        "jurisdiction_focus": _text(p.jurisdiction_focus, 80),
        "screening_decision": _text(p.screening_decision, 40),
        "included_in_review": bool(p.included_in_review),
        "overlap_score": p.overlap_score,
        "is_sample_data": bool(p.is_sample_data),
    } for p in papers] or None,
        f"academic_papers analysis columns joined to research_sources "
        f"({len(papers)} analysed row(s); a column is blank where no extraction ran for it)")
    out.add("claim_records", [{"code": _text(c.code, 40), "claim": _text(c.claim_text, 400),
                               "type": _text(c.claim_type, 40), "jurisdiction": _text(c.jurisdiction, 60),
                               "importance": _text(c.importance, 20),
                               "verification_status": _text(c.verification_status, 40),
                               "needs_pinpoint": bool(c.needs_pinpoint), "disputed": bool(c.disputed),
                               "question_code": _text(c.question_code, 40)} for c in claims] or None,
            f"extracted_claims rows for this project ({len(claims)} read)")
    def _link(e) -> dict:
        return {"claim_id": e.claim_id, "source_code": _text(
            (source_by_id.get(e.source_id).code if e.source_id in source_by_id else "") or "", 40),
            "relation": _text(e.relation, 24), "pinpoint": _text(e.pinpoint or e.locator or e.page, 200),
            "verification_status": _text(e.verification_status, 40),
            "quote": _text(e.quote_text, 200)}
    out.add("supporting_evidence", [_link(e) for e in links if str(e.relation or "").upper() == "SUPPORTS"],
            "claim_evidence rows with relation=SUPPORTS (the ledger's own relation column, not an "
            "inference from proximity)", empty_ok=True)
    out.add("counter_evidence", [_link(e) for e in links
                                 if str(e.relation or "").upper() in ("CONTRADICTS", "DISTINGUISHES")],
            "claim_evidence rows with relation=CONTRADICTS or DISTINGUISHES. Note the limit: the "
            "automated writers in evidence/ledger.py only ever record SUPPORTS, so an empty list here "
            "means no counter-evidence was *linked*, not that none exists",
            empty_ok=True)
    limits = payload.get("limitations")
    out.add("limitations", limits or None,
            "output_payload['limitations'] as annotated by the agent that synthesised the review")
    unresolved = payload.get("unanswered")
    if unresolved is None:
        pending = _rows(session, models.ResearchQuestion,
                        where=[models.ResearchQuestion.project_id == pid],
                        order=models.ResearchQuestion.id.asc())
        unresolved = [{"code": _text(q.code, 40), "question": _text(q.question, 300),
                       "answer_state": _text(q.answer_state, 40)} for q in pending
                      if str(q.answer_state or "").upper() not in ("ANSWERED", "SETTLED")]
        out.add("unresolved_questions", unresolved,
                "research_questions whose answer_state is not ANSWERED/SETTLED "
                "(no synthesis output to read)", empty_ok=True)
    else:
        out.add("unresolved_questions", unresolved,
                "output_payload['unanswered'] written by the synthesis step", empty_ok=True)


def _gap_report(session: Session, pid: int, payload: dict, out: Collected) -> None:
    gaps = _rows(session, models.ResearchGap, where=[models.ResearchGap.project_id == pid],
                 order=models.ResearchGap.id.asc())
    report = session.scalars(
        select(models.OriginalityReport).where(models.OriginalityReport.project_id == pid)
        .order_by(models.OriginalityReport.version.desc(), models.OriginalityReport.id.desc())
    ).first()
    candidate = [{"code": _text(g.code, 40), "title": _text(g.title, 240),
                  "gap_type": _text(g.gap_type, 60), "confidence": _text(g.confidence, 40),
                  "unresolved": bool(g.unresolved), "requires_human_review": bool(g.requires_human_review),
                  "is_sample_data": bool(g.is_sample_data)} for g in gaps]
    for area in list((report.underexamined_authorities or []) if report else [])[:ROW_LIMIT]:
        candidate.append({"code": "", "title": _text(area if isinstance(area, str)
                                                     else area.get("authority", area), 240),
                          "gap_type": "underexamined_authority", "confidence": "",
                          "unresolved": True, "requires_human_review": True,
                          "is_sample_data": bool(report.is_sample_data) if report else False})
    out.add("candidate_gaps", candidate or None,
            f"research_gaps rows ({len(gaps)}) plus originality_reports.underexamined_authorities "
            "-- the latter are candidates the originality run named, never approved findings")
    basis = [{"gap_code": _text(g.code, 40), "evidence_basis": [_text(b, 200) for b in (g.evidence_basis or [])][:12],
              "supporting_claim_ids": list(g.supporting_claim_ids or [])[:12]} for g in gaps]
    out.add("supporting_sources", [b for b in basis if b["evidence_basis"] or b["supporting_claim_ids"]] or None,
            "research_gaps.evidence_basis / supporting_claim_ids (a gap recorded without any evidence "
            "row behind it is listed as unsupported rather than dropped)")
    overlaps = payload.get("overlaps")
    if not overlaps and report is not None:
        overlaps = report.closest_studies or report.similar_arguments
        source = "originality_reports.closest_studies / similar_arguments (no overlaps in the step output)"
    else:
        source = "output_payload['overlaps'] written by the originality step"
    out.add("overlapping_sources", overlaps or None, source)
    novelty = payload.get("limitations")
    if not novelty and report is not None:
        novelty = report.search_limitations
        source = "originality_reports.search_limitations (the step reported no limitations of its own)"
    else:
        source = "output_payload['limitations'] from the originality agent's annotation"
    out.add("novelty_limitations", novelty or None,
            f"{source} -- these bound what the overlap numbers can be said to prove")
    risks = list((report.disputed_questions or []) if report else [])
    risks = risks + [{"gap_code": _text(g.code, 40), "unresolved": _text(g.notes, 200)}
                     for g in gaps if g.unresolved][:ROW_LIMIT]
    out.add("unresolved_risks", risks,
            "originality_reports.disputed_questions plus research_gaps still marked unresolved",
            empty_ok=True)


def _manuscript_plan(session: Session, pid: int, payload: dict, out: Collected) -> None:
    project = _project(session, pid)
    version = session.scalars(
        select(models.ManuscriptVersion).where(models.ManuscriptVersion.project_id == pid)
        .order_by(models.ManuscriptVersion.version.desc()).limit(1)).first()
    report = session.scalars(
        select(models.OriginalityReport).where(models.OriginalityReport.project_id == pid)
        .order_by(models.OriginalityReport.version.desc(), models.OriginalityReport.id.desc())
    ).first()
    candidate = session.scalars(
        select(models.TopicCandidate).where(models.TopicCandidate.project_id == pid)
        .order_by(models.TopicCandidate.id.desc()).limit(1)).first()
    proto = _protocol(session, pid)
    pfields = dict((proto.fields or {}) if proto else {})
    title = _text(getattr(version, "title", ""), 300) or _text(getattr(candidate, "working_title", ""), 300) \
        or _text(getattr(project, "title", ""), 300)
    out.add("working_title", title or None,
            "manuscript_versions.title, else topic_candidates.working_title, else "
            "research_projects.title -- whichever row actually holds it")
    thesis = _text(getattr(project, "thesis_statement", ""), 2000)
    out.add("central_thesis", {"statement": thesis, "state": _text(project.thesis_state, 40)}
           if thesis or project is not None else None,
           f"research_projects.thesis_statement with thesis_state="
           f"{_text(getattr(project, 'thesis_state', ''), 40)} (a thesis is the researcher's position; "
           "the platform does not settle it)")
    contribution = _text(getattr(report, "potential_contribution", ""), 2000) if report else ""
    if not contribution:
        contribution = _text(payload.get("plan", {}).get("contribution") if isinstance(payload.get("plan"), dict)
                             else "", 2000)
        source = "output_payload['plan']['contribution'] as the planning agent phrased it"
    else:
        source = "originality_reports.potential_contribution (the contribution the originality run could defend)"
    out.add("contribution_statement", contribution or None, source)
    questions = payload.get("questions")
    if not questions:
        rows = _rows(session, models.ResearchQuestion, where=[models.ResearchQuestion.project_id == pid],
                     order=models.ResearchQuestion.priority, limit=ROW_LIMIT)
        questions = [{"code": _text(q.code, 40), "question": _text(q.question, 300),
                      "type": _text(q.question_type, 40)} for q in rows]
        source = f"research_questions rows for this project ({len(rows)} read)"
    else:
        source = "output_payload['questions'] written by the planning step"
    out.add("research_questions", questions or None, source)
    methodology = payload.get("methodology_options") or _bullets(_field_text(pfields.get("methodology")))
    out.add("methodology", methodology or None,
            "output_payload['methodology_options'], else research_protocols.fields['methodology']")
    outline = getattr(version, "outline", None) if version is not None else None
    out.add("section_outline", outline or None,
            f"manuscript_versions[id={getattr(version, 'id', 0)}].outline (written by the drafting "
            "step, so it is usually absent at planning time)")
    claims = _rows(session, models.ExtractedClaim, where=[models.ExtractedClaim.project_id == pid],
                   order=models.ExtractedClaim.id.asc())
    claim_ids = [c.id for c in claims]
    linked = set()
    if claim_ids:
        linked = {row for row in session.scalars(
            select(models.ClaimEvidence.claim_id).where(models.ClaimEvidence.claim_id.in_(claim_ids))).all()}
    gaps = [{"claim_code": _text(c.code, 40), "claim": _text(c.claim_text, 300),
             "why": "no evidence row is linked" if c.id not in linked else "needs a pinpoint",
             "needs_pinpoint": bool(c.needs_pinpoint)} for c in claims
            if c.id not in linked or c.needs_pinpoint][:ROW_LIMIT]
    out.add("evidence_gaps", gaps if claims else None,
            f"extracted_claims ({len(claims)} read) with no claim_evidence row, or flagged "
            "needs_pinpoint -- empty means every recorded claim has a located evidence row")
    limits = payload.get("limitations") or list(getattr(proto, "limitations", []) or [])[:12] \
        or _bullets(_field_text(pfields.get("risks_and_limitations")))
    out.add("limitations_plan", limits or None,
            "output_payload['limitations'], else research_protocols.limitations, else "
            "fields['risks_and_limitations']")


def _draft_bundle(session: Session, pid: int, payload: dict, out: Collected) -> None:
    version_id = payload.get("manuscript_id") or payload.get("version")
    version = None
    if version_id is not None:
        version = session.get(models.ManuscriptVersion, int(version_id))
    if version is None:
        version = session.scalars(
            select(models.ManuscriptVersion).where(models.ManuscriptVersion.project_id == pid)
            .order_by(models.ManuscriptVersion.version.desc()).limit(1)).first()
    out.add("manuscript_version_id",
            {"id": version.id, "version": version.version, "label": _text(version.label, 80),
             "status": _text(version.status, 40)} if version is not None else None,
            "manuscript_versions row read back by id from the step output" if version_id is not None
            else "the newest manuscript_versions row for this project (the step named no id)")
    if version is not None:
        sections = _rows(session, models.ManuscriptSection,
                         where=[models.ManuscriptSection.manuscript_id == version.id],
                         order=models.ManuscriptSection.ordinal.asc())
        out.add("section_artifacts", [{
            "ordinal": s.ordinal, "heading": _text(s.heading, 200), "purpose": _text(s.purpose, 200),
            "words": s.word_count, "status": _text(s.status, 40),
            "claim_codes": [_text(c, 40) for c in (s.claim_codes or [])][:20],
            "source_ids": list(s.source_ids or [])[:20],
            "reviewer_notes": _text(s.reviewer_notes, 200)} for s in sections] or None,
            f"manuscript_sections rows for manuscript_versions[id={version.id}] ({len(sections)} read)")
    claims = _rows(session, models.ExtractedClaim, where=[models.ExtractedClaim.project_id == pid],
                   order=models.ExtractedClaim.id.asc())
    by_claim: dict[int, list[dict]] = {}
    if claims:
        for e in session.scalars(select(models.ClaimEvidence).where(
                models.ClaimEvidence.claim_id.in_([c.id for c in claims]))).all():
            by_claim.setdefault(int(e.claim_id), []).append(
                {"evidence_id": e.id, "source_id": e.source_id, "relation": _text(e.relation, 24),
                 "pinpoint": _text(e.pinpoint or e.locator or e.page, 200)})
    code_by_id = {c.id: _text(c.code, 40) for c in claims}
    out.add("claim_to_evidence_map", [{"claim_code": code_by_id.get(cid, str(cid)),
                                        "evidence": links[:20]}
                                       for cid, links in list(by_claim.items())[:ROW_LIMIT]] or None,
            f"claim_evidence joined to extracted_claims ({len(by_claim)} of {len(claims)} claim(s) "
            "carry at least one evidence row)")
    citation = payload.get("citation_markers")
    integrity = getattr(version, "integrity_report", None) if version is not None else None
    out.add("citation_report", citation or integrity or None,
            "output_payload['citation_markers'], else manuscript_versions.integrity_report "
            "(S29-citation-integrity writes the integrity report; this bundle restates it, it does not "
            "recheck it)")
    unsupported = [code_by_id[c.id] for c in claims if not by_claim.get(int(c.id))]
    unsupported = unsupported + [_text(c.code, 40) for c in claims if c.needs_pinpoint
                                 and _text(c.code, 40) not in unsupported]
    out.add("unsupported_claims", unsupported if claims else None,
            "extracted_claims with no linked claim_evidence row, plus those flagged needs_pinpoint")
    objections = payload.get("critical_objections")
    out.add("counterargument_report", objections or None,
            "output_payload['critical_objections'] -- the critic agent's objections, kept as written")
    out.add("limitations", payload.get("limitations") or None,
            "output_payload['limitations'] as annotated by the drafting agent")
    notes = payload.get("needs_author_input")
    note_source = ("output_payload['needs_author_input'] -- what the draft says a human still has "
                   "to decide")
    if not notes and version is not None and str(version.notes or "").strip():
        notes = _text(version.notes, 2000)
        note_source = f"manuscript_versions[id={version.id}].notes (the step named nothing to revise)"
    out.add("revision_notes", notes or None, note_source)


def _readiness_verdicts(session: Session, pid: int) -> dict[str, dict[str, Any]]:
    """The persisted readiness checks, keyed by the ids ``contract.READINESS_REUSE`` borrows."""
    from legalresearch.services import readiness as readiness_service

    row = readiness_service.current(session, pid)
    if row is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for check in list(row.checks or []) + list(row.blockers or []):
        if not isinstance(check, dict):
            continue
        ident = _text(check.get("id"), 60)
        if not ident:
            continue
        out.setdefault(ident, {"status": _text(check.get("status"), 20).upper(),
                               "evidence": check.get("evidence"),
                               "severity": check.get("severity"),
                               "as_of": f"readiness_assessments v{row.version} "
                                        f"{_iso(row.created_at)}"})
    return out


def _submission_bundle(session: Session, pid: int, payload: dict, out: Collected) -> None:
    assessments = _rows(session, models.VenueAssessment,
                        where=[models.VenueAssessment.project_id == pid],
                        order=models.VenueAssessment.score.desc())
    requirements = _rows(session, models.JournalRequirement,
                         where=[models.JournalRequirement.project_id == pid],
                         order=models.JournalRequirement.version.desc())
    submission = session.scalars(
        select(models.PublicationSubmission).where(models.PublicationSubmission.project_id == pid)
        .order_by(models.PublicationSubmission.id.desc()).limit(1)).first()
    readiness_row = session.scalars(
        select(models.ReadinessAssessment).where(models.ReadinessAssessment.project_id == pid)
        .order_by(models.ReadinessAssessment.version.desc()).limit(1)).first()
    out.add("venue_shortlist", [{"journal_code": _text(a.journal_code, 60), "stage": _text(a.stage, 40),
                                 "score": a.score, "position": a.position,
                                 "assessed_at": _iso(a.assessed_at),
                                 "actor_kind": _text(a.actor_kind, 20)} for a in assessments] or None,
            f"venue_assessments rows ({len(assessments)} read, one per journal per scoring stage)")
    out.add("legitimacy_evidence", [{"journal_code": _text(a.journal_code, 60),
                                     "flags": [_text(f, 120) for f in (a.flags or [])][:12],
                                     "components": {k: _text(v, 120) if not isinstance(v, (int, float)) else v
                                                    for k, v in list((a.components or {}).items())[:8]}}
                                    for a in assessments if a.flags or a.components] or None,
            "venue_assessments.flags / components -- the dated evidence behind each legitimacy call")
    out.add("fit_assessments", [{"journal_code": _text(a.journal_code, 60), "score": a.score,
                                 "rationale": _text(a.rationale, 400),
                                 "weights": a.weights if isinstance(a.weights, dict) else None,
                                 "scorer_version": _text(a.scorer_version, 40)} for a in assessments] or None,
            "venue_assessments.rationale / weights, with the scorer version that produced them")
    out.add("guideline_snapshots", [{"journal_id": r.journal_id, "version": r.version,
                                     "source_url": _text(r.source_url, 300),
                                     "captured_from": _text(r.captured_from, 40),
                                     "captured_by": _text(r.captured_by, 60),
                                     "content_hash": _text(r.content_hash, 80),
                                     "requirements": {k: _text(v, 200) if not isinstance(v, (int, float, bool)) else v
                                                      for k, v in list((r.requirements or {}).items())[:24]}}
                                    for r in requirements] or None,
            f"journal_requirements rows ({len(requirements)} read) -- author guidelines as captured, "
            "each with its content hash so a later edit is visible")
    checklist = payload.get("checklist_items")
    if checklist is None and submission is not None:
        checklist = list(submission.checklist or [])[:ROW_LIMIT]
        source = f"publication_submissions[id={submission.id}].checklist"
    else:
        source = "output_payload['checklist_items'] from the packaging step"
    if readiness_row is not None:
        out.add("readiness_checklist", {
            "state": _text(readiness_row.state, 40), "version": readiness_row.version,
            "checks": [{"id": _text(c.get("id"), 60), "status": _text(c.get("status"), 20),
                        "severity": _text(c.get("severity"), 20)}
                       for c in list(readiness_row.checks or []) if isinstance(c, dict)][:60],
            "blockers": [_text(b.get("id"), 60) for b in list(readiness_row.blockers or [])
                         if isinstance(b, dict)][:40],
            "human_approved": bool(readiness_row.human_approved),
        }, f"readiness_assessments v{readiness_row.version} (machine assessment; "
           "SUBMISSION_READY is never set by the machine)")
    else:
        out.add("readiness_checklist", checklist if checklist else None, source)
    risks = list(payload.get("compliance_gaps") or [])
    if not risks and submission is not None:
        risks = [str(g) for g in (submission.compliance_gaps or [])]
        source = f"publication_submissions[id={submission.id}].compliance_gaps"
    else:
        source = "output_payload['compliance_gaps'] from the packaging step"
    out.add("unresolved_risks", [_text(r, 300) for r in risks][:ROW_LIMIT] if (risks or submission) else None,
            source, empty_ok=True)
    files = payload.get("files") or []
    names = [f.get("name") if isinstance(f, dict) else f for f in files][:20]
    out.add("submission_package_artifacts", {
        "package_path": _text(payload.get("path") or getattr(submission, "package_path", ""), 500),
        "files": [{"name": _text(n, 200), "bytes": (f.get("bytes") if isinstance(f, dict) else None)}
                  for n, f in list(zip(names, files))],
        "submission_code": _text(payload.get("code") or getattr(submission, "code", ""), 40),
        "auto_submission": payload.get("auto_submission",
                                       getattr(submission, "status", "") if submission else None),
    } if (names or payload.get("path") or submission is not None) else None,
        "output_payload['files'/'path'] as the packaging step listed them; each file that is still on "
        "disk gets its own storage='file' export_artifacts row with a recomputed sha256 beside this one")


#: artifact_type -> collector. A type absent from this map gets the payload only, and the report says
#: which fields nobody could source; that is the ratchet that keeps a new manifest task visible.
COLLECTORS: dict[str, Callable[[Session, int, dict, Collected], None]] = {
    "search_strategy": _search_strategy,
    "literature_collection": _literature_collection,
    "legal_authority_register": _legal_authority_register,
    "literature_and_evidence_map": _evidence_map,
    "research_gap_report": _gap_report,
    "manuscript_plan": _manuscript_plan,
    "manuscript_draft_bundle": _draft_bundle,
    "publication_readiness_bundle": _submission_bundle,
}


# ---------------------------------------------------------------------------- the report


def contract_report(session: Session, project_id: int, node: Any,
                    task: Any) -> dict[str, Any]:
    """Validate ``task`` against the contract ``node`` declares, reading stored rows for the values."""
    return validate(session, project_id, node, task)[0]


def validate(session: Session, project_id: int, node: Any,
             task: Any) -> tuple[dict[str, Any], Collected]:
    """The contract verdict for one finished task, plus the values the collectors read.

    Split out from :func:`record` because the artifact writer needs both and nothing should read the
    same rows twice in one settlement: a table written between two reads would make the stored body and
    the stored verdict disagree.
    """
    declared = node.task.output_contract
    payload = dict(task.output_payload or {})
    out = Collected()
    collect = COLLECTORS.get(str(declared.artifact_type))
    if collect is not None:
        try:
            collect(session, project_id, payload, out)
        except Exception as exc:  # a collector bug must not lose the task's own state
            log.warning("task artifact collection failed for %s: %s", declared.artifact_type, exc)
            out = Collected()
            out.add("collection_error", _text(f"{type(exc).__name__}: {exc}", 300),
                    "raised while reading stored rows; the fields it could not read stay absent")
    human_gate = node.task.human_gate
    report = contract_service.validate_contract(
        declared.model_dump(),
        quality_checks=list(node.task.quality_checks),
        gate_behavior=str(getattr(human_gate, "gate_behavior", "") or ""),
        output=payload,
        collected=out.values,
        sources=out.sources,
        verdicts=_readiness_verdicts(session, project_id),
        not_emitted=sorted(getattr(node, "not_emitted", {}) or {}),
        empty_ok=out.empty_ok,
    )
    report["task_id"] = str(task.code or "")
    report["collected_fields"] = sorted(set(out.values) - set(payload))
    return report, out


def _canonical(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")


def _save_body(session: Session, project_id: int, scope: str, key: str,
               payload: dict[str, Any], settings: Any) -> tuple[int, int]:
    """A versioned ``checkpoints`` row, the same way ``Orchestrator.save_checkpoint`` writes one.

    Duplicated deliberately: ``_settle`` runs in the service layer with no engine instance to ask, and
    the engine's own method needs its session-bound object. The pruning rule is the engine's
    (``checkpoint_keep_versions``) so one table stays one size.
    """
    current = session.scalars(
        select(models.CheckpointRecord).where(
            models.CheckpointRecord.project_id == project_id,
            models.CheckpointRecord.scope == scope,
            models.CheckpointRecord.key == key,
            models.CheckpointRecord.is_current.is_(True))
    ).all()
    version = max([int(row.version or 0) for row in current] or [0]) + 1
    for row in current:
        row.is_current = False
    record = models.CheckpointRecord(project_id=project_id, scope=scope, key=key, version=version,
                                     payload=payload, is_current=True)
    session.add(record)
    session.flush()
    keep = max(1, int(getattr(settings, "checkpoint_keep_versions", 3) or 3))
    stale = session.scalars(
        select(models.CheckpointRecord).where(
            models.CheckpointRecord.project_id == project_id,
            models.CheckpointRecord.scope == scope,
            models.CheckpointRecord.key == key,
            models.CheckpointRecord.version <= version - keep)
    ).all()
    for row in stale:
        session.delete(row)
    return int(record.id), version


def _artifact_row(session: Session, project_id: int, task: Any, *, kind: str, artifact_type: str,
                  storage: str, ref: str, path: str, sha256: str, byte_count: int,
                  verification: dict[str, Any],
                  generated_by: str) -> tuple[models.ExportArtifact, bool]:
    """One provenance row, and whether this call created it.

    The row a previous settlement wrote for the same bytes is returned instead of duplicated -- that is
    what the ``(task_id, artifact_type, sha256)`` unique index means, and reading it first keeps a
    re-run from poisoning the transaction the task's own state change is riding in.
    """
    existing = session.scalars(
        select(models.ExportArtifact).where(
            models.ExportArtifact.task_id == int(task.id),
            models.ExportArtifact.artifact_type == artifact_type[:48],
            models.ExportArtifact.sha256 == sha256)
    ).first()
    if existing is not None:
        return existing, False
    row = models.ExportArtifact(
        project_id=project_id, manuscript_id=None, task_id=int(task.id), kind=kind[:16],
        artifact_type=artifact_type[:48], storage=storage[:16], ref=ref[:2000], path=path[:2000],
        sha256=sha256, byte_count=int(byte_count or 0), verification=verification,
        generated_by=generated_by[:64])
    session.add(row)
    session.flush()
    return row, True


def _inside(root: Path, name: str) -> Path | None:
    """Resolve one file named by a stored row, refusing anything outside the package directory."""
    try:
        candidate = (root / name).resolve()
        return candidate if candidate.is_relative_to(root.resolve()) else None
    except (OSError, ValueError):
        return None


def record(session: Session, project_id: int, node: Any, task: Any, *,
           settings: Any = None, run_id: int = 0) -> dict[str, Any]:
    """Persist a finished task's artifact body, its provenance rows, and its contract verdict.

    Called once, from the settlement that moves the task to ``completed``. The verdict is written onto
    ``task.checkpoint['contract']`` as well, because that is where ``dependency_ready`` looks when it
    decides whether a dependent may start -- and after a restart, that column is the only place the
    decision survives.
    """
    settings = settings or get_settings()
    report, out = validate(session, project_id, node, task)
    artifact_type = report["artifact_type"] or "artifact"
    body = {
        "task_id": str(task.code or ""),
        "artifact_type": artifact_type,
        "format": report["format"],
        "producer": {"step": node.step.code, "base_step": node.base_step_code,
                     "handler": node.step.handler, "agent": node.step.agent},
        "run_id": int(run_id or 0),
        "output_payload": dict(task.output_payload or {}),
        "values": dict(out.values),
        "sources": dict(out.sources),
        "contract": {key: report[key] for key in
                     ("ok", "pass_to_dependents", "missing_fields", "blocking_fields",
                      "declared_not_emitted", "failed_checks", "checks_not_run",
                      "blocking_reasons", "note")},
    }
    scope = f"{SCOPE_PREFIX}{task.code}"
    encoded = _canonical(body)
    digest = sha256_bytes(encoded)
    record_id, version = _save_body(session, project_id, scope, artifact_type, body, settings)
    generated_by = f"manifest:{task.code}:{node.base_step_code}"
    verification = {
        "task_code": str(task.code or ""), "task_row_id": int(task.id),
        "run_id": int(run_id or 0), "producer": node.step.handler,
        "contract_ok": report["ok"], "pass_to_dependents": report["pass_to_dependents"],
        "missing_fields": report["missing_fields"],
        "declared_not_emitted": report["declared_not_emitted"],
        "failed_checks": report["failed_checks"],
        "checks_not_run": report["checks_not_run"],
        "blocking_reasons": report["blocking_reasons"],
        "checkpoint_record_id": record_id, "checkpoint_version": version,
        "sha256_over": "canonical JSON of the artifact body (sorted keys, default=str)",
    }
    stored: list[int] = []
    with session.begin_nested():
        row, created = _artifact_row(session, project_id, task, kind=KIND_JSON,
                                     artifact_type=artifact_type, storage=STORAGE_CHECKPOINT,
                                     ref=f"checkpoints:{record_id}:v{version}", path="",
                                     sha256=digest, byte_count=len(encoded),
                                     verification=verification, generated_by=generated_by)
        stored.append(int(row.id))
    # The package files are the other half of the record: a bundle that names files nobody can find on
    # disk is a claim about a deliverable, so each file is hashed here or reported as missing.
    files: list[dict[str, Any]] = []
    bundle = out.values.get("submission_package_artifacts")
    listed = bundle.get("files") if isinstance(bundle, dict) else None
    package_path = str(bundle.get("package_path") if isinstance(bundle, dict) else "")
    if listed and package_path:
        root = Path(package_path)
        for item in listed[:20]:
            name = str((item or {}).get("name") if isinstance(item, dict) else item or "")
            target = _inside(root, name) if name else None
            exists = bool(target is not None and target.is_file())
            file_sha = sha256_file(target) if exists else ""
            size = target.stat().st_size if exists else 0
            with session.begin_nested():
                row, _ = _artifact_row(
                    session, project_id, task, kind=(Path(name).suffix.lstrip(".") or "file"),
                    artifact_type="SUBMISSION_PACKAGE_FILE", storage=STORAGE_FILE,
                    ref=f"file:{target}" if target else "file:missing",
                    path=str(target or ""), sha256=file_sha, byte_count=size,
                    verification={**verification, "file_name": _text(name, 200),
                                  "exists_on_disk": exists,
                                  "hash_source": "recomputed here with safe_files.sha256_file"},
                    generated_by=generated_by)
                stored.append(int(row.id))
            files.append({"name": _text(name, 200), "exists": exists, "sha256": file_sha,
                          "bytes": size})
    report["artifact_ids"] = stored
    report["artifact_reused"] = not created
    report["package_files"] = files
    checkpoint = dict(task.checkpoint or {})
    checkpoint["contract"] = report
    task.checkpoint = checkpoint
    return report


def artifact_view(session: Session, project_id: int, *, limit: int = 80) -> list[dict[str, Any]]:
    """Artifact rows for the workbench: what was produced, and what its contract said."""
    rows = session.scalars(
        select(models.ExportArtifact).where(models.ExportArtifact.project_id == project_id)
        .order_by(models.ExportArtifact.id.desc()).limit(max(1, int(limit)))).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        verify = dict(row.verification or {})
        out.append({
            "id": row.id, "task_id": row.task_id, "task_code": _text(verify.get("task_code"), 40),
            "kind": row.kind, "artifact_type": row.artifact_type, "storage": row.storage,
            "ref": row.ref, "path": row.path, "sha256": row.sha256, "bytes": row.byte_count,
            "generated_by": row.generated_by,
            "created_at": _iso(row.created_at),
            "contract_ok": bool(verify.get("contract_ok")),
            "pass_to_dependents": bool(verify.get("pass_to_dependents")),
            "missing_fields": list(verify.get("missing_fields") or []),
            "declared_not_emitted": list(verify.get("declared_not_emitted") or []),
            "failed_checks": list(verify.get("failed_checks") or []),
            "checkpoint_version": verify.get("checkpoint_version"),
        })
    return out


__all__ = ["SCOPE_PREFIX", "KIND_JSON", "STORAGE_CHECKPOINT", "STORAGE_FILE", "ROW_LIMIT",
           "Collected", "COLLECTORS", "contract_report", "record", "artifact_view"]
