"""SARRE lifecycle enforcement.

The policy engine in :mod:`legalresearch.source_access.sarrie` decides whether one of the six
rights dimensions permits an action.  This module connects that decision to the places where
source text is actually consumed: extraction, search/indexing, retrieval, LLM transfer,
manuscript export and publication packages.  A document is linked to one or more access cases
either explicitly (``document.meta["source_access_case_id"]`` / ``source_access_case_ids``) or
by matching the case identifier against the document's source metadata, DOI/URL, filename,
sha256 or stored metadata identifiers.

Fail-closed rules:
  * only an explicit ``ALLOWED`` state permits an action (``CONDITIONAL`` is not assumed met);
  * the six dimensions stay independent (TDM permission never implies retrieval, export never
    implies retention);
  * a case in a restricted/retracted/withdrawn/not-located status permits metadata/abstract
    reading only;
  * restriction changes invalidate derived package manifests and flag documents/indices.
"""
from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.source_access import sarrie
from legalresearch.source_access import service as access_service

EXPORT_ACTIONS: tuple[str, ...] = (
    "export_document", "include_in_package", "publish_quote_package",
)
INDEX_ACTIONS: tuple[str, ...] = ("extract_text", "tdm_analysis", "embed_index")
_RESTRICTED_STATUSES = ("RETRACTED_OR_WITHDRAWN", "RESTRICTED_ACCESS", "NOT_LOCATED")
_METADATA_ACTIONS = ("read_metadata", "view_abstract")


def _explicit_case_ids(document: models.Document) -> list[int]:
    meta = dict(document.meta or {})
    raw = meta.get("source_access_case_ids")
    values: list[Any] = list(raw) if isinstance(raw, (list, tuple, set)) else []
    single = meta.get("source_access_case_id")
    if single is not None:
        values.append(single)
    out: list[int] = []
    for value in values:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number not in out:
            out.append(number)
    return out


def _document_identifiers(session: Session, document: models.Document) -> set[str]:
    meta = dict(document.meta or {})
    values: list[Any] = [
        document.sha256, document.original_filename,
        meta.get("identifier"), meta.get("doi"), meta.get("url"),
        meta.get("source_url"), meta.get("fulltext_url"),
    ]
    if document.source_id:
        source = session.get(models.ResearchSource, int(document.source_id))
        if source is not None:
            values.extend([source.code, source.doi, source.url, source.landing_url,
                           source.fulltext_url, source.title, source.provider_record_id])
    return {str(v).strip().lower() for v in values if str(v or "").strip()}


def _identifier_matches(identifier: str, tokens: set[str]) -> bool:
    ident = identifier.strip().lower()
    if not ident:
        return False
    for token in tokens:
        if ident == token:
            return True
        if len(ident) >= 8 and ident in token:
            return True
        if len(token) >= 8 and token in ident:
            return True
    return False


def linked_cases(session: Session, document: models.Document) -> list[models.SourceAccessCase]:
    """All access cases that govern ``document``.

    Explicit links are honoured first (same project, or a project-less global case).  Automatic
    matching only uses same-project cases whose ``identifier`` is non-empty, so an unrelated
    case with a blank identifier (common for early-stage access requests) never binds a file.
    """
    found: list[models.SourceAccessCase] = []
    seen: set[int] = set()
    for case_id in _explicit_case_ids(document):
        case = session.get(models.SourceAccessCase, case_id)
        if case is None:
            continue
        if case.project_id is not None and case.project_id != document.project_id:
            continue
        if case.id not in seen:
            found.append(case)
            seen.add(case.id)
    cases = session.scalars(
        select(models.SourceAccessCase)
        .where(models.SourceAccessCase.project_id == document.project_id)
        .order_by(models.SourceAccessCase.id)
    ).all()
    tokens = _document_identifiers(session, document)
    for case in cases:
        if case.id in seen:
            continue
        if _identifier_matches(case.identifier or "", tokens):
            found.append(case)
            seen.add(case.id)
    return found


