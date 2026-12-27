"""Legal as-of snapshots and contrary-authority reports.

Rules held in code:

* commencement is never inferred from the enactment date — an unknown commencement keeps the
  in-force state UNKNOWN and is shown as such;
* a repeal takes effect on its own date, and savings provisions are listed, never assumed away;
* only a named human can record official verification; machine-collected rows stay unverified;
* contrary authority is a first-class list: a report with zero contrary entries is only valid
  when the search scope is recorded, and every entry keeps its treatment label and locator.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now

IN_FORCE_STATES = ("IN_FORCE", "NOT_IN_FORCE", "PARTIALLY_IN_FORCE", "REPEALED", "UNKNOWN")
TREATMENT_LABELS = (
    "FOLLOWED", "APPROVED", "DISTINGUISHED", "DOUBTED", "OVERRULED", "REVERSED",
    "PER_INCURIAM", "NOT_FOLLOWED", "NEUTRAL", "PENDING",
)
STANCE_LABELS = ("SUPPORTING", "CONTRARY", "NEUTRAL")


class LegalSnapshotError(ValueError):
    pass


class HumanVerificationRequired(PermissionError):
    pass


def _as_date(value: Any, label: str) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError as exc:
        raise LegalSnapshotError(f"{label} must be an ISO date (YYYY-MM-DD)") from exc


def derive_in_force_state(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Deterministic in-force state as of ``as_of_date`` from recorded dates only.

    Missing commencement keeps the state UNKNOWN; enactment date alone never establishes that a
    provision is in force.
    """
    as_of = _as_date(snapshot.get("as_of_date"), "as_of_date")
    if as_of is None:
        raise LegalSnapshotError("as_of_date is required")
    commencement = _as_date(snapshot.get("commencement_date"), "commencement_date")
    repeal = dict(snapshot.get("repeal") or {})
    repeal_date = _as_date(repeal.get("effective_date"), "repeal.effective_date")
    savings = list(snapshot.get("savings") or [])
    declared = str(snapshot.get("in_force_state") or "UNKNOWN").upper()
    if declared not in IN_FORCE_STATES:
        raise LegalSnapshotError(f"in_force_state must be one of {', '.join(IN_FORCE_STATES)}")
    reasons: list[str] = []

    if repeal_date is not None and repeal_date <= as_of:
        state = "REPEALED"
        reasons.append(f"repealed with effect from {repeal_date.isoformat()}")
        if savings:
            reasons.append(f"{len(savings)} savings/transitional provision(s) recorded; they are "
                           "noted, not treated as reviving the repealed text")
        return {"state": state, "reasons": reasons, "unknown": False, "in_force_by_dates": False}
    if commencement is None:
        if declared == "PARTIALLY_IN_FORCE":
            return {"state": "PARTIALLY_IN_FORCE", "unknown": False, "in_force_by_dates": False,
                    "reasons": reasons + [
                        "partially in force as declared, but no commencement date is recorded; "
                        "commencement is not inferred from the enactment date"]}
        reasons.append("commencement date not recorded; it is not inferred from the enactment date")
        return {"state": "UNKNOWN", "reasons": reasons, "unknown": True, "in_force_by_dates": False}
    if commencement > as_of:
        return {"state": "NOT_IN_FORCE", "reasons": [f"commencement {commencement.isoformat()} is "
                f"after the as-of date {as_of.isoformat()}"], "unknown": False,
                "in_force_by_dates": False}
    # Commenced on or before the as-of date and not repealed by it.
    if declared == "PARTIALLY_IN_FORCE":
        return {"state": "PARTIALLY_IN_FORCE", "reasons": reasons + [
            f"commenced {commencement.isoformat()}; only part of the provision is in force as recorded"],
            "unknown": False, "in_force_by_dates": True}
    if declared == "NOT_IN_FORCE" and not repeal_date:
        return {"state": "UNKNOWN", "reasons": reasons + [
            "recorded as not in force although commencement is on or before the as-of date; "
            "the conflict is left UNKNOWN for a person to resolve"], "unknown": True,
            "in_force_by_dates": False}
    return {"state": "IN_FORCE", "reasons": [
        f"commenced {commencement.isoformat()}, on or before the as-of date {as_of.isoformat()}"
        + (f"; repeal effective {repeal_date.isoformat()} is after the as-of date"
           if repeal_date is not None else "")
    ], "unknown": False, "in_force_by_dates": True}


