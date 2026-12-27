"""Research Tool Integration Registry and the common adapter contract.

Every external research tool has one entry here: what it is, how a user would connect it, which
of the common methods are actually implemented (never advertised beyond that), and the status it
starts in. Statuses are honest by construction:

* a tool with no verified standalone API starts ``UNAVAILABLE_NOT_VERIFIED`` and keeps the
  import/export fallback — nothing scrapes it;
* a tool that needs a key the environment does not hold starts ``KEY_REQUIRED`` and stays there
  until the operator configures it outside this process (keys are never stored in the database);
* a method not listed in ``supports`` raises :class:`ToolMethodUnsupported`; there is no stub
  that returns invented results.

Two tools returning the same paper are provenance, not corroboration; external AI reports are
advisory and never set a score, gate or verification state.
"""
from __future__ import annotations

import json
import urllib.error
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now

COMMON_METHODS: tuple[str, ...] = (
    "connect", "disconnect", "health_check", "get_capabilities", "get_usage_and_limits",
    "search", "get_record", "get_citations", "get_references", "get_full_text",
    "import_items", "export_items", "get_terms_and_rights_metadata",
)
TOOL_STATUSES: tuple[str, ...] = (
    "AVAILABLE", "CONNECTED", "KEY_REQUIRED", "PLAN_REQUIRED", "USER_ACTION_REQUIRED",
    "MANUAL_ONLY", "DEGRADED", "BLOCKED", "DISABLED", "NOT_TESTED", "UNAVAILABLE_NOT_VERIFIED",
)
_FALLBACK_ONLY = ("import_items", "export_items", "get_capabilities",
                  "get_terms_and_rights_metadata")


class ToolMethodUnsupported(NotImplementedError):
    def __init__(self, tool_id: str, method: str, reason: str):
        super().__init__(f"{tool_id}.{method} is not supported: {reason}")
        self.tool_id = tool_id
        self.method = method
        self.reason = reason


@dataclass(frozen=True)
class ToolSpec:
    id: str
    name: str
    category: str
    auth_mode: str
    default_status: str
    supports: frozenset[str] = field(default_factory=frozenset)
    fallback: str = "import/export"
    notes: str = ""
    requires_key_setting: str = ""
    advisory_only: bool = False

    def view(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "category": self.category,
            "auth_mode": self.auth_mode, "default_status": self.default_status,
            "supports": sorted(self.supports),
            "unsupported": sorted(set(COMMON_METHODS) - set(self.supports)),
            "fallback": self.fallback, "notes": self.notes,
            "requires_key_setting": self.requires_key_setting,
            "advisory_only": self.advisory_only,
        }