def evaluate_case(session: Session, case: models.SourceAccessCase, action: str,
                  *, version_kind: str | None = None) -> dict[str, Any]:
    dimension = sarrie.ACTION_DIMENSION.get(action)
    if dimension is None:
        raise ValueError(f"unknown action {action!r}")
    if case.status in _RESTRICTED_STATUSES and action not in _METADATA_ACTIONS:
        return {"allowed": False, "dimension": dimension, "state": "NOT_ALLOWED",
                "reason": (f"source access case {case.case_code} status is {case.status}; "
                           "only metadata and abstract reading remain"),
                "case_id": case.id, "case_code": case.case_code}
    profile = access_service.latest_rights(session, case.id, version_kind=version_kind)
    rights = profile.rights if profile is not None else sarrie.unknown_rights(case.id)["rights"]
    result = sarrie.check(rights, action)
    return {**result, "case_id": case.id, "case_code": case.case_code}


def denial_for_document(session: Session, document: models.Document, action: str,
                        *, version_kind: str | None = None) -> dict[str, Any] | None:
    """First linked-case refusal for ``action``, or ``None`` when no linked case refuses."""
    for case in linked_cases(session, document):
        result = evaluate_case(session, case, action, version_kind=version_kind)
        if not result["allowed"]:
            return result
    return None


def assert_document_action(session: Session, document: models.Document, action: str,
                           *, version_kind: str | None = None) -> dict[str, Any]:
    denial = denial_for_document(session, document, action, version_kind=version_kind)
    if denial is not None:
        raise sarrie.RightsRefused(
            action, denial["dimension"], denial["state"],
            f"{denial['reason']} (source access case {denial['case_code']})")
    return {"allowed": True, "action": action,
            "linked_cases": [c.case_code for c in linked_cases(session, document)]}


def assert_project_documents_action(session: Session, project_id: int,
                                    action: str) -> dict[str, Any]:
    rows = session.scalars(
        select(models.Document).where(models.Document.project_id == int(project_id))
        .order_by(models.Document.id)
    ).all()
    checked = 0
    for document in rows:
        if linked_cases(session, document):
            checked += 1
        assert_document_action(session, document, action)
    return {"allowed": True, "action": action, "documents_checked": checked}


def document_denial_summary(session: Session, document: models.Document) -> dict[str, Any]:
    blocked = {}
    for action in sarrie.ACTION_DIMENSION:
        denial = denial_for_document(session, document, action)
        if denial is not None:
            blocked[action] = {"dimension": denial["dimension"], "state": denial["state"],
                               "reason": denial["reason"],
                               "case_code": denial["case_code"]}
    return blocked


def _origin_tokens(session: Session, document: models.Document,
                   cases: Iterable[models.SourceAccessCase]) -> list[str]:
    tokens: list[str] = []
    meta = dict(document.meta or {})
    for case in cases:
        for value in (case.identifier, case.title):
            text = str(value or "").strip()
            if len(text) >= 6:
                tokens.append(text)
    if document.source_id:
        source = session.get(models.ResearchSource, int(document.source_id))
        if source is not None:
            for value in (source.code, source.title, source.doi, source.url,
                          source.landing_url, source.fulltext_url):
                text = str(value or "").strip()
                if len(text) >= 8:
                    tokens.append(text)
    for key in ("identifier", "doi", "url"):
        text = str(meta.get(key) or "").strip()
        if len(text) >= 8:
            tokens.append(text)
    chunks = session.scalars(
        select(models.DocumentChunk.text)
        .where(models.DocumentChunk.document_id == document.id)
        .order_by(models.DocumentChunk.ordinal)
    ).all()
    for value in chunks:
        text = str(value or "").strip()
        if len(text) >= 16:
            tokens.append(text)
    return tokens


def blocked_evidence(session: Session, project_id: int,
                     actions: Iterable[str] = EXPORT_ACTIONS) -> list[dict[str, Any]]:
    """Tokens from restricted documents plus the case/dimension that refused them."""
    wanted = tuple(actions)
    rows = session.scalars(
        select(models.Document).where(models.Document.project_id == int(project_id))
        .order_by(models.Document.id)
    ).all()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for document in rows:
        cases = linked_cases(session, document)
        if not cases:
            continue
        denial: dict[str, Any] | None = None
        for action in wanted:
            for case in cases:
                result = evaluate_case(session, case, action)
                if not result["allowed"]:
                    denial = {**result, "action": action}
                    break
            if denial is not None:
                break
        if denial is None:
            continue
        for token in _origin_tokens(session, document, cases):
            key = token.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "token": token, "document_id": document.id,
                "case_id": denial["case_id"], "case_code": denial["case_code"],
                "action": denial["action"], "dimension": denial["dimension"],
                "state": denial["state"], "reason": denial["reason"],
            })
    return out


