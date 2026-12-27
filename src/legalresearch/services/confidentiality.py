"""Confidentiality classes and external-transfer disclosure (`LRAI-SEC-003`, REQ-050, REQ-055).

Default-local is the product promise: unpublished manuscript text, confidential source material
and any project still holding restricted documents stay on this machine unless a named human has
approved that exact destination and data category. This module holds the inventory of data classes,
the destination identity an approval is bound to, and the disclosure shown before a transfer.

It performs no transfer and imports no transport; the gateway calls it to decide, the API calls it
to explain.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.services import projects

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}  # nosec B104 - classification set; bind policy enforces loopback

#: Every class of data this platform could ever hand to a model or provider, with the gate and
#: the global switch that each one needs in addition to an APPROVED, destination-scoped record.
DATA_CATEGORIES: dict[str, dict[str, Any]] = {
    "manuscript": {
        "label": "Unpublished manuscript text",
        "description": "Draft sections, paragraphs and any passage from a manuscript version.",
        "approval_gate": ApprovalGate.EXTERNAL_MODEL_UPLOAD.value,
        "global_switch": "allow_manuscript_text_to_external_llm",
        "default": "local_only_until_approved",
    },
    "confidential_source": {
        "label": "Confidential source material",
        "description": ("Extracted text or metadata of uploaded sources that have not been cleared "
                        "for external upload, and any prompt explicitly marked confidential."),
        "approval_gate": ApprovalGate.SHARE_CONFIDENTIAL.value,
        "global_switch": "allow_confidential_source_to_external_llm",
        "default": "local_only_until_approved",
    },
}

CATEGORY_GATE = {
    "manuscript": ApprovalGate.EXTERNAL_MODEL_UPLOAD,
    "confidential_source": ApprovalGate.SHARE_CONFIDENTIAL,
}

CATEGORY_SWITCH = {
    "manuscript": "allow_manuscript_text_to_external_llm",
    "confidential_source": "allow_confidential_source_to_external_llm",
}

CATEGORY_LABEL = {key: str(value["label"]) for key, value in DATA_CATEGORIES.items()}
CATEGORY_LABEL["research_metadata"] = "Public research metadata (not confidential)"


def destination(settings: Settings) -> dict[str, Any]:
    """One identity for the configured model endpoint.

    The approval is bound to ``destination_id``: backend plus normalised base URL. Changing the
    base URL changes the id and therefore invalidates an approval issued for the old endpoint.
    Credentials and userinfo are never included.
    """
    backend = str(settings.llm_backend)
    if backend == "ollama":
        base_url, model = str(settings.ollama_base_url or ""), str(settings.ollama_model or "")
    elif backend == "openai_compatible":
        base_url = str(settings.openai_compatible_base_url or "")
        model = str(settings.openai_compatible_model or "")
    else:
        base_url, model = "", ""
    clean_base = base_url.rstrip("/")
    parsed = urlsplit(clean_base)
    host = (parsed.hostname or "").lower()
    external = backend != "none" and bool(host) and host not in LOCAL_HOSTS
    destination_id = f"{backend}:{clean_base}" if backend != "none" else ""
    return {
        "backend": backend,
        "base_url": clean_base,
        "host": host,
        "model": model,
        "external": external,
        "destination_id": destination_id,
    }


def restricted_document_count(session: Session | None, project_id: int | None) -> int:
    """Uploaded documents still carrying the default-deny confidentiality flags."""
    if not (session is not None and project_id):
        return 0
    return int(session.scalar(
        select(func.count(models.Document.id)).where(
            models.Document.project_id == int(project_id),
            or_(models.Document.is_confidential.is_(True),
                models.Document.external_upload_allowed.is_(False)),
        )
    ) or 0)


def required_categories(session: Session | None, project_id: int | None, *,
                        includes_confidential: bool = False,
                        includes_manuscript_text: bool = False,
                        prompt: str = "") -> list[str]:
    """The data classes a prompt must be treated as carrying, in deterministic order."""
    upper = str(prompt or "").upper()
    found: list[str] = []
    if (includes_manuscript_text or "[MANUSCRIPT]" in upper
            or "DRAFT TEXT" in upper):
        found.append("manuscript")
    if (includes_confidential or "[CONFIDENTIAL]" in upper
            or restricted_document_count(session, project_id) > 0):
        found.append("confidential_source")
    return found


def approval_scope(category: str, dest: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "external_transfer",
        "destination": dest.get("destination_id", ""),
        "base_url": dest.get("base_url", ""),
        "model": dest.get("model", ""),
        "categories": [category],
    }


def transfer_terms(settings: Settings) -> dict[str, Any]:
    """What is truthfully known about retention and training at the configured destination."""
    dest = destination(settings)
    if not dest["external"]:
        return {
            "external": False,
            "retention": "local runtime only; nothing leaves this machine",
            "training": "not applicable; no third party receives the text",
            "known": True,
        }
    return {
        "external": True,
        "retention": ("unknown from this platform; retention is set by the operator of "
                      f"{dest['host'] or 'the configured endpoint'} and no retention term is verified here"),
        "training": ("unknown from this platform; no training or model-improvement terms are verified "
                     f"for {dest['host'] or 'the configured endpoint'}"),
        "known": False,
    }


def disclosure(session: Session | None, settings: Settings, project_id: int | None = None) -> dict:
    """The destination, categories, purpose, terms and approval version shown before a transfer."""
    dest = destination(settings)
    categories: list[dict[str, Any]] = []
    for cid, spec in DATA_CATEGORIES.items():
        gate = CATEGORY_GATE[cid]
        switch = str(spec["global_switch"])
        record = None
        latest = None
        if session is not None and project_id and dest["destination_id"]:
            record = projects.find_approved(
                session, project_id, gate, destination=dest["destination_id"], category=cid,
                require_scope=True)
            latest = session.scalar(
                select(models.ApprovalRecord).where(
                    models.ApprovalRecord.project_id == int(project_id),
                    models.ApprovalRecord.gate == gate,
                ).order_by(models.ApprovalRecord.id.desc())
            )
        state = (str(record.state) if record is not None
                 else str(latest.state) if latest is not None else ApprovalState.PENDING.value)
        rows = {
            "id": cid,
            "label": spec["label"],
            "description": spec["description"],
            "approval_gate": gate,
            "global_switch": switch,
            "global_switch_enabled": bool(getattr(settings, switch, False)),
            "default": spec["default"],
            "approval": {
                "state": ApprovalState.APPROVED.value if record is not None else (
                    "EXPIRED" if latest is not None and latest.expires_at is not None
                    and str(latest.state) == ApprovalState.APPROVED.value else state),
                "approval_version": projects.approval_version(record or latest) if (record or latest) else None,
                "approval_id": (record or latest).id if (record or latest) else None,
                "decided_by": str(((record or latest).payload or {}).get("decided_by_name") or "") if (record or latest) else "",
                "decided_at": ((record or latest).decided_at.isoformat()
                               if (record or latest) and (record or latest).decided_at else None),
                "expires_at": ((record or latest).expires_at.isoformat()
                               if (record or latest) and (record or latest).expires_at else None),
                "scope": ((record or latest).scope_json if (record or latest) else None),
                "valid_for_this_destination": record is not None,
            },
        }
        categories.append(rows)
    return {
        "local_by_default": True,
        "destination": dest,
        "data_categories": categories,
        "purpose": ("AI-assisted legal research: analysis, drafting checks and summarising over "
                    "material the researcher has supplied or the project has collected"),
        "terms": transfer_terms(settings),
        "restricted_document_count": restricted_document_count(session, project_id),
        "approval_rule": ("an APPROVED record must match the destination id and the data category, "
                          "and must not be expired; approval version identifies the decision"),
        "note": ("nothing is transferred by reading this disclosure; each external call is gated "
                 "separately and refused unless every required approval is valid"),
    }
