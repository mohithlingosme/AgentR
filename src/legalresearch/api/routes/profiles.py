"""Immutable research profile versions: list, inspect, diff and verify the snapshot chain."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found
from legalresearch.services import profile_versions

router = APIRouter(tags=["profiles"])


@router.get("/profiles/versions", summary="Immutable ResearchProfileVersion snapshots")
def list_profile_versions(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = profile_versions.list_versions(session, limit=limit)
    return {"versions": rows, "count": len(rows),
            "note": "each row is an immutable snapshot of the saved profile at that version"}


@router.get("/profiles/versions/verify", summary="Recompute every snapshot hash and report gaps")
def verify_profile_versions(session: Session = Depends(deps.db_session)) -> dict:
    return profile_versions.verify_chain(session)


@router.get("/profiles/versions/{version}", summary="One immutable profile version snapshot")
def get_profile_version(
    version: int,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = profile_versions.get_version(session, version)
    if row is None:
        not_found("profile version", version)
    return profile_versions.view(row)


@router.get("/profiles/versions/{version}/diff", summary="Stored diff for one profile version")
def diff_profile_version(
    version: int,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = profile_versions.get_version(session, version)
    if row is None:
        not_found("profile version", version)
    return {"version": row.version, "diff": row.diff, "changed_fields": sorted(row.diff),
            "reason": row.reason, "source": row.source, "created_by": row.created_by,
            "created_at": row.created_at}
