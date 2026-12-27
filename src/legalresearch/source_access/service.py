"""SARRE persistence: access cases, six-dimension rights profiles, waterfall attempts, enforcement."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.source_access import sarrie


class AccessError(ValueError):
    pass


def create_case(
    session: Session,
    payload: dict[str, Any],
    *,
    project_id: int | None = None,
    actor: str = "",
    actor_kind: str = "",
) -> models.SourceAccessCase:
    title = " ".join(str(payload.get("title") or "").split())
    if not title:
        raise AccessError("a source access case needs a title")
    importance = str(payload.get("importance") or "CONTEXTUAL").upper()
    if importance not in sarrie.IMPORTANCE_LEVELS:
        raise AccessError(f"importance must be one of {', '.join(sarrie.IMPORTANCE_LEVELS)}")
    count = len(session.scalars(select(models.SourceAccessCase.id)).all())
    case = models.SourceAccessCase(
        case_code=f"SAC-{count + 1:04d}",
        project_id=project_id,
        title=title[:500],
        identifier=str(payload.get("identifier") or "").strip()[:256],
        importance=importance,
        status="ACCESS_PENDING",
        needed_for=str(payload.get("needed_for") or ""),
        notes=str(payload.get("notes") or ""),
        created_by=actor[:120],
    )
    session.add(case)
    session.flush()
    # Every case starts with UNKNOWN rights unless the caller explicitly supplies evidenced ones.
    rights = sarrie.unknown_rights(case.id)
    version_kind = "METADATA"
    license_name = str(payload.get("license_name") or payload.get("license") or "")
    license_url = str(payload.get("license_url") or "")
    if payload.get("rights"):
        rights["rights"] = sarrie.validate_rights(payload["rights"])
        rights["rights_basis"] = dict(payload.get("rights_basis") or {})
    elif license_name:
        derived = sarrie.rights_from_license(license_name)
        if derived:
            rights["rights"] = derived["rights"]
            rights["rights_basis"] = derived["rights_basis"]
    if payload.get("version_kind"):
        version_kind = str(payload["version_kind"]).upper()
        if version_kind not in sarrie.SOURCE_VERSION_KINDS:
            raise AccessError(f"version_kind must be one of {', '.join(sarrie.SOURCE_VERSION_KINDS)}")
    if payload.get("quotation_policy"):
        policy = dict(payload["quotation_policy"])
        state = str(policy.get("short_quotation", "UNKNOWN")).upper()
        if state not in sarrie.RIGHTS_STATES:
            raise AccessError(f"quotation short_quotation must be one of {', '.join(sarrie.RIGHTS_STATES)}")
        policy["short_quotation"] = state
        rights["quotation_policy"] = policy
    evidenced = bool(payload.get("rights")) or bool(license_name)
    session.add(models.SourceRightsProfile(
        source_access_case_id=case.id,
        identifier=case.identifier,
        version_kind=version_kind,
        rights=rights["rights"],
        rights_basis=rights["rights_basis"],
        quotation_policy=rights["quotation_policy"],
        license_name=license_name[:160],
        license_url=license_url[:1024],
        terms_url=str(payload.get("terms_url") or "")[:1024],
        # An all-UNKNOWN row is the system's default, not anyone's assertion; it stays unattributed so
        # that a later reader cannot mistake "opened a case" for "decided the rights".
        verified_by=actor[:120] if evidenced else "",
        verified_by_kind=str(actor_kind or "").strip().upper()[:16] if evidenced else "",
        verified_at=utc_now() if evidenced else None,
        notes=str(payload.get("rights_notes") or ""),
    ))
    session.flush()
    from legalresearch.source_access import lifecycle
    lifecycle.invalidate_for_case(session, case)
    return case


def latest_rights(
    session: Session,
    case_id: int,
    *,
    version_kind: str | None = None,
    prefer_fulltext: bool = True,
) -> models.SourceRightsProfile | None:
    q = select(models.SourceRightsProfile).where(
        models.SourceRightsProfile.source_access_case_id == case_id)
    if version_kind:
        q = q.where(models.SourceRightsProfile.version_kind == version_kind.upper())
    rows = session.scalars(q.order_by(models.SourceRightsProfile.id.desc())).all()
    if not rows:
        return None
    if prefer_fulltext and not version_kind:
        # Abstract/metadata rights never stand in for the full-text version's rights.
        for row in rows:
            if row.version_kind not in ("METADATA", "ABSTRACT"):
                return row
    return rows[0]


def record_rights(
    session: Session,
    case_id: int,
    payload: dict[str, Any],
    *,
    actor: str = "",
    actor_kind: str = "",
) -> models.SourceRightsProfile:
    """Assert the six rights dimensions for one version kind, and say who asserted them.

    ``verified_by_kind`` keeps the distinction the charter asks a rights record to carry: an entry made
    under a machine-shaped name is stored as ``AGENT``, never as ``USER``, because
    :func:`legalresearch.api.deps.actor_identity` decides the kind and a rights profile must not be able
    to launder an automation into a human judgement.
    """
    case = session.get(models.SourceAccessCase, case_id)
    if case is None:
        raise AccessError(f"source access case {case_id} does not exist")
    version_kind = str(payload.get("version_kind") or "VERSION_OF_RECORD").upper()
    if version_kind not in sarrie.SOURCE_VERSION_KINDS:
        raise AccessError(f"version_kind must be one of {', '.join(sarrie.SOURCE_VERSION_KINDS)}")
    base = sarrie.unknown_rights(case.id)
    merged = dict(payload.get("rights") or {})
    if payload.get("license_name") and not merged:
        derived = sarrie.rights_from_license(str(payload["license_name"]))
        if derived:
            merged = derived["rights"]
    for key in merged:
        if key not in sarrie.RIGHTS_DIMENSIONS:
            raise AccessError(f"unknown rights dimension {key!r}")
    rights = sarrie.validate_rights({**base["rights"], **merged})
    policy = {**base["quotation_policy"], **dict(payload.get("quotation_policy") or {})}
    policy["short_quotation"] = str(policy.get("short_quotation", "UNKNOWN")).upper()
    if policy["short_quotation"] not in sarrie.RIGHTS_STATES:
        raise AccessError("quotation short_quotation has an unknown state")
    name = str(actor or "").strip()
    kind = str(actor_kind or "").strip().upper()[:16]
    row = models.SourceRightsProfile(
        source_access_case_id=case.id,
        identifier=case.identifier,
        version_kind=version_kind,
        rights=rights,
        rights_basis={d: str((payload.get("rights_basis") or {}).get(d, ""))[:500]
                      for d in sarrie.RIGHTS_DIMENSIONS},
        quotation_policy=policy,
        license_name=str(payload.get("license_name") or "")[:160],
        license_url=str(payload.get("license_url") or "")[:1024],
        terms_url=str(payload.get("terms_url") or "")[:1024],
        verified_by=name[:120],
        verified_by_kind=(kind if name else "")[:16],
        verified_at=utc_now() if name else None,
        notes=str(payload.get("notes") or ""),
    )
    session.add(row)
    session.flush()
    from legalresearch.source_access import lifecycle
    lifecycle.invalidate_for_case(session, case)
    return row


def enforce_case_action(
    session: Session, case_id: int, action: str, *, version_kind: str | None = None
) -> dict[str, Any]:
    """Enforcement point other engines call before consuming a source's text."""
    case = session.get(models.SourceAccessCase, case_id)
    if case is None:
        raise sarrie.RightsRefused(action, sarrie.ACTION_DIMENSION.get(action, "?"), "UNKNOWN",
                                   f"source access case {case_id} does not exist")
    if case.status in ("RETRACTED_OR_WITHDRAWN", "RESTRICTED_ACCESS", "NOT_LOCATED"):
        if action not in ("read_metadata", "view_abstract"):
            raise sarrie.RightsRefused(
                action, sarrie.ACTION_DIMENSION.get(action, "?"), "NOT_ALLOWED",
                f"source status is {case.status}; only metadata and abstract reading remain")
    profile = latest_rights(session, case.id, version_kind=version_kind)
    rights = profile.rights if profile is not None else sarrie.unknown_rights(case.id)["rights"]
    result = sarrie.check(rights, action)
    if not result["allowed"]:
        raise sarrie.RightsRefused(action, result["dimension"], result["state"], result["reason"])
    return result


