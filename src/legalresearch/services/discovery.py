"""Provider search: the front of the §7 pipeline (discovery → normalisation → dedup → enrichment).

Three rules shape this module:

* A query is a record, not a throwaway. Every search is written to `search_query_logs`
  with provider, date, returned count, new/duplicate counts and cost, so the methods
  section of the eventual paper can be reconstructed from the database alone.
* Cross-provider duplicates are resolved by `services.ingest`, which keys on DOI/title and
  enriches the surviving row instead of creating a second one. Nothing here deletes a hit.
* Relevance is *not* decided here. Discovery gathers; `literature.screening` scores against
  stated criteria, and a human can override either. Fetching a record is not endorsement.

`state` dicts are threaded through each function so the orchestrator can checkpoint after
every provider and resume mid-round after a crash without re-searching what already ran.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind
from legalresearch.domain.normalise import clean_ws, is_valid_doi, normalise_doi
from legalresearch.domain.timeutils import utc_now
from legalresearch.providers import registry
from legalresearch.providers.base import SearchFilters, SearchRequest, SearchResponse
from legalresearch.services import ingest
from legalresearch.services.projects import audit

log = logging.getLogger(__name__)

DEFAULT_LIMIT = 20
FULLTEXT_CAPABILITIES = ("official_fulltext_link", "fulltext_links", "open_copy_lookup")
ENRICHABLE = ("volume", "issue", "first_page", "last_page", "publisher", "abstract")
FULLTEXT_FETCHABLE = {RetrievalAccess.FULL_TEXT_OPEN, RetrievalAccess.FULL_TEXT_FREE_REGISTERED}
CITATION_MATCH_FLOOR = 0.75


@dataclass
class QuerySpec:
    """One planned search: what to ask, of whom, and with which fences."""

    label: str
    query: str
    year_from: int | None = None
    open_access_only: bool = False
    peer_reviewed_only: bool = False
    jurisdiction: str = ""
    providers: tuple[str, ...] = ()
    limit: int = DEFAULT_LIMIT

    def to_request(self) -> SearchRequest:
        return SearchRequest(
            query=self.query,
            label=self.label,
            code=self.label,
            filters=SearchFilters(
                year_from=self.year_from, open_access_only=self.open_access_only,
                peer_reviewed_only=self.peer_reviewed_only, jurisdiction=self.jurisdiction,
                limit=self.limit,
            ),
        )

    def key(self, provider: str) -> str:
        return f"{provider}::{self.label}"


@dataclass
class _SearchJob:
    """One (query, provider) pair and the position it keeps in the report."""

    order: int
    spec: QuerySpec
    key: str
    adapter_id: str


@dataclass
class ProviderOutcome:
    provider: str
    label: str
    status: str = "OK"
    returned: int = 0
    created: int = 0
    duplicates: int = 0
    flagged: int = 0
    detail: str = ""

    def as_dict(self) -> dict:
        return {"provider": self.provider, "query": self.label, "status": self.status,
                "returned": self.returned, "new": self.created, "duplicates": self.duplicates,
                "possible_duplicates": self.flagged, "detail": self.detail[:300]}


def _search_group(adapter: Any, jobs: list[_SearchJob], project_id: int, settings: Any,
                  counter: Any, ceiling: int) -> list[dict]:
    """Run one provider's queued searches in order, on a worker thread.

    The gateway is deliberately session-less: a worker writes only to the HTTP response cache,
    the shared call counter and its own usage log. The caller persists those rows and ingests
    the responses on the main session, so providers can search concurrently without opening a
    second SQLite writer. Provider pacing still holds — the gateway's host lock is process-wide.
    """
    from legalresearch.providers.http import HttpGateway, ProviderUnavailable, mask_text

    gateway = HttpGateway(None, project_id, settings=settings, call_counter=counter)
    results: list[dict] = []
    for job in jobs:
        if ceiling and counter.value >= ceiling:
            results.append({"job": job, "status": "STOPPED", "error": "", "response": None,
                            "usage": []})
            continue
        try:
            response = adapter.search(gateway, job.spec.to_request())
        except ProviderUnavailable as exc:
            results.append({"job": job, "status": "STOPPED" if exc.deferred else "ERROR",
                            "error": "" if exc.deferred else mask_text(exc.detail),
                            "response": None, "usage": list(gateway.usage_log)})
            gateway.usage_log.clear()
            continue
        except Exception as exc:  # a provider that throws is still a reported provider
            results.append({"job": job, "status": "ERROR",
                            "error": mask_text(f"{type(exc).__name__}: {exc}"),
                            "response": None, "usage": list(gateway.usage_log)})
            gateway.usage_log.clear()
            continue
        gateway.note_records(getattr(response, "count", 0))
        results.append({"job": job, "status": getattr(response, "status", "") or "OK",
                        "error": getattr(response, "error", "") or "", "response": response,
                        "usage": list(gateway.usage_log)})
        gateway.usage_log.clear()
    return results


def build_queries(session: Session, project_id: int, *, extra: Iterable[str] = (),
                  limit: int = DEFAULT_LIMIT) -> list[QuerySpec]:
    """Queries from the project's own words: title, problem statement, keywords, questions.

    Derived rather than invented — a search strategy that was never written down cannot be
    defended in a methods section, so every spec traces back to a field the researcher set.
    """
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    specs: list[QuerySpec] = []
    seen: set[str] = set()

    def add(label: str, query: str, **kw) -> None:
        text = clean_ws(query)
        if not text or label in seen:
            return
        seen.add(label)
        specs.append(QuerySpec(label=label, query=text, limit=limit, **kw))

    base = clean_ws(project.research_problem or project.title)
    add("Q1-primary", base[:400], jurisdiction=project.jurisdiction or "")
    if clean_ws(project.title) and clean_ws(project.title) != base:
        add("Q2-title", project.title[:400])
    keywords = [clean_ws(str(k)) for k in (project.keywords or []) if clean_ws(str(k))]
    if keywords:
        add("Q3-keywords", " ".join(keywords[:8]))
        if len(keywords) > 2:
            add("Q4-keyword-pair", f'"{keywords[0]}" {keywords[1]}')
    for idx, question in enumerate(session.scalars(
        select(models.ResearchQuestion)
        .where(models.ResearchQuestion.project_id == project_id)
        .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.id)
    ).all(), start=5):
        add(f"Q{idx}-rq-{question.code}", clean_ws(question.question)[:400],
            jurisdiction=question.jurisdiction or "")
    for idx, text in enumerate([clean_ws(str(e)) for e in extra if clean_ws(str(e))], start=1):
        add(f"Q9-extra-{idx}", text[:400])
    return specs


def run_discovery(session: Session, project_id: int, *,
                  specs: list[QuerySpec] | None = None,
                  provider_ids: Iterable[str] | None = None,
                  adapters: list[Any] | None = None,
                  state: dict | None = None,
                  on_progress: Callable[[str, dict], None] | None = None,
                  commit: bool = True) -> dict:
    """Search every enabled provider for every planned query and ingest the hits.

    Returns a report with per-query/per-provider rows. A provider error is recorded as a
    row with an explanation; it never aborts the round, because "Crossref timed out" has to
    appear in the log rather than be silently absorbed.
    """
    from legalresearch.config import get_settings
    from legalresearch.providers.http import (
        CallCounter, HttpGateway, ProviderUnavailable, mask_text,
    )

    settings = get_settings()
    state = state if state is not None else {}
    done: dict[str, dict] = dict(state.get("done", {}))
    if adapters is None:
        chosen = set(provider_ids) if provider_ids else None
        # Zotero holds the items the researcher already saved. Sweeping it up during discovery would
        # report their own shelf as literature found, so it is imported on purpose instead.
        adapters = [a for a in registry.enabled_adapters()
                    if a.id != "zotero" and (chosen is None or a.id in chosen)]
    specs = specs if specs is not None else build_queries(session, project_id)
    started = len(done)

    if not adapters:
        # Same keys as a real round: a caller must be able to read the report without
        # knowing whether anything was searched.
        return {"status": "NO_PROVIDERS", "outcomes": [],
                "note": "no provider adapters are enabled — check LRP_ENABLE_* / offline_mode",
                "queries": len(specs), "providers": 0, "attempted_this_call": 0,
                "already_done": started, "new": 0, "duplicates": 0,
                "possible_duplicates": 0, "errors": 0, "resumable": True,
                "library": ingest.library_stats(session, project_id)}

    ceiling = int(getattr(settings, "max_requests_per_run", 0) or 0)

    # Plan every (query, provider) pair once. Each keeps the position the old nested loop gave
    # it, so the report stays spec-major/adapter-minor no matter which provider answers first.
    jobs: list[_SearchJob] = []
    groups: dict[str, list[_SearchJob]] = {}
    by_id = {adapter.id: adapter for adapter in adapters}
    for spec in specs:
        for adapter in adapters:
            if spec.providers and adapter.id not in spec.providers:
                continue
            key = spec.key(adapter.id)
            if key in done:
                continue
            job = _SearchJob(order=len(jobs), spec=spec, key=key, adapter_id=adapter.id)
            jobs.append(job)
            groups.setdefault(adapter.id, []).append(job)

    def mark_stopped() -> None:
        state["stopped_early"] = (
            f"per-run request ceiling ({ceiling}) reached after {len(done)} searches — "
            "resume to continue; no results were lost, only deferred")

    ordered: list[tuple[int, ProviderOutcome]] = []
    pending_commits = 0

    def consume(job: _SearchJob, response: Any, status: str, error: str,
                usage_rows: list[Any]) -> None:
        """Persist one search's audit trail and ingest its hits, on the main session."""
        nonlocal pending_commits
        for row in usage_rows:
            session.add(row)
        if usage_rows:
            session.flush()
        request = job.spec.to_request()
        if response is None:
            # A search that never answered is still a search that was run, and it has to be
            # recorded: with no row here, an outage and "we looked, the corpus is empty" leave the
            # same evidence behind, which is exactly how a dead provider becomes a fake research
            # gap (LRAI-PRD-007: a missing result is not a gap). `total_available` stays NULL
            # rather than 0, because the provider never said the corpus was empty.
            outcome = ProviderOutcome(job.adapter_id, job.spec.label, status="ERROR",
                                      detail=error or "the provider did not answer")
            ingest.record_search(
                session, project_id, job.adapter_id, request,
                SearchResponse(provider=job.adapter_id, query_text=request.query,
                               status="ERROR",
                               error=error or "the provider did not answer"))
        else:
            result = ingest.ingest_response(session, project_id, response, request)
            ingest.record_search(
                session, project_id, job.adapter_id, request, response,
                cost_inr=float(getattr(response, "cost_inr", 0.0) or 0.0),
                new_records=result.created, duplicates=result.exact_duplicates)
            outcome = ProviderOutcome(
                job.adapter_id, job.spec.label, status=status,
                returned=getattr(response, "count", 0), created=result.created,
                duplicates=result.exact_duplicates, flagged=result.possible_duplicates,
                detail=error or getattr(response, "access_limitations", "") or "")
        ordered.append((job.order, outcome))
        # A failure is reported but not checkpointed as done: the next round retries that
        # (query, provider) pair instead of inheriting a transient outage forever.
        if outcome.status != "ERROR":
            done[job.key] = outcome.as_dict()
            state["done"] = done
        if commit:
            # Batched on purpose: one fsync per search made the database, not the network, the
            # slowest part of a round on Windows. A crash between batches re-runs at most a few
            # searches; dedup keeps that from duplicating anything.
            pending_commits += 1
            if pending_commits >= 8:
                session.commit()
                pending_commits = 0
        else:
            session.flush()
        if on_progress is not None:
            on_progress(job.key, outcome.as_dict())

    workers = max(1, min(int(getattr(settings, "discovery_workers", 4) or 1),
                         max(1, len(groups))))
    if any(a.cost_class in (CostClass.PAID, CostClass.OPTIONAL_PAID) for a in adapters):
        # A worker gateway has no session, so the cost controller cannot precheck its spend.
        # Paid-capable providers therefore stay on the session-owning sequential path; the free
        # fleet still runs concurrently, which is where the latency is.
        workers = 1
    if workers <= 1:
        http = HttpGateway(session, project_id, settings=settings)
        for job in jobs:
            if ceiling and http.calls_this_run >= ceiling:
                mark_stopped()
                break
            try:
                response = by_id[job.adapter_id].search(http, job.spec.to_request())
            except ProviderUnavailable as exc:
                if exc.deferred:
                    mark_stopped()
                    break
                consume(job, None, "ERROR", mask_text(exc.detail), [])
                continue
            except Exception as exc:  # a provider that throws is still a reported provider
                # mask_text: a provider error can carry the failing URL, and this detail is
                # shown on the dashboard and in the API, so no key may ride along in it.
                consume(job, None, "ERROR", mask_text(f"{type(exc).__name__}: {exc}"), [])
                continue
            # Stamped before ingest, which may fetch again through the same gateway and move
            # the pointer off the row this response belongs to.
            http.note_records(response.count)
            consume(job, response, response.status or "OK", response.error or "", [])
    else:
        counter = CallCounter()
        with ThreadPoolExecutor(max_workers=workers,
                                thread_name_prefix="discovery") as pool:
            futures = {
                pool.submit(_search_group, by_id[adapter_id], group_jobs, project_id,
                            settings, counter, ceiling): group_jobs
                for adapter_id, group_jobs in groups.items()
            }
            # Each provider is consumed as soon as it finishes, committing its checkpoint
            # before the next provider has to be waited on.
            for future in as_completed(futures):
                group_jobs = futures[future]
                try:
                    results = future.result()
                except Exception as exc:  # a crashed worker must not sink its siblings
                    detail = mask_text(f"{type(exc).__name__}: {exc}")
                    results = [{"job": job, "status": "ERROR", "error": detail,
                                "response": None, "usage": []} for job in group_jobs]
                for item in sorted(results, key=lambda row: row["job"].order):
                    if item["status"] == "STOPPED":
                        mark_stopped()
                        continue
                    consume(item["job"], item["response"], item["status"],
                            item["error"], item["usage"])

    if commit and pending_commits:
        session.commit()
    ordered.sort(key=lambda pair: pair[0])
    outcomes = [outcome for _, outcome in ordered]
    state["rounds"] = int(state.get("rounds", 0)) + 1
    summary = {
        "status": "OK" if any(o.created or o.returned for o in outcomes) else "NO_HITS",
        "queries": len(specs), "providers": len(adapters),
        "attempted_this_call": len(outcomes), "already_done": started,
        "new": sum(o.created for o in outcomes),
        "duplicates": sum(o.duplicates for o in outcomes),
        "possible_duplicates": sum(o.flagged for o in outcomes),
        "errors": sum(1 for o in outcomes if o.status == "ERROR"),
        "outcomes": [o.as_dict() for o in outcomes],
        "library": ingest.library_stats(session, project_id),
        "resumable": True,
        "note": state.get("stopped_early", ""),
    }
    audit(session, project_id, "discovery.round", "research_projects", project_id,
          after={"new": summary["new"], "attempted": summary["attempted_this_call"],
                 "errors": summary["errors"]})
    return summary


