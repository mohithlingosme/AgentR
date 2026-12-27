"""SARRE — Source Access, Rights and Retrieval Engine (deterministic policy core).

Six rights dimensions — ``read``, ``retrieve``, ``process``, ``tdm``, ``retain``, ``export`` —
are tracked independently. There is no implication between them: an ALLOWED ``read`` says
nothing about ``retrieve``, and a ``process`` permission is never read as a ``tdm`` licence.
A dimension with no evidence stays ``UNKNOWN`` and an UNKNOWN (like NOT_ALLOWED) blocks the
corresponding action.

Rights are enforced here, at the point where an action would consume the text, not painted on a
badge. Callers that extract, send text to a model, quote, retain or export call
:func:`enforce` and stop with ``RightsRefused`` when it refuses.
"""
from __future__ import annotations

from typing import Any

RIGHTS_DIMENSIONS: tuple[str, ...] = ("read", "retrieve", "process", "tdm", "retain", "export")
RIGHTS_STATES: tuple[str, ...] = ("ALLOWED", "NOT_ALLOWED", "CONDITIONAL", "UNKNOWN")

SOURCE_STATUSES: tuple[str, ...] = (
    "OPEN_FULLTEXT_VERIFIED", "AUTHORISED_LICENSED_ACCESS", "USER_SUPPLIED_DOCUMENT",
    "AUTHOR_VERSION_AVAILABLE", "METADATA_ONLY", "ABSTRACT_ONLY", "ACCESS_PENDING",
    "RESTRICTED_ACCESS", "NOT_LOCATED", "RIGHTS_REVIEW_REQUIRED", "CORRECTED",
    "RETRACTED_OR_WITHDRAWN",
)
SOURCE_VERSION_KINDS: tuple[str, ...] = (
    "METADATA", "ABSTRACT", "PREPRINT", "ACCEPTED_MANUSCRIPT", "VERSION_OF_RECORD",
    "CORRECTED", "RETRACTED", "OFFICIAL_LEGAL",
)
IMPORTANCE_LEVELS: tuple[str, ...] = ("CRITICAL", "HIGH", "CONTEXTUAL")

#: The ten-step waterfall, in the order it is tried. Paid or gated routes are never automated.
WATERFALL: tuple[dict[str, Any], ...] = (
    {"step": 1, "method": "OPEN_URL_FETCH", "status": "OPEN_FULLTEXT_VERIFIED",
     "label": "Fetch an openly reachable full text (publisher OA or repository page)"},
    {"step": 2, "method": "OA_LOCATION_LOOKUP", "status": "OPEN_FULLTEXT_VERIFIED",
     "label": "Look up an open-access location through a free OA-location index (e.g. Unpaywall, OpenAlex)"},
    {"step": 3, "method": "INSTITUTIONAL_OR_LICENSED", "status": "AUTHORISED_LICENSED_ACCESS",
     "label": "Use an institutional or licensed route the user is entitled to (user-mediated)"},
    {"step": 4, "method": "REPOSITORY", "status": "AUTHOR_VERSION_AVAILABLE",
     "label": "Retrieve an author manuscript or preprint from a repository"},
    {"step": 5, "method": "PROVIDER_API_FULLTEXT", "status": "OPEN_FULLTEXT_VERIFIED",
     "label": "Retrieve full text through a free provider API that supplies it (CORE, PMC, arXiv)"},
    {"step": 6, "method": "PROVIDER_API_ABSTRACT", "status": "ABSTRACT_ONLY",
     "label": "Record abstract and metadata through a free provider API"},
    {"step": 7, "method": "USER_UPLOAD", "status": "USER_SUPPLIED_DOCUMENT",
     "label": "Accept a document the researcher supplies, with the rights they state"},
    {"step": 8, "method": "INTERLIBRARY_OR_AUTHOR_REQUEST", "status": "ACCESS_PENDING",
     "label": "Leave a request the researcher may make through their library or to the author"},
    {"step": 9, "method": "MANUAL_LIBRARY", "status": "METADATA_ONLY",
     "label": "Record metadata only and capture the reading manually"},
    {"step": 10, "method": "RIGHTS_REVIEW", "status": "RIGHTS_REVIEW_REQUIRED",
     "label": "Escalate to rights review; the user decides what their licence permits"},
)
WATERFALL_BY_STEP = {row["step"]: row for row in WATERFALL}

