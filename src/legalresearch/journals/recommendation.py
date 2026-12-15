"""Publication-target recommendation built on stored evidence only.

The score is computed in Python by :func:`legalresearch.journals.discovery.score_journal`
and never by a language model. A model may explain a score elsewhere; it cannot change it,
cannot clear an integrity warning, and cannot invent an acceptance rate, impact factor,
review time or indexing status.

Every venue is reported across twelve due-diligence dimensions with one of six states:
``VERIFIED``, ``PARTIAL``, ``UNVERIFIED``, ``INSUFFICIENT``, ``DISCONTINUED`` or
``NO_RECORD``. Absence of a check is never worded as absence of the thing checked.

Nothing here submits, contacts an editor, pays a fee, or recommends a venue whose integrity
flags block it. CFP availability is reported separately and is explicitly not legitimacy.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.cfp import service as cfp_service
from legalresearch.db import models
from legalresearch.journals.discovery import (
    MATCH_WEIGHTS, apc_inr_estimate, match_to_manuscript, remaining_budget_inr,
)
from legalresearch.journals.issn import is_valid_issn

VERIFIED = "VERIFIED"
PARTIAL = "PARTIAL"
UNVERIFIED = "UNVERIFIED"
INSUFFICIENT = "INSUFFICIENT"
DISCONTINUED = "DISCONTINUED"
NO_RECORD = "NO_RECORD"

PICK_LABELS = ("best", "second", "third")

_HARD_FLAGS = {
    "TITLE_ISSN_MISMATCH", "ISSN_CHECKSUM_INVALID", "NO_ISSN",
    "OPENALEX_FLAGS_SUSPECTED_HIJACKED", "IMPLAUSIBLE_REVIEW_SPEED",
    "SCOPE_COVERS_EVERY_FIELD", "NEAR_DUPLICATE_TITLE_DIFFERENT_ISSN",
}
_ARCHIVE_TERMS = re.compile(r"(archiv|portico|clockss|lockss|preservation|doaj seal)", re.I)
_AI_TERMS = re.compile(r"(artificial intelligence|generative ai|large language model|\bai\b)", re.I)
_ETHICS_TERMS = re.compile(r"(ethic|plagiar|misconduct|conflict of interest|retraction)", re.I)
_DISCONTINUED_TERMS = re.compile(r"(discontinued|ceased publication|no longer published|"
                                 r"publication ceased)", re.I)


def _dim(state: str, evidence: str, *, checked_at: Any = None) -> dict:
    return {
        "state": state,
        "evidence": evidence,
        "checked_at": (checked_at.isoformat() if isinstance(checked_at, datetime)
                       else (str(checked_at) if checked_at else None)),
    }


def _recorded_register(journal: models.Journal, names: tuple[str, ...]) -> list[str]:
    hits = []
    for check in (journal.indexing_checks or []):
        if not isinstance(check, dict) or not check.get("verified"):
            continue
        if str(check.get("index") or "").lower() in names:
            hits.append(str(check.get("index")))
    return sorted(set(hits))


def verification_dimensions(journal: models.Journal) -> dict[str, dict]:
    """Twelve checks with the record that supports each state.

    A machine may reach PARTIAL for a policy it actually read (quoted from the venue's own
    page). VERIFIED is reserved for records a check actually confirmed, and the official
    ISSN register, Scopus/WoS/UGC-CARE membership remain human-only look-ups.
    """
    issns = [v for v in (journal.issn_print, journal.issn_electronic, journal.oissn) if v]
    valid = [v for v in issns if is_valid_issn(v)]
    corroborated = _recorded_register(journal, ("doaj", "crossref", "openalex"))
    flags = {str(f) for f in (journal.red_flags or [])}
    notes = journal.notes or ""
    checked = journal.last_checked_at

    if not issns:
        identity = _dim(UNVERIFIED, "no ISSN is recorded, so identity has no identifier to check")
    elif not valid:
        identity = _dim(UNVERIFIED, f"recorded ISSN(s) {', '.join(issns)} fail the mod-11 "
                                    "checksum and cannot be valid registrations")
    elif corroborated:
        identity = _dim(PARTIAL, "title and ISSN corroborated by "
                                 f"{', '.join(corroborated)}; the official ISSN register is a "
                                 "human look-up", checked_at=checked)
    else:
        identity = _dim(UNVERIFIED, "ISSN checksum is valid but no register record returned it; "
                                    "this is unverified, not proof of absence", checked_at=checked)

    if not issns:
        issn_state = _dim(NO_RECORD, "no ISSN on the record")
    elif not valid:
        issn_state = _dim(UNVERIFIED, "the recorded ISSN fails the checksum")
    elif corroborated:
        issn_state = _dim(PARTIAL, "corroborated by " + ", ".join(corroborated)
                          + "; ISSN International Centre portal remains a human check",
                          checked_at=checked)
    else:
        issn_state = _dim(UNVERIFIED, "valid checksum, no third-party mirror confirmed it",
                          checked_at=checked)

    if journal.publisher:
        publisher = _dim(UNVERIFIED, f"publisher recorded as {journal.publisher!r}; the entity "
                                     "itself has not been independently confirmed")
    else:
        publisher = _dim(NO_RECORD, "no publisher recorded")

    if _DISCONTINUED_TERMS.search(notes):
        website = _dim(DISCONTINUED, "the stored record describes the venue as discontinued or "
                                     "ceased; confirm before any submission", checked_at=checked)
    elif journal.homepage and checked:
        website = _dim(PARTIAL, f"homepage {journal.homepage!r} recorded and the venue has been "
                                "checked at least once", checked_at=checked)
    elif journal.homepage:
        website = _dim(UNVERIFIED, f"homepage recorded as {journal.homepage!r}; not yet read")
    else:
        website = _dim(NO_RECORD, "no homepage recorded")

    if "EDITORIAL_BOARD_ABSENT" in flags:
        editorial = _dim(UNVERIFIED, "no editorial board could be found in the stored record")
    elif journal.editorial_board_notes and "found 0 entry" not in journal.editorial_board_notes:
        editorial = _dim(PARTIAL, journal.editorial_board_notes[:400], checked_at=checked)
    else:
        editorial = _dim(NO_RECORD, "no editorial-board reading is recorded")

    if journal.peer_review_policy and journal.peer_review_basis:
        review = _dim(PARTIAL, f"statement read: {journal.peer_review_basis[:300]}")
    elif journal.peer_review_policy:
        review = _dim(UNVERIFIED, f"policy text recorded: {journal.peer_review_policy[:300]}")
    else:
        review = _dim(NO_RECORD, "no peer-review statement recorded")

    if "PUBLICATION_ETHICS_POLICY_ABSENT" in flags:
        ethics = _dim(UNVERIFIED, "no publication-ethics policy was found in the stored record")
    elif _ETHICS_TERMS.search(notes):
        ethics = _dim(PARTIAL, "the stored notes contain an ethics/plagiarism statement; read "
                               "the venue's own policy before relying on it")
    else:
        ethics = _dim(NO_RECORD, "no publication-ethics policy recorded")

    archive_hit = _ARCHIVE_TERMS.search(notes)
    if archive_hit:
        archiving = _dim(PARTIAL, f"stored notes mention {archive_hit.group(0)!r}; confirm the "
                                  "preservation arrangement with the venue")
    else:
        archiving = _dim(NO_RECORD, "no archiving/preservation arrangement recorded")

    estimate = apc_inr_estimate(journal)
    if journal.APC_verified:
        fees = _dim(VERIFIED, f"fee statement read from the venue: {journal.APC_amount or 'zero'}")
    elif estimate.get("amount") is not None:
        fees = _dim(UNVERIFIED, f"fee recorded as {journal.APC_amount or estimate.get('note')}; "
                                "not confirmed on the venue's own page")
    else:
        fees = _dim(NO_RECORD, "no fee figure recorded; unknown is not zero")

    if journal.author_guidelines_url:
        guidelines = _dim(UNVERIFIED, f"guidelines URL recorded as "
                                      f"{journal.author_guidelines_url!r}; requirements not yet "
                                      "extracted into a versioned checklist")
    else:
        guidelines = _dim(NO_RECORD, "no author-guidelines URL recorded")

    ai_hit = _AI_TERMS.search(notes)
    if ai_hit:
        ai_policy = _dim(PARTIAL, f"stored notes mention {ai_hit.group(0)!r}; read the venue's "
                                  "own AI policy before disclosing use")
    else:
        ai_policy = _dim(NO_RECORD, "no AI-use policy recorded")

    verified_indexes = [str(c.get("index")) for c in (journal.indexing_checks or [])
                        if isinstance(c, dict) and c.get("verified")]
    if verified_indexes:
        indexing = _dim(PARTIAL, "register checks recorded: " + ", ".join(sorted(
            set(verified_indexes))) + "; Scopus/WoS/UGC-CARE membership remains a human "
            "content-list check")
    elif journal.indexing_claims:
        indexing = _dim(UNVERIFIED, "the venue claims indexing, but no check has confirmed it")
    else:
        indexing = _dim(NO_RECORD, "no indexing record or claim stored")

    return {
        "identity": identity,
        "issn_registration": issn_state,
        "publisher": publisher,
        "website": website,
        "editorial_board": editorial,
        "peer_review": review,
        "publication_ethics": ethics,
        "archiving": archiving,
        "fees": fees,
        "author_guidelines": guidelines,
        "ai_policy": ai_policy,
        "indexing": indexing,
    }


def integrity(journal: models.Journal, match_flags: list[str]) -> dict:
    flags = sorted({str(f) for f in (journal.red_flags or [])} | set(match_flags or []))
    state = str(journal.legitimacy_state or "").upper()
    blocking = (
        state == "REJECTED"
        or "LEGITIMACY_REJECTED" in flags
        or "LEGITIMACY_QUESTIONABLE" in flags
        or "SUSPECTED_HIJACKED_IN_OPENALEX" in flags
        or bool(set(flags) & _HARD_FLAGS)
    )
    return {
        "state": state or "UNKNOWN",
        "warnings": flags,
        "blocking": blocking,
        "cannot_be_overridden": True,
        "note": ("an integrity warning blocks a recommendation; no model or score can clear it. "
                 "Only a named human can change a legitimacy verdict after checking the source"),
    }


def _venue_view(journal: models.Journal, row: dict) -> dict:
    return {
        "journal_id": journal.id,
        "code": journal.code,
        "title": journal.title,
        "publisher": journal.publisher,
        "issn": journal.issn_print or journal.issn_electronic,
        "homepage": journal.homepage,
        "guidelines_url": journal.author_guidelines_url,
        "score": row["score"],
        "weights": dict(MATCH_WEIGHTS),
        "components": row["components"],
        "flags": row["flags"],
        "fit_rationale": row.get("rationale") or journal.match_rationale,
        "verification": verification_dimensions(journal),
        "integrity": integrity(journal, row["flags"]),
    }


def recommend_targets(session: Session, project_id: int, *,
                      manuscript_id: int | None = None,
                      cfp_limit: int = 5) -> dict:
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ValueError("project not found")
    manuscript = None
    if manuscript_id is not None:
        manuscript = session.get(models.ManuscriptVersion, manuscript_id)
        if manuscript is not None and manuscript.project_id != project_id:
            raise ValueError("manuscript belongs to another project")
    if manuscript is None:
        manuscript = session.scalar(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == project_id)
            .order_by(models.ManuscriptVersion.version.desc())
        )
    rows = match_to_manuscript(session, project_id, manuscript or "", persist=False)
    views = []
    for row in rows:
        journal = session.get(models.Journal, row["journal_id"])
        if journal is not None:
            views.append(_venue_view(journal, row))

    eligible = [v for v in views if not v["integrity"]["blocking"] and v["score"] > 0]
    picks = []
    for label, view in zip(PICK_LABELS, eligible[:3]):
        picks.append({"label": label} | view)

    cfp = cfp_service.recommend(session, project, limit=max(1, min(cfp_limit, 20)),
                                persist=False)
    active_cfps = [item for item in cfp.get("recommendations", [])
                   if str(item.get("status") or "").upper() not in ("CLOSED", "EXPIRED")]
    return {
        "status": "ok",
        "project": project.code,
        "manuscript": None if manuscript is None else {
            "id": manuscript.id, "version": int(manuscript.version or 0),
            "title": (manuscript.title or "")[:220],
            "words": int(manuscript.word_count or 0),
            "status": str(manuscript.status),
        },
        "score_basis": "deterministic Python score; a model may explain, never compute or upgrade",
        "weights": dict(MATCH_WEIGHTS),
        "considered": len(views),
        "eligible": len(eligible),
        "picks": picks,
        "alternatives": eligible[3:8],
        "blocked": [v for v in views if v["integrity"]["blocking"]],
        "active_cfps": active_cfps,
        "cfp_count": len(active_cfps),
        "remaining_budget_inr": remaining_budget_inr(session, project_id),
        "integrity_warnings_cannot_be_overridden": True,
        "cfp_availability_is_not_legitimacy": True,
        "never_claimed": [
            "acceptance rate", "impact factor", "review time", "indexing membership",
            "guaranteed publication", "editorial interest",
        ],
        "human_gate": {
            "gate": "JOURNAL_SELECTION",
            "statement": ("choosing a target is a named human decision; this function prepares "
                          "evidence and a reading order only"),
        },
        "no_submission": True,
    }


__all__ = [
    "DISCONTINUED",
    "INSUFFICIENT",
    "NO_RECORD",
    "PARTIAL",
    "PICK_LABELS",
    "UNVERIFIED",
    "VERIFIED",
    "integrity",
    "recommend_targets",
    "verification_dimensions",
]
