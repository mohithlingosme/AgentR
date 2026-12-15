"""Versioned venue requirements and compliance against a fixed manuscript.

A journal's requirements are captured as immutable snapshots. Compliance is measured
against a named snapshot version; nothing here edits the manuscript, and a word-limit
overshoot is a blocking finding for submission, never a licence to trim text silently.
Absent requirements stay UNKNOWN rather than being scored as satisfied.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.normalise import clean_ws
from legalresearch.services.projects import audit

PASS = "PASS"
WARNING = "WARNING"
BLOCKING = "BLOCKING"
UNKNOWN = "UNKNOWN"

STANDARD_KEYS = (
    "word_limit_min", "word_limit_max", "abstract_limit", "citation_style",
    "keywords_max", "ai_policy", "formatting", "submission_procedure", "fees", "deadline",
)


def _hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def latest_snapshot(session: Session, journal_id: int) -> models.JournalRequirement | None:
    return session.scalar(
        select(models.JournalRequirement)
        .where(models.JournalRequirement.journal_id == journal_id)
        .order_by(models.JournalRequirement.version.desc())
    )


def capture_snapshot(
    session: Session,
    project_id: int,
    journal_id: int,
    requirements: dict,
    *,
    source_url: str = "",
    captured_from: str = "MANUAL",
    actor: str = "researcher",
    notes: str = "",
) -> models.JournalRequirement:
    """Store one immutable requirement snapshot and return it."""
    journal = session.get(models.Journal, journal_id)
    if journal is None or journal.project_id != project_id:
        raise ValueError("journal not found in this project")
    payload = {str(key): value for key, value in (requirements or {}).items()}
    unknowns = [key for key in STANDARD_KEYS
                if payload.get(key) in (None, "", [])]
    if unknowns:
        payload["unknowns"] = sorted(set(payload.get("unknowns") or []) | set(unknowns))
    version = int(session.scalar(
        select(func.max(models.JournalRequirement.version))
        .where(models.JournalRequirement.journal_id == journal_id)
    ) or 0) + 1
    row = models.JournalRequirement(
        project_id=project_id, journal_id=journal_id, version=version,
        requirements=payload, source_url=clean_ws(source_url),
        captured_from=str(captured_from or "MANUAL").upper(),
        captured_by=clean_ws(actor)[:64], content_hash=_hash(payload), notes=clean_ws(notes),
    )
    session.add(row)
    session.flush()
    audit(session, project_id, "journal.requirements_captured", "journal_requirement", row.id,
          after={"journal": journal.code, "version": version, "source_url": row.source_url,
                 "captured_from": row.captured_from, "unknowns": payload.get("unknowns", [])},
          actor=actor or "researcher",
          actor_kind="AGENT" if str(captured_from).upper() == "MACHINE" else "USER")
    return row


def _fallback_requirements(journal: models.Journal) -> dict:
    import re

    text = (journal.notes or "").lower()
    limit = re.search(r"(\d{3,5})\s*(?:\+/-\s*)?(?:words|word)", text)
    payload: dict[str, Any] = {
        "word_limit_max": int(limit.group(1)) if limit else None,
        "citation_style": None,
        "ai_policy": None,
        "formatting": None,
    }
    payload["unknowns"] = [key for key in STANDARD_KEYS
                           if payload.get(key) in (None, "", [])]
    return payload


def compliance_report(session: Session, journal: models.Journal,
                      manuscript: models.ManuscriptVersion) -> dict:
    snapshot = latest_snapshot(session, journal.id)
    if snapshot is not None:
        requirements = dict(snapshot.requirements or {})
        version = int(snapshot.version)
        source_url = snapshot.source_url
        captured_from = snapshot.captured_from
    else:
        requirements = _fallback_requirements(journal)
        version = 0
        source_url = journal.author_guidelines_url or ""
        captured_from = "JOURNAL_RECORD_NOT_VENUE_PAGE"

    checks: list[dict] = []

    def add(name: str, state: str, finding: str, *, expected: Any = None,
            actual: Any = None) -> None:
        checks.append({"check": name, "state": state, "finding": finding,
                       "expected": expected, "actual": actual})

    limit = requirements.get("word_limit_max")
    words = int(manuscript.word_count or len((manuscript.body_markdown or "").split()))
    if limit in (None, ""):
        add("word_limit", UNKNOWN, "no word limit is recorded in this requirement snapshot")
    elif words <= int(limit):
        add("word_limit", PASS, f"{words} words is within the recorded limit",
            expected=int(limit), actual=words)
    else:
        add("word_limit", BLOCKING,
            (f"{words} words exceeds the recorded limit of {int(limit)}. The manuscript is "
             "not edited automatically; shortening is an authorial decision."),
            expected=int(limit), actual=words)

    abstract_limit = requirements.get("abstract_limit")
    abstract_words = len(clean_ws(manuscript.abstract or "").split())
    if abstract_limit in (None, ""):
        add("abstract_limit", UNKNOWN, "no abstract limit is recorded")
    elif abstract_words <= int(abstract_limit):
        add("abstract_limit", PASS, f"abstract of {abstract_words} words fits",
            expected=int(abstract_limit), actual=abstract_words)
    else:
        add("abstract_limit", BLOCKING,
            f"abstract of {abstract_words} words exceeds the recorded limit of "
            f"{int(abstract_limit)}", expected=int(abstract_limit), actual=abstract_words)

    keywords_max = requirements.get("keywords_max")
    keyword_count = len(manuscript.keywords or [])
    if keywords_max in (None, ""):
        add("keywords", UNKNOWN, "no keyword limit is recorded")
    elif keyword_count <= int(keywords_max):
        add("keywords", PASS, f"{keyword_count} keywords fits",
            expected=int(keywords_max), actual=keyword_count)
    else:
        add("keywords", WARNING,
            f"{keyword_count} keywords exceeds the recorded maximum of {int(keywords_max)}; "
            "dropping a keyword is an authorial choice", expected=int(keywords_max),
            actual=keyword_count)

    required_style = requirements.get("citation_style")
    if not required_style:
        add("citation_style", UNKNOWN, "the venue's required citation style is not recorded")
    elif clean_ws(str(required_style)).lower() == clean_ws(manuscript.citation_style).lower():
        add("citation_style", PASS, f"manuscript style matches {required_style}",
            expected=required_style, actual=manuscript.citation_style)
    else:
        add("citation_style", WARNING,
            (f"manuscript is in {manuscript.citation_style}; the venue records "
             f"{required_style}. Conversion must preserve every citation and pinpoint."),
            expected=required_style, actual=manuscript.citation_style)

    ai_policy = requirements.get("ai_policy")
    if ai_policy:
        add("ai_policy", WARNING,
            f"the venue's AI policy is recorded as {clean_ws(str(ai_policy))[:300]}; the "
            "author must make the disclosure the policy requires")
    else:
        add("ai_policy", UNKNOWN, "no AI-use policy is recorded; confirm before disclosure")

    for key, label in (("formatting", "formatting"), ("submission_procedure", "submission"),
                       ("fees", "fees"), ("deadline", "deadline")):
        value = requirements.get(key)
        if value:
            add(key, WARNING, f"{label} requirement recorded: {clean_ws(str(value))[:400]}")
        else:
            add(key, UNKNOWN, f"no {label} requirement is recorded")

    blocking = [check for check in checks if check["state"] == BLOCKING]
    unknown = [check["check"] for check in checks if check["state"] == UNKNOWN]
    return {
        "journal_code": journal.code,
        "manuscript_id": manuscript.id,
        "manuscript_version": int(manuscript.version or 0),
        "requirement_version": version,
        "requirement_source_url": source_url,
        "captured_from": captured_from,
        "checks": checks,
        "blocking": [check["check"] for check in blocking],
        "unknowns": unknown,
        "compliant": not blocking,
        "substance_unchanged": True,
        "note": ("compliance measures the fixed manuscript against a named requirement "
                 "snapshot; it never edits the manuscript or weakens the argument"),
    }


__all__ = [
    "BLOCKING",
    "PASS",
    "STANDARD_KEYS",
    "UNKNOWN",
    "WARNING",
    "capture_snapshot",
    "compliance_report",
    "latest_snapshot",
]