def _specs() -> tuple[ToolSpec, ...]:
    fb = frozenset(_FALLBACK_ONLY)
    return (
        ToolSpec(
            "sider_scholar", "Sider Scholar", "AI_RESEARCH_ASSISTANT", "OAUTH_OR_BROWSER", 
            "UNAVAILABLE_NOT_VERIFIED", fb,
            notes=("No standalone public API is verified for this client. Its presence inside "
                   "another product's connector gallery is not evidence of an API. Use the "
                   "import/export fallback; scraping is not implemented."),
            advisory_only=True,
        ),
        ToolSpec(
            "consensus", "Consensus", "AI_RESEARCH_ASSISTANT", "API_KEY", "KEY_REQUIRED", fb,
            notes="API access requires a key and typically a plan; until configured, use export/import.",
            requires_key_setting="consensus_api_key", advisory_only=True,
        ),
        ToolSpec(
            "elicit", "Elicit", "AI_RESEARCH_ASSISTANT", "API_KEY", "PLAN_REQUIRED", fb,
            notes="No free public API verified; use CSV/BibTeX export imported through the library.",
            advisory_only=True,
        ),
        ToolSpec(
            "scite", "Scite", "CITATION_NETWORK", "API_KEY", "PLAN_REQUIRED", fb,
            notes="Citation-statement data needs a subscription API; use export/import meanwhile.",
        ),
        ToolSpec(
            "zotero", "Zotero", "REFERENCE_MANAGER", "LOCAL_API_OR_WEB_API_KEY", "NOT_TESTED",
            frozenset({"connect", "disconnect", "health_check", "get_capabilities",
                       "get_usage_and_limits", "search", "get_record", "get_references",
                       "import_items", "export_items", "get_terms_and_rights_metadata"}),
            notes=("Local API is read-only at http://127.0.0.1:23119 and must be enabled in Zotero; "
                   "Web API v3 needs a key. Writes require explicit per-call authorisation. "
                   "This client never opens or edits the Zotero SQLite file."),
            requires_key_setting="zotero_api_key",
        ),
        ToolSpec(
            "researchrabbit", "ResearchRabbit", "CITATION_NETWORK", "NONE", "MANUAL_ONLY", fb,
            notes="No public API verified; collections are exported and imported as files.",
        ),
        ToolSpec(
            "litmaps", "Litmaps", "CITATION_NETWORK", "API_KEY", "PLAN_REQUIRED", fb,
            notes="Paid API; use export/import until an entitled key is configured.",
        ),
        ToolSpec(
            "inciteful", "Inciteful", "CITATION_NETWORK", "NONE", "UNAVAILABLE_NOT_VERIFIED", fb,
            notes="No public API verified; use exported files.",
        ),
        ToolSpec(
            "connected_papers", "Connected Papers", "CITATION_NETWORK", "NONE", "MANUAL_ONLY", fb,
            notes="No public API verified; use exported files.",
        ),
        ToolSpec(
            "mendeley", "Mendeley", "REFERENCE_MANAGER", "NONE", "MANUAL_ONLY", fb,
            notes="Library exchange happens through RIS/BibTeX export and import only.",
        ),
        ToolSpec(
            "endnote", "EndNote", "REFERENCE_MANAGER", "NONE", "MANUAL_ONLY",
            frozenset({"import_items", "export_items", "get_capabilities"}),
            fallback="RIS/BibTeX", notes="Desktop reference manager; exchange through RIS/BibTeX files.",
        ),
        ToolSpec(
            "manupatra", "Manupatra", "LEGAL_DATABASE", "INSTITUTIONAL", "USER_ACTION_REQUIRED",
            frozenset(),
            notes=("Indian legal database available only through the user's institutional or vendor "
                   "entitlement. Not automated: no login, no scraping. The researcher exports or "
                   "uploads authorised documents."),
        ),
        ToolSpec(
            "scc_online", "SCC Online", "LEGAL_DATABASE", "INSTITUTIONAL", "USER_ACTION_REQUIRED",
            frozenset(),
            notes="Vendor database; only the user's authorised exports or uploads are accepted.",
        ),
        ToolSpec(
            "westlaw", "Westlaw", "LEGAL_DATABASE", "INSTITUTIONAL", "USER_ACTION_REQUIRED",
            frozenset(), notes="Vendor database; authorised exports/uploads only; never automated.",
        ),
        ToolSpec(
            "lexisnexis", "LexisNexis", "LEGAL_DATABASE", "INSTITUTIONAL", "USER_ACTION_REQUIRED",
            frozenset(), notes="Vendor database; authorised exports/uploads only; never automated.",
        ),
        ToolSpec(
            "heinonline", "HeinOnline", "LEGAL_DATABASE", "INSTITUTIONAL", "USER_ACTION_REQUIRED",
            frozenset(), notes="Institutional database; authorised exports/uploads only; never automated.",
        ),
    )


SPECS: dict[str, ToolSpec] = {spec.id: spec for spec in _specs()}

#: Scholarly provider adapters already in the platform, surfaced in the same registry view.
SCHOLARLY_TOOLS: dict[str, str] = {
    "openalex": "OpenAlex", "crossref": "Crossref", "semantic_scholar": "Semantic Scholar",
    "openaire": "OpenAIRE", "core": "CORE", "lens": "The Lens", "unpaywall": "Unpaywall",
    "arxiv": "arXiv", "pubmed": "PubMed / PMC", "biorxiv": "bioRxiv", "doaj": "DOAJ",
    "ssrn": "SSRN", "repec": "RePEc",
}

#: Batch import formats accepted as the universal fallback when a tool has no API.
IMPORT_FORMATS: tuple[str, ...] = ("RIS", "BibTeX", "CSV", "JSON")


# --------------------------------------------------------------------------- persistence


def _row(session: Session, tool_id: str) -> models.ResearchToolConnection | None:
    return session.scalar(select(models.ResearchToolConnection).where(
        models.ResearchToolConnection.tool_id == tool_id))