def _enrich_one(lookup: list[Any], doi: str, project_id: int, settings: Any,
                counter: Any, ceiling: int) -> dict:
    """Ask each DOI-capable provider, in order, on a worker thread.

    Returns every record that answered rather than stopping at the first: only the main thread
    can see which fields the stored source is actually missing, and it applies records in this
    same order until one fills something — the sequential loop's choice, made after the fact.
    """
    from legalresearch.providers.http import HttpGateway, ProviderUnavailable

    gateway = HttpGateway(None, project_id, settings=settings, call_counter=counter)
    records: list[Any] = []
    errors = 0
    deferred = False
    for adapter in lookup:
        if ceiling and counter.value >= ceiling:
            deferred = True
            break
        try:
            record = adapter.by_doi(gateway, doi)
        except ProviderUnavailable as exc:
            if exc.deferred:
                deferred = True
                break
            errors += 1
            continue
        except Exception:  # noqa: BLE001 - one lookup failing must not stop the rest
            errors += 1
            continue
        if record is not None:
            records.append(record)
    return {"records": records, "errors": errors, "deferred": deferred,
            "usage": list(gateway.usage_log)}


def enrich_library(session: Session, project_id: int, *, limit: int = 40,
                   state: dict | None = None, commit: bool = True) -> dict:
    """Fill empty bibliographic fields from DOI lookup; never overwrite a recorded value.

    Enrichment is metadata only. It cannot make a source verified, cannot decide
    peer-review status, and records which provider supplied each field.
    """
    from legalresearch.config import get_settings
    from legalresearch.providers.http import CallCounter, HttpGateway, ProviderUnavailable

    settings = get_settings()
    state = state if state is not None else {}
    done: dict[str, int] = dict(state.get("done", {}))
    lookup = [a for a in registry.enabled_adapters() if a.supports("by_doi")]
    rows = session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project_id)
        .order_by(models.ResearchSource.id)
    ).all()
    candidates = [s for s in rows if s.doi and is_valid_doi(s.doi) and _has_gaps(s)]
    window = candidates[:limit]
    todo = [s for s in window if str(s.id) not in done]
    skipped = len(window) - len(todo)
    enriched = errors = 0
    ceiling = int(getattr(settings, "max_requests_per_run", 0) or 0)
    ceil_note = (f"per-run request ceiling ({ceiling}) reached during enrichment — "
                 "resume to continue")

    def finish(source: models.ResearchSource, filled: list[str]) -> None:
        nonlocal enriched
        if filled:
            source.raw_metadata = {**(source.raw_metadata or {}),
                                   "enriched_fields": sorted(set(filled)),
                                   "enriched_at": utc_now().isoformat()}
            enriched += 1
        done[str(source.id)] = len(filled)
        state["done"] = done
        if commit:
            session.commit()

    workers = max(1, min(int(getattr(settings, "discovery_workers", 4) or 1),
                         max(1, len(todo))))
    if any(a.cost_class in (CostClass.PAID, CostClass.OPTIONAL_PAID) for a in lookup):
        # Same reason as discovery: a session-less gateway cannot run the spend precheck.
        workers = 1
    if workers <= 1:
        http = HttpGateway(session, project_id, settings=settings)
        stopped = False
        for source in todo:
            if ceiling and http.calls_this_run >= ceiling:
                state["stopped_early"] = ceil_note
                break
            filled: list[str] = []
            for adapter in lookup:
                try:
                    record = adapter.by_doi(http, source.doi)
                except ProviderUnavailable as exc:
                    if exc.deferred:
                        state["stopped_early"] = ceil_note
                        stopped = True
                        break
                    errors += 1
                    continue
                except Exception:
                    errors += 1
                    continue
                if record is None:
                    continue
                filled += _apply_gaps(session, source, record)
                if filled:
                    break
            if stopped:
                break
            finish(source, filled)
    else:
        counter = CallCounter()
        with ThreadPoolExecutor(max_workers=workers,
                                thread_name_prefix="enrich") as pool:
            futures = {
                pool.submit(_enrich_one, lookup, source.doi, project_id, settings,
                            counter, ceiling): source
                for source in todo
            }
            for future in as_completed(futures):
                source = futures[future]
                try:
                    item = future.result()
                except Exception:  # a crashed worker costs one lookup, not the step
                    errors += 1
                    continue
                for row in item["usage"]:
                    session.add(row)
                if item["usage"]:
                    session.flush()
                errors += item["errors"]
                if item["deferred"] and not item["records"]:
                    state["stopped_early"] = ceil_note
                    continue
                filled = []
                for record in item["records"]:
                    filled += _apply_gaps(session, source, record)
                    if filled:
                        break
                finish(source, filled)

    state["finished"] = enriched + skipped >= min(len(candidates), limit)
    return {"status": "OK" if candidates else "NOTHING_TO_ENRICH",
            "with_gaps": len(candidates), "enriched": enriched,
            "already_done": skipped, "lookups_failed": errors,
            "fields": ENRICHABLE, "resumable": True,
            "note": state.get("stopped_early")
                    or "metadata completion only — verification status is untouched"}


