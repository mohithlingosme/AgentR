"""Opportunity Register: three intake engines, identifier-first dedupe, human-only commitment.

``Opportunity`` (something worth considering, or an external call), ``ResearchCandidate`` (a
considered option assessed against the profile) and ``ResearchProject`` (a committed project) are
separate rows with separate lifecycles. Nothing in this module turns an opportunity into a
candidate or a candidate into a project without the step that says so, and only a named human
may commit a candidate to a project.

Deduplication follows the same split. ``register_opportunity`` folds only on an exact identifier,
and folding a submission never deletes the row it landed on. Everything short of that — a near
identical title, the same organiser, a deadline that looks like the same rolling call — goes to a
review queue (``near_duplicate_pairs``) for a human, and a human merge (``merge_opportunities``)
is a reversible record rather than a delete. Ageing is derived at read time (``lifecycle``), so an
expired CFP is still visibly expired after a crash.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.db.models_growth import (
    INTAKE_ENGINES, OPPORTUNITY_STATES, OPPORTUNITY_TYPES,
)
from legalresearch.domain.normalise import clean_ws, normalise_title, title_similarity, truncate
from legalresearch.domain.timeutils import iso, utc_now

_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                    "gclid", "fbclid", "ref", "source"}
_DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.I)


class IntakeError(ValueError):
    """Invalid intake payload (bad engine, type, URL or state)."""


class HumanRequired(PermissionError):
    """A machine-shaped actor attempted a human-only decision."""


def _assert_human(actor: str, actor_kind: str) -> None:
    if not str(actor or "").strip() or str(actor_kind).upper() != "USER":
        raise HumanRequired("this decision needs a named human actor; machines cannot approve")


def _code(session: Session, column, prefix: str) -> str:
    count = session.scalar(select(func.count()).select_from(column.class_)) or 0
    return f"{prefix}-{int(count) + 1:04d}-{uuid.uuid4().hex[:4].upper()}"


def _jsonable(payload: dict[str, Any]) -> dict[str, Any]:
    """A payload with its dates written as text.

    ``deadline`` is a date column, so a caller may hand over a parsed ``date`` or the ISO string the
    HTTP surface sends. Both are valid intake; neither can be dropped into a JSON column as-is.
    """
    return {key: (value.isoformat() if isinstance(value, (date, datetime)) else value)
            for key, value in payload.items()}


def normalise_url(url: str) -> str:
    """Lower-case host, drop fragments, tracking parameters and a trailing slash."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise IntakeError("opportunity URL must be http(s); other schemes are refused")
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                             if k.lower() not in _TRACKING_PARAMS))
    path = parsed.path.rstrip("/") or ""
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return urlunparse((parsed.scheme, host, path, "", query, ""))


def normalise_doi(value: str) -> str:
    match = _DOI_RE.search(str(value or ""))
    return match.group(0).lower().rstrip(".,;)") if match else ""


def dedup_keys(payload: dict[str, Any]) -> list[tuple[str, str]]:
    """Identifier keys only: DOI, canonical URL, organiser+external id, grant/call number.

    A title is never a dedup key: two different calls can share a title and one call can be
    re-titled. Without an identifier there is nothing to collapse on, so the row is a new one.
    """
    keys: list[tuple[str, str]] = []
    doi = normalise_doi(str(payload.get("doi") or payload.get("identifier") or ""))
    if doi:
        keys.append(("DOI", doi))
    for field in ("canonical_url", "url"):
        if payload.get(field):
            url = normalise_url(str(payload[field]))
            if url:
                keys.append(("URL", url))
            break
    external = str(payload.get("external_id") or "").strip().lower()
    source_kind = str(payload.get("source_kind") or payload.get("organiser") or "").strip().lower()
    if external and source_kind:
        keys.append(("EXTERNAL_ID", f"{source_kind}:{external}"))
    ref = str(payload.get("call_number") or "").strip().lower()
    if ref and source_kind:
        keys.append(("CALL_NUMBER", f"{source_kind}:{ref}"))
    seen: set[tuple[str, str]] = set()
    return [k for k in keys if not (k in seen or seen.add(k))]


def find_duplicate(session: Session, keys: list[tuple[str, str]]) -> models.Opportunity | None:
    if not keys:
        return None
    for key_type, key_value in keys:
        row = session.scalar(select(models.OpportunityDedupKey).where(
            models.OpportunityDedupKey.key_type == key_type,
            models.OpportunityDedupKey.key_value == key_value[:512],
        ))
        if row is not None:
            return session.get(models.Opportunity, row.opportunity_id)
    return None


def _event(session: Session, *, opportunity_id=None, candidate_id=None, project_id=None,
           event_type: str, from_state: str = "", to_state: str = "", actor: str = "",
           actor_kind: str = "SYSTEM", detail: dict[str, Any] | None = None) -> None:
    session.add(models.OpportunityPipelineEvent(
        opportunity_id=opportunity_id, candidate_id=candidate_id, project_id=project_id,
        event_type=event_type, from_state=from_state, to_state=to_state,
        actor=actor, actor_kind=actor_kind, detail=detail or {},
    ))


