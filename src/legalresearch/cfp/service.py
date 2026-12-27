"""CFP discovery, storage, matching and watch monitoring.

All fetching goes through the shared :class:`HttpGateway`: robots.txt is honoured, per-host rate
limits apply, responses are cached, and every attempt is recorded in ``api_usage``. Discovery
never approves an opportunity, never contacts an organiser, and never upgrades legitimacy.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.cfp import extract as extractor
from legalresearch.cfp import feeds as feed_parser
from legalresearch.cfp.matching import build_profile, score as score_match
from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.providers.http import BlockedByBudget, HttpGateway, ProviderUnavailable
from legalresearch.services import projects as project_service

log = logging.getLogger(__name__)

MAX_URLS_PER_CALL = 10
MAX_ITEMS_PER_CALL = 15
DEADLINE_ALERT_DAYS = 14


def _opportunity_dict(row: models.CFPOpportunity) -> dict:
    return {
        "code": row.code,
        "title": row.title,
        "organiser": row.organiser,
        "publisher": row.publisher,
        "venue": row.venue,
        "opportunity_type": row.opportunity_type,
        "theme": row.theme,
        "subthemes": list(row.subthemes or []),
        "subject_areas": list(row.subject_areas or []),
        "eligibility": row.eligibility,
        "word_limit_text": row.word_limit_text,
        "word_limit_min": row.word_limit_min,
        "word_limit_max": row.word_limit_max,
        "abstract_limit_text": row.abstract_limit_text,
        "keywords": list(row.keywords or []),
        "citation_style": row.citation_style,
        "formatting_notes": row.formatting_notes,
        "ai_policy": row.ai_policy,
        "originality_policy": row.originality_policy,
        "procedure": row.procedure,
        "fees": row.fees,
        "deadline": row.deadline.isoformat() if row.deadline else None,
        "deadline_text": row.deadline_text,
        "deadline_timezone": row.deadline_timezone,
        "previous_deadline": (row.previous_deadline.isoformat()
                              if row.previous_deadline else None),
        "status": row.status,
        "url": row.url,
        "source_name": row.source_name,
        "source_url": row.source_url,
        "source_evidence": dict(row.source_evidence or {}),
        "extraction_state": row.extraction_state,
        "unknown_fields": list(row.unknown_fields or []),
        "legitimacy_state": row.legitimacy_state,
        "match": dict(row.match or {}),
        "fetched_at": row.fetched_at.isoformat() if row.fetched_at else "",
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else "",
        "change_note": row.change_note,
    }


def row_view(row: models.CFPOpportunity, *, now: datetime | None = None) -> dict:
    data = _opportunity_dict(row)
    now = now or datetime.utcnow()
    if row.deadline is None:
        data["days_remaining"] = None
        data["deadline_alert"] = False
    else:
        days = (row.deadline - now).days
        data["days_remaining"] = days
        data["deadline_alert"] = 0 <= days <= DEADLINE_ALERT_DAYS
    data["availability_is_not_legitimacy"] = True
    return data


def list_opportunities(session: Session, project_id: int, *, status: str = "",
                       opportunity_type: str = "", limit: int = 100) -> list[dict]:
    stmt = select(models.CFPOpportunity).where(
        models.CFPOpportunity.project_id == project_id)
    if status:
        stmt = stmt.where(models.CFPOpportunity.status == status.upper())
    if opportunity_type:
        stmt = stmt.where(models.CFPOpportunity.opportunity_type == opportunity_type.upper())
    stmt = stmt.order_by(models.CFPOpportunity.deadline.is_(None),
                         models.CFPOpportunity.deadline,
                         models.CFPOpportunity.id.desc()).limit(max(1, min(limit, 500)))
    return [row_view(row) for row in session.scalars(stmt).all()]


def get(session: Session, project_id: int, code: str) -> models.CFPOpportunity | None:
    return session.scalar(select(models.CFPOpportunity).where(
        models.CFPOpportunity.project_id == project_id,
        models.CFPOpportunity.code == code))


# A recheck always touches these, so they say nothing about whether the call itself changed.
_CHECK_METADATA_FIELDS = ("change_note", "fetched_at", "last_checked_at")


def _field_diff(before: dict, after: dict) -> list[dict]:
    """What this check altered, as ``{field, from, to}`` — the finding, not the bookkeeping."""
    return [
        {"field": key, "from": before.get(key), "to": value}
        for key, value in after.items()
        if key not in _CHECK_METADATA_FIELDS and before.get(key) != value
    ]


def _archive(session: Session, row: models.CFPOpportunity, *, state: dict, reason: str,
             actor: str, actor_kind: str, changes: list[dict], content_hash: str,
             captured_at: datetime | None) -> models.CFPCaptureSnapshot:
    """Append one superseded version. Archived rows are never edited afterwards.

    ``state`` is the version being replaced, together with the fit that was scored from it, so an
    old recommendation can still be read against the evidence that produced it.
    """
    snap = models.CFPCaptureSnapshot(
        opportunity_id=row.id, project_id=row.project_id, code=row.code,
        fingerprint=row.fingerprint, reason=reason[:48],
        actor=str(actor or "")[:120], actor_kind=str(actor_kind or "SYSTEM").upper()[:16],
        content_hash=content_hash, captured_at=captured_at or utc_now(),
        changes=changes, snapshot=state)
    session.add(snap)
    session.flush()
    return snap


def snapshot_view(snap: models.CFPCaptureSnapshot) -> dict:
    return {
        "id": snap.id,
        "code": snap.code,
        "reason": snap.reason,
        "actor": snap.actor,
        "actor_kind": snap.actor_kind,
        "content_hash": snap.content_hash,
        "captured_at": snap.captured_at.isoformat() if snap.captured_at else "",
        "changes": list(snap.changes or []),
        "snapshot": dict(snap.snapshot or {}),
    }


def history(session: Session, project_id: int, code: str) -> list[dict]:
    """The versions a later check superseded, oldest first. The stored call is the current one."""
    rows = session.scalars(select(models.CFPCaptureSnapshot).where(
        models.CFPCaptureSnapshot.project_id == project_id,
        models.CFPCaptureSnapshot.code == code).order_by(models.CFPCaptureSnapshot.id)).all()
    return [snapshot_view(row) for row in rows]


def upsert(session: Session, project_id: int, data: dict, *,
           change_reason: str = "", actor: str = "",
           actor_kind: str = "SYSTEM") -> tuple[models.CFPOpportunity, str]:
    """Insert or update by fingerprint. Returns (row, "created"|"updated"|"unchanged").

    A check that finds the page changed archives the version it replaces before rewriting the live
    row, so the evidence and the fit an earlier recommendation was ranked on stay readable. A check
    that finds the same page hashes identically and archives nothing.
    """
    existing = session.scalar(select(models.CFPOpportunity).where(
        models.CFPOpportunity.project_id == project_id,
        models.CFPOpportunity.fingerprint == data["fingerprint"]))
    if existing is None:
        row = models.CFPOpportunity(
            project_id=project_id,
            code=f"CFP-{uuid.uuid4().hex[:8].upper()}",
            fingerprint=data["fingerprint"],
            title=data.get("title", ""),
            organiser=data.get("organiser", ""),
            publisher=data.get("publisher", ""),
            venue=data.get("venue", ""),
            opportunity_type=data.get("opportunity_type", "UNKNOWN"),
            theme=data.get("theme", ""),
            subthemes=list(data.get("subthemes") or []),
            subject_areas=list(data.get("subject_areas") or []),
            eligibility=data.get("eligibility", ""),
            word_limit_text=data.get("word_limit_text", ""),
            word_limit_min=data.get("word_limit_min"),
            word_limit_max=data.get("word_limit_max"),
            abstract_limit_text=data.get("abstract_limit_text", ""),
            keywords=list(data.get("keywords") or []),
            citation_style=data.get("citation_style", ""),
            formatting_notes=data.get("formatting_notes", ""),
            ai_policy=data.get("ai_policy", ""),
            originality_policy=data.get("originality_policy", ""),
            procedure=data.get("procedure", ""),
            fees=data.get("fees", ""),
            deadline=data.get("deadline"),
            deadline_text=data.get("deadline_text", ""),
            deadline_timezone=data.get("deadline_timezone", ""),
            status=data.get("status", "UNKNOWN"),
            url=data.get("url", ""),
            source_name=data.get("source_name", ""),
            source_url=data.get("source_url", ""),
            source_evidence=dict(data.get("source_evidence") or {}),
            extraction_state=data.get("extraction_state", "PARTIAL"),
            unknown_fields=list(data.get("unknown_fields") or []),
            content_hash=data.get("content_hash", ""),
            legitimacy_state="UNVERIFIED",
            fetched_at=utc_now(),
            last_checked_at=utc_now(),
            change_note="first captured from the official page",
        )
        session.add(row)
        session.flush()
        return row, "created"

    if existing.content_hash == data.get("content_hash"):
        existing.last_checked_at = utc_now()
        if change_reason:
            existing.change_note = change_reason[:2000]
        session.flush()
        return existing, "unchanged"

    before = _opportunity_dict(existing)
    before_hash = existing.content_hash
    before_checked = existing.last_checked_at or existing.fetched_at
    old_deadline = existing.deadline
    new_deadline = data.get("deadline")
    if old_deadline is not None and new_deadline is not None and new_deadline != old_deadline:
        existing.previous_deadline = old_deadline
        direction = "extended" if new_deadline > old_deadline else "moved earlier"
        existing.change_note = (f"deadline {direction}: {old_deadline.date()} → "
                                f"{new_deadline.date()}")
    elif change_reason:
        existing.change_note = change_reason[:2000]
    elif existing.content_hash != data.get("content_hash"):
        existing.change_note = "the page changed since the last check"

    for field in ("title", "organiser", "publisher", "venue", "opportunity_type", "eligibility",
                  "word_limit_text", "abstract_limit_text", "citation_style", "formatting_notes",
                  "ai_policy", "originality_policy", "procedure", "fees", "deadline", "status",
                  "url", "source_name", "source_url", "content_hash", "extraction_state"):
        value = data.get(field)
        if value not in (None, "", []):
            setattr(existing, field, value)
    # A page that stops printing a field does not erase what was captured from it earlier; the
    # new check simply contributes nothing for that field.
    for field in ("subthemes", "subject_areas", "keywords", "unknown_fields", "source_evidence"):
        value = data.get(field)
        if value:
            setattr(existing, field, value)
    if data.get("theme"):
        existing.theme = data["theme"]
    if data.get("deadline_text"):
        existing.deadline_text = data["deadline_text"]
    if data.get("deadline_timezone"):
        existing.deadline_timezone = data["deadline_timezone"]
    if data.get("word_limit_min") is not None:
        existing.word_limit_min = data.get("word_limit_min")
    if data.get("word_limit_max") is not None:
        existing.word_limit_max = data.get("word_limit_max")
    existing.fetched_at = utc_now()
    existing.last_checked_at = utc_now()
    session.flush()
    changes = _field_diff(before, _opportunity_dict(existing))
    if any(item["field"] == "deadline" for item in changes):
        reason = "deadline changed"
    elif changes:
        reason = "call details changed"
    else:
        reason = "page text changed"
    _archive(session, existing, state=before, reason=reason, actor=actor, actor_kind=actor_kind,
             changes=changes, content_hash=before_hash, captured_at=before_checked)
    return existing, "updated"


def rescore(session: Session, project: models.ResearchProject,
            rows: list[models.CFPOpportunity] | None = None) -> list[models.CFPOpportunity]:
    rows = rows if rows is not None else list(session.scalars(select(
        models.CFPOpportunity).where(models.CFPOpportunity.project_id == project.id)).all())
    profile = build_profile(session, project)
    for row in rows:
        result = score_match(project, _opportunity_dict(row), profile)
        row.match = result
    session.flush()
    return rows


def recommend(session: Session, project: models.ResearchProject, *, limit: int = 5,
              include_closed: bool = False, persist: bool = True) -> dict:
    rows = list(session.scalars(select(models.CFPOpportunity).where(
        models.CFPOpportunity.project_id == project.id)).all())
    if not include_closed:
        rows = [row for row in rows if row.status != "CLOSED"]
    if persist:
        rescore(session, project, rows)
        matches = {row.id: row.match for row in rows}
    else:
        profile = build_profile(session, project)
        matches = {row.id: score_match(project, _opportunity_dict(row), profile)
                   for row in rows}
    ranked = sorted(rows, key=lambda row: float((matches.get(row.id) or {}).get("total") or 0),
                    reverse=True)[:max(1, min(limit, 20))]
    return {
        "status": "ok",
        "project": project.code,
        "count": len(ranked),
        "recommendations": [row_view(row) | {"match": matches.get(row.id)} for row in ranked],
        "policy": ("ranked by deterministic fit only. Legitimacy, indexing and peer-review "
                   "claims remain unverified and are never inferred from fit"),
    }


def alert_report(session: Session, project_id: int) -> dict:
    now = datetime.utcnow()
    rows = list(session.scalars(select(models.CFPOpportunity).where(
        models.CFPOpportunity.project_id == project_id,
        models.CFPOpportunity.status == "OPEN")).all())
    alerts = []
    for row in rows:
        if row.deadline is None:
            continue
        days = (row.deadline - now).days
        if 0 <= days <= DEADLINE_ALERT_DAYS:
            alerts.append({
                "code": row.code, "title": row.title, "deadline": row.deadline.isoformat(),
                "days_remaining": days, "timezone": row.deadline_timezone,
                "source_url": row.source_url, "change_note": row.change_note,
            })
    alerts.sort(key=lambda item: item["days_remaining"])
    return {"status": "ok", "window_days": DEADLINE_ALERT_DAYS, "alerts": alerts,
            "note": "alerts are computed from stored deadlines; the platform sends no email"}


# ------------------------------------------------------------------ discovery


def _fetch(gateway: HttpGateway, url: str) -> str:
    result = gateway.get(url, provider="cfp", purpose=f"cfp:{urlparse(url).hostname}"[:160])
    if isinstance(result, bytes):  # pragma: no cover - defensive
        raise ProviderUnavailable("cfp", "binary response for a CFP page")
    return result.body


def _candidates_from_page(gateway: HttpGateway, url: str, body: str,
                          *, limit: int) -> list[dict]:
    if feed_parser.looks_like_feed(body):
        return feed_parser.parse_feed(body, url, limit=limit)
    links = feed_parser.page_links(body, url, limit=limit)
    if len(links) >= 3:
        return links
    return [{"title": "", "link": url, "summary": "", "published": ""}]


def discover(session: Session, project: models.ResearchProject, settings, *,
             urls: list[str], source_name: str = "", opportunity_type: str = "",
             actor: str = "cfp-discovery", actor_kind: str = "SYSTEM") -> dict:
    """Fetch the supplied official pages/feeds and store what they actually state."""
    clean_urls = []
    for url in urls:
        url = str(url or "").strip()
        if url.startswith(("http://", "https://")) and url not in clean_urls:
            clean_urls.append(url[:2000])
    report: dict = {"attempted": True, "urls": clean_urls[:MAX_URLS_PER_CALL],
                    "found": 0, "created": 0, "updated": 0, "unchanged": 0, "errors": []}
    if not clean_urls:
        return report | {"attempted": False, "reason": "no http(s) URL was supplied"}
    if bool(getattr(settings, "offline_mode", False)) or not bool(project.allow_network):
        return report | {"attempted": False, "reason": (
            "offline mode is on" if bool(getattr(settings, "offline_mode", False))
            else f"project {project.code} has network collection disabled")}

    gateway = HttpGateway(session, project.id, settings)
    items: list[dict] = []
    bodies: dict[str, str] = {}
    for url in clean_urls[:MAX_URLS_PER_CALL]:
        try:
            body = _fetch(gateway, url)
            bodies[url] = body
            items.extend(_candidates_from_page(gateway, url, body,
                                               limit=MAX_ITEMS_PER_CALL - len(items)))
        except (ProviderUnavailable, BlockedByBudget) as exc:
            report["errors"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"[:400]})
        except Exception as exc:  # a parser fault is recorded, not hidden
            report["errors"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"[:400]})
        if len(items) >= MAX_ITEMS_PER_CALL:
            break

    seen: set[str] = set()
    for item in items[:MAX_ITEMS_PER_CALL]:
        link = item.get("link") or ""
        if not link or link in seen:
            continue
        seen.add(link)
        try:
            try:
                body = bodies[link] if link in bodies else _fetch(gateway, link)
            except (ProviderUnavailable, BlockedByBudget) as exc:
                report["errors"].append({"url": link, "error": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            name = source_name or urlparse(link).hostname or ""
            data = extractor.extract(body, link, source_name=name,
                                     feed_title=item.get("title", ""),
                                     feed_summary=item.get("summary", ""))
            if opportunity_type:
                data["opportunity_type"] = opportunity_type.upper()
            if not data.get("title"):
                continue
            row, action = upsert(session, project.id, data, actor=actor, actor_kind=actor_kind)
            report["found"] += 1
            report[{"created": "created", "updated": "updated",
                    "unchanged": "unchanged"}[action]] += 1
            report.setdefault("opportunities", []).append(
                {"code": row.code, "title": row.title, "status": row.status,
                 "deadline": row.deadline.isoformat() if row.deadline else None})
        except Exception as exc:
            report["errors"].append({"url": link,
                                     "error": f"{type(exc).__name__}: {exc}"[:300]})
    rescore(session, project)
    project_service.audit(session, project.id, "cfp.discovered", "cfp_opportunity", "",
                          after={key: report[key] for key in ("found", "created", "updated")},
                          actor=actor)
    return report


# ------------------------------------------------------------------ watches


def add_watch(session: Session, project_id: int, *, name: str, url: str,
              source_name: str = "", feed_type: str = "AUTO",
              opportunity_type: str = "UNKNOWN", actor: str = "") -> models.CFPWatch:
    existing = session.scalar(select(models.CFPWatch).where(
        models.CFPWatch.project_id == project_id, models.CFPWatch.url == url))
    if existing is not None:
        return existing
    watch = models.CFPWatch(
        project_id=project_id, name=name[:160], url=url[:2000],
        source_name=source_name[:128], feed_type=feed_type.upper(),
        opportunity_type=opportunity_type.upper(), enabled=True, created_by=actor[:120])
    session.add(watch)
    session.flush()
    project_service.audit(session, project_id, "cfp.watch_added", "cfp_watch", watch.id,
                          after={"name": watch.name, "url": watch.url[:300]}, actor=actor)
    return watch


def check_watch(session: Session, watch: models.CFPWatch, settings, *,
                actor: str = "cfp-check", actor_kind: str = "SYSTEM") -> dict:
    """Fetch one watch, upsert its calls, and record whether anything changed."""
    project = session.get(models.ResearchProject, watch.project_id)
    if project is None:
        raise ValueError("watch project no longer exists")
    gateway = HttpGateway(session, project.id, settings)
    report: dict = {"watch": watch.id, "name": watch.name, "created": 0, "updated": 0,
                    "unchanged": 0, "errors": []}
    try:
        body = _fetch(gateway, watch.url)
        items = _candidates_from_page(gateway, watch.url, body, limit=MAX_ITEMS_PER_CALL)
        seen: set[str] = set()
        for item in items[:MAX_ITEMS_PER_CALL]:
            link = item.get("link") or ""
            if not link or link in seen:
                continue
            seen.add(link)
            page = body if link == watch.url else _fetch(gateway, link)
            data = extractor.extract(page, link, source_name=watch.source_name,
                                     feed_title=item.get("title", ""),
                                     feed_summary=item.get("summary", ""))
            if watch.opportunity_type not in ("", "UNKNOWN"):
                data["opportunity_type"] = watch.opportunity_type
            if not data.get("title"):
                continue
            row, action = upsert(session, project.id, data, actor=actor, actor_kind=actor_kind)
            report[action] += 1
            report.setdefault("opportunities", []).append(
                {"code": row.code, "title": row.title, "change": row.change_note})
        watch.last_checked_at = utc_now()
        watch.last_status = "OK"
        watch.last_error = ""
        watch.last_hash = hashlib.sha256(body.encode("utf-8", "ignore")).hexdigest()[:32]
        session.commit()
        rescore(session, project)
        session.commit()
        project_service.audit(session, project.id, "cfp.watch_checked", "cfp_watch", watch.id,
                              after={key: report[key] for key in ("created", "updated")},
                              actor=actor, actor_kind="USER" if actor != "scheduler" else "SCHEDULER")
        session.commit()
        report["ok"] = True
        return report
    except (ProviderUnavailable, BlockedByBudget) as exc:
        session.rollback()
        watch = session.get(models.CFPWatch, watch.id)
        watch.last_checked_at = utc_now()
        watch.last_status = "FAILED"
        watch.last_error = f"{type(exc).__name__}: {exc}"[:4000]
        session.commit()
        report.update(ok=False, error=watch.last_error, errors=[{"url": watch.url,
                                                                 "error": watch.last_error}])
        return report
    except Exception as exc:  # a parser fault is a failed check, recorded on the watch
        session.rollback()
        watch = session.get(models.CFPWatch, watch.id)
        watch.last_checked_at = utc_now()
        watch.last_status = "FAILED"
        watch.last_error = f"{type(exc).__name__}: {exc}"[:4000]
        session.commit()
        report.update(ok=False, error=watch.last_error, errors=[{"url": watch.url,
                                                                 "error": watch.last_error}])
        return report


def schedule_watch(session: Session, watch: models.CFPWatch, *, interval_minutes: int,
                   actor: str = "") -> models.ScheduledJob:
    """Create a disabled CFP_WATCH job; a named human enables it through the jobs API."""
    existing = session.scalar(select(models.ScheduledJob).where(
        models.ScheduledJob.project_id == watch.project_id,
        models.ScheduledJob.code == f"CFP-{watch.id}"))
    if existing is not None:
        return existing
    job = models.ScheduledJob(
        project_id=watch.project_id, code=f"CFP-{watch.id}",
        name=f"Check {watch.name}"[:128], kind="CFP_WATCH",
        payload={"watch_id": watch.id},
        schedule_type="interval", interval_minutes=max(60, int(interval_minutes)),
        enabled=False, created_by=actor[:64], created_by_kind="USER")
    session.add(job)
    session.flush()
    project_service.audit(session, watch.project_id, "cfp.watch_scheduled", "scheduled_job",
                          job.id, after={"watch_id": watch.id,
                                         "interval_minutes": job.interval_minutes},
                          actor=actor)
    return job


def run_watch_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    watch_id = int((job.payload or {}).get("watch_id") or 0)
    watch = session.get(models.CFPWatch, watch_id)
    if watch is None:
        raise ValueError(f"cfp watch {watch_id} no longer exists")
    report = check_watch(session, watch, settings, actor="scheduler", actor_kind="SCHEDULER")
    if not report.get("ok"):
        raise RuntimeError(report.get("error") or "watch check failed")
    return report


def watch_view(watch: models.CFPWatch) -> dict:
    return {
        "id": watch.id, "name": watch.name, "url": watch.url,
        "source_name": watch.source_name, "feed_type": watch.feed_type,
        "opportunity_type": watch.opportunity_type, "enabled": bool(watch.enabled),
        "last_checked_at": watch.last_checked_at.isoformat() if watch.last_checked_at else "",
        "last_status": watch.last_status, "last_error": watch.last_error,
        "created_by": watch.created_by,
    }


def seed_catalog() -> list[dict]:
    """No URLs are shipped: a guessed feed would be a fabricated source. Watches are supplied by
    the researcher (or ``LRP_CFP_WATCHES``), and official pages are discovered from them."""
    return []


__all__ = ["DEADLINE_ALERT_DAYS", "add_watch", "alert_report", "check_watch", "discover",
           "get", "history", "list_opportunities", "recommend", "rescore", "row_view",
           "run_watch_job", "schedule_watch", "seed_catalog", "snapshot_view", "upsert",
           "watch_view"]