def _has_gaps(source: models.ResearchSource) -> bool:
    paper = source.paper
    if paper is None:
        return not source.venue or not source.abstract
    return any(not str(getattr(paper, f, "") or "") for f in ("volume", "issue", "first_page",
                                                              "publisher")) or not source.abstract


def _apply_gaps(session: Session, source: models.ResearchSource, record: Any) -> list[str]:
    paper = ingest._paper_for(session, source) or ingest._ensure_paper(session, source)
    filled: list[str] = []
    if not source.venue and record.venue:
        source.venue = clean_ws(record.venue)[:500]
        filled.append("venue")
    if not source.abstract and record.abstract:
        source.abstract = clean_ws(record.abstract)[:4000]
        filled.append("abstract")
    if not source.landing_url and record.landing_url:
        source.landing_url = record.landing_url
        filled.append("landing_url")
    if not source.fulltext_url and record.fulltext_url:
        source.fulltext_url = record.fulltext_url
        filled.append("fulltext_url")
    for field_name in ("volume", "issue", "first_page", "last_page", "publisher"):
        incoming = str(getattr(record, field_name, "") or "")
        if incoming and not str(getattr(paper, field_name, "") or ""):
            setattr(paper, field_name, incoming[:250])
            filled.append(field_name)
    if paper.referenced_work_count in (None, 0) and record.referenced_work_count:
        paper.referenced_work_count = int(record.referenced_work_count)
        filled.append("referenced_work_count")
    session.flush()
    return filled