def ensure_connection_row(session: Session, spec: ToolSpec) -> models.ResearchToolConnection:
    row = _row(session, spec.id)
    if row is not None:
        return row
    row = models.ResearchToolConnection(
        tool_id=spec.id, status=spec.default_status, auth_mode=spec.auth_mode,
        capabilities={"supports": sorted(spec.supports),
                      "unsupported": sorted(set(COMMON_METHODS) - set(spec.supports))},
    )
    session.add(row)
    session.flush()
    return row


def _effective_status(spec: ToolSpec, row: models.ResearchToolConnection | None,
                      settings: Any = None) -> str:
    status = row.status if row is not None else spec.default_status
    health = (row.last_health or {}) if row is not None else {}
    if status == "CONNECTED" and not (health.get("verified_at") and health.get("ok") is not False):
        # CONNECTED needs a passing health check on record; otherwise fall back to the default.
        return spec.default_status if spec.default_status != "NOT_TESTED" else "AVAILABLE"
    if spec.requires_key_setting and settings is not None:
        configured = bool(str(getattr(settings, spec.requires_key_setting, "") or "").strip())
        if not configured and status in ("CONNECTED", "AVAILABLE"):
            status = "KEY_REQUIRED"
    return status


def tool_view(spec: ToolSpec, row: models.ResearchToolConnection | None,
              settings: Any = None) -> dict[str, Any]:
    view = spec.view()
    status = _effective_status(spec, row, settings)
    view.update({
        "status": status,
        "last_checked_at": row.last_checked_at if row else None,
        "last_health": row.last_health if row else {},
        "notes": (row.notes if row and row.notes else spec.notes),
        "configured_by": row.configured_by if row else "",
        "has_connection_record": row is not None,
    })
    return view


def list_tools(session: Session, settings: Any = None) -> list[dict[str, Any]]:
    rows = {r.tool_id: r for r in session.scalars(select(models.ResearchToolConnection)).all()}
    return [tool_view(spec, rows.get(spec.id), settings) for spec in SPECS.values()]


def get_tool(session: Session, tool_id: str, settings: Any = None) -> dict[str, Any] | None:
    spec = SPECS.get(tool_id)
    if spec is None:
        return None
    return tool_view(spec, _row(session, tool_id), settings)


def require_method(tool_id: str, method: str) -> ToolSpec:
    spec = SPECS.get(tool_id)
    if spec is None:
        raise ToolMethodUnsupported(tool_id, method, "unknown tool")
    if method not in COMMON_METHODS:
        raise ToolMethodUnsupported(tool_id, method, "not part of the common adapter contract")
    if method not in spec.supports:
        raise ToolMethodUnsupported(tool_id, method, spec.notes or "not implemented for this tool")
    return spec


