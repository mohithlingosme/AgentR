"""Research Intelligence: explicit feedback capture and human-approved preference learning.

The loop is deliberately narrow and auditable:

1. A researcher records an *explicit* signal (PREFER / AVOID / NEUTRAL) about a topic, venue,
   protocol field or claim. Nothing is inferred from browsing or timing.
2. ``derive_suggestions`` turns repeated signals into deterministic, bounded proposals — for
   example "raise Artificial intelligence and technology law weight from 9.0 to 9.5 after four
   PREFER signals". A suggestion is stored as PROPOSED. It does not touch the profile, the
   topic rubric or the venue weights.
3. Only a named human (``actor_kind == "USER"``) can apply or dismiss a proposal. Applying calls
   ``profile_service.save``, which increments the profile version and writes a history entry.
   The frozen scoring weights never change through this module.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.services import profile as profile_service
from legalresearch.services.projects import audit

SIGNALS = ("PREFER", "AVOID", "NEUTRAL")
TARGET_TYPES = (
    "topic_candidate", "journal", "protocol_field", "claim", "manuscript_section", "other",
)
MIN_SAMPLES = 3
MAX_STEP = 0.5


def _normalise_signal(value: Any) -> str:
    text = str(value or "").strip().upper()
    if text not in SIGNALS:
        raise ValueError(f"signal must be one of {', '.join(SIGNALS)}")
    return text


def event_row(row: models.FeedbackEvent) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "target_label": row.target_label,
        "signal": row.signal,
        "reason_code": row.reason_code,
        "note": row.note,
        "area_key": row.area_key,
        "actor": row.actor,
        "actor_kind": row.actor_kind,
        "profile_version": int(row.profile_version or 0),
        "rubric_version": row.rubric_version,
        "snapshot": dict(row.snapshot or {}),
        "occurred_at": row.occurred_at.isoformat() if row.occurred_at else "",
    }


def _profile_version(session: Session) -> int:
    return int(profile_service.stored_profile(session).get("version") or 0)


def record(
    session: Session,
    *,
    signal: str,
    target_type: str,
    target_id: str = "",
    target_label: str = "",
    reason_code: str = "",
    note: str = "",
    area_key: str = "",
    project_id: int | None = None,
    actor: str = "",
    actor_kind: str = "AGENT",
    snapshot: dict | None = None,
) -> models.FeedbackEvent:
    """Store one explicit signal. Never edits the profile or any score."""
    signal = _normalise_signal(signal)
    target_type = str(target_type or "other").strip().lower()
    if target_type not in TARGET_TYPES:
        raise ValueError(f"target_type must be one of {', '.join(TARGET_TYPES)}")
    from legalresearch.services import governance

    row = models.FeedbackEvent(
        project_id=project_id,
        target_type=target_type,
        target_id=str(target_id or "")[:64],
        target_label=" ".join(str(target_label or "").split())[:256],
        signal=signal,
        reason_code=str(reason_code or "").strip()[:48],
        note=str(note or "")[:2000],
        area_key=str(area_key or "").strip()[:64],
        actor=str(actor or "")[:120],
        actor_kind=str(actor_kind or "AGENT").upper()[:16],
        profile_version=_profile_version(session),
        rubric_version=governance.policy_version(),
        snapshot=dict(snapshot or {}),
    )
    session.add(row)
    session.flush()
    audit(session, project_id, "feedback.recorded", "feedback_event", row.id,
          after={"signal": signal, "target_type": target_type, "target_id": row.target_id,
                 "area_key": row.area_key},
          actor=actor or "unknown", actor_kind=row.actor_kind)
    return row


def list_events(
    session: Session, *, project_id: int | None = None, limit: int = 200
) -> list[models.FeedbackEvent]:
    stmt = select(models.FeedbackEvent).order_by(models.FeedbackEvent.id.desc())
    if project_id is not None:
        stmt = stmt.where(models.FeedbackEvent.project_id == project_id)
    return list(session.scalars(stmt.limit(max(1, min(1000, limit)))).all())


def _fingerprint(kind: str, area_key: str, proposed: dict) -> str:
    blob = json.dumps({"kind": kind, "area_key": area_key, "proposed": proposed},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def _event_area_key(row: models.FeedbackEvent, areas: list[dict]) -> str:
    if row.area_key:
        return row.area_key
    haystack = f"{row.target_label} {row.note}".lower()
    for area in areas:
        tokens = [area.get("name", "")] + list(area.get("sub_interests") or [])
        if any(token and token.lower() in haystack for token in tokens):
            return str(area.get("key") or "")
    return ""


def change_row(row: models.PreferenceChange) -> dict:
    return {
        "id": row.id,
        "fingerprint": row.fingerprint,
        "project_id": row.project_id,
        "kind": row.kind,
        "area_key": row.area_key,
        "area_name": row.area_name,
        "current_value": dict(row.current_value or {}),
        "proposed_value": dict(row.proposed_value or {}),
        "rationale": row.rationale,
        "sample_size": int(row.sample_size or 0),
        "source_event_ids": list(row.source_event_ids or []),
        "status": row.status,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at.isoformat() if row.decided_at else "",
        "decision_note": row.decision_note,
        "applied_profile_version": int(row.applied_profile_version or 0),
        "applied_snapshot": dict(row.applied_snapshot or {}),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


def derive_suggestions(
    session: Session, *, project_id: int | None = None, persist: bool = True
) -> list[models.PreferenceChange]:
    """Deterministic proposals from explicit feedback. Never applies them."""
    profile = profile_service.stored_profile(session)
    areas = list(profile.get("research_areas") or [])
    avoid = [str(a).lower() for a in (profile.get("avoid_areas") or [])]
    by_area = {str(a.get("key") or ""): a for a in areas}
    events = list(session.scalars(
        select(models.FeedbackEvent).where(models.FeedbackEvent.signal != "NEUTRAL")
        .order_by(models.FeedbackEvent.id)
    ).all())
    grouped: dict[str, list[models.FeedbackEvent]] = {}
    for event in events:
        if project_id is not None and event.project_id not in (None, project_id):
            continue
        key = _event_area_key(event, areas)
        if key and key in by_area:
            grouped.setdefault(key, []).append(event)
        elif not key and event.signal == "AVOID" and event.target_label:
            candidate = " ".join(event.target_label.split())[:120]
            grouped.setdefault(f"avoid:{candidate.lower()}", []).append(event)

    out: list[models.PreferenceChange] = []
    for key, group in grouped.items():
        if len(group) < MIN_SAMPLES:
            continue
        prefers = sum(1 for e in group if e.signal == "PREFER")
        avoids = sum(1 for e in group if e.signal == "AVOID")
        sample_ids = [int(e.id) for e in group]
        note_bits = [e.note for e in group if e.note][:3]

        if key.startswith("avoid:"):
            label = key.split(":", 1)[1]
            if len(label) < 3 or len(label) > 120 or label in avoid:
                continue
            proposed = {"avoid_areas_add": [label]}
            current = {"avoid_areas_count": len(avoid)}
            kind = "add_avoid_area"
            area_name = label
            rationale = (f"{len(group)} explicit AVOID signal(s) about '{label}' "
                         f"({avoids} avoid, {prefers} prefer). Adding it to avoid_areas only "
                         "ranks matching topics lower; nothing is hidden or excluded. "
                         + ("Researcher notes: " + " | ".join(note_bits) if note_bits else ""))
            fingerprint = _fingerprint(kind, "", proposed)
        else:
            area = by_area.get(key)
            if area is None:
                continue
            if prefers < 2 and avoids < 2:
                continue
            current_weight = float(area.get("weight") or 0.0)
            step = MAX_STEP if (prefers - avoids) > 0 else -MAX_STEP
            proposed_weight = round(max(0.0, min(10.0, current_weight + step)), 2)
            if proposed_weight == current_weight:
                continue
            proposed = {"weight": proposed_weight}
            current = {"weight": round(current_weight, 2)}
            kind = "adjust_area_weight"
            area_name = str(area.get("name") or key)
            direction = "raise" if step > 0 else "lower"
            rationale = (
                f"{len(group)} explicit signal(s) on '{area_name}' ({prefers} prefer, "
                f"{avoids} avoid) suggest to {direction} its priority weight from "
                f"{current_weight:g} to {proposed_weight:g}. The step is capped at "
                f"{MAX_STEP:g} and the weight stays within 0-10; the frozen scoring rubric is "
                "unchanged and nothing changes until a named human applies this proposal."
                + (" Researcher notes: " + " | ".join(note_bits) if note_bits else "")
            )
            fingerprint = _fingerprint(kind, key, proposed)

        existing = session.scalar(select(models.PreferenceChange).where(
            models.PreferenceChange.fingerprint == fingerprint))
        if existing is not None:
            out.append(existing)
            continue
        row = models.PreferenceChange(
            fingerprint=fingerprint,
            project_id=project_id,
            kind=kind,
            area_key="" if key.startswith("avoid:") else key,
            area_name=area_name,
            current_value=current,
            proposed_value=proposed,
            rationale=rationale,
            sample_size=len(group),
            source_event_ids=sample_ids,
            status="PROPOSED",
        )
        if persist:
            session.add(row)
            session.flush()
            audit(session, project_id, "profile.suggestion_proposed",
                  "preference_change", row.id,
                  after={"fingerprint": fingerprint, "kind": kind,
                         "proposed": proposed, "sample_size": len(group)},
                  actor="research_intelligence", actor_kind="SYSTEM")
        out.append(row)
    return out


def list_changes(
    session: Session, *, status: str | None = None, limit: int = 100
) -> list[models.PreferenceChange]:
    stmt = select(models.PreferenceChange).order_by(models.PreferenceChange.id.desc())
    if status:
        stmt = stmt.where(models.PreferenceChange.status == status.upper())
    return list(session.scalars(stmt.limit(max(1, min(500, limit)))).all())


def decide_suggestion(
    session: Session,
    fingerprint: str,
    *,
    approve: bool,
    actor: str,
    actor_kind: str = "AGENT",
    note: str = "",
) -> models.PreferenceChange:
    """Apply or dismiss a proposal. Named humans only; applying never edits frozen weights."""
    if str(actor_kind).upper() != "USER" or not str(actor or "").strip():
        raise PermissionError("only a named human may apply or dismiss a preference proposal")
    row = session.scalar(select(models.PreferenceChange).where(
        models.PreferenceChange.fingerprint == fingerprint))
    if row is None:
        raise LookupError(f"preference proposal {fingerprint} not found")
    if row.status in ("APPLIED", "DISMISSED"):
        return row
    if row.status != "PROPOSED":
        raise ValueError(f"proposal is {row.status} and cannot be decided")
    profile = profile_service.stored_profile(session)
    areas = [dict(a) for a in (profile.get("research_areas") or [])]
    avoid = list(profile.get("avoid_areas") or [])
    payload: dict[str, Any] = {}
    if row.kind == "adjust_area_weight":
        area = next((a for a in areas if str(a.get("key")) == row.area_key), None)
        if area is None:
            raise ValueError(f"research area {row.area_key!r} no longer exists in the profile")
        if round(float(area.get("weight") or 0.0), 2) != round(
                float((row.current_value or {}).get("weight") or 0.0), 2):
            raise ValueError("the profile changed since this proposal was derived; re-derive it")
        area["weight"] = float((row.proposed_value or {}).get("weight") or area.get("weight") or 0.0)
        payload["research_areas"] = areas
    elif row.kind == "add_avoid_area":
        additions = [str(x) for x in (row.proposed_value or {}).get("avoid_areas_add") or []]
        avoid = list(dict.fromkeys(avoid + additions))
        payload["avoid_areas"] = avoid
    else:
        raise ValueError(f"unsupported proposal kind {row.kind!r}")

    row.status = "APPLIED" if approve else "DISMISSED"
    row.decided_by = str(actor)[:120]
    row.decided_at = utc_now()
    row.decision_note = str(note or "")[:2000]
    if approve:
        saved = profile_service.save(session, payload, actor=row.decided_by,
                                     change_note=f"approved preference proposal {row.fingerprint}")
        row.applied_profile_version = int(saved.get("version") or 0)
        row.applied_snapshot = dict(saved.get("profile") or {})
        audit(session, row.project_id, "profile.suggestion_applied",
              "preference_change", row.id,
              after={"fingerprint": row.fingerprint, "kind": row.kind,
                     "profile_version": row.applied_profile_version},
              actor=row.decided_by, actor_kind="USER")
    else:
        audit(session, row.project_id, "profile.suggestion_dismissed",
              "preference_change", row.id,
              after={"fingerprint": row.fingerprint},
              actor=row.decided_by, actor_kind="USER")
    session.flush()
    return row


def summary(session: Session) -> dict:
    changes = list(session.scalars(select(models.PreferenceChange)).all())
    return {
        "events": int(session.query(models.FeedbackEvent).count()),
        "proposed": sum(1 for c in changes if c.status == "PROPOSED"),
        "applied": sum(1 for c in changes if c.status == "APPLIED"),
        "dismissed": sum(1 for c in changes if c.status == "DISMISSED"),
        "auto_applied": 0,
        "rule": "explicit feedback -> deterministic proposal -> named human approves or dismisses",
    }


__all__ = [
    "MIN_SAMPLES", "SIGNALS", "TARGET_TYPES", "change_row", "decide_suggestion",
    "derive_suggestions", "event_row", "list_changes", "list_events", "record", "summary",
]
