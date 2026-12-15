"""The saved researcher profile: what this person works on, written once and reused.

The profile is a ``users`` row — that table already carries ``display_name``, ``affiliation``,
``orcid`` and a JSON ``preferences`` blob — so no schema was added to hold it. One row per
workstation is the contract: ``username = "researcher"`` is the singleton the API reads and
writes, and an older installation with a differently-named row still answers with it.

What the profile is used for, and what it is not:

* topic discovery reads the interests and legal subjects as *subject strings the researcher
  supplied*, so a framing built from them is labelled ``researcher_profile`` rather than found
  in the literature;
* publication matching reads the outlet preferences when a project has none of its own;
* nothing here scores a candidate, approves anything or states that an interest is novel.

Lists are trimmed and bounded so a paste of an entire CV cannot turn into a 40,000-character
prompt later. No credentials belong in this blob, and none are accepted.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now

PROFILE_USERNAME = "researcher"
PROFILE_KEY = "researcher_profile"

#: The list-valued fields §5.1 names. Each entry is (key, maximum items, maximum length).
LIST_FIELDS: tuple[tuple[str, int, int], ...] = (
    ("interests", 40, 120),
    ("disciplines", 20, 80),
    ("legal_subjects", 30, 120),
    ("jurisdictions", 20, 80),
    ("technology_interests", 30, 120),
    ("financial_interests", 30, 120),
    ("methodologies", 20, 120),
)

DEFAULT_PROFILE: dict[str, Any] = {
    "interests": [],
    "disciplines": [],
    "legal_subjects": [],
    "jurisdictions": [],
    "technology_interests": [],
    "financial_interests": [],
    "methodologies": [],
    "publication_preferences": {},
    "weekly_hours": 0.0,
    "budget_inr": 0.0,
    "updated_by": "",
    "updated_at": "",
}


def _clean_list(value: Any, limit: int, length: int) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in value:
        text = " ".join(str(raw or "").split())[:length]
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _clean_preferences(value: Any) -> dict:
    """Only the outlet keys the deterministic scorer understands survive the write."""
    source = value if isinstance(value, dict) else {}
    out: dict[str, Any] = {}
    if "open_access" in source and source.get("open_access") is not None:
        out["open_access"] = bool(source.get("open_access"))
    if source.get("max_apc_inr") not in (None, ""):
        try:
            ceiling = float(source.get("max_apc_inr"))
            if ceiling >= 0:
                out["max_apc_inr"] = round(ceiling, 2)
        except (TypeError, ValueError):
            pass
    for key in ("preferred_publishers", "required_indexes"):
        items = _clean_list(source.get(key), 20, 80)
        if items:
            out[key] = items
    styles = _clean_list(source.get("preferred_styles"), 10, 40)
    if styles:
        out["preferred_styles"] = styles
    return out


def _stored(row: models.User) -> dict:
    blob = row.preferences if isinstance(row.preferences, dict) else {}
    raw = blob.get(PROFILE_KEY)
    return raw if isinstance(raw, dict) else {}


def stored_profile(session: Session) -> dict:
    """The profile as stored, or empty defaults when none has been written yet."""
    row = session.scalar(
        select(models.User).where(models.User.username == PROFILE_USERNAME)
    ) or session.scalar(select(models.User).order_by(models.User.id))
    if row is None:
        return dict(DEFAULT_PROFILE)
    merged = dict(DEFAULT_PROFILE)
    merged.update(_stored(row))
    merged["display_name"] = row.display_name or ""
    merged["affiliation"] = row.affiliation or ""
    merged["orcid"] = row.orcid or ""
    return merged


def view(session: Session) -> dict:
    row = session.scalar(
        select(models.User).where(models.User.username == PROFILE_USERNAME)
    ) or session.scalar(select(models.User).order_by(models.User.id))
    profile = stored_profile(session)
    return {
        "status": "ok",
        "exists": row is not None,
        "profile": {
            "username": row.username if row is not None else PROFILE_USERNAME,
            "display_name": profile.get("display_name", ""),
            "affiliation": profile.get("affiliation", ""),
            "orcid": profile.get("orcid", ""),
            **{key: profile.get(key) or [] for key, _, _ in LIST_FIELDS},
            "publication_preferences": profile.get("publication_preferences") or {},
            "weekly_hours": float(profile.get("weekly_hours") or 0.0),
            "budget_inr": float(profile.get("budget_inr") or 0.0),
            "updated_by": profile.get("updated_by", ""),
            "updated_at": profile.get("updated_at", ""),
        },
        "note": ("the profile is saved on this workstation and reused by topic discovery and "
                 "publication matching. It records what you say you work on; it is not evidence "
                 "that a topic is novel or that a venue is suitable for a particular paper."),
    }


def save(session: Session, payload: dict, *, actor: str = "") -> dict:
    """Write the profile. Absent list fields clear; absent scalar fields keep their value."""
    row = session.scalar(
        select(models.User).where(models.User.username == PROFILE_USERNAME)
    )
    if row is None:
        row = models.User(username=PROFILE_USERNAME, display_name=actor or "Researcher",
                          preferences={})
        session.add(row)
        session.flush()

    current = dict(DEFAULT_PROFILE)
    current.update(_stored(row))

    for key, limit, length in LIST_FIELDS:
        if key in payload:
            current[key] = _clean_list(payload.get(key), limit, length)
    if "publication_preferences" in payload:
        current["publication_preferences"] = _clean_preferences(
            payload.get("publication_preferences"))
    if "weekly_hours" in payload and payload.get("weekly_hours") not in (None, ""):
        try:
            current["weekly_hours"] = max(0.0, min(168.0, float(payload.get("weekly_hours"))))
        except (TypeError, ValueError):
            pass
    if "budget_inr" in payload and payload.get("budget_inr") not in (None, ""):
        try:
            current["budget_inr"] = max(0.0, float(payload.get("budget_inr")))
        except (TypeError, ValueError):
            pass

    if "display_name" in payload:
        row.display_name = " ".join(str(payload.get("display_name") or "").split())[:128]
    if "affiliation" in payload:
        row.affiliation = " ".join(str(payload.get("affiliation") or "").split())[:256]
    if "orcid" in payload:
        row.orcid = str(payload.get("orcid") or "").strip()[:32]

    current["updated_by"] = actor
    current["updated_at"] = utc_now().isoformat()
    blob = dict(row.preferences if isinstance(row.preferences, dict) else {})
    blob[PROFILE_KEY] = current
    row.preferences = blob

    session.flush()
    return view(session)


def journal_preferences(session: Session) -> dict:
    """Outlet preferences for venue matching, preferring a project's own overrides.

    The caller supplies the project override when it has one; this is the fallback the profile
    provides so a researcher sets their defaults once instead of per project.
    """
    profile = stored_profile(session)
    prefs = profile.get("publication_preferences")
    return dict(prefs) if isinstance(prefs, dict) else {}


__all__ = ["PROFILE_USERNAME", "journal_preferences", "save", "stored_profile", "view"]