def register_opportunity(
    session: Session,
    payload: dict[str, Any],
    *,
    intake_engine: str,
    actor: str = "",
    actor_kind: str = "USER",
    discovery_run_id: int | None = None,
    profile_version_id: int | None = None,
    is_sample_data: bool = False,
) -> tuple[models.Opportunity, bool]:
    """Insert an opportunity or attach provenance to the existing row. Returns (row, created)."""
    if intake_engine not in INTAKE_ENGINES:
        raise IntakeError(f"intake_engine must be one of {', '.join(INTAKE_ENGINES)}")
    title = " ".join(str(payload.get("title") or "").split())
    if not title:
        raise IntakeError("an opportunity needs a title")
    opp_type = str(payload.get("opportunity_type") or "RESEARCH_TOPIC").upper()
    if opp_type not in OPPORTUNITY_TYPES:
        raise IntakeError(f"opportunity_type must be one of {', '.join(OPPORTUNITY_TYPES)}")
    keys = dedup_keys(payload)
    existing = find_duplicate(session, keys)
    source = models.OpportunitySource(
        source_kind=str(payload.get("source_kind") or intake_engine),
        external_id=str(payload.get("external_id") or "")[:256],
        url=str(payload.get("canonical_url") or payload.get("url") or "")[:1024],
        payload_hash=hashlib.sha256(
            repr(sorted(payload.items(), key=lambda kv: kv[0])).encode("utf-8", "replace")
        ).hexdigest(),
        meta={k: value for k, value in _jsonable(payload).items()
              if k in ("organiser", "deadline", "discipline") and value},
    )
    if existing is not None:
        source.opportunity_id = existing.id
        session.add(source)
        session.flush()
        _event(session, opportunity_id=existing.id, event_type="DUPLICATE_MERGED",
               from_state=existing.status, to_state=existing.status, actor=actor,
               actor_kind=actor_kind, detail={"matched_keys": [f"{t}:{v}" for t, v in keys]})
        return existing, False

    deadline = payload.get("deadline")
    if isinstance(deadline, str) and deadline.strip():
        try:
            deadline = date.fromisoformat(deadline.strip()[:10])
        except ValueError as exc:
            raise IntakeError("deadline must be an ISO date (YYYY-MM-DD)") from exc
    elif not hasattr(deadline, "year"):
        deadline = None

    opp = models.Opportunity(
        code=_code(session, models.Opportunity.code, "OPP"),
        title=title[:500],
        description=str(payload.get("description") or ""),
        opportunity_type=opp_type,
        intake_engine=intake_engine,
        jurisdiction=str(payload.get("jurisdiction") or "")[:64],
        discipline=str(payload.get("discipline") or "")[:96],
        organiser=str(payload.get("organiser") or "")[:200],
        deadline=deadline,
        canonical_url=str(payload.get("canonical_url") or payload.get("url") or "")[:1024],
        status="DISCOVERED",
        discovery_run_id=discovery_run_id,
        profile_version_id=profile_version_id,
        raw={k: v for k, v in _jsonable(payload).items() if k not in ("title", "description")},
        created_by=actor[:120],
        created_by_kind=actor_kind,
        is_sample_data=is_sample_data,
    )
    session.add(opp)
    session.flush()
    for key_type, key_value in keys:
        session.add(models.OpportunityDedupKey(
            opportunity_id=opp.id, key_type=key_type, key_value=key_value[:512]))
    source.opportunity_id = opp.id
    session.add(source)
    session.flush()
    _event(session, opportunity_id=opp.id, event_type="OPPORTUNITY_REGISTERED",
           from_state="", to_state="DISCOVERED", actor=actor, actor_kind=actor_kind,
           detail={"intake_engine": intake_engine, "keys": [f"{t}:{v}" for t, v in keys]})
    return opp, True


def create_candidate(
    session: Session,
    *,
    opportunity_id: int | None,
    title: str,
    problem_statement: str = "",
    research_question: str = "",
    jurisdiction: str = "",
    methodology_hint: str = "",
    origin: str = "A_RESEARCH_OPPORTUNITY",
    profile_version_id: int | None = None,
    discovery_run_id: int | None = None,
    provenance: list[dict[str, Any]] | None = None,
    actor: str = "",
    is_sample_data: bool = False,
) -> models.ResearchCandidate:
    """Create a candidate. Never creates a project and never starts qualification by itself."""
    if not str(title or "").strip():
        raise IntakeError("a candidate needs a title")
    if opportunity_id is not None and session.get(models.Opportunity, opportunity_id) is None:
        raise IntakeError(f"opportunity {opportunity_id} does not exist")
    cand = models.ResearchCandidate(
        candidate_code=_code(session, models.ResearchCandidate.candidate_code, "CND"),
        opportunity_id=opportunity_id,
        profile_version_id=profile_version_id,
        discovery_run_id=discovery_run_id,
        title=str(title).strip()[:500],
        problem_statement=str(problem_statement or ""),
        research_question=str(research_question or ""),
        jurisdiction=str(jurisdiction or "")[:64],
        methodology_hint=str(methodology_hint or "")[:120],
        origin=origin,
        status="PROFILE_SNAPSHOT" if profile_version_id else "DRAFT",
        provenance=list(provenance or []),
        created_by=actor[:120],
    )
    if is_sample_data:
        cand.is_sample_data = True
    session.add(cand)
    session.flush()
    _event(session, opportunity_id=opportunity_id, candidate_id=cand.id,
           event_type="CANDIDATE_CREATED", to_state=cand.status, actor=actor,
           detail={"origin": origin, "profile_version_id": profile_version_id})
    return cand


def start_discovery_run(
    session: Session,
    *,
    intake_engine: str,
    inputs: dict[str, Any],
    profile_version_id: int | None,
    actor: str = "",
    actor_kind: str = "USER",
) -> models.DiscoveryRun:
    """Create the durable run row before any discovery work happens.

    The run records which screening, de-duplication and query recipe it applied (LRAI-OPP-007), so a
    candidate found last month can be read against the rules that were in force then rather than
    today's. These are content digests of the shipped code, not release tags.
    """
    from legalresearch.services import versions

    if intake_engine not in INTAKE_ENGINES:
        raise IntakeError(f"intake_engine must be one of {', '.join(INTAKE_ENGINES)}")
    stamped = dict(inputs or {})
    stamped.setdefault("versions", versions.compact())
    run = models.DiscoveryRun(
        run_code=f"DSC-{uuid.uuid4().hex[:10].upper()}",
        intake_engine=intake_engine,
        status="RUNNING",
        profile_version_id=profile_version_id,
        inputs=stamped,
        stages=[{"name": "discover", "state": "RUNNING", "at": utc_now().isoformat()}],
        started_at=utc_now(),
        heartbeat_at=utc_now(),
        created_by=actor[:120],
        created_by_kind=actor_kind,
    )
    session.add(run)
    session.flush()
    return run


def finish_discovery_run(session: Session, run: models.DiscoveryRun, *, status: str,
                         results: dict[str, Any], error: str = "") -> models.DiscoveryRun:
    run.status = status
    run.results = results
    run.error = error[:1000]
    run.finished_at = utc_now()
    run.heartbeat_at = utc_now()
    stages = list(run.stages or [])
    stages.append({"name": "complete" if status == "COMPLETE" else "failed",
                   "state": status, "at": utc_now().isoformat()})
    run.stages = stages
    session.flush()
    return run


def _profile_terms(profile: dict[str, Any]) -> list[str]:
    terms: list[str] = []
    for key in ("interests", "legal_subjects", "technology_interests", "financial_interests",
                "methodologies"):
        terms.extend(str(t).strip().lower() for t in (profile.get(key) or []) if str(t).strip())
    for area in profile.get("research_areas") or []:
        terms.extend(str(t).strip().lower() for t in (area.get("sub_interests") or []))
    return terms