def harvest_citations(session: Session, project_id: int, *, limit: int = 20,
                      per_paper: int = 60, state: dict | None = None,
                      commit: bool = True) -> dict:
    """Pull reference lists for screened papers and resolve them against the library.

    Only edges that a provider actually returned are stored. An unmatched reference stays
    unmatched (`cited_source_id` null) — the citation network reports it as unresolved
    rather than guessing at a title.
    """
    from legalresearch.providers.http import HttpGateway

    state = state if state is not None else {}
    done: dict[str, int] = dict(state.get("done", {}))
    http = HttpGateway(session, project_id)
    adapters = [a for a in registry.enabled_adapters() if a.supports("citation_discovery")]
    papers = session.scalars(
        select(models.AcademicPaper)
        .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
        .where(models.AcademicPaper.project_id == project_id,
               models.AcademicPaper.screening_status.in_(("INCLUDE", "REVIEW")))
        .order_by(models.ResearchSource.relevance_score.desc(), models.AcademicPaper.id)
    ).all()
    if not papers:
        papers = session.scalars(
            select(models.AcademicPaper).where(
                models.AcademicPaper.project_id == project_id)
            .order_by(models.AcademicPaper.id)).all()
    edges = unresolved = skipped = 0
    notes: list[str] = []
    if not adapters:
        notes.append("no enabled provider exposes reference lists — the citation network "
                     "will only contain references recorded by hand or by upload")
    for paper in papers[:limit]:
        if str(paper.id) in done:
            skipped += 1
            continue
        source = session.get(models.ResearchSource, paper.source_id)
        added = 0
        for adapter in adapters:
            if source is None:
                break
            try:
                refs = adapter.referenced_works(http, _as_record(source))[:per_paper]
            except Exception as exc:
                notes.append(f"{adapter.id}: {type(exc).__name__}")
                continue
            if refs:
                added += _store_edges(session, project_id, paper, refs, adapter.id)
                break
        edges += added
        unresolved += sum(1 for e in paper.citing_edges if not e.resolved)
        done[str(paper.id)] = added
        state["done"] = done
        if commit:
            session.commit()
    return {"status": "OK" if papers else "NO_PAPERS", "papers": len(papers),
            "processed": len(done), "already_done": skipped, "edges": edges,
            "unresolved": unresolved, "notes": notes[:8], "resumable": True}


