"""The saved researcher profile: what this person works on, written once and reused.

The profile is a ``users`` row — that table already carries ``display_name``, ``affiliation``,
``orcid`` and a JSON ``preferences`` blob — so no schema was added to hold it. One row per
workstation is the contract: ``username = "researcher"`` is the singleton the API reads and
writes, and an older installation with a differently-named row still answers with it.

What the profile is used for, and what it is not:

* topic discovery reads the research areas, interests and legal subjects as *subject strings
  the researcher supplied*, so a framing built from them is labelled ``researcher_profile``
  rather than found in the literature, and scores candidates on how well they fit the areas;
* publication matching reads the outlet preferences when a project has none of its own, and
  reports a supporting fit between a venue's recorded scope and the research areas;
* the protocol dossier echoes the split fields it is given — primary versus comparator
  jurisdiction, the languages sources are read in, the stated objectives, and the skills,
  database, hardware and model constraints — and labels each with a `profile:<field>` basis entry
  so a reader can see the line came from the researcher rather than from the collected corpus;
* `completeness()` names which groups of the profile are still empty. It is a gap list, not a
  score: nothing in a run is gated on it, because an undecided comparator jurisdiction widens
  what discovery may assume rather than breaking anything;
* nothing here scores a candidate, approves anything or states that an interest is novel.

``research_areas`` are starting priorities, not restrictions: four broad fields ship as
defaults so a fresh installation is already configured, the researcher can rewrite or clear
them, each carries a 0–10 priority weight and a list of particular interests, and
``avoid_areas`` names fields to rank lower. The weights order candidates; they never remove a
topic or a venue from consideration.

Lists are trimmed and bounded so a paste of an entire CV cannot turn into a 40,000-character
prompt later. No credentials belong in this blob, and none are accepted.
"""
from __future__ import annotations

import math
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now

PROFILE_USERNAME = "researcher"
PROFILE_KEY = "researcher_profile"

#: The list-valued fields §5.1 names. Each entry is (key, maximum items, maximum length).
#: The last seven are the split the charter asks for: a primary jurisdiction and a comparator
#: jurisdiction are different claims about a project, and skills, hardware, database access and
#: model constraints are the resource side of feasibility rather than a free-text note.
LIST_FIELDS: tuple[tuple[str, int, int], ...] = (
    ("interests", 40, 120),
    ("disciplines", 20, 80),
    ("legal_subjects", 30, 120),
    ("jurisdictions", 20, 80),
    ("primary_jurisdictions", 20, 80),
    ("comparator_jurisdictions", 20, 80),
    ("languages", 12, 60),
    ("skills", 20, 80),
    ("hardware_constraints", 10, 160),
    ("database_access", 20, 120),
    ("model_constraints", 10, 160),
    ("technology_interests", 30, 120),
    ("financial_interests", 30, 120),
    ("methodologies", 20, 120),
)

#: §5.1's five objective kinds, recorded separately because they want different things from the
#: same hour of work: a paper that advances scholarship is not a paper that wins an award, and a
#: consultancy that earns income is not a piece of policy advocacy.
OBJECTIVE_KINDS: tuple[tuple[str, str], ...] = (
    ("scholarship", "Advance the scholarly conversation"),
    ("professional_development", "Build teaching, practice or standing"),
    ("policy_impact", "Change how a rule is applied or written"),
    ("recognition", "Awards, invited work, citation"),
    ("income", "Paid consultancy or commissioned research"),
)
MAX_OBJECTIVE_NOTE = 200

#: Starting priorities, not restrictions. Broad fields with the particular interests named in
#: each, editable per workstation and stored in the same JSON blob as the rest of the profile.
DEFAULT_RESEARCH_AREAS: list[dict[str, Any]] = [
    {
        "key": "corporate_commercial",
        "name": "Corporate and commercial law",
        "weight": 8.0,
        "sub_interests": [
            "corporate governance", "company law", "commercial contracts",
            "mergers and acquisitions", "insolvency and restructuring",
            "competition law", "consumer protection",
        ],
    },
    {
        "key": "automobile_mobility",
        "name": "Automobile and mobility law",
        "weight": 8.0,
        "sub_interests": [
            "autonomous vehicles", "product liability", "motor insurance",
            "road safety regulation", "electric vehicle regulation",
            "shared mobility platforms",
        ],
    },
    {
        "key": "ai_technology",
        "name": "Artificial intelligence and technology law",
        "weight": 9.0,
        "sub_interests": [
            "AI governance and accountability", "data protection", "platform regulation",
            "algorithmic liability", "fintech and digital lending",
            "intellectual property and technology",
        ],
    },
    {
        "key": "financial_regulatory",
        "name": "Financial law and regulatory frameworks",
        "weight": 9.0,
        "sub_interests": [
            "banking regulation", "securities regulation", "digital lending",
            "payments and fintech regulation", "financial consumer protection",
            "regulatory compliance and enforcement",
        ],
    },
]