def _avoided(text: str, avoid: list[str]) -> bool:
    low = text.lower()
    return any(a and a in low for a in avoid)


def _screen(opportunity: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Deterministic profile-fit screening: a transparent overlap count, not a model opinion."""
    terms = _profile_terms(profile)
    text = " ".join(str(opportunity.get(k) or "") for k in
                    ("title", "description", "discipline")).lower()
    hits = sorted({t for t in terms if t and t in text})
    jurisdictions = {str(j).lower() for j in (profile.get("jurisdictions") or [])}
    jur = str(opportunity.get("jurisdiction") or "").lower()
    jur_match = bool(jur and jur in jurisdictions)
    score = round(min(1.0, (len(hits) + (1 if jur_match else 0)) / 4.0), 3)
    return {"profile_hits": hits[:12], "jurisdiction_match": jur_match,
            "fit_score": score, "screened_by": "DETERMINISTIC_KEYWORD_OVERLAP"}


def run_profile_discovery(
    session: Session,
    *,
    profile_version: models.ResearchProfileVersion | None,
    profile: dict[str, Any] | None = None,
    extra_signals: list[dict[str, Any]] | None = None,
    actor: str = "",
    actor_kind: str = "USER",
) -> dict[str, Any]:
    """Engine A: discover research opportunities from the saved profile (no typed topic needed).

    Deterministic and offline: it derives opportunity rows from the profile's weighted research
    areas and sub-interests (excluding avoided areas), then screens them. The run is pinned to the
    profile version. A profile with no interests yields zero opportunities — nothing is invented.
    If ``profile`` is not supplied it is read from the pinned version snapshot.
    """
    snapshot = dict(profile or (profile_version.snapshot if profile_version else {}) or {})
    run = start_discovery_run(
        session, intake_engine="A_RESEARCH_OPPORTUNITY",
        inputs={"profile_version_id": getattr(profile_version, "version", None),
                "signal_count": len(extra_signals or [])},
        profile_version_id=getattr(profile_version, "id", None),
        actor=actor, actor_kind=actor_kind,
    )
    avoid = [str(a).strip().lower() for a in (snapshot.get("avoid_areas") or []) if str(a).strip()]
    created: list[dict[str, Any]] = []
    merged = 0
    areas = sorted(snapshot.get("research_areas") or [],
                   key=lambda a: (-float(a.get("weight") or 0.0), str(a.get("name") or "")))
    jurisdiction_default = ", ".join(snapshot.get("jurisdictions") or []) or "India"
    signals: list[dict[str, Any]] = []
    for area in areas:
        name = str(area.get("name") or "").strip()
        if not name or _avoided(name, avoid) or float(area.get("weight") or 0.0) <= 0:
            continue
        subs = [str(s).strip() for s in (area.get("sub_interests") or []) if str(s).strip()
                and not _avoided(str(s), avoid)]
        if not subs:
            continue
        for sub in subs[:4]:
            signals.append({
                "title": f"{sub.title()} within {name.lower()}: legal attribution and accountability",
                "description": (f"Research opportunity derived from the saved profile area "
                                f"'{name}' (sub-interest: {sub}). Jurisdictional and doctrinal "
                                f"scope must be confirmed by a person before any project exists."),
                "opportunity_type": "RESEARCH_TOPIC",
                "jurisdiction": jurisdiction_default[:64],
                "discipline": name[:96],
                "source_kind": "profile_area",
                "external_id": hashlib.sha1(f"{name}|{sub}".encode(), usedforsecurity=False).hexdigest()[:16],
                "area_weight": float(area.get("weight") or 0.0),
            })
    signals.extend(extra_signals or [])
    screened: list[dict[str, Any]] = []
    for signal in signals:
        if _avoided(str(signal.get("title") or ""), avoid):
            continue
        screening = _screen(signal, snapshot)
        if screening["fit_score"] <= 0 and not extra_signals:
            continue
        opp, was_created = register_opportunity(
            session, signal, intake_engine="A_RESEARCH_OPPORTUNITY", actor=actor,
            actor_kind=actor_kind, discovery_run_id=run.id,
            profile_version_id=getattr(profile_version, "id", None),
        )
        if was_created:
            opp.status = "SCREENED"
            opp.raw = {**(opp.raw or {}), "screening": screening}
            _event(session, opportunity_id=opp.id, event_type="SCREENED",
                   from_state="DISCOVERED", to_state="SCREENED", actor=actor,
                   actor_kind=actor_kind, detail=screening)
            created.append({"id": opp.id, "code": opp.code, "title": opp.title,
                            "screening": screening})
        else:
            merged += 1
        screened.append({"title": signal["title"], **screening})
    results = {"opportunities_created": len(created), "duplicates_merged": merged,
               "screened": screened, "created": created,
               "note": "screening is deterministic keyword overlap and is not a qualification"}
    finish_discovery_run(session, run, status="COMPLETE", results=results)
    return {"run": discovery_run_view(run), "results": results}


def run_external_discovery(
    session: Session,
    *,
    items: list[dict[str, Any]],
    profile_version: models.ResearchProfileVersion | None = None,
    actor: str = "",
    actor_kind: str = "USER",
) -> dict[str, Any]:
    """Engine B: register external CFPs, conferences, grants and consultancies supplied as items.

    Each item must carry a source_kind and (external id or url or doi) or it is recorded with an
    error rather than registered without provenance. No external portal is contacted here; the
    items come from an authorised feed, an export file, or a person.
    """
    snapshot = dict((profile_version.snapshot if profile_version else {}) or {})
    run = start_discovery_run(
        session, intake_engine="B_EXTERNAL_OPPORTUNITY",
        inputs={"item_count": len(items)},
        profile_version_id=getattr(profile_version, "id", None),
        actor=actor, actor_kind=actor_kind,
    )
    created: list[dict[str, Any]] = []
    merged = 0
    rejected: list[dict[str, Any]] = []
    for item in items:
        payload = dict(item)
        payload.setdefault("opportunity_type", "CFP")
        if not payload.get("source_kind"):
            rejected.append({"title": payload.get("title", ""), "reason": "source_kind required"})
            continue
        if not dedup_keys(payload):
            rejected.append({"title": payload.get("title", ""),
                             "reason": "no identifier (external_id, url, doi or call_number)"})
            continue
        try:
            opp, was_created = register_opportunity(
                session, payload, intake_engine="B_EXTERNAL_OPPORTUNITY", actor=actor,
                actor_kind=actor_kind, discovery_run_id=run.id,
                profile_version_id=getattr(profile_version, "id", None),
            )
        except IntakeError as exc:
            rejected.append({"title": payload.get("title", ""), "reason": str(exc)})
            continue
        if was_created:
            screening = _screen(payload, snapshot)
            opp.status = "SCREENED"
            opp.raw = {**(opp.raw or {}), "screening": screening}
            _event(session, opportunity_id=opp.id, event_type="SCREENED",
                   from_state="DISCOVERED", to_state="SCREENED", actor=actor,
                   actor_kind=actor_kind, detail=screening)
            created.append({"id": opp.id, "code": opp.code, "title": opp.title})
        else:
            merged += 1
    results = {"opportunities_created": len(created), "duplicates_merged": merged,
               "rejected": rejected, "created": created}
    finish_discovery_run(session, run, status="COMPLETE", results=results)
    return {"run": discovery_run_view(run), "results": results}


def user_intake(
    session: Session,
    payload: dict[str, Any],
    *,
    actor: str = "",
    actor_kind: str = "USER",
) -> dict[str, Any]:
    """Engine C: a researcher types a topic or pastes a call. Records intake, opportunity, candidate."""
    title = " ".join(str(payload.get("title") or "").split())
    if not title:
        raise IntakeError("topic title is required")
    run = start_discovery_run(
        session, intake_engine="C_USER_INITIATED",
        inputs={"title": title, "by": actor}, profile_version_id=None, actor=actor,
        actor_kind=actor_kind,
    )
    opp_payload = dict(payload)
    opp_payload.setdefault("opportunity_type", "RESEARCH_TOPIC")
    opp_payload.setdefault("source_kind", "user_initiated")
    opp_payload.setdefault("external_id", hashlib.sha1(
        f"{title.lower()}|{actor}".encode(), usedforsecurity=False).hexdigest()[:16])
    opp, created = register_opportunity(
        session, opp_payload, intake_engine="C_USER_INITIATED", actor=actor,
        actor_kind=actor_kind, discovery_run_id=run.id,
    )
    cand = create_candidate(
        session, opportunity_id=opp.id, title=title,
        problem_statement=str(payload.get("description") or payload.get("problem_statement") or ""),
        research_question=str(payload.get("research_question") or ""),
        jurisdiction=str(payload.get("jurisdiction") or ""),
        methodology_hint=str(payload.get("methodology") or payload.get("methodology_hint") or ""),
        origin="C_USER_INITIATED",
        provenance=[{"type": "user_intake", "actor": actor, "at": utc_now().isoformat()}],
        actor=actor,
    )
    record = models.IntakeRecord(
        intake_engine="C_USER_INITIATED", opportunity_id=opp.id, candidate_id=cand.id,
        title=title[:500], inputs={k: v for k, v in payload.items() if k != "actor"},
        state="RECORDED", actor=actor[:120], actor_kind=actor_kind,
    )
    session.add(record)
    session.flush()
    results = {"opportunity_id": opp.id, "candidate_id": cand.id, "duplicate_opportunity": not created}
    finish_discovery_run(session, run, status="COMPLETE", results=results)
    return {"run": discovery_run_view(run), "opportunity": opportunity_view(opp),
            "candidate": candidate_view(cand), "intake_id": record.id}


def attach_candidate_from_opportunity(
    session: Session,
    opportunity_id: int,
    *,
    profile_version: models.ResearchProfileVersion | None = None,
    actor: str = "",
    actor_kind: str = "USER",
    title: str = "",
) -> models.ResearchCandidate:
    opp = session.get(models.Opportunity, opportunity_id)
    if opp is None:
        raise IntakeError(f"opportunity {opportunity_id} does not exist")
    cand = create_candidate(
        session, opportunity_id=opp.id, title=(title or opp.title),
        problem_statement=opp.description, jurisdiction=opp.jurisdiction,
        origin=opp.intake_engine,
        profile_version_id=getattr(profile_version, "id", None),
        provenance=[{"type": "opportunity", "id": opp.id, "code": opp.code,
                     "intake_engine": opp.intake_engine}],
        actor=actor,
    )
    opp.status = "CANDIDATE"
    _event(session, opportunity_id=opp.id, candidate_id=cand.id,
           event_type="CANDIDATE_LINKED", from_state="SCREENED", to_state="CANDIDATE",
           actor=actor, actor_kind=actor_kind)
    return cand


def set_opportunity_state(session: Session, opportunity_id: int, state: str, *, actor: str,
                          actor_kind: str = "USER") -> models.Opportunity:
    opp = session.get(models.Opportunity, opportunity_id)
    if opp is None:
        raise IntakeError(f"opportunity {opportunity_id} does not exist")
    state = str(state).upper()
    if state not in OPPORTUNITY_STATES:
        raise IntakeError(f"state must be one of {', '.join(OPPORTUNITY_STATES)}")
    if state == "CONVERTED":
        raise HumanRequired("an opportunity becomes a project only through committing a candidate")
    previous = opp.status
    opp.status = state
    _event(session, opportunity_id=opp.id, event_type="STATE_CHANGED", from_state=previous,
           to_state=state, actor=actor, actor_kind=actor_kind)
    return opp


def commit_candidate_to_project(
    session: Session,
    candidate_id: int,
    *,
    actor: str,
    actor_kind: str,
    note: str = "",
    confirm_title: str = "",
    code: str = "",
) -> dict[str, Any]:
    """Human topic approval: create the project, pin a charter draft, record the decision.

    Refused for a machine actor and refused unless the candidate has a PASS qualification
    assessment or a prior human QUALIFY decision. The human repeats the candidate title as
    confirmation, mirroring the platform's other irreversible-in-spirit actions.
    """
    from legalresearch.services import projects as project_service

    _assert_human(actor, actor_kind)
    cand = session.get(models.ResearchCandidate, candidate_id)
    if cand is None:
        raise IntakeError(f"candidate {candidate_id} does not exist")
    if cand.created_project_id is not None:
        raise IntakeError(f"candidate {cand.candidate_code} is already committed to a project")
    if confirm_title and " ".join(confirm_title.split()).lower() != " ".join(cand.title.split()).lower():
        raise IntakeError("confirm_title must repeat the candidate title exactly")
    passed = session.scalar(
        select(models.QualificationAssessment.id).where(
            models.QualificationAssessment.candidate_id == cand.id,
            models.QualificationAssessment.outcome == "PASS")
    )
    qualified_by_human = session.scalar(
        select(models.QualificationDecision.id).where(
            models.QualificationDecision.candidate_id == cand.id,
            models.QualificationDecision.decision == "QUALIFY")
    )
    if not passed and not qualified_by_human:
        raise IntakeError(
            "candidate has no PASS qualification assessment or human QUALIFY decision; "
            "run qualification first")
    project = project_service.create_project(
        session, title=cand.title, code=code, research_problem=cand.problem_statement,
        jurisdiction=cand.jurisdiction or "India", keywords=[],
    )
    if hasattr(project, "budget_max_inr") and project.budget_max_inr is None:
        pass
    previous = cand.status
    cand.status = "APPROVED_FOR_PROJECT"
    cand.created_project_id = project.id
    session.add(models.QualificationDecision(
        candidate_id=cand.id, decision="COMMIT_TO_PROJECT", reason=note[:2000],
        decided_by=actor[:120], decided_by_kind="USER", created_project_id=project.id,
    ))
    if cand.opportunity_id:
        opp = session.get(models.Opportunity, cand.opportunity_id)
        if opp is not None:
            opp.status = "CONVERTED"
    _event(session, opportunity_id=cand.opportunity_id, candidate_id=cand.id,
           project_id=project.id, event_type="COMMITTED_TO_PROJECT", from_state=previous,
           to_state="APPROVED_FOR_PROJECT", actor=actor, actor_kind="USER",
           detail={"project_code": project.code, "project_id": project.id, "note": note[:500]})
    from legalresearch.research_control import service as control

    charter = control.ensure_charter(session, project.id, candidate=cand, actor=actor,
                                     actor_kind="USER")
    session.flush()
    return {"candidate": candidate_view(cand), "project": {"id": project.id, "code": project.code,
            "title": project.title}, "charter_version": charter.version, "approval": note[:500]}


# ------------------------------------------------- near-duplicates, merges, ageing
#
# LRAI-OPP-006. Two rules shape everything below. Identity is only ever an exact identifier, so a
# near-identical title, a shared organiser or a nearby deadline is *evidence for a human* and never
# a reason to fold a row on its own. And a fold is a reversible record rather than a delete: the
# register keeps every row it ever had, so an un-merge restores what was there without a backup,
# and a reader can still see that the same call was once offered twice.

_NEAR_TITLE_FLOOR = 0.60
_NEAR_DEADLINE_DAYS = 45
_NEAR_SCAN_CAP = 600
_OUTCOMES = ("distinct", "review_later")


def _host(url: Any) -> str:
    text = urlparse(str(url or "")).netloc.lower()
    return text[4:] if text.startswith("www.") else text


def _keys_by_opportunity(session: Session, ids: list[int]) -> dict[int, list[str]]:
    """`{"DOI:10.x/y", ...}` per row, so identity overlap is one query rather than N."""
    out: dict[int, list[str]] = {i: [] for i in ids}
    if not ids:
        return out
    for row in session.scalars(select(models.OpportunityDedupKey).where(
            models.OpportunityDedupKey.opportunity_id.in_(ids))):
        out.setdefault(row.opportunity_id, []).append(f"{row.key_type}:{row.key_value}")
    return out


def similarity_signals(a: models.Opportunity, b: models.Opportunity, *,
                       keys_a: list[str] | None = None,
                       keys_b: list[str] | None = None) -> dict[str, Any]:
    """Every reason two register rows might be the same call, split by how much it proves.

    `structural` is identity-adjacent: a shared identifier, the same organiser, the same host, or
    deadlines close enough to be one rolling deadline. `supporting` (title, type) explains a pair to
    a reader but cannot qualify it alone — two universities issue different calls under one name.
    """
    shared = sorted(set(keys_a or []) & set(keys_b or []))
    title = title_similarity(a.title, b.title)
    structural: list[str] = []
    if shared:
        structural.append("shared identifier " + ", ".join(shared))
    if a.organiser and b.organiser and normalise_title(a.organiser) == normalise_title(b.organiser):
        structural.append(f"same organiser {clean_ws(a.organiser)[:80]}")
    host_a, host_b = _host(a.canonical_url), _host(b.canonical_url)
    if host_a and host_a == host_b:
        structural.append(f"same host {host_a}")
    deadline_gap = None
    if a.deadline and b.deadline:
        deadline_gap = abs((a.deadline - b.deadline).days)
        if deadline_gap <= _NEAR_DEADLINE_DAYS:
            structural.append(f"deadlines {deadline_gap} days apart")
    supporting: list[str] = []
    if title >= _NEAR_TITLE_FLOOR:
        supporting.append(f"title similarity {title:.2f}")
    if a.opportunity_type == b.opportunity_type:
        supporting.append(f"same type {a.opportunity_type}")
    score = 1.0 if shared else round(min(
        1.0, 0.5 * title
        + (0.2 if any(s.startswith("same organiser") for s in structural) else 0.0)
        + (0.15 if any(s.startswith("same host") for s in structural) else 0.0)
        + (0.15 if any(s.startswith("deadlines") for s in structural) else 0.0)), 3)
    return {
        "a_id": a.id, "b_id": b.id, "a_code": a.code, "b_code": b.code,
        "a_title": truncate(a.title, 120), "b_title": truncate(b.title, 120),
        "a_status": a.status, "b_status": b.status,
        "score": score, "title_similarity": round(title, 3),
        "structural": structural, "supporting": supporting, "identical": bool(shared),
        "deadline_gap_days": deadline_gap,
        "pair_key": "|".join(sorted((a.code, b.code))),
        "qualifies": bool(shared) or (title >= _NEAR_TITLE_FLOOR and bool(structural))
                     or len(structural) >= 2,
    }


def near_duplicate_pairs(session: Session, *, limit: int = 100,
                         include_merged: bool = False) -> dict[str, Any]:
    """Pairs the register cannot decide about. Nothing here folds, archives or deletes a row."""
    rows = list(session.scalars(select(models.Opportunity).order_by(models.Opportunity.id)))
    total = len(rows)
    keys = _keys_by_opportunity(session, [r.id for r in rows])
    if not include_merged:
        rows = [r for r in rows if not (r.raw or {}).get("merged_into")]
    truncated = len(rows) > _NEAR_SCAN_CAP
    rows = rows[-_NEAR_SCAN_CAP:] if truncated else rows
    found: list[dict[str, Any]] = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            pair = similarity_signals(a, b, keys_a=keys.get(a.id, []), keys_b=keys.get(b.id, []))
            if pair["qualifies"]:
                found.append(pair)
    found.sort(key=lambda p: (-p["score"], p["pair_key"]))
    return {
        "pairs": found[:limit], "candidate_pairs": len(found),
        "rows_scanned": len(rows), "rows_in_register": total, "truncated": truncated,
        "rule": ("a title alone never qualifies a pair; at least one structural signal must agree, "
                 "or two structural signals must"),
    }


def _resolved_pairs(session: Session) -> set[str]:
    """Pairs a human has already judged. A resolution is permanent, so a re-scan cannot re-flag."""
    return {str((e.detail or {}).get("pair_key")) for e in session.scalars(
        select(models.OpportunityPipelineEvent).where(
            models.OpportunityPipelineEvent.event_type == "NEAR_DUPLICATE_RESOLVED"))}


def near_duplicate_queue(session: Session) -> list[dict[str, Any]]:
    """Open review flags: queued pairs with no later human resolution."""
    resolved = _resolved_pairs(session)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    events = session.scalars(select(models.OpportunityPipelineEvent).where(
        models.OpportunityPipelineEvent.event_type == "NEAR_DUPLICATE").order_by(
        models.OpportunityPipelineEvent.id))
    for ev in events:
        detail = ev.detail or {}
        key = str(detail.get("pair_key") or "")
        if not key or key in seen or key in resolved:
            continue
        seen.add(key)
        out.append({**detail, "flag_id": ev.id, "flagged_at": ev.created_at})
    return out


def refresh_near_duplicate_queue(session: Session, *, actor: str = "") -> dict[str, Any]:
    """Record the current near-duplicate pairs as review events, once per pair.

    The queue lives in ``OpportunityPipelineEvent`` because that table is already the register's
    append-only transition log, and the schema head is pinned — a near-duplicate table would be a
    17th migration for a fact about two rows that already exist.
    """
    scan = near_duplicate_pairs(session)
    open_keys = {p["pair_key"] for p in near_duplicate_queue(session)}
    resolved = _resolved_pairs(session)
    queued = 0
    for pair in scan["pairs"]:
        if pair["pair_key"] in open_keys or pair["pair_key"] in resolved:
            continue
        _event(session, opportunity_id=pair["a_id"], event_type="NEAR_DUPLICATE",
               from_state=pair["a_status"], to_state=pair["b_status"], actor=actor,
               actor_kind="SYSTEM", detail=pair)
        queued += 1
    session.flush()
    return {"queued": queued, "already_open": len(open_keys), "judged": len(resolved),
            "candidates": scan["candidate_pairs"], "queue": near_duplicate_queue(session)}


def resolve_near_duplicate(session: Session, *, pair_key: str, outcome: str, actor: str,
                           actor_kind: str = "USER", note: str = "") -> dict[str, Any]:
    """A human says a flagged pair is two different calls, or asks to look again later."""
    _assert_human(actor, actor_kind)
    outcome = str(outcome or "").strip().lower()
    if outcome not in _OUTCOMES:
        raise IntakeError(f"outcome must be one of {', '.join(_OUTCOMES)}")
    flag = next((p for p in near_duplicate_queue(session) if p["pair_key"] == pair_key), None)
    if flag is None:
        raise IntakeError(f"{pair_key} is not an open near-duplicate flag")
    _event(session, opportunity_id=flag.get("a_id"), event_type="NEAR_DUPLICATE_RESOLVED",
           actor=actor, actor_kind=actor_kind,
           detail={"pair_key": pair_key, "outcome": outcome, "note": note[:500],
                   "signals": flag.get("structural", []) + flag.get("supporting", [])})
    session.flush()
    return {"pair_key": pair_key, "outcome": outcome, "open_flags": len(near_duplicate_queue(session))}


def _snapshot(session: Session, opp: models.Opportunity) -> dict[str, Any]:
    """Everything a merge would otherwise lose, which is what makes an un-merge possible."""
    sources = session.scalars(select(models.OpportunitySource).where(
        models.OpportunitySource.opportunity_id == opp.id))
    return {
        "id": opp.id, "code": opp.code, "title": opp.title, "description": opp.description,
        "opportunity_type": opp.opportunity_type, "intake_engine": opp.intake_engine,
        "jurisdiction": opp.jurisdiction, "discipline": opp.discipline,
        "organiser": opp.organiser, "deadline": opp.deadline.isoformat() if opp.deadline else None,
        "canonical_url": opp.canonical_url, "status": opp.status, "notes": opp.notes,
        "created_by": opp.created_by, "created_by_kind": opp.created_by_kind,
        "is_sample_data": opp.is_sample_data,
        "raw": {k: v for k, v in (opp.raw or {}).items() if k != "merged_into"},
        "sources": [{"source_kind": s.source_kind, "external_id": s.external_id, "url": s.url,
                     "payload_hash": s.payload_hash, "retrieved_at": iso(s.retrieved_at)}
                    for s in sources],
        "dedup_keys": [f"{k.key_type}:{k.key_value}" for k in session.scalars(
            select(models.OpportunityDedupKey).where(
                models.OpportunityDedupKey.opportunity_id == opp.id))],
    }


def merge_opportunities(session: Session, keep_id: int, drop_id: int, *, actor: str,
                        actor_kind: str = "USER", reason: str = "") -> dict[str, Any]:
    """Fold one register row into another on a human's judgement, reversibly.

    The dropped row is never deleted: it keeps its own history and gains a ``merged_into`` marker,
    while the keeper carries the snapshot needed to undo the fold. Refusing a machine actor is the
    point — a scorer that guesses two calls are one must not be able to collapse the register.
    """
    _assert_human(actor, actor_kind)
    keep = session.get(models.Opportunity, keep_id)
    drop = session.get(models.Opportunity, drop_id)
    if keep is None or drop is None:
        raise IntakeError("both opportunities must exist")
    if keep.id == drop.id:
        raise IntakeError("cannot merge a row into itself")
    for row in (keep, drop):
        marker = (row.raw or {}).get("merged_into") or {}
        if marker:
            raise IntakeError(f"{row.code} is already merged into {marker.get('code')}; unmerge first")
    pair = similarity_signals(
        keep, drop,
        keys_a=[f"{k.key_type}:{k.key_value}" for k in session.scalars(
            select(models.OpportunityDedupKey).where(
                models.OpportunityDedupKey.opportunity_id == keep.id))],
        keys_b=[f"{k.key_type}:{k.key_value}" for k in session.scalars(
            select(models.OpportunityDedupKey).where(
                models.OpportunityDedupKey.opportunity_id == drop.id))])
    if not pair["qualifies"] and not str(reason or "").strip():
        raise IntakeError("these rows share no identifier, organiser, host or nearby deadline: "
                          "give a reason before folding them")
    merge_id = uuid.uuid4().hex[:12]
    snapshot = _snapshot(session, drop)
    keep_keys = {f"{k.key_type}:{k.key_value}" for k in session.scalars(
        select(models.OpportunityDedupKey).where(
            models.OpportunityDedupKey.opportunity_id == keep.id))}
    moved: list[str] = []
    already: list[str] = []
    for key in snapshot["dedup_keys"]:
        key_type, _sep, key_value = key.partition(":")
        if key in keep_keys:
            already.append(key)
            continue
        row = session.scalar(select(models.OpportunityDedupKey).where(
            models.OpportunityDedupKey.key_type == key_type,
            models.OpportunityDedupKey.key_value == key_value))
        if row is not None:
            row.opportunity_id = keep.id
            moved.append(key)
    moment = iso(utc_now())
    record = {"merge_id": merge_id, "at": moment, "actor": actor[:120], "actor_kind": actor_kind,
              "reason": str(reason or "")[:500], "signals": pair, "dropped": snapshot,
              "moved_keys": moved, "already_on_keeper": already}
    keep.raw = {**(keep.raw or {}), "merges": [*(keep.raw or {}).get("merges", []), record]}
    drop.raw = {**(drop.raw or {}), "merged_into": {
        "code": keep.code, "id": keep.id, "merge_id": merge_id, "at": moment,
        "actor": actor[:120], "reason": str(reason or "")[:500]}}
    _event(session, opportunity_id=keep.id, event_type="MERGED", from_state=keep.status,
           to_state=keep.status, actor=actor, actor_kind=actor_kind,
           detail={"merge_id": merge_id, "dropped": drop.code, "moved_keys": moved,
                   "already_on_keeper": already, "reversible": True})
    _event(session, opportunity_id=drop.id, event_type="MERGED", from_state=drop.status,
           to_state=drop.status, actor=actor, actor_kind=actor_kind,
           detail={"merge_id": merge_id, "into": keep.code, "reversible": True})
    if any(p["pair_key"] == pair["pair_key"] for p in near_duplicate_queue(session)):
        _event(session, opportunity_id=keep.id, event_type="NEAR_DUPLICATE_RESOLVED",
               actor=actor, actor_kind=actor_kind,
               detail={"pair_key": pair["pair_key"], "outcome": "merged", "note": reason[:500]})
    session.flush()
    return {"merge_id": merge_id, "kept": keep.code, "dropped": drop.code, "moved_keys": moved,
            "already_on_keeper": already, "reversible": True}


def unmerge_opportunities(session: Session, keep_id: int, merge_id: str, *, actor: str,
                          actor_kind: str = "USER", reason: str = "") -> dict[str, Any]:
    """Undo a recorded merge: the keys go back, the marker clears, the fold stays in the history."""
    _assert_human(actor, actor_kind)
    keep = session.get(models.Opportunity, keep_id)
    if keep is None:
        raise IntakeError(f"opportunity {keep_id} does not exist")
    merges = list((keep.raw or {}).get("merges") or [])
    record = next((m for m in merges if m.get("merge_id") == merge_id), None)
    if record is None:
        raise IntakeError(f"no merge {merge_id} is recorded on {keep.code}")
    snapshot = record.get("dropped") or {}
    drop = session.get(models.Opportunity, snapshot.get("id") or 0) if snapshot.get("id") else None
    if drop is None:
        drop = session.scalar(select(models.Opportunity).where(
            models.Opportunity.code == snapshot.get("code")))
    if drop is None:
        raise IntakeError(f"the row folded into {keep.code} ({snapshot.get('code')}) is gone; "
                          "its identifiers cannot be restored")
    restored: list[str] = []
    for key in record.get("moved_keys") or []:
        key_type, _sep, key_value = key.partition(":")
        row = session.scalar(select(models.OpportunityDedupKey).where(
            models.OpportunityDedupKey.key_type == key_type,
            models.OpportunityDedupKey.key_value == key_value,
            models.OpportunityDedupKey.opportunity_id == keep.id))
        if row is not None:
            row.opportunity_id = drop.id
            restored.append(key)
    marker = (drop.raw or {}).get("merged_into") or {}
    if marker and marker.get("merge_id") == merge_id:
        drop.raw = {k: v for k, v in (drop.raw or {}).items() if k != "merged_into"}
    keep.raw = {**(keep.raw or {}),
                "merges": [m for m in merges if m.get("merge_id") != merge_id],
                "unmerged": [*(keep.raw or {}).get("unmerged", []),
                             {**{k: v for k, v in record.items() if k != "dropped"},
                              "dropped": drop.code, "undone_at": iso(utc_now()),
                              "undone_by": actor[:120], "reason": str(reason or "")[:500],
                              "restored_keys": restored}]}
    _event(session, opportunity_id=keep.id, event_type="UNMERGED", from_state=keep.status,
           to_state=keep.status, actor=actor, actor_kind=actor_kind,
           detail={"merge_id": merge_id, "restored": drop.code, "restored_keys": restored})
    _event(session, opportunity_id=drop.id, event_type="UNMERGED", from_state=drop.status,
           to_state=drop.status, actor=actor, actor_kind=actor_kind,
           detail={"merge_id": merge_id, "out_of": keep.code, "restored_keys": restored})
    session.flush()
    return {"merge_id": merge_id, "restored": drop.code, "restored_keys": restored,
            "remaining_merges": len((keep.raw or {}).get("merges") or [])}


def supersede_opportunity(session: Session, old_id: int, new_id: int, *, actor: str,
                          actor_kind: str = "USER", reason: str = "") -> dict[str, Any]:
    """Point a stale call at the row that replaced it. The old row keeps its status and history."""
    _assert_human(actor, actor_kind)
    old = session.get(models.Opportunity, old_id)
    new = session.get(models.Opportunity, new_id)
    if old is None or new is None:
        raise IntakeError("both opportunities must exist")
    if old.id == new.id:
        raise IntakeError("a row cannot supersede itself")
    if (old.raw or {}).get("superseded_by"):
        raise IntakeError(f"{old.code} is already superseded by "
                          f"{(old.raw or {}).get('superseded_by', {}).get('code')}")
    moment = iso(utc_now())
    old.raw = {**(old.raw or {}), "superseded_by": {
        "code": new.code, "id": new.id, "at": moment, "actor": actor[:120],
        "reason": str(reason or "")[:500]}}
    new.raw = {**(new.raw or {}), "supersedes": {
        "code": old.code, "id": old.id, "at": moment, "actor": actor[:120]}}
    _event(session, opportunity_id=old.id, event_type="SUPERSEDED", from_state=old.status,
           to_state=old.status, actor=actor, actor_kind=actor_kind,
           detail={"by": new.code, "reason": str(reason or "")[:500]})
    _event(session, opportunity_id=new.id, event_type="SUPERSEDES", from_state="",
           to_state=new.status, actor=actor, actor_kind=actor_kind, detail={"of": old.code})
    session.flush()
    return {"superseded": old.code, "by": new.code, "old_status": old.status}


def lifecycle(opp: models.Opportunity, *, now: datetime | None = None) -> dict[str, Any]:
    """What the register knows about a row's clock, derived at read time and never stored.

    Expiry is a property of the deadline, not a status the operator has to remember to set, so an
    old CFP still reads as expired after a crash that loses the process that would have said so.
    ``created_at`` comes back from SQLite without a tzinfo; comparing it against ``utc_now`` without
    normalising first raises, so both sides are made aware here.
    """
    moment = now or utc_now()
    raw = opp.raw or {}
    merged = raw.get("merged_into") or {}
    supersedes = raw.get("superseded_by") or {}
    days_to_deadline = None
    if opp.deadline is not None:
        days_to_deadline = (opp.deadline - moment.date()).days
    age_days = None
    if opp.created_at is not None:
        created = opp.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age_days = max(0, (moment - created).days)
    closed = opp.status in ("CONVERTED", "REJECTED", "ARCHIVED")
    reasons = []
    if merged:
        reasons.append(f"merged into {merged.get('code')}")
    if supersedes:
        reasons.append(f"superseded by {supersedes.get('code')}")
    if days_to_deadline is not None and days_to_deadline < 0:
        reasons.append(f"deadline passed {-days_to_deadline} days ago")
    if closed:
        reasons.append(f"status is {opp.status}")
    return {
        "deadline": opp.deadline.isoformat() if opp.deadline else None,
        "days_to_deadline": days_to_deadline,
        "expired": bool(days_to_deadline is not None and days_to_deadline < 0),
        "age_days": age_days,
        "merged_into": str(merged.get("code") or ""),
        "merge_count": len(raw.get("merges") or []),
        "unmerge_count": len(raw.get("unmerged") or []),
        "superseded_by": str(supersedes.get("code") or ""),
        "supersedes": str((raw.get("supersedes") or {}).get("code") or ""),
        "actionable": not reasons,
        "why_not_actionable": "; ".join(reasons),
    }


# --------------------------------------------------------------------------- views


def opportunity_view(opp: models.Opportunity, *, sources: list[models.OpportunitySource] | None = None) -> dict[str, Any]:
    return {
        "id": opp.id, "code": opp.code, "title": opp.title, "description": opp.description,
        "opportunity_type": opp.opportunity_type, "intake_engine": opp.intake_engine,
        "jurisdiction": opp.jurisdiction, "discipline": opp.discipline, "organiser": opp.organiser,
        "deadline": opp.deadline.isoformat() if opp.deadline else None,
        "canonical_url": opp.canonical_url, "status": opp.status,
        "discovery_run_id": opp.discovery_run_id, "profile_version_id": opp.profile_version_id,
        "screening": (opp.raw or {}).get("screening"),
        "lifecycle": lifecycle(opp),
        "merges": [
            {"merge_id": m.get("merge_id"), "at": m.get("at"), "dropped": (m.get("dropped") or {}).get("code"),
             "actor": m.get("actor"), "reason": m.get("reason")}
            for m in ((opp.raw or {}).get("merges") or [])
        ],
        "unmerged": [
            {"merge_id": m.get("merge_id"), "dropped": m.get("dropped"), "undone_by": m.get("undone_by")}
            for m in ((opp.raw or {}).get("unmerged") or [])
        ],
        "notes": opp.notes, "created_by": opp.created_by, "created_at": opp.created_at,
        "is_sample_data": opp.is_sample_data,
        "sources": [
            {"id": s.id, "source_kind": s.source_kind, "external_id": s.external_id,
             "url": s.url, "retrieved_at": s.retrieved_at}
            for s in (sources or [])
        ],
    }


def candidate_view(cand: models.ResearchCandidate) -> dict[str, Any]:
    return {
        "id": cand.id, "candidate_code": cand.candidate_code,
        "opportunity_id": cand.opportunity_id, "profile_version_id": cand.profile_version_id,
        "discovery_run_id": cand.discovery_run_id, "title": cand.title,
        "problem_statement": cand.problem_statement, "research_question": cand.research_question,
        "jurisdiction": cand.jurisdiction, "methodology_hint": cand.methodology_hint,
        "origin": cand.origin, "status": cand.status, "provenance": cand.provenance,
        "created_project_id": cand.created_project_id, "created_by": cand.created_by,
        "created_at": cand.created_at, "is_sample_data": cand.is_sample_data,
    }


def discovery_run_view(run: models.DiscoveryRun) -> dict[str, Any]:
    return {
        "id": run.id, "run_code": run.run_code, "intake_engine": run.intake_engine,
        "status": run.status, "profile_version_id": run.profile_version_id,
        "inputs": run.inputs, "stages": run.stages, "results": run.results,
        "error": run.error, "started_at": run.started_at, "finished_at": run.finished_at,
        "heartbeat_at": run.heartbeat_at, "created_by": run.created_by,
    }


def pipeline_event_view(ev: models.OpportunityPipelineEvent) -> dict[str, Any]:
    return {"id": ev.id, "opportunity_id": ev.opportunity_id, "candidate_id": ev.candidate_id,
            "project_id": ev.project_id, "event_type": ev.event_type,
            "from_state": ev.from_state, "to_state": ev.to_state, "actor": ev.actor,
            "actor_kind": ev.actor_kind, "detail": ev.detail, "created_at": ev.created_at}