def create_snapshot(
    session: Session, payload: dict[str, Any], *, project_id: int | None = None,
    actor: str = "", actor_kind: str = "SYSTEM",
) -> models.LegalSnapshot:
    title = " ".join(str(payload.get("instrument_title") or "").split())
    if not title:
        raise LegalSnapshotError("instrument_title is required")
    as_of = _as_date(payload.get("as_of_date"), "as_of_date")
    if as_of is None:
        raise LegalSnapshotError("as_of_date is required")
    enactment = _as_date(payload.get("enactment_date"), "enactment_date")
    commencement = _as_date(payload.get("commencement_date"), "commencement_date")
    derived = derive_in_force_state({**payload, "as_of_date": as_of})
    is_human = str(actor_kind).upper() == "USER" and bool(str(actor).strip())
    verified_by = ""
    verified_at = None
    if payload.get("verified_by_human"):
        if not is_human:
            raise HumanVerificationRequired("only a named human can record official verification")
        verified_by = actor[:120]
        verified_at = utc_now()
    row = models.LegalSnapshot(
        project_id=project_id, instrument_title=title[:500],
        provision_ref=str(payload.get("provision_ref") or "")[:160],
        jurisdiction=str(payload.get("jurisdiction") or "India")[:64],
        as_of_date=as_of, in_force_state=derived["state"],
        enactment_date=enactment, commencement_date=commencement,
        commencement_source=str(payload.get("commencement_source") or "")[:1024],
        amendments=list(payload.get("amendments") or []),
        repeal=dict(payload.get("repeal") or {}),
        savings=list(payload.get("savings") or []),
        official_source_url=str(payload.get("official_source_url") or "")[:1024],
        verified_by=verified_by, verified_by_kind="USER" if verified_by else "",
        verified_at=verified_at,
        notes=str(payload.get("notes") or ""),
    )
    session.add(row)
    session.flush()
    return row


def snapshot_view(session: Session, row: models.LegalSnapshot) -> dict[str, Any]:
    texts = session.scalars(select(models.AuthoritativeTextVersion).where(
        models.AuthoritativeTextVersion.legal_snapshot_id == row.id)
        .order_by(models.AuthoritativeTextVersion.id)).all()
    derived = derive_in_force_state({
        "as_of_date": row.as_of_date, "commencement_date": row.commencement_date,
        "repeal": row.repeal, "savings": row.savings, "in_force_state": row.in_force_state,
    })
    return {
        "id": row.id, "project_id": row.project_id, "instrument_title": row.instrument_title,
        "provision_ref": row.provision_ref, "jurisdiction": row.jurisdiction,
        "as_of_date": row.as_of_date.isoformat(), "in_force_state": row.in_force_state,
        "derivation": derived,
        "enactment_date": row.enactment_date.isoformat() if row.enactment_date else None,
        "commencement_date": row.commencement_date.isoformat() if row.commencement_date else None,
        "commencement_source": row.commencement_source, "amendments": row.amendments,
        "repeal": row.repeal, "savings": row.savings,
        "official_source_url": row.official_source_url,
        "verified_by": row.verified_by, "verified_by_kind": row.verified_by_kind,
        "verified_at": row.verified_at, "notes": row.notes,
        "text_versions": [text_view(t) for t in texts],
        "warning": ("in-force state is UNKNOWN; confirm commencement against the official source"
                    if row.in_force_state == "UNKNOWN" else ""),
    }


def text_view(row: models.AuthoritativeTextVersion) -> dict[str, Any]:
    return {"id": row.id, "legal_snapshot_id": row.legal_snapshot_id,
            "provision_ref": row.provision_ref, "version_label": row.version_label,
            "effective_from": row.effective_from.isoformat() if row.effective_from else None,
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
            "official_source_url": row.official_source_url, "text_hash": row.text_hash,
            "capture_status": row.capture_status, "captured_by": row.captured_by,
            "captured_at": row.captured_at, "note": row.note}