MAX_RESEARCH_AREAS = 12
MAX_SUB_INTERESTS = 20
MAX_AVOID_AREAS = 20

DEFAULT_PROFILE: dict[str, Any] = {
    "interests": [],
    "disciplines": [],
    "legal_subjects": [],
    "jurisdictions": [],
    "primary_jurisdictions": [],
    "comparator_jurisdictions": [],
    "languages": [],
    "skills": [],
    "hardware_constraints": [],
    "database_access": [],
    "model_constraints": [],
    "technology_interests": [],
    "financial_interests": [],
    "methodologies": [],
    "research_areas": DEFAULT_RESEARCH_AREAS,
    "avoid_areas": [],
    "objectives": {},
    "publication_preferences": {},
    "weekly_hours": 0.0,
    "budget_inr": 0.0,
    "version": 0,
    "history": [],
    "updated_by": "",
    "updated_at": "",
}

MAX_HISTORY = 25


def _history(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            out.append(dict(item))
    return out[-MAX_HISTORY:]


def _area_key(value: Any, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")
    return slug[:48] or fallback


def _clean_research_areas(value: Any) -> list[dict[str, Any]]:
    """Bounded, deduplicated areas with weights clamped to 0–10."""
    if not isinstance(value, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_names: set[str] = set()
    for index, raw in enumerate(value):
        item = {"name": raw} if isinstance(raw, str) else raw
        if not isinstance(item, dict):
            continue
        name = " ".join(str(item.get("name") or "").split())[:120]
        if not name or name.lower() in seen_names:
            continue
        key = _area_key(item.get("key") or name, f"area_{index + 1}")
        if key in seen_keys:
            continue
        try:
            weight = float(item.get("weight", 5.0))
        except (TypeError, ValueError):
            weight = 5.0
        if not math.isfinite(weight):
            weight = 5.0
        weight = round(max(0.0, min(10.0, weight)), 2)
        subs = _clean_list(item.get("sub_interests"), MAX_SUB_INTERESTS, 120)
        seen_keys.add(key)
        seen_names.add(name.lower())
        out.append({"key": key, "name": name, "weight": weight, "sub_interests": subs})
        if len(out) >= MAX_RESEARCH_AREAS:
            break
    return out


def _base_profile() -> dict[str, Any]:
    base = {
        key: (list(value) if isinstance(value, list) else dict(value) if isinstance(value, dict)
              else value)
        for key, value in DEFAULT_PROFILE.items()
    }
    base["research_areas"] = [
        dict(area, sub_interests=list(area.get("sub_interests") or []))
        for area in DEFAULT_RESEARCH_AREAS
    ]
    return base


def _normalised(profile: dict[str, Any]) -> dict[str, Any]:
    profile["research_areas"] = _clean_research_areas(profile.get("research_areas"))
    profile["avoid_areas"] = _clean_list(
        profile.get("avoid_areas"), MAX_AVOID_AREAS, 120)
    profile["objectives"] = _clean_objectives(profile.get("objectives"))
    return profile


def _clean_objectives(value: Any) -> dict[str, dict[str, Any]]:
    """The five §5.1 objectives, each with a 0–10 priority and a short note.

    Only a stated objective is kept: an unticked kind is absent rather than zero, so the profile can
    tell "not important to me" apart from "never asked". A kind nobody can rank yet still belongs in
    the payload once the researcher writes a note against it.
    """
    source = value if isinstance(value, dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for key, _label in OBJECTIVE_KINDS:
        item = source.get(key)
        if item is None:
            continue
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            item = {"priority": float(item)}
        if not isinstance(item, dict):
            continue
        note = " ".join(str(item.get("note") or "").split())[:MAX_OBJECTIVE_NOTE]
        try:
            priority = float(item.get("priority", 0.0))
        except (TypeError, ValueError):
            priority = 0.0
        if not math.isfinite(priority):
            priority = 0.0
        priority = round(max(0.0, min(10.0, priority)), 2)
        if priority == 0.0 and not note:
            continue
        out[key] = {"priority": priority, "note": note}
    return out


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
        return _normalised(_base_profile())
    merged = _base_profile()
    merged.update(_stored(row))
    merged = _normalised(merged)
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
            "research_areas": profile.get("research_areas") or [],
            "avoid_areas": profile.get("avoid_areas") or [],
            "objectives": _clean_objectives(profile.get("objectives")),
            "publication_preferences": profile.get("publication_preferences") or {},
            "weekly_hours": float(profile.get("weekly_hours") or 0.0),
            "budget_inr": float(profile.get("budget_inr") or 0.0),
            "version": int(profile.get("version") or 0),
            "updated_by": profile.get("updated_by", ""),
            "updated_at": profile.get("updated_at", ""),
        },
        "version": int(profile.get("version") or 0),
        "history": _history(profile.get("history")),
        "completeness": completeness(profile),
        "note": ("the profile is saved on this workstation and reused by topic discovery, "
                 "protocol planning and publication matching. Research areas are starting "
                 "priorities with weights, not restrictions; they record what you say you work "
                 "on and are not evidence that a topic is novel or that a venue is suitable for "
                 "a particular paper. Every edit increments the profile version and is kept in "
                 "the history below so a change can be audited or reverted."),
    }


#: The §5.1 field groups, so an empty profile can say which half of itself is missing instead of
#: showing a wall of blank inputs. Nothing here blocks a run: a researcher who has not decided
#: their comparator jurisdiction yet should still be able to search.
COMPLETENESS_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("subject", "What you work on", ("interests", "legal_subjects", "disciplines")),
    ("jurisdiction", "Primary and comparator jurisdictions",
     ("primary_jurisdictions", "comparator_jurisdictions", "jurisdictions")),
    ("languages", "Languages you read sources in", ("languages",)),
    ("methods", "Methods you can run", ("methodologies",)),
    ("objectives", "What the work is for", ("objectives",)),
    ("capacity", "Time, money and equipment",
     ("weekly_hours", "budget_inr", "hardware_constraints")),
    ("capability", "Skills, databases and models available",
     ("skills", "database_access", "model_constraints")),
)


def completeness(profile: dict[str, Any]) -> dict[str, Any]:
    """Which profile groups are filled, stated as a gap list rather than a score."""
    filled: list[str] = []
    missing: list[str] = []
    for key, label, fields in COMPLETENESS_GROUPS:
        present = False
        for field in fields:
            value = profile.get(field)
            if isinstance(value, dict):
                present = present or bool(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                present = present or float(value) > 0.0
            else:
                present = present or bool(value)
        (filled if present else missing).append(f"{key}:{label}")
    return {
        "filled": filled,
        "missing": missing,
        "note": ("an empty group is a gap in what the system knows about you, not a defect: it "
                 "widens what discovery can assume rather than blocking anything"),
    }


def history(session: Session, limit: int = 20) -> dict:
    profile = stored_profile(session)
    entries = _history(profile.get("history"))
    return {
        "status": "ok",
        "version": int(profile.get("version") or 0),
        "count": len(entries),
        "history": list(reversed(entries))[:max(1, int(limit))],
        "note": "each entry is a snapshot of the fields that changed in that version",
    }


def revert(session: Session, version: int, *, actor: str = "") -> dict:
    """Restore the editable fields recorded in ``version`` as a new version.

    Reverting is itself an edit with a new version number; no history row is deleted.
    """
    entries = _history(stored_profile(session).get("history"))
    match = next((e for e in entries if int(e.get("version") or 0) == int(version)), None)
    if match is None:
        raise ValueError(f"profile version {version} not found")
    snapshot = dict(match.get("after") or {})
    # Derived from LIST_FIELDS rather than written out again: a field added to the profile is
    # revertible the moment it is saveable, and cannot be silently left out of a revert.
    editable = tuple(key for key, _, _ in LIST_FIELDS) + (
        "research_areas", "avoid_areas", "objectives", "publication_preferences",
        "weekly_hours", "budget_inr", "display_name", "affiliation", "orcid",
    )
    payload = {k: snapshot[k] for k in editable if k in snapshot}
    return save(session, payload, actor=actor, change_note=f"reverted to version {version}")


def save(session: Session, payload: dict, *, actor: str = "",
         change_note: str = "") -> dict:
    """Write the profile. Absent list fields clear; absent scalar fields keep their value."""
    row = session.scalar(
        select(models.User).where(models.User.username == PROFILE_USERNAME)
    )
    if row is None:
        row = models.User(username=PROFILE_USERNAME, display_name=actor or "Researcher",
                          preferences={})
        session.add(row)
        session.flush()

    current = _normalised(_base_profile())
    current.update(_stored(row))
    current = _normalised(current)

    before = {
        "display_name": row.display_name or "",
        "affiliation": row.affiliation or "",
        "orcid": row.orcid or "",
        **{key: current.get(key) for key, _, _ in LIST_FIELDS},
        "research_areas": [_copy_area(a) for a in (current.get("research_areas") or [])],
        "avoid_areas": list(current.get("avoid_areas") or []),
        "objectives": _clean_objectives(current.get("objectives")),
        "publication_preferences": dict(current.get("publication_preferences") or {}),
        "weekly_hours": float(current.get("weekly_hours") or 0.0),
        "budget_inr": float(current.get("budget_inr") or 0.0),
    }

    for key, limit, length in LIST_FIELDS:
        if key in payload:
            current[key] = _clean_list(payload.get(key), limit, length)
    if "research_areas" in payload:
        current["research_areas"] = _clean_research_areas(payload.get("research_areas"))
    if "avoid_areas" in payload:
        current["avoid_areas"] = _clean_list(
            payload.get("avoid_areas"), MAX_AVOID_AREAS, 120)
    if "objectives" in payload:
        current["objectives"] = _clean_objectives(payload.get("objectives"))
    if ("primary_jurisdictions" in payload or "comparator_jurisdictions" in payload) \
            and "jurisdictions" not in payload:
        # Writing the split recomputes the flat list, which is what venue matching and the protocol
        # dossier read. A jurisdiction in both columns is listed once. Writing the flat field on its
        # own still works; the split simply becomes out of date and the view shows both.
        union = list(current.get("primary_jurisdictions") or [])
        union += [j for j in (current.get("comparator_jurisdictions") or []) if j not in union]
        current["jurisdictions"] = _clean_list(union, 20, 80)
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
    after = {
        "display_name": row.display_name or "",
        "affiliation": row.affiliation or "",
        "orcid": row.orcid or "",
        **{key: current.get(key) for key, _, _ in LIST_FIELDS},
        "research_areas": [_copy_area(a) for a in (current.get("research_areas") or [])],
        "avoid_areas": list(current.get("avoid_areas") or []),
        "objectives": _clean_objectives(current.get("objectives")),
        "publication_preferences": dict(current.get("publication_preferences") or {}),
        "weekly_hours": float(current.get("weekly_hours") or 0.0),
        "budget_inr": float(current.get("budget_inr") or 0.0),
    }
    changed = sorted(k for k in after if before.get(k) != after.get(k))
    version = int(current.get("version") or 0) + 1
    entries = _history(current.get("history"))
    entries.append({
        "version": version,
        "at": current["updated_at"],
        "by": actor,
        "changed_fields": changed,
        "note": change_note[:300],
        "after": after,
    })
    current["version"] = version
    current["history"] = entries[-MAX_HISTORY:]
    blob = dict(row.preferences if isinstance(row.preferences, dict) else {})
    blob[PROFILE_KEY] = current
    row.preferences = blob

    session.flush()
    from legalresearch.services import profile_versions

    profile_versions.record(
        session, version=version, snapshot=after, before=before, changed=changed,
        reason=change_note, source="edit", actor=actor,
    )
    return view(session)


def _copy_area(area: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": area.get("key", ""),
        "name": area.get("name", ""),
        "weight": float(area.get("weight") or 0.0),
        "sub_interests": list(area.get("sub_interests") or []),
    }


def defaults() -> dict:
    """The shipped default profile, without reading or writing the database."""
    base = _normalised(_base_profile())
    return {
        "status": "ok",
        "profile": {
            "display_name": "",
            "affiliation": "",
            "orcid": "",
            **{key: list(base.get(key) or []) for key, _, _ in LIST_FIELDS},
            "research_areas": [_copy_area(a) for a in base.get("research_areas") or []],
            "avoid_areas": list(base.get("avoid_areas") or []),
            "objectives": dict(base.get("objectives") or {}),
            "publication_preferences": dict(base.get("publication_preferences") or {}),
            "weekly_hours": float(base.get("weekly_hours") or 0.0),
            "budget_inr": float(base.get("budget_inr") or 0.0),
            "version": 0,
            "updated_by": "",
            "updated_at": "",
        },
        "objective_kinds": [{"key": key, "label": label} for key, label in OBJECTIVE_KINDS],
        "note": ("shipped starting priorities only: they record what a researcher says they "
                 "work on and are not evidence that a topic is novel or that a venue is "
                 "suitable. Restoring defaults preserves the researcher identity fields and "
                 "writes the defaults as a new version; older versions stay in history."),
    }


def reset_to_defaults(session: Session, *, actor: str = "") -> dict:
    """Write the shipped defaults as a new version, preserving history and identity fields."""
    base = _normalised(_base_profile())
    payload: dict[str, Any] = {key: [] for key, _, _ in LIST_FIELDS}
    payload.update({
        "research_areas": [_copy_area(a) for a in base.get("research_areas") or []],
        "avoid_areas": [],
        "objectives": {},
        "publication_preferences": {},
        "weekly_hours": 0.0,
        "budget_inr": 0.0,
    })
    return save(session, payload, actor=actor, change_note="reset to shipped default profile")


def research_intelligence(session: Session) -> dict:
    """The researcher-stated configuration consumed by topic scoring, planning and venue matching.

    Every key is something the researcher *said*, and the payload says so downstream: a plan that
    reads `profile:languages` cites the profile as its source, not the literature. Absent fields
    come back empty rather than guessed, so an unset profile widens a plan instead of skewing it.
    """
    profile = stored_profile(session)
    return {
        "research_areas": list(profile.get("research_areas") or []),
        "avoid_areas": list(profile.get("avoid_areas") or []),
        "weekly_hours": float(profile.get("weekly_hours") or 0.0),
        "budget_inr": float(profile.get("budget_inr") or 0.0),
        "jurisdictions": list(profile.get("jurisdictions") or []),
        "primary_jurisdictions": list(profile.get("primary_jurisdictions") or []),
        "comparator_jurisdictions": list(profile.get("comparator_jurisdictions") or []),
        "languages": list(profile.get("languages") or []),
        "skills": list(profile.get("skills") or []),
        "hardware_constraints": list(profile.get("hardware_constraints") or []),
        "database_access": list(profile.get("database_access") or []),
        "model_constraints": list(profile.get("model_constraints") or []),
        "objectives": _clean_objectives(profile.get("objectives")),
        "methodologies": list(profile.get("methodologies") or []),
        "disciplines": list(profile.get("disciplines") or []),
        "legal_subjects": list(profile.get("legal_subjects") or []),
        "technology_interests": list(profile.get("technology_interests") or []),
        "financial_interests": list(profile.get("financial_interests") or []),
        "interests": list(profile.get("interests") or []),
    }


def journal_preferences(session: Session) -> dict:
    """Outlet preferences for venue matching, preferring a project's own overrides.

    The caller supplies the project override when it has one; this is the fallback the profile
    provides so a researcher sets their defaults once instead of per project.
    """
    profile = stored_profile(session)
    prefs = profile.get("publication_preferences")
    return dict(prefs) if isinstance(prefs, dict) else {}


__all__ = [
    "DEFAULT_RESEARCH_AREAS",
    "OBJECTIVE_KINDS",
    "PROFILE_USERNAME",
    "completeness",
    "defaults",
    "history",
    "journal_preferences",
    "research_intelligence",
    "reset_to_defaults",
    "revert",
    "save",
    "stored_profile",
    "view",
]
