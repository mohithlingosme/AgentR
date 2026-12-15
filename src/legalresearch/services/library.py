"""Importing the researcher's own Zotero library into the project's library.

One function, one direction: *in*. A Zotero item is metadata somebody saved, so the rows this
creates carry ``provider="zotero"`` and stay ``NOT_VERIFIED``, exactly like any other ingest path —
the library is not a verification authority and neither is the person who saved an item.

The adapter decides whether it can be used at all (switch, key, offline mode). This module turns
that into an API-shaped answer and never half-writes: when the adapter is disabled or unreachable,
nothing is ingested and the caller gets the reason the adapter itself reports.
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from legalresearch.config import Settings, get_settings
from legalresearch.providers.base import SearchFilters, SearchRequest
from legalresearch.providers.http import HttpGateway
from legalresearch.services import ingest, projects as project_service

log = logging.getLogger(__name__)

PROVIDER_ID = "zotero"


def zotero_status(settings: Settings | None = None) -> dict:
    """What the configuration allows, in the adapter's own words — no request is made."""
    from legalresearch.providers.registry import get_adapter

    resolved = settings or get_settings()
    adapter = get_adapter(PROVIDER_ID, resolved)
    if adapter is None:  # pragma: no cover - the registry always carries it
        return {"id": PROVIDER_ID, "enabled": False, "note": "no Zotero adapter is registered"}
    return {"id": PROVIDER_ID, "enabled": bool(adapter.is_enabled()),
            "endpoint": adapter.base_url, "library": adapter.library_id or "(unset)",
            "key_configured": bool(adapter._key()), "note": adapter.availability_note(),
            "direction": "library items are read into this project; nothing is written to Zotero"}


def import_zotero(session: Session, project_id: int, *, query: str = "", limit: int = 25,
                  settings: Settings | None = None, actor: str = PROVIDER_ID) -> dict:
    """Pull up to ``limit`` items from the configured library and ingest them as metadata."""
    from legalresearch.providers.registry import get_adapter

    resolved = settings or get_settings()
    adapter = get_adapter(PROVIDER_ID, resolved)
    if adapter is None or not adapter.is_enabled():
        note = adapter.availability_note() if adapter else "no Zotero adapter is registered"
        return {"status": "DISABLED", "created": 0, "updated": 0, "duplicates": 0,
                "reason": note, "items_read": 0,
                "note": ("nothing was fetched and nothing was written: the adapter is off until "
                         "LRP_ENABLE_ZOTERO, a library ID and (for the Web API) a key are set")}

    request = SearchRequest(
        query=(query or "").strip(), label="zotero library import",
        code=f"ZOT-{str(project_id)[:6]}",
        filters=SearchFilters(limit=max(1, min(int(limit or 25), 100)), sort="relevance"),
    )
    http = HttpGateway(session, project_id, resolved)
    response = adapter.search(http, request)
    if response.status in ("UNAVAILABLE", "DISABLED"):
        return {"status": response.status, "created": 0, "updated": 0, "duplicates": 0,
                "reason": (response.error or response.access_limitations)[:400],
                "items_read": 0,
                "note": "the library could not be read; no records were changed"}

    entry = ingest.record_search(session, project_id, PROVIDER_ID, request, response,
                                 new_records=0)
    result = ingest.ingest_response(session, project_id, response, request,
                                    search_log_id=entry.id)
    http.note_records(len(response.records))
    payload = result.as_dict()
    project_service.audit(
        session, project_id, "library.zotero_imported", "research_source", str(project_id),
        after={"items_read": len(response.records), "created": payload.get("created"),
               "duplicates": payload.get("exact_duplicates"), "actor_kind": "MACHINE"},
        actor=actor, note="imported metadata from the researcher's own Zotero library; "
                          "no item was verified by this action")
    return {"status": "OK", "items_read": len(response.records),
            "created": payload.get("created", 0), "updated": payload.get("updated", 0),
            "duplicates": payload.get("exact_duplicates", 0),
            "possible_duplicates": payload.get("possible_duplicates", 0),
            "flagged": len(payload.get("flagged") or []),
            "provider": PROVIDER_ID,
            "limitations": response.access_limitations,
            "verification_note": ("imported items arrive NOT_VERIFIED with provider 'zotero'. An "
                                 "item the researcher saved is not evidence that its claims hold")}