def _as_record(source: models.ResearchSource):
    from legalresearch.providers.base import NormalizedRecord

    return NormalizedRecord(
        provider=source.provider, provider_record_id=source.provider_record_id,
        title=source.title, doi=source.doi, url=source.url, landing_url=source.landing_url,
        year=source.year, venue=source.venue,
        external_ids=dict(source.raw_metadata or {}).get("external_ids", {}) or {},
    )


def _store_edges(session: Session, project_id: int, paper: models.AcademicPaper,
                 refs: list[Any], provider: str) -> int:
    existing = {(e.cited_doi, e.cited_raw[:200]) for e in paper.citing_edges}
    added = 0
    for pos, ref in enumerate(refs):
        doi = normalise_doi(ref.doi)
        raw = clean_ws(f"{', '.join(ref.authors[:2])} — {ref.title}")[:900] or ref.title
        if not raw or (doi, raw[:200]) in existing:
            continue
        matched, confidence = _match_in_library(session, project_id, ref)
        edge = models.Citation(
            project_id=project_id, citing_paper_id=paper.id,
            cited_source_id=matched, cited_raw=raw, cited_doi=doi[:250],
            cited_title=clean_ws(ref.title)[:500], cited_year=ref.year,
            citation_type="reference", position=pos, matched_confidence=confidence,
            resolved=matched is not None, provider=provider,
        )
        session.add(edge)
        existing.add((doi, raw[:200]))
        added += 1
    session.flush()
    return added