def blocked_tokens_for_project(session: Session, project_id: int,
                               actions: Iterable[str] = EXPORT_ACTIONS) -> list[str]:
    return [entry["token"] for entry in blocked_evidence(session, project_id, actions)]


def assert_text_action(session: Session, project_id: int, text: str, action: str = "export_document",
                       *, context: str = "exported text",
                       actions: Iterable[str] = EXPORT_ACTIONS) -> dict[str, Any]:
    """Refuse if ``text`` contains any token from a restricted source in the project."""
    evidence = blocked_evidence(session, project_id, actions)
    haystack = str(text or "")
    for entry in evidence:
        token = entry["token"]
        if token and token in haystack:
            raise sarrie.RightsRefused(
                action, entry["dimension"], entry["state"],
                f"{context} contains text from source access case {entry['case_code']}: "
                f"{entry['reason']}")
    return {"allowed": True, "action": action, "tokens_checked": len(evidence)}


def invalidate_for_case(session: Session, case: models.SourceAccessCase) -> dict[str, Any]:
    """Re-evaluate linked documents and packages after a rights profile change."""
    now = utc_now().isoformat()
    rows = session.scalars(
        select(models.Document)
        .where(models.Document.project_id == case.project_id)
        .order_by(models.Document.id)
    ).all() if case.project_id is not None else []
    affected_docs: list[dict[str, Any]] = []
    project_ids: set[int] = set()
    for document in rows:
        cases = linked_cases(session, document)
        if case.id not in {c.id for c in cases}:
            continue
        blocked = document_denial_summary(session, document)
        blocked_actions = sorted(blocked)
        runtime = dict(document.meta or {})
        rights_state = {
            "evaluated_at": now,
            "case_codes": sorted({c.case_code for c in cases}),
            "blocked_actions": blocked_actions,
            "blocked": blocked,
            "state": "BLOCKED" if blocked_actions else "CLEARED",
        }
        previous = runtime.get("rights_state") or {}
        if blocked_actions:
            runtime["rights_invalidated_at"] = now
        if any(action in blocked_actions for action in INDEX_ACTIONS):
            runtime["index_invalidated_at"] = now
            runtime["index_invalidated_reason"] = (
                f"SARRE rights for {case.case_code} no longer permit indexing actions: "
                + ", ".join(sorted(set(blocked_actions) & set(INDEX_ACTIONS))))
        if blocked_actions and any(action in blocked_actions for action in ("extract_text",)):
            runtime["extraction_rights_blocked"] = True
        runtime["rights_state"] = rights_state
        document.meta = runtime
        if previous != rights_state:
            affected_docs.append({"document_id": document.id,
                                  "blocked_actions": blocked_actions})
        if document.project_id is not None:
            project_ids.add(int(document.project_id))
    session.flush()
    return {"case_code": case.case_code, "documents": affected_docs,
            "projects_touched": sorted(project_ids)}


def backup_copy_refusal(database_path: Any) -> str:
    """Read-only check used by backup creation: fail closed if any case denies retention."""
    import json
    import sqlite3
    from contextlib import closing
    from pathlib import Path

    path = Path(database_path)
    if not path.is_file():
        return ""
    try:
        uri = f"file:{path.as_posix()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=20)) as conn:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"source_access_cases", "source_rights_profiles"} <= tables:
                return ""
            cases = conn.execute(
                "SELECT id, case_code FROM source_access_cases ORDER BY id").fetchall()
            for case_id, case_code in cases:
                rows = conn.execute(
                    "SELECT version_kind, rights FROM source_rights_profiles "
                    "WHERE source_access_case_id=? ORDER BY id DESC", (case_id,)).fetchall()
                selected = None
                for version_kind, rights in rows:
                    if version_kind not in ("METADATA", "ABSTRACT"):
                        selected = rights
                        break
                if selected is None and rows:
                    selected = rows[0][1]
                try:
                    rights = json.loads(selected) if selected else {}
                except (TypeError, ValueError):
                    rights = {}
                state = str((rights or {}).get("retain", "UNKNOWN")).upper()
                if state != "ALLOWED":
                    return (f"source access case {case_code} has retain={state}; "
                            "a backup copy is not permitted until retention rights are ALLOWED")
    except sqlite3.Error:
        return ""
    return ""