#: Techniques SARRE never performs. Presence of one in a request is a hard refusal.
FORBIDDEN_BYPASS_TECHNIQUES: frozenset[str] = frozenset({
    "paywall_bypass", "login_bypass", "credential_sharing", "captcha_solving", "captcha_bypass",
    "waf_bypass", "robots_ignore", "rate_limit_bypass", "scraping_behind_auth",
    "session_cookie_injection", "proxy_rotation_to_evade_limits",
})

#: Known open licence → rights. Anything not matched stays UNKNOWN for every dimension.
_LICENSE_RULES: dict[str, dict[str, str]] = {
    "CC0-1.0": {d: "ALLOWED" for d in RIGHTS_DIMENSIONS},
    "CC-BY-4.0": {d: "ALLOWED" for d in RIGHTS_DIMENSIONS},
    "CC-BY-3.0": {d: "ALLOWED" for d in RIGHTS_DIMENSIONS},
    "CC-BY-NC-4.0": {"read": "ALLOWED", "retrieve": "ALLOWED", "process": "ALLOWED",
                     "tdm": "ALLOWED", "retain": "ALLOWED", "export": "CONDITIONAL"},
    "CC-BY-NC-ND-4.0": {"read": "ALLOWED", "retrieve": "ALLOWED", "process": "CONDITIONAL",
                        "tdm": "UNKNOWN", "retain": "ALLOWED", "export": "CONDITIONAL"},
    "CC-BY-SA-4.0": {d: "ALLOWED" for d in RIGHTS_DIMENSIONS},
    "PUBLIC-DOMAIN-US-GOVERNMENT-WORK": {d: "ALLOWED" for d in RIGHTS_DIMENSIONS},
}

#: Action → the one dimension it consumes. ``quotation`` is handled by the separate quotation policy.
ACTION_DIMENSION: dict[str, str] = {
    "read_metadata": "read",
    "view_abstract": "read",
    "retrieve_fulltext": "retrieve",
    "download_pdf": "retrieve",
    "extract_text": "process",
    "llm_processing": "process",
    "translate": "process",
    "tdm_analysis": "tdm",
    "embed_index": "tdm",
    "retain_copy": "retain",
    "backup_copy": "retain",
    "export_document": "export",
    "include_in_package": "export",
    "publish_quote_package": "export",
}


class RightsRefused(PermissionError):
    """Raised when an action would exceed a source's recorded rights."""

    def __init__(self, action: str, dimension: str, state: str, reason: str):
        super().__init__(reason)
        self.action = action
        self.dimension = dimension
        self.state = state
        self.reason = reason


def unknown_rights(source_access_case_id: int | None = None) -> dict[str, Any]:
    """A fresh rights record: every dimension UNKNOWN, nothing assumed."""
    return {
        "source_access_case_id": source_access_case_id,
        "rights": {d: "UNKNOWN" for d in RIGHTS_DIMENSIONS},
        "rights_basis": {d: "" for d in RIGHTS_DIMENSIONS},
        "quotation_policy": {"short_quotation": "UNKNOWN", "max_words": None,
                             "attribution_required": True, "note": ""},
    }


def rights_from_license(license_id: str) -> dict[str, Any] | None:
    """Rights for a recognised open licence, or ``None`` (caller keeps UNKNOWN)."""
    key = (license_id or "").strip().upper().replace(" ", "-")
    rules = _LICENSE_RULES.get(key)
    if rules is None:
        return None
    basis = f"recognised open licence {key}"
    return {
        "rights": dict(rules),
        "rights_basis": {d: basis for d in RIGHTS_DIMENSIONS},
        "license_name": key,
    }


def validate_rights(rights: dict[str, Any]) -> dict[str, str]:
    """Normalise to all six dimensions, refusing unknown states and unknown dimension keys."""
    out: dict[str, str] = {}
    for key in rights:
        if key not in RIGHTS_DIMENSIONS:
            raise ValueError(f"unknown rights dimension {key!r}")
    for dim in RIGHTS_DIMENSIONS:
        state = str(rights.get(dim, "UNKNOWN")).upper()
        if state not in RIGHTS_STATES:
            raise ValueError(f"rights dimension {dim!r} has unknown state {state!r}")
        out[dim] = state
    return out


def check(rights: dict[str, Any], action: str, *, conditions_met: set[str] | None = None) -> dict[str, Any]:
    """Decide whether ``action`` is permitted. Never infers one dimension from another."""
    dimension = ACTION_DIMENSION.get(action)
    if dimension is None:
        raise ValueError(f"unknown action {action!r}")
    normalised = validate_rights(rights)
    state = normalised[dimension]
    if state == "ALLOWED":
        return {"allowed": True, "dimension": dimension, "state": state, "reason": ""}
    if state == "CONDITIONAL" and conditions_met and dimension in conditions_met:
        return {"allowed": True, "dimension": dimension, "state": state,
                "reason": "conditional permission satisfied"}
    reason = (
        f"{action} needs the '{dimension}' right, which is {state} for this source; "
        "SARRE does not infer one right from another and does not assume permission"
    )
    return {"allowed": False, "dimension": dimension, "state": state, "reason": reason}