def _match_in_library(session: Session, project_id: int, ref: Any) -> tuple[int | None, float]:
    doi = normalise_doi(ref.doi)
    if doi:
        hit = session.scalars(
            select(models.ResearchSource).where(
                models.ResearchSource.project_id == project_id,
                models.ResearchSource.doi == doi)
        ).first()
        if hit is not None:
            return hit.id, 1.0
    title = clean_ws(ref.title).lower()[:200]
    if title:
        for candidate in session.scalars(
            select(models.ResearchSource).where(
                models.ResearchSource.project_id == project_id)
        ).all():
            if candidate.normalised_title and candidate.normalised_title.lower()[:200] == title:
                return candidate.id, 0.9
    return None, 0.0


def discover_fulltext(session: Session, project_id: int, *, limit: int = 12,
                      fetch: bool = True, state: dict | None = None,
                      commit: bool = True) -> dict:
    """Look for legitimately open copies of included works and record what was found.

    Paywalls are respected as boundaries, not obstacles: a record whose access class is
    PAYWALLED is reported as unavailable and never fetched. Retrieval is capped per run and
    every fetched file goes through the same validation as an upload.
    """
    from legalresearch.providers.http import HttpGateway
    from legalresearch.services import documents

    state = state if state is not None else {}
    done: dict[str, dict] = dict(state.get("done", {}))
    http = HttpGateway(session, project_id)
    rows = session.scalars(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.kind == SourceKind.SCHOLARLY_PUBLICATION)
        .order_by(models.ResearchSource.relevance_score.desc(), models.ResearchSource.id)
    ).all()
    candidates = [s for s in rows if s.full_text_status in ("NOT_RETRIEVED", "LINK_FOUND", "")]
    report = {"status": "OK", "candidates": len(candidates), "linked": 0,
              "captured": 0, "fetch_failed": 0, "paywalled": 0, "skipped": 0,
              "rows": [], "notes": []}
    for source in candidates[:limit]:
        key = str(source.id)
        if key in done:
            report["skipped"] += 1
            continue
        urls = _candidate_urls(session, project_id, source, http)
        if not urls:
            source.full_text_status = "NOT_FOUND" if source.access not in (
                RetrievalAccess.PAYWALLED, RetrievalAccess.INACCESSIBLE) else "PAYWALLED"
            if source.access is RetrievalAccess.PAYWALLED:
                report["paywalled"] += 1
                source.paywall_note = clean_ws(source.paywall_note or
                                               "publisher access only — no open copy located")
            report["rows"].append({"code": source.code, "status": source.full_text_status,
                                  "access": str(source.access), "urls": []})
        else:
            report["linked"] += 1
            source.full_text_status = "LINK_FOUND"
            source.fulltext_url = source.fulltext_url or urls[0]
            row = {"code": source.code, "status": "LINK_FOUND", "access": str(source.access),
                   "urls": urls[:3]}
            if fetch:
                row["captured"] = _capture(session, project_id, source, urls, http,
                                           documents.ingest_file)
                if row["captured"]:
                    report["captured"] += 1
                else:
                    report["fetch_failed"] += 1
            report["rows"].append(row)
        done[key] = report["rows"][-1]
        state["done"] = done
        report["outcomes_done"] = len(done)
        if commit:
            session.commit()
    report["resumable"] = True
    if len(candidates) > limit:
        report["notes"].append(f"{len(candidates) - limit} works were not examined in this "
                               "round; run again to continue (the queue is resumable)")
    if report["paywalled"]:
        report["notes"].append(f"{report['paywalled']} work(s) are paywalled: metadata is "
                               "recorded, full text is not available, and neither is cited as read")
    return report