def record_attempt(
    session: Session,
    case_id: int,
    payload: dict[str, Any],
    *,
    actor: str = "",
) -> dict[str, Any]:
    """Record one waterfall step and move the case status honestly."""
    case = session.get(models.SourceAccessCase, case_id)
    if case is None:
        raise AccessError(f"source access case {case_id} does not exist")
    step = int(payload.get("step") or case.waterfall_step + 1)
    if step not in sarrie.WATERFALL_BY_STEP:
        raise AccessError("waterfall step must be 1..10")
    row_def = sarrie.WATERFALL_BY_STEP[step]
    method = str(payload.get("method") or row_def["method"]).upper()
    if method not in {r["method"] for r in sarrie.WATERFALL}:
        raise AccessError(f"unknown access method {method!r}")
    techniques = list(payload.get("techniques") or [])
    try:
        sarrie.assert_lawful_method(method, techniques)
    except sarrie.RightsRefused as exc:
        # A forbidden technique is recorded as a policy refusal, never executed.
        attempt = models.AccessAttempt(
            source_access_case_id=case.id, step=step, method=method,
            target_host=str(payload.get("target_host") or "")[:200],
            outcome="SKIPPED_POLICY", detail={"refused": exc.reason,
                                              "techniques": techniques},
            attempted_by=actor[:120],
        )
        session.add(attempt)
        session.flush()
        return {"attempt": attempt_view(attempt), "refused": True, "reason": exc.reason,
                "case_status": case.status}
    outcome = str(payload.get("outcome") or "NOT_AVAILABLE").upper()
    if outcome not in ("SUCCESS", "NOT_AVAILABLE", "RESTRICTED", "RATE_LIMITED", "BLOCKED_ROBOTS",
                       "BLOCKED_LOGIN", "BLOCKED_CAPTCHA", "BLOCKED_WAF", "ERROR", "SKIPPED_POLICY"):
        raise AccessError("unknown access attempt outcome")
    if outcome == "SUCCESS" and method in ("INSTITUTIONAL_OR_LICENSED", "USER_UPLOAD",
                                           "INTERLIBRARY_OR_AUTHOR_REQUEST"):
        # These routes are user-mediated: the platform records the person's report, it does not
        # log in on their behalf.
        if not str(actor or "").strip():
            raise AccessError("a user-mediated access success must name the person reporting it")
    next_state = sarrie.status_after_attempt(step, outcome, current=case.status)
    attempt = models.AccessAttempt(
        source_access_case_id=case.id, step=step, method=method,
        target_host=str(payload.get("target_host") or "")[:200],
        outcome=outcome, http_status=payload.get("http_status"),
        detail={k: v for k, v in payload.items()
                if k not in ("step", "method", "outcome", "target_host", "http_status",
                             "techniques")},
        attempted_by=actor[:120], attempted_at=utc_now(),
    )
    session.add(attempt)
    case.waterfall_step = max(case.waterfall_step, step)
    log = list(case.waterfall_log or [])
    log.append({"step": step, "method": method, "outcome": outcome,
                "status_after": next_state["status"], "at": attempt.attempted_at.isoformat()})
    case.waterfall_log = log
    case.status = next_state["status"]
    session.flush()
    from legalresearch.source_access import lifecycle
    invalidation = lifecycle.invalidate_for_case(session, case)
    return {"attempt": attempt_view(attempt), "refused": False, "case_status": case.status,
            "invalidation": invalidation,
            "fulltext_obtained": next_state["fulltext_obtained"],
            "next_step": next_state.get("next_step")}