def enforce(rights: dict[str, Any], action: str, *, conditions_met: set[str] | None = None) -> None:
    result = check(rights, action, conditions_met=conditions_met)
    if not result["allowed"]:
        raise RightsRefused(action, result["dimension"], result["state"], result["reason"])


def check_quotation(policy: dict[str, Any], *, words: int, for_export: bool = False) -> dict[str, Any]:
    """Separate quotation policy. Export of quoted text additionally needs quotation allowed."""
    state = str((policy or {}).get("short_quotation", "UNKNOWN")).upper()
    max_words = (policy or {}).get("max_words")
    if state == "ALLOWED" and (max_words is None or words <= int(max_words)):
        return {"allowed": True, "state": state, "reason": ""}
    if state == "UNKNOWN":
        return {"allowed": False, "state": state,
                "reason": "quotation policy is UNKNOWN; a quota cannot be assumed from access"}
    if state == "NOT_ALLOWED":
        return {"allowed": False, "state": state, "reason": "quotation is not permitted for this source"}
    return {"allowed": False, "state": state,
            "reason": f"quotation of {words} words exceeds the recorded limit {max_words!r} or is conditional"}


def assert_lawful_method(method: str, techniques: list[str] | None = None) -> None:
    """Refuse any access technique that would bypass a paywall, login, CAPTCHA, WAF, robots or limit."""
    used = {str(t).strip().lower() for t in (techniques or []) if str(t).strip()}
    bad = sorted(used & FORBIDDEN_BYPASS_TECHNIQUES)
    if bad:
        raise RightsRefused(method, "retrieve", "NOT_ALLOWED",
                            f"access method {method!r} requests forbidden technique(s): {', '.join(bad)}")
    valid_methods = {row["method"] for row in WATERFALL}
    if method not in valid_methods:
        raise ValueError(f"unknown access method {method!r}")


def status_after_attempt(step: int, outcome: str, *, current: str = "ACCESS_PENDING") -> dict[str, Any]:
    """Map a waterfall attempt to the next source status, without ever skipping to a better status.

    A blocked or restricted outcome leaves the source no better than it was; a success at a step
    yields that step's status; a success at a metadata-only step never yields full-text status.
    """
    if step not in WATERFALL_BY_STEP:
        raise ValueError(f"waterfall step must be 1..10, got {step!r}")
    row = WATERFALL_BY_STEP[step]
    outcome = str(outcome).upper()
    answer = {"status": current, "fulltext_obtained": False, "next_step": step + 1 if step < 10 else None}
    if outcome == "SUCCESS":
        answer["status"] = row["status"]
        answer["fulltext_obtained"] = row["status"] in (
            "OPEN_FULLTEXT_VERIFIED", "AUTHORISED_LICENSED_ACCESS", "USER_SUPPLIED_DOCUMENT",
            "AUTHOR_VERSION_AVAILABLE",
        )
    elif outcome == "RESTRICTED":
        answer["status"] = "RESTRICTED_ACCESS"
    elif outcome in ("BLOCKED_ROBOTS", "BLOCKED_LOGIN", "BLOCKED_CAPTCHA", "BLOCKED_WAF"):
        answer["status"] = "ACCESS_PENDING"
        answer["blocked"] = outcome
    elif outcome == "SKIPPED_POLICY":
        answer["status"] = current
    elif step == 10:
        answer["status"] = "RIGHTS_REVIEW_REQUIRED"
    if current in ("CORRECTED", "RETRACTED_OR_WITHDRAWN"):
        # A retraction/correction notice is never overwritten by a later access success.
        answer["status"] = current
        answer["fulltext_obtained"] = False
    return answer


def enforcement_matrix() -> dict[str, Any]:
    """Readable summary for the Source Access Centre and documentation."""
    return {
        "dimensions": list(RIGHTS_DIMENSIONS),
        "states": list(RIGHTS_STATES),
        "actions": dict(ACTION_DIMENSION),
        "waterfall": [dict(row) for row in WATERFALL],
        "forbidden_techniques": sorted(FORBIDDEN_BYPASS_TECHNIQUES),
        "default": "every dimension starts UNKNOWN and blocks; no implication between dimensions",
    }
