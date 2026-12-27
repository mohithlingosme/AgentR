"""Immutable ``ResearchProfileVersion`` snapshots: record, list, diff, verify chain."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models


def _hash(snapshot: dict[str, Any]) -> str:
    payload = json.dumps(snapshot, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key), after.get(key)
        if b != a:
            out[key] = {"before": b, "after": a}
    return out


def record(
    session: Session,
    *,
    version: int,
    snapshot: dict[str, Any],
    before: dict[str, Any] | None = None,
    changed: list[str] | None = None,
    reason: str = "",
    source: str = "edit",
    actor: str = "",
    actor_kind: str = "USER",
    reverted_from_version: int | None = None,
    is_sample_data: bool = False,
) -> models.ResearchProfileVersion:
    """Store the snapshot for ``version`` once. A duplicate version is never rewritten."""
    existing = session.scalar(
        select(models.ResearchProfileVersion).where(
            models.ResearchProfileVersion.version == version)
    )
    if existing is not None:
        return existing
    snapshot = json.loads(json.dumps(snapshot, default=str))
    computed = _diff(before or {}, snapshot) if before is not None else {}
    if changed:
        computed = {k: computed.get(k, {"changed": True}) for k in changed} | computed
    row = models.ResearchProfileVersion(
        version=int(version),
        snapshot=snapshot,
        diff=computed,
        reason=(reason or "")[:1000],
        source=source,
        snapshot_hash=_hash(snapshot),
        reverted_from_version=reverted_from_version,
        created_by=(actor or "")[:120],
        created_by_kind=actor_kind,
        is_sample_data=is_sample_data,
    )
    session.add(row)
    session.flush()
    return row


def view(row: models.ResearchProfileVersion) -> dict[str, Any]:
    return {
        "id": row.id,
        "version": row.version,
        "snapshot": row.snapshot,
        "diff": row.diff,
        "reason": row.reason,
        "source": row.source,
        "snapshot_hash": row.snapshot_hash,
        "reverted_from_version": row.reverted_from_version,
        "created_by": row.created_by,
        "created_by_kind": row.created_by_kind,
        "created_at": row.created_at,
        "immutable": True,
    }


def list_versions(session: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(models.ResearchProfileVersion)
        .order_by(models.ResearchProfileVersion.version.desc())
        .limit(max(1, min(limit, 200)))
    ).all()
    return [view(r) for r in rows]


def get_version(session: Session, version: int) -> models.ResearchProfileVersion | None:
    return session.scalar(
        select(models.ResearchProfileVersion).where(
            models.ResearchProfileVersion.version == int(version))
    )


def verify_chain(session: Session) -> dict[str, Any]:
    """Recompute every stored snapshot hash; a mismatch is reported, never silently repaired."""
    rows = session.scalars(
        select(models.ResearchProfileVersion).order_by(models.ResearchProfileVersion.version)
    ).all()
    mismatched = [r.version for r in rows if r.snapshot_hash != _hash(r.snapshot)]
    versions = [r.version for r in rows]
    gaps = [v for v in range(1, (max(versions) if versions else 0) + 1) if v not in versions]
    return {"count": len(rows), "versions": versions, "hash_mismatches": mismatched,
            "version_gaps": gaps, "intact": not mismatched and not gaps}