def add_text_version(session: Session, snapshot_id: int, payload: dict[str, Any], *,
                     actor: str = "") -> models.AuthoritativeTextVersion:
    if session.get(models.LegalSnapshot, snapshot_id) is None:
        raise LegalSnapshotError(f"legal snapshot {snapshot_id} does not exist")
    row = models.AuthoritativeTextVersion(
        legal_snapshot_id=snapshot_id,
        provision_ref=str(payload.get("provision_ref") or "")[:160],
        version_label=str(payload.get("version_label") or "")[:120],
        effective_from=_as_date(payload.get("effective_from"), "effective_from"),
        effective_to=_as_date(payload.get("effective_to"), "effective_to"),
        official_source_url=str(payload.get("official_source_url") or "")[:1024],
        text_hash=str(payload.get("text_hash") or "")[:64],
        capture_status=str(payload.get("capture_status") or "NOT_CAPTURED")[:24],
        captured_by=actor[:120], captured_at=utc_now() if payload.get("capture_status") == "CAPTURED" else None,
        note=str(payload.get("note") or ""),
    )
    session.add(row)
    session.flush()
    return row


# --------------------------------------------------------------------------- contrary authority


def create_contrary_report(
    session: Session, project_id: int, payload: dict[str, Any], *, actor: str = ""
) -> dict[str, Any]:
    if session.get(models.ResearchProject, project_id) is None:
        raise LegalSnapshotError(f"project {project_id} does not exist")
    proposition = " ".join(str(payload.get("proposition") or "").split())
    if not proposition:
        raise LegalSnapshotError("proposition is required")
    authorities: list[dict[str, Any]] = []
    for item in payload.get("authorities") or []:
        treatment = str(item.get("treatment") or "NEUTRAL").upper()
        if treatment not in TREATMENT_LABELS:
            raise LegalSnapshotError(f"treatment must be one of {', '.join(TREATMENT_LABELS)}")
        stance = str(item.get("stance") or "NEUTRAL").upper()
        if stance not in STANCE_LABELS:
            raise LegalSnapshotError(f"stance must be one of {', '.join(STANCE_LABELS)}")
        authorities.append({
            "citation": str(item.get("citation") or "")[:500],
            "court_or_body": str(item.get("court_or_body") or "")[:200],
            "date": str(item.get("date") or "")[:32],
            "treatment": treatment,
            "stance": stance,
            "treatment_source": str(item.get("treatment_source") or "")[:512],
            "locator": str(item.get("locator") or "")[:512],
            "note": str(item.get("note") or "")[:1000],
        })
    supporting = sum(1 for a in authorities if a["stance"] == "SUPPORTING")
    contrary = sum(1 for a in authorities if a["stance"] == "CONTRARY")
    report = models.ContraryAuthorityReport(
        project_id=project_id, proposition=proposition[:2000], authorities=authorities,
        search_scope=dict(payload.get("search_scope") or {}),
        status="RECORDED", limitations=str(payload.get("limitations") or "")[:2000],
        created_by=actor[:120],
    )
    session.add(report)
    session.flush()
    return contrary_view(report, {"supporting": supporting, "contrary": contrary,
                                  "neutral": len(authorities) - supporting - contrary})


def contrary_view(row: models.ContraryAuthorityReport, counts: dict[str, int] | None = None
                  ) -> dict[str, Any]:
    auth = list(row.authorities or [])
    counts = counts or {
        "supporting": sum(1 for a in auth if a.get("stance") == "SUPPORTING"),
        "contrary": sum(1 for a in auth if a.get("stance") == "CONTRARY"),
        "neutral": sum(1 for a in auth if a.get("stance") not in ("SUPPORTING", "CONTRARY")),
    }
    return {"id": row.id, "project_id": row.project_id, "proposition": row.proposition,
            "authorities": auth, "counts": counts,
            "has_contrary": counts["contrary"] > 0,
            "search_scope": row.search_scope, "status": row.status,
            "limitations": row.limitations, "created_by": row.created_by,
            "created_at": row.created_at}