def set_status(
    session: Session, tool_id: str, status: str, *, actor: str = "", note: str = "",
    health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec = SPECS.get(tool_id)
    if spec is None:
        raise ValueError(f"unknown tool {tool_id!r}")
    status = str(status).upper()
    if status not in TOOL_STATUSES:
        raise ValueError(f"status must be one of {', '.join(TOOL_STATUSES)}")
    if spec.default_status == "UNAVAILABLE_NOT_VERIFIED" and status == "CONNECTED":
        raise ValueError(
            f"{spec.name} has no verified standalone API; it cannot be marked CONNECTED. "
            "Use the import/export fallback.")
    if status == "CONNECTED" and not (health or {}).get("verified_at"):
        raise ValueError("CONNECTED requires a recorded passing health check")
    row = ensure_connection_row(session, spec)
    if row.status == "DISABLED" and status == "CONNECTED":
        raise ValueError("a disabled tool must be enabled explicitly before connecting")
    row.status = status
    row.notes = (note or spec.notes)[:2000]
    row.configured_by = actor[:120]
    if health is not None:
        row.last_health = health
        row.last_checked_at = utc_now()
    session.flush()
    return tool_view(spec, row)


def record_health(session: Session, tool_id: str, health: dict[str, Any], *,
                  ok: bool) -> dict[str, Any]:
    """Store a health-check result. A failure degrades status; it never hides the failure."""
    spec = SPECS.get(tool_id)
    if spec is None:
        raise ValueError(f"unknown tool {tool_id!r}")
    row = ensure_connection_row(session, spec)
    row.last_health = health
    row.last_checked_at = utc_now()
    if ok:
        if row.status in ("NOT_TESTED", "USER_ACTION_REQUIRED", "DEGRADED", "AVAILABLE"):
            row.status = "CONNECTED" if row.status != "AVAILABLE" else "AVAILABLE"
    else:
        if row.status not in ("DISABLED", "UNAVAILABLE_NOT_VERIFIED", "MANUAL_ONLY"):
            row.status = "DEGRADED"
    session.flush()
    return tool_view(spec, row)


def check_zotero_local(base_url: str = "http://127.0.0.1:23119", timeout: float = 2.0) -> dict[str, Any]:
    """Probe the Zotero local API (read-only). Only ever talks to loopback.

    A connection refused is a normal, honest outcome: Zotero is not running or its local API is
    disabled in the Zotero connector preferences.

    ``base_url`` arrives from a request body, so the loopback decision is made by the shared
    outbound policy -- resolving the name and requiring every answer to be a loopback address --
    rather than by comparing the hostname string, which ``localhost`` satisfies while the connection
    it enables does not. The call is made through ``safe_request``: no redirects, bounded body.
    """
    from legalresearch.providers.http import ResponseTooLarge, safe_request

    url = base_url.rstrip("/") + "/api/users/0/items?limit=1"
    checked_at = utc_now().isoformat()
    try:
        out = safe_request("get", url, timeout=timeout, field="the Zotero local API",
                           headers={"Zotero-API-Version": "3", "Accept": "application/json"})
    except ResponseTooLarge as exc:
        # A probe that answers with megabytes is not the connector; report it as the invalid target
        # it is rather than as "Zotero is unreachable", which would send the researcher to the wrong
        # setting. `refusal()` maps ValueError to a 400 envelope.
        raise ValueError(str(exc)) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return {"ok": False, "error": type(exc).__name__, "verified_at": checked_at,
                "endpoint": "loopback:/api/users/0/items", "mode": "LOCAL_READ_ONLY",
                "note": "Zotero desktop not reachable on its local API; enable it in Zotero settings"}
    return {"ok": 200 <= out.status_code < 300, "status": out.status_code,
            "endpoint": "loopback:/api/users/0/items", "bytes": len(out.body),
            "verified_at": checked_at, "mode": "LOCAL_READ_ONLY"}


def record_external_run(
    session: Session, tool_id: str, operation: str, *, status: str = "RECORDED",
    request_meta: dict[str, Any] | None = None, result_meta: dict[str, Any] | None = None,
    items_imported: int = 0, error: str = "", actor: str = "", actor_kind: str = "USER",
) -> dict[str, Any]:
    row = models.ExternalToolRun(
        tool_id=tool_id, operation=operation, status=status,
        request_meta=request_meta or {}, result_meta=result_meta or {},
        items_imported=int(items_imported), error=error[:1000], finished_at=utc_now(),
        actor=actor[:120], actor_kind=str(actor_kind).upper(),
    )
    session.add(row)
    session.flush()
    return run_view(row)


def run_view(row: models.ExternalToolRun) -> dict[str, Any]:
    return {"id": row.id, "tool_id": row.tool_id, "operation": row.operation,
            "status": row.status, "request_meta": row.request_meta,
            "result_meta": row.result_meta, "items_imported": row.items_imported,
            "error": row.error, "started_at": row.started_at, "finished_at": row.finished_at,
            "actor": row.actor, "actor_kind": row.actor_kind}


def capability_snapshot(session: Session, settings: Any = None) -> dict[str, Any]:
    """Snapshot of every tool and scholarly provider: what exists, what is configured, what is
    not verified. Stored rows let the Operations view compare over time."""
    from legalresearch.providers.registry import provider_status

    providers = []
    if settings is not None:
        for row in provider_status(settings):
            providers.append({
                "provider_id": row.get("provider_id"), "name": row.get("name", row.get("provider_id")),
                "enabled": bool(row.get("enabled")), "cost_class": row.get("cost_class"),
                "note": row.get("note", ""), "tool_name": SCHOLARLY_TOOLS.get(
                    str(row.get("provider_id")), str(row.get("provider_id"))),
            })
    tools = list_tools(session, settings)
    snap = {"captured_at": utc_now(), "tools": tools, "providers": providers,
            "advisory_only_tools": [t["id"] for t in tools if t["advisory_only"]],
            "note": ("external AI tools are advisory; a paper returned by several tools is "
                     "provenance, not independent corroboration")}
    session.add(models.ProviderCapabilitySnapshot(
        provider_count=len(providers), tool_count=len(tools),
        snapshot=json.loads(json.dumps(snap, default=str)),
    ))
    session.flush()
    return snap
