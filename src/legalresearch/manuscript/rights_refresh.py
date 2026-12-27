"""Refresh submission packages after SARRE rights change.

Manuscript depends on source-access policy, never the reverse. Keeping this orchestration in the
manuscript package lets the source-access services record a rights change without importing the
publication layer (which would create a forbidden mutual dependency between the two packages).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.manuscript import publication
from legalresearch.source_access import lifecycle as rights_lifecycle


def _refresh_package(session: Session, package: models.SubmissionPackage,
                     tokens: list[str]) -> bool:
    contents = dict(package.contents or {})
    old_status = package.status
    if not tokens and old_status != "INVALIDATED_RIGHTS":
        return False
    prior_refused = {m["key"] for m in (package.manifest or [])
                     if m.get("status") == "REFUSED_RIGHTS"}
    first = publication.build_manifest(contents, rights_blocked=tokens)
    refused_keys = {m["key"] for m in first if m.get("status") == "REFUSED_RIGHTS"}
    if tokens:
        refused_keys |= prior_refused
    safe = {k: v for k, v in contents.items()
            if k in publication.ARTIFACT_KEYS and k != "package_manifest"
            and k not in refused_keys}
    manifest = publication.build_manifest(
        {**safe, "package_manifest": {"note": "manifest is completed at the next assembly pass"}},
        rights_blocked=tokens)
    for entry in manifest:
        if entry.get("key") in refused_keys:
            entry.update({
                "status": "REFUSED_RIGHTS",
                "reason": "content includes text from a source whose export right is "
                          "not granted; restricted text is never exported"})
    summary = publication.manifest_view(manifest)
    refused = bool(refused_keys) or any(m.get("status") == "REFUSED_RIGHTS" for m in manifest)
    package.manifest = manifest
    package.manifest_hash = summary["manifest_hash"]
    package.contents = safe
    if refused:
        if old_status in ("HUMAN_APPROVED_FINAL", "INVALIDATED_RIGHTS"):
            package.status = "INVALIDATED_RIGHTS"
        else:
            package.status = "ASSEMBLY_INCOMPLETE"
        package.readiness_state = "NOT_READY"
    elif old_status == "INVALIDATED_RIGHTS":
        package.status = ("READY_FOR_HUMAN_REVIEW" if summary["complete"]
                          else "ASSEMBLY_INCOMPLETE")
    changed = (old_status != package.status or refused or bool(refused_keys))
    session.flush()
    return changed


def refresh_project_packages(session: Session, project_id: int,
                             *, tokens: list[str] | None = None) -> dict[str, Any]:
    if tokens is None:
        tokens = rights_lifecycle.blocked_tokens_for_project(
            session, project_id, rights_lifecycle.EXPORT_ACTIONS)
    rows = session.scalars(
        select(models.SubmissionPackage)
        .where(models.SubmissionPackage.project_id == int(project_id))
        .order_by(models.SubmissionPackage.id)
    ).all()
    changed: list[dict[str, Any]] = []
    for package in rows:
        before = package.status
        if _refresh_package(session, package, tokens) and before != package.status:
            changed.append({"package_id": package.id, "package_code": package.package_code,
                            "from": before, "to": package.status})
    return {"changed": changed, "blocked_tokens": len(tokens)}