def attempt_view(row: models.AccessAttempt) -> dict[str, Any]:
    return {"id": row.id, "source_access_case_id": row.source_access_case_id, "step": row.step,
            "method": row.method, "target_host": row.target_host, "outcome": row.outcome,
            "http_status": row.http_status, "detail": row.detail,
            "attempted_by": row.attempted_by, "attempted_at": row.attempted_at}


def rights_view(row: models.SourceRightsProfile) -> dict[str, Any]:
    return {"id": row.id, "source_access_case_id": row.source_access_case_id,
            "identifier": row.identifier, "version_kind": row.version_kind,
            "rights": row.rights, "rights_basis": row.rights_basis,
            "quotation_policy": row.quotation_policy, "license_name": row.license_name,
            "license_url": row.license_url, "terms_url": row.terms_url,
            "verified_by": row.verified_by, "verified_by_kind": row.verified_by_kind,
            "verified_at": row.verified_at, "notes": row.notes,
            "created_at": row.created_at}


def case_view(session: Session, case: models.SourceAccessCase) -> dict[str, Any]:
    profiles = session.scalars(select(models.SourceRightsProfile).where(
        models.SourceRightsProfile.source_access_case_id == case.id)
        .order_by(models.SourceRightsProfile.version_kind, models.SourceRightsProfile.id)).all()
    attempts = session.scalars(select(models.AccessAttempt).where(
        models.AccessAttempt.source_access_case_id == case.id)
        .order_by(models.AccessAttempt.id)).all()
    latest = latest_rights(session, case.id)
    rights = latest.rights if latest is not None else sarrie.unknown_rights(case.id)["rights"]
    return {
        "id": case.id, "case_code": case.case_code, "project_id": case.project_id,
        "title": case.title, "identifier": case.identifier, "importance": case.importance,
        "status": case.status, "needed_for": case.needed_for,
        "waterfall_step": case.waterfall_step, "waterfall_log": case.waterfall_log,
        "rights": rights, "effective_version_kind": latest.version_kind if latest else None,
        "rights_profiles": [rights_view(p) for p in profiles],
        "attempts": [attempt_view(a) for a in attempts],
        "actions": {action: sarrie.check(rights, action) for action in sarrie.ACTION_DIMENSION},
        "notes": case.notes, "created_by": case.created_by, "created_at": case.created_at,
        "capabilities": {"extract": sarrie.check(rights, "extract_text")["allowed"],
                         "llm": sarrie.check(rights, "llm_processing")["allowed"],
                         "tdm": sarrie.check(rights, "tdm_analysis")["allowed"],
                         "export": sarrie.check(rights, "export_document")["allowed"],
                         "retain": sarrie.check(rights, "retain_copy")["allowed"]},
    }