def _candidate_urls(session: Session, project_id: int, source: models.ResearchSource,
                    http: Any) -> list[str]:
    if source.access in (RetrievalAccess.PAYWALLED, RetrievalAccess.INACCESSIBLE):
        return []
    urls = [u for u in (source.fulltext_url,) if u]
    if source.access is not RetrievalAccess.FULL_TEXT_OPEN and source.access is not RetrievalAccess.FULL_TEXT_FREE_REGISTERED:
        return urls
    for adapter in registry.enabled_adapters():
        if not any(adapter.supports(cap) for cap in FULLTEXT_CAPABILITIES):
            continue
        try:
            urls += adapter.fulltext_links(http, _as_record(source))
        except Exception as exc:
            source.raw_metadata = {**(source.raw_metadata or {}),
                                   "fulltext_probe_error": f"{adapter.id}: "
                                                            f"{type(exc).__name__}"}
            continue
        if urls:
            break
    out: list[str] = []
    for url in urls:
        if url and url not in out:
            out.append(url)
    return out


def _capture(session: Session, project_id: int, source: models.ResearchSource,
             urls: list[str], http: Any, ingest_file: Callable) -> int:
    from legalresearch.extraction.safe_files import UploadRejected

    for url in urls[:2]:
        try:
            data = http.get(url, provider=source.provider or "fulltext", binary=True,
                            purpose=f"open-access copy for {source.code}")
        except Exception as exc:
            source.notes = clean_ws(f"{source.notes} full-text fetch failed for {url}: "
                                    f"{type(exc).__name__}")[:2000]
            continue
        if not data:
            continue
        name = url.rsplit("/", 1)[-1] or f"{source.code}.pdf"
        try:
            document = ingest_file(session, project_id, name, data, source,
                                  origin="RETRIEVED",
                                  license_note="retrieved from an open-access location; "
                                               "licence not re-checked by the platform",
                                  report=None)
        except UploadRejected as exc:
            source.notes = clean_ws(f"{source.notes} rejected: {exc}")[:2000]
            continue
        except Exception as exc:
            source.notes = clean_ws(f"{source.notes} ingest failed: {type(exc).__name__}")[:2000]
            continue
        source.full_text_status = ("FULL_TEXT_AVAILABLE" if document.extraction_status
                                   not in ("FAILED",) else "EXTRACTION_FAILED")
        document.origin = "RETRIEVED"
        document.meta = {**(document.meta or {}), "retrieved_from": url}
        session.flush()
        return 1
    return 0
