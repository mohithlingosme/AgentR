"""Shortlisting and submission-package preparation. Package preparation only, always.

There is no transmission path in this module
--------------------------------------------
Nothing here posts a manuscript, uploads a file, pays a fee or sends an email. A prepared
package is a directory of files on the researcher's own disk plus a `PublicationSubmission`
row sitting at `submission_approval_state=PENDING`.

Two guards enforce that rather than merely document it:

  * `refuse_auto_submission()` raises `PermissionError` unconditionally. Any caller that
    wants to actually submit reaches this function and stops there. It is wired into
    `prepare_submission_package()` through the `submit`/`transmit` parameters, so asking the
    packager to submit is a hard error rather than a silent no-op.
  * `assert_not_submitted()` re-reads the row after writing it and refuses if anything has
    put it past PREPARED/PENDING without a human decision and a manually recorded date.

`NO_AUTO_SUBMISSION` is a module constant that no function in this package assigns.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
from pathlib import Path
from typing import Any, NoReturn

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.citation.bibliography import (
    build_bibliography, dedupe_bibliography, group_bibliography,
)
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.domain.normalise import clean_ws
from legalresearch.domain.timeutils import utc_now
from legalresearch.evidence import ledger as evidence_ledger
from legalresearch.journals import requirements as venue_requirements
from legalresearch.journals.discovery import (
    apc_inr_estimate, match_to_manuscript, record_assessment, remaining_budget_inr,
)
from legalresearch.journals.issn import is_valid_issn, issn_portal_url, normalise_issn
from legalresearch.journals.legitimacy import CANDIDATE_INDEXES, NOT_CHECKED
from legalresearch.manuscript import docx_export, mdparse, pdf_export, references
from legalresearch.services.projects import audit, next_code, request_approval

log = logging.getLogger(__name__)

#: Tripwire constant. No code in legalresearch assigns to this; tests read it.
NO_AUTO_SUBMISSION = True

PLACEHOLDER = "[RESEARCHER TO COMPLETE]"

#: States a machine-prepared package is allowed to sit in.
ALLOWED_MACHINE_STATES = {"PREPARED", "DRAFT", "REVIEWING"}


# --------------------------------------------------------------------------- no-submission
def refuse_auto_submission(destination: str = "") -> NoReturn:
    """The only behaviour any submission attempt is allowed to have: refuse, loudly."""
    where = f" (destination offered: {destination})" if destination else ""
    raise PermissionError(
        "LexResearch AI does not submit manuscripts. This platform prepares a submission package "
        f"and stops{where}. Submitting to a journal portal or emailing an editor is a human "
        "act: it needs the SUBMIT_PAPER approval gate resolved by a named person, and paying "
        "an APC additionally needs MAKE_PAYMENT. Nothing in this package will ever POST a "
        "manuscript anywhere."
    )


def assert_not_submitted(session: Session, submission_id: int | None = None, *,
                         action: str = "verify", actor: str = "journal_shortlist_agent"
                         ) -> dict:
    """Confirm the package is prepared and not submitted; refuse automated state changes.

    Raises `PermissionError` when the row claims to be submitted without a human decision and
    a manually recorded submission date, or when an automated caller asks for a state change
    away from PREPARED.
    """
    submission = session.get(models.PublicationSubmission, submission_id) if submission_id else None
    if submission is None:
        raise ValueError("submission not found")
    state = str(submission.submission_approval_state or "")
    submitted = str(submission.status or "").upper() not in ALLOWED_MACHINE_STATES
    if submitted:
        if not submission.submitted_manually_on:
            raise PermissionError(
                f"{submission.code} is in status {submission.status} with no "
                f"`submitted_manually_on` date. A submission either happened by a human hand "
                f"(record that date) or it did not happen; a machine cannot leave it ambiguous."
            )
        if state != ApprovalState.APPROVED.value and state != "APPROVED":
            raise PermissionError(
                f"{submission.code} is marked submitted but its submission_approval_state is "
                f"{state or 'unset'} — no human approved this gate."
            )
        return {"submitted": True, "by_hand_on": str(submission.submitted_manually_on),
                "code": submission.code, "approval_state": state,
                "note": "recorded as submitted manually by the researcher; this platform "
                        "never performs the submission itself"}
    if str(action).lower() in {"submit", "transmit", "send", "upload", "mark_submitted"}:
        refuse_auto_submission(f"requested action {action!r} on {submission.code}")
    return {"submitted": False, "code": submission.code, "status": submission.status,
            "approval_state": state or str(submission.submission_approval_state),
            "note": "package prepared only; awaiting a human decision at the SUBMIT_PAPER gate"}


# ------------------------------------------------------------------------------ shortlist
def rank_shortlist(session: Session, project_id: int, top_n: int = 8,
                   *, manuscript_id: int | None = None,
                   subjects: list[str] | None = None,
                   jurisdictions: list[str] | None = None,
                   style_hint: str = "") -> list[dict]:
    """Re-score the project's journals for the manuscript and assign ranks 1..top_n.

    Ranks are a reading order, not an endorsement: every row keeps its own
    `match_rationale`, and `selected_for_submission` is deliberately left to a human. Both writes
    are archived first (`discovery.record_assessment`), so the score a venue held before this run —
    and the weighting that produced it — can still be read after the live columns move on.
    """
    manuscript = None
    if manuscript_id:
        manuscript = session.get(models.ManuscriptVersion, manuscript_id)
    if manuscript is None:
        manuscript = session.scalar(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == project_id)
            .order_by(models.ManuscriptVersion.version.desc())
        )

    project = session.get(models.ResearchProject, project_id)
    jurisdictions = jurisdictions or ([project.jurisdiction] if project and project.jurisdiction else [])

    scored = match_to_manuscript(session, project_id, manuscript or "", subjects,
                                 jurisdictions, style_hint)
    for row in scored:
        journal = session.get(models.Journal, row["journal_id"])
        if journal is not None:
            journal.shortlisted_rank = None
    session.flush()

    ranked: list[dict] = []
    # A venue this platform could not corroborate at all is not something to put in front of
    # a researcher as a shortlist entry, so REJECTED never appears and QUESTIONABLE is capped.
    eligible = [r for r in scored if r.get("legitimacy_state") != "REJECTED"]
    for position, row in enumerate(eligible[:top_n], start=1):
        journal = session.get(models.Journal, row["journal_id"])
        if journal is None:
            continue
        journal.shortlisted_rank = position
        row["rank"] = position
        row["shortlisted"] = True
        line = (f"Shortlist position {position} of {min(top_n, len(eligible))}. "
                + (journal.match_rationale or ""))
        # The position line is what the live row is about to say, so that is what gets archived.
        record_assessment(session, journal, dict(row, rationale=line),
                          project_id=project_id, stage="shortlisted",
                          text_hash=row.get("text_hash", ""), manuscript=manuscript,
                          position=position, actor="journal_shortlist_agent", actor_kind="AGENT")
        journal.match_rationale = line[:4000]
        ranked.append(row)
    session.flush()
    audit(session, project_id, "journals.shortlisted", "journal", "",
          after={"top_n": top_n, "ranked": [(r["code"], r["rank"], r["score"]) for r in ranked],
                 "note": "ranks are a reading order; selected_for_submission is a human call"},
          actor="journal_shortlist_agent", actor_kind="AGENT")
    return ranked


# ------------------------------------------------------------------------ anonymisation
def anonymise_text(text: str, author_identity: list[str] | None = None) -> tuple[str, list[str]]:
    """Strip author identifiers from manuscript text. Returns (clean_text, applied_edits).

    Best-effort by design: it removes the identity strings supplied by the caller, then
    sweeps email addresses and ORCID iDs, then removes an obviously author-identifying
    acknowledgements/funding line. It cannot promise anonymity — a name embedded in prose, a
    self-citation written in the first person, or an institutional detail in a footnote will
    survive. The checklist carries that as a human task.
    """
    out = text or ""
    edits: list[str] = []
    for identity in [clean_ws(str(i)) for i in (author_identity or []) if clean_ws(str(i))]:
        if len(identity) < 2:
            continue
        pattern = re.compile(re.escape(identity), re.IGNORECASE)
        out, hits = pattern.subn(f"[{PLACEHOLDER}]", out)
        if hits:
            edits.append(f"removed {hits} occurrence(s) of a supplied identity string "
                         f"({identity[:2]}***)")
    emails = re.findall(r"[\w.+\-]+@[\w\-]+\.[A-Za-z]{2,}", out)
    if emails:
        out = re.sub(r"[\w.+\-]+@[\w\-]+\.[A-Za-z]{2,}", f"[{PLACEHOLDER} email]", out)
        edits.append(f"masked {len(emails)} email address(es)")
    orcids = re.findall(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b", out)
    if orcids:
        out = re.sub(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b", f"[{PLACEHOLDER} ORCID]", out)
        edits.append(f"masked {len(orcids)} ORCID iD(s)")
    phone_hits = re.findall(r"(?:\+?\d{1,3}[\s-]?)?(?:9\d{9}|\d{10})", out)
    if phone_hits:
        out = re.sub(r"(?:\+?\d{1,3}[\s-]?)?(?:9\d{9}|\d{10})", f"[{PLACEHOLDER} phone]", out)
        edits.append(f"masked {len(phone_hits)} plausible phone number(s)")
    acknowledgements = re.compile(
        r"(?im)^\s*(?:#+\s*)?(acknowledg(?:e)?ments?|author(?:s)? notes?|biographical note[s]?|"
        r"about the author[s]?|funding|declaration[s]? of (?:interest|conflict))\s*$\n+.*?"
        r"(?=\n#{1,3}\s|\Z)", re.S)
    if acknowledgements.search(out):
        out = acknowledgements.sub(lambda m: f"## [{PLACEHOLDER} review before submitting]\n"
                                             f"{m.group(1)}\n\n{PLACEHOLDER}\n", out)
        edits.append("blanked acknowledgement/biography/funding/declaration blocks")
    if not edits:
        edits.append("no supplied identity string, email, ORCID or phone pattern was found; "
                     "the text was left substantively unchanged")
    return out, edits


# ------------------------------------------------------------------- package construction
def _checklist_rows(journal: models.Journal, manuscript: models.ManuscriptVersion | None,
                    gaps: list[str], verified_indexes: list[str],
                    not_checked_indexes: list[str]) -> list[dict]:
    issn = normalise_issn(journal.issn_print or journal.issn_electronic)
    portal = issn_portal_url(issn) or "https://portal.issn.org/"
    # If no indexing check has ever been run on this row, the checklist must say so rather than
    # presenting an empty "still to check" list, which would read as "all done".
    pending = ", ".join(not_checked_indexes) if not_checked_indexes else (
        "nothing recorded yet — no indexing check has been run, so every candidate index stands "
        "at NOT_CHECKED: " + ", ".join(CANDIDATE_INDEXES))
    items: list[dict] = [
        {"id": "journal-selection",
         "text": f"A named researcher has chosen {journal.title} and the JOURNAL_SELECTION "
                 f"gate has been approved by that person (this platform only ranks candidates).",
         "why": "journal choice is an approval gate, not an inference"},
        {"id": "issn-confirmed",
         "text": f"Confirm ISSN {issn or '(none recorded)'} against the ISSN International "
                 f"Centre record at {portal} and check the registered title matches exactly.",
         "why": "the ISSN International Centre register is the authoritative source; the "
                "Crossref/OpenAlex/DOAJ values on this row are third-party mirrors"},
        {"id": "guidelines-read",
         "text": f"Read the journal's own author guidelines at "
                 f"{journal.author_guidelines_url or '(none recorded — find it on the journal site)'} "
                 f"and reconcile every formatting rule against this manuscript.",
         "why": "machine-read page text is not a substitute for reading the requirements"},
        {"id": "word-limit",
         "text": f"Confirm the word limit (recorded here: "
                 f"{'not recorded' if 'limit' in ' '.join(gaps).lower() else 'see notes'}) and "
                 f"trim the manuscript if needed.",
         "why": "an unknown limit is a compliance risk, not a pass"},
        {"id": "apc-verified",
         "text": f"Confirm the article processing charge on the journal's own statement. "
                 f"Recorded: {journal.APC_amount or 'none'}. "
                 f"{'Verified from the journal page.' if journal.APC_verified else 'NOT verified — the figure on this row came from a provider record.'}",
         "why": "payment is a separate human gate (MAKE_PAYMENT); the platform never pays"},
        {"id": "ethics-policy",
         "text": "Locate the journal's publication ethics / plagiarism / acceptable use policy "
                 "and confirm it is consistent with UGC and institutional expectations.",
         "why": "an absent ethics policy is a structural warning sign"},
        {"id": "anonymisation-checked",
         "text": "Read manuscript_anonymised.md top to bottom. The automated pass removes the "
                 "identifiers you supplied plus emails/ORCIDs; it cannot guarantee anonymity "
                 "against self-citation, institutional detail in footnotes, or a name in prose.",
         "why": "a machine cannot know which sentences identify you"},
        {"id": "indexing-verified",
         "text": f"Index membership: status NOT_CHECKED except where verified below. Verified in "
                 f"{', '.join(verified_indexes) or 'nothing'}. Still to be checked by hand in: "
                 f"{pending}. Do not describe the journal as indexed anywhere you have not "
                 f"personally confirmed in that index's current title list.",
         "why": "absence of a check is not evidence of indexing or of non-indexing"},
        {"id": "peer-review-realism",
         "text": "Read the review-policy statements quoted in the record and judge whether the "
                 "promised timelines are credible for genuine peer review.",
         "why": "decision-in-a-few-hours claims are inconsistent with real review"},
        {"id": "citation-audit",
         "text": "Audit every citation in bibliography_"
                 f"{(manuscript.citation_style if manuscript else 'OSCOLA').lower()}.md against "
                 f"the source itself, pinpoints included, and check the style against the "
                 f"journal's house rules.",
         "why": "uncited or unlocated propositions are the main integrity failure mode"},
        {"id": "cover-letter",
         "text": f"Finish cover_letter.md. Every {PLACEHOLDER} must be replaced with a sentence "
                 f"you personally stand behind; the draft asserts nothing about originality or "
                 f"fit because a machine cannot know either.",
         "why": "a cover letter contains claims only an author may make"},
        {"id": "formatting",
         "text": "Apply the journal's formatting (headings, abstract length, keywords, spacing, "
                 "figures, table style) and re-check against the guidelines.",
         "why": "desk rejection risk"},
        {"id": "final-manuscript-gate",
         "text": "Obtain FINAL_MANUSCRIPT approval from the researcher before sending anything.",
         "why": "the platform never signs off on a final manuscript"},
        {"id": "manual-submission",
         "text": "Submit manually through the journal's own portal and record the date and "
                 "reference in this row afterwards.",
         "why": "submission is a human act; this package will not do it"},
    ]
    for gap in gaps:
        # Stable digest, not builtin hash(): str hashing is salted per process, which would
        # give the same gap a different id on every run and break re-runs.
        stable = hashlib.sha1(gap.encode("utf-8"), usedforsecurity=False).hexdigest()[:6]
        items.append({"id": f"gap-{stable}", "text": gap,
                      "why": "identified automatically as an unresolved compliance question"})
    if not is_valid_issn(issn):
        items.insert(0, {"id": "no-issn",
                         "text": "BLOCKER: this journal has no checksum-valid ISSN. Resolve "
                                 "before doing anything else; an unregistered serial is not a "
                                 "credible venue for a thesis publication.",
                         "why": "ISSN validity is a precondition for any indexing claim"})
    return items


def _cover_letter(journal: models.Journal, manuscript: models.ManuscriptVersion | None,
                  issn: str) -> str:
    title = (manuscript.title if manuscript else "") or f"{PLACEHOLDER}"
    return f"""# Cover letter — draft for the author to finish

**To:** The Editor-in-Chief, {journal.title}
**Journal ISSN (as recorded here, mirror data only):** {issn or 'not recorded'}
**Journal homepage:** {journal.homepage or PLACEHOLDER}

---

Dear Editor,

I wish to submit an article entitled "{title}" for consideration by {journal.title}.

{PLACEHOLDER} — state the article type you are submitting (article / review / comment) and
confirm the journal actually publishes that type. This platform has not verified the
journal's current call for papers.

{PLACEHOLDER} — describe, in your own words, the specific contribution the article makes.
No claim of originality, novelty, or contribution appears in this draft, because a
machine that has not read the whole literature cannot make one, and a claim of originality
in a cover letter must come from the author alone.

{PLACEHOLDER} — explain the fit with this journal's *current* scope by citing the scope
statement on the journal's own site. No fit claim is asserted here: the scope recorded on
this row reads "{clean_ws(journal.scope)[:200] or '(not recorded)'}", which was not captured
from the journal's own page.

{PLACEHOLDER} — state the word count, number of tables/figures, and any supplementary files.

{PLACEHOLDER} — declare funding, conflicts of interest, generative-AI use in preparation,
ethics approval if applicable, and any prior circulation of the work. A declaration is a
statement by the author and cannot be drafted for you.

{PLACEHOLDER} — confirm the manuscript is not under consideration elsewhere. This platform
has no way to know that.

{PLACEHOLDER} — name a suggested/declined reviewer only if your institution and the journal's
policy permit it, and only with real knowledge of the people concerned.

Kind regards,

{PLACEHOLDER} (author name, affiliation, correspondence email — to be added by the author)

---

### Why this letter is mostly brackets

Every sentence above the line that asserts a fact about the manuscript, its originality, its
fit, or its ethics status would be an invented claim authored by software and sent to an
editor in a human author's name. This package deliberately leaves them unwritten.
"""


def _highlights(manuscript: models.ManuscriptVersion | None) -> str:
    points = []
    if manuscript:
        for item in (manuscript.outline or [])[:6]:
            if isinstance(item, dict):
                points.append(item.get("heading") or item.get("title") or "")
            else:
                points.append(str(item))
        if manuscript.abstract:
            points.insert(0, clean_ws(manuscript.abstract)[:280])
    body = "\n".join(f"- {clean_ws(p)}" for p in points if clean_ws(p)) or f"- {PLACEHOLDER}"
    return f"""# Highlights

Short statements of what the article does, in the number and length the journal's guidelines
require (see checklist item `guidelines-read`; many journals cap each line at 85 characters).

{body}

- {PLACEHOLDER} — rewrite each line so it states one verifiable thing your article does, in
  your own words. Do not keep any line above merely because it was drafted automatically.

## Do not include in highlights
- {PLACEHOLDER} — claims of being "the first" study, or of having established something,
  unless you have personally satisfied yourself that the literature supports it.
- {PLACEHOLDER} — any assertion about the article's originality. The originality report for
  this project records what was compared and what was not; it is not a licence to claim
  novelty to an editor.
"""


def _bibliography(manuscript: models.ManuscriptVersion | None, style: str) -> str:
    entries = (manuscript.bibliography if manuscript else []) or []
    lines = []
    for i, entry in enumerate(entries, start=1):
        if isinstance(entry, dict):
            text = (entry.get("citation") or entry.get("reference")
                    or entry.get("raw_text")
                    or ", ".join(str(v) for v in entry.values() if v))
            pin = entry.get("pinpoint") or ""
            url = entry.get("url") or entry.get("official_url") or ""
            lines.append(f"{i}. {text}{'; ' + pin if pin else ''}{f' — {url}' if url else ''}")
        else:
            lines.append(f"{i}. {entry}")
    listing = "\n".join(lines) or f"1. {PLACEHOLDER} — no bibliography entries recorded on this manuscript version."
    return f"""# Bibliography — {style}

Draft only. Every entry below must be checked against the source itself before submission.

{listing}

## Audit tasks before sending
- {PLACEHOLDER} — verify every citation resolves to a real, currently valid source, and that
  the proposition it supports actually appears at the pinpoint given.
- {PLACEHOLDER} — reformat to the journal's house style; {style} is the style recorded on the
  manuscript version, which is not necessarily what this journal wants.
- {PLACEHOLDER} — confirm authorities are cited to their official report, not to a secondary
  mention of them.
- {PLACEHOLDER} — remove any entry that was never actually read.
"""


def _readme(journal: models.Journal, submission: models.PublicationSubmission,
            gate_id: int, gaps: list[str]) -> str:
    return f"""READ THIS BEFORE DOING ANYTHING WITH THIS FOLDER
=================================================

DO NOT SUBMIT AUTOMATICALLY. This package is PREPARED, not submitted, and the software that
made it is not permitted to submit it.

Journal       : {journal.title}
Journal code  : {journal.code}
ISSN recorded : {journal.issn_print or journal.issn_electronic or 'NONE — resolve this first'}
Submission    : {submission.code}
Package state : {submission.status}
Approval gate : submission_approval_state = {submission.submission_approval_state}
Gate record   : approval id {gate_id} (JOURNAL_SELECTION) — awaiting a human decision

WHAT THE SOFTWARE DID
---------------------
It ranked candidate journals, pulled bibliographic metadata from OpenAlex/DOAJ/Crossref,
counted markup on the editorial board page, quoted pages it could reach, and wrote these
files. That is all.

WHAT THE SOFTWARE DID NOT DO, AND CANNOT CLAIM TO HAVE DONE
----------------------------------------------------------
1. It did NOT verify this journal is indexed in anything. Indexing is verified only by
   finding this exact title and ISSN in the current content list of the index concerned.
   Scopus, Web of Science/ESCI, SSCI and UGC-CARE require a human to open their official
   pages; the record for this journal says NOT_CHECKED for those, which is not the same as
   saying they are absent.
2. It did NOT verify the ISSN registration. The authoritative register is the ISSN
   International Centre (https://portal.issn.org/resource/ISSN/<issn>); the values on this
   row come from third-party mirrors.
3. It did NOT confirm any article processing charge, and it will not pay one. Payment is a
   separate human gate (MAKE_PAYMENT).
4. It did NOT verify that the peer review the journal describes actually happens, or that
   the people on its editorial board hold the posts listed.
5. It has NOT submitted anything, will NOT submit anything, and will NOT email an editor.
   Submission is a human act performed by you, on the journal's own portal, after you have
   read its guidelines.
6. UGC-CARE, if relevant to your institution, is a recognised list maintained by the
   Information for Library and Education Service (ILES) section of the UGC's Human Resource
   Development Division, used for academic assessment. Appearing on it is not a UGC approval,
   accreditation, or quality certification, and must not be described as one.

OPEN COMPLIANCE QUESTIONS
-------------------------
{chr(10).join(f' - {g}' for g in gaps) or ' - none detected by software (that is not the same as none existing)'}

THE NEXT STEPS ARE YOURS
------------------------
Read checklist.md top to bottom and tick each box only after you have personally done it.
Replace every {PLACEHOLDER} in cover_letter.md with a sentence you are willing to sign.
Only then submit, by hand, and record the date and reference in the submission row.
"""


def prepare_submission_package(
    session: Session,
    project_id: int,
    journal_id: int,
    manuscript_id: int,
    out_dir: Any,
    *,
    author_identity: list[str] | None = None,
    submit: bool = False,
    transmit: bool = False,
) -> dict:
    """Write `submission_<code>/` and open the human gate. Refuses to submit anything.

    Pass `submit=True` or `transmit=True` and this function raises `PermissionError` before
    it touches the filesystem — the packager has no transmission path at all.
    """
    if submit or transmit:
        refuse_auto_submission("prepare_submission_package(submit/transmit=True)")

    journal = session.get(models.Journal, journal_id)
    if journal is None:
        raise ValueError(f"journal {journal_id} not found")
    manuscript = session.get(models.ManuscriptVersion, manuscript_id)
    if manuscript is None:
        raise ValueError(f"manuscript {manuscript_id} not found")
    if manuscript.project_id != project_id or journal.project_id != project_id:
        raise ValueError("journal and manuscript must belong to the given project")
    # `ManuscriptVersion` has no code column; the human-readable handle is its label + version.
    ms_ref = clean_ws(str(manuscript.label or "")) or f"manuscript v{manuscript.version}"

    existing = session.scalars(
        select(models.PublicationSubmission).where(
            models.PublicationSubmission.project_id == project_id,
            models.PublicationSubmission.journal_id == journal_id,
            models.PublicationSubmission.manuscript_id == manuscript_id,
            models.PublicationSubmission.status == "PREPARED",
        ).order_by(models.PublicationSubmission.id.desc())
    ).first()
    if existing is not None:
        existing_folder = Path(existing.package_path)
        manifest_path = existing_folder / "manifest.json"
        if existing_folder.is_dir() and manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            approval = None
            for row in session.scalars(
                select(models.ApprovalRecord).where(
                    models.ApprovalRecord.project_id == project_id,
                    models.ApprovalRecord.gate == ApprovalGate.JOURNAL_SELECTION,
                ).order_by(models.ApprovalRecord.id.desc())
            ).all():
                if str((row.payload or {}).get("submission_code") or "") == existing.code:
                    approval = row
                    break
            return {
                "submission_id": existing.id,
                "code": existing.code,
                "package_path": str(existing_folder),
                "files": sorted(p.name for p in existing_folder.iterdir() if p.is_file()),
                "manifest": manifest,
                "warnings": list(manifest.get("warnings") or []),
                "compliance": manifest.get("compliance") or {},
                "checklist": list(existing.checklist or []),
                "compliance_gaps": list(existing.compliance_gaps or []),
                "word_limit": existing.word_limit,
                "fees_expected_inr": existing.fees_expected_inr,
                "fee_note": "Reused the package already prepared for this journal and manuscript.",
                "anonymisation_edits": list(manifest.get("anonymisation_edits") or []),
                "approval_gate": {
                    "id": approval.id if approval is not None else None,
                    "gate": str(approval.gate) if approval is not None
                    else str(ApprovalGate.JOURNAL_SELECTION),
                    "state": str(approval.state) if approval is not None
                    else str(existing.submission_approval_state),
                },
                "submission_approval_state": str(existing.submission_approval_state),
                "status": existing.status,
                "auto_submission": "refused by design — nothing was submitted",
                "reused": True,
            }

    root = Path(out_dir).expanduser()
    issn = normalise_issn(journal.issn_print or journal.issn_electronic)
    checks = [c for c in (journal.indexing_checks or []) if isinstance(c, dict)]
    verified_indexes = [str(c.get("index")) for c in checks if c.get("verified")]
    not_checked_indexes = [str(c.get("index")) for c in checks if c.get("status") == NOT_CHECKED]

    gaps: list[str] = []
    if not is_valid_issn(issn):
        gaps.append("No checksum-valid ISSN recorded for this journal.")
    if not clean_ws(journal.author_guidelines_url):
        gaps.append("No author-guidelines URL recorded; formatting requirements are unknown.")
    if not journal.APC_verified:
        gaps.append("The APC has not been confirmed from the journal's own statement, so the "
                    "fee is not budget-grade information yet.")
    if not_checked_indexes:
        gaps.append("Index membership NOT_CHECKED in: " + ", ".join(not_checked_indexes)
                    + ". Do not describe the journal as indexed in these.")
    if str(journal.legitimacy_state) in ("DISCOVERED", "UNVERIFIED", "UNCHECKED"):
        gaps.append(f"Legitimacy state is {journal.legitimacy_state}: no human has confirmed "
                    "this venue's identity.")
    word_limit = _recorded_word_limit(journal)
    if word_limit is None:
        gaps.append("No word limit recorded; the manuscript length has not been compared to "
                    "anything.")
    elif manuscript.word_count and manuscript.word_count > word_limit:
        gaps.append(f"Manuscript is {manuscript.word_count} words against a recorded limit of "
                    f"{word_limit}.")

    compliance = venue_requirements.compliance_report(session, journal, manuscript)
    for check in compliance["checks"]:
        if check["state"] == venue_requirements.BLOCKING:
            gaps.append(f"Venue requirement ({check['check']}): {check['finding']}")

    style = (manuscript.citation_style or "OSCOLA").strip() or "OSCOLA"
    anon_body, anon_edits = anonymise_text(manuscript.body_markdown or "", author_identity)
    anon_abstract, _ = anonymise_text(manuscript.abstract or "", author_identity)
    plan = references.build_note_plan(session, project_id, anon_body, style)
    entries = dedupe_bibliography(build_bibliography(session, project_id, style))
    grouped = group_bibliography(entries)
    cover_letter = _cover_letter(journal, manuscript, issn)
    checklist = _checklist_rows(journal, manuscript, gaps, verified_indexes, not_checked_indexes)
    estimate = apc_inr_estimate(journal)

    # The directory name uses the submission's own code, which is allocated below; reserve it.
    code = next_code(session, models.PublicationSubmission, project_id, "submission")
    folder = root / f"submission_{code}"
    folder.mkdir(parents=True, exist_ok=True)

    (folder / "manuscript_anonymised.md").write_text(
        f"---\ntitle: {manuscript.title}\njournal: {journal.title}\n"
        f"prepared: {clean_ws(str(manuscript.updated_at))}\n"
        f"anonymisation: machine pass, NOT guaranteed (see edits below)\n---\n\n"
        f"> **An author must read this file before submitting.** The automated pass removed:\n"
        + "\n".join(f"> - {e}" for e in anon_edits)
        + "\n\n# Abstract\n\n" + (anon_abstract or "[abstract not recorded]")
        + "\n\n**Keywords:** " + ", ".join(manuscript.keywords or [])
        + "\n\n" + mdparse_note_body(plan)
        + "\n\n## Notes\n\n" + (references.notes_markdown(plan.notes) or "_no notes resolved_")
        + "\n\n## Bibliography\n\n" + bibliography_markdown(grouped)
        + "\n", encoding="utf-8")
    (folder / "abstract_keywords.md").write_text(
        f"# Abstract and keywords\n\n**Title:** {manuscript.title}\n\n"
        f"**Abstract:**\n\n{anon_abstract or '[abstract not recorded]'}\n\n"
        f"**Keywords:** {', '.join(manuscript.keywords or []) or '[none recorded]'}\n\n"
        f"**Word count:** {manuscript.word_count or 0}\n\n"
        "The abstract is machine-composed from recorded claims unless a human has approved "
        "this manuscript version; no originality claim is made.\n", encoding="utf-8")
    docx_warnings = docx_export.write_docx(
        folder / "manuscript_anonymised.docx", title=manuscript.title,
        abstract=anon_abstract, keywords=list(manuscript.keywords or []),
        body_markdown=plan.body, notes=list(plan.notes), bibliography=grouped,
        closing_note=("Prepared locally by LexResearch AI. Notes are numbered citations "
                      "resolved from the evidence ledger; unresolved markers stay visible."))
    pdf_warnings = pdf_export.write_pdf(
        folder / "manuscript_anonymised.pdf", title=manuscript.title,
        abstract=anon_abstract, keywords=list(manuscript.keywords or []),
        body_markdown=plan.body, notes=list(plan.notes), bibliography=grouped,
        closing_note=pdf_export.FORMATTING_NOTE)
    (folder / "cover_letter.md").write_text(cover_letter, encoding="utf-8")
    (folder / "highlights.md").write_text(_highlights(manuscript), encoding="utf-8")
    (folder / "checklist.md").write_text(
        f"# Submission checklist — {journal.title} ({journal.code})\n\n"
        f"Submission {code}. Every box starts unchecked by design: this software cannot know "
        f"whether you have done any of it, so it will not pre-tick anything.\n\n"
        + "\n".join(f"- [ ] {item['text']}\n      _why: {item['why']}_" for item in checklist)
        + "\n\n## Unresolved at package time\n"
        + "\n".join(f"- {g}" for g in gaps)
        + "\n", encoding="utf-8")
    (folder / f"bibliography_{style.lower()}.md").write_text(
        _bibliography(manuscript, style), encoding="utf-8")
    (folder / "citation_report.md").write_text(
        _citation_report(plan, manuscript, style), encoding="utf-8")
    (folder / "source_register.csv").write_text(
        _source_register_csv(session, project_id), encoding="utf-8")
    (folder / "evidence_ledger.csv").write_text(
        _ledger_csv(evidence_ledger.ledger_rows(session, project_id)), encoding="utf-8")
    (folder / "peer_review_report.md").write_text(
        _peer_review_report(session, project_id), encoding="utf-8")
    (folder / "revision_history.md").write_text(
        _revision_history(session, project_id), encoding="utf-8")
    (folder / "unresolved_verification_report.md").write_text(
        _unresolved_report(gaps, manuscript, plan, checklist), encoding="utf-8")
    (folder / "compliance_report.md").write_text(
        _compliance_markdown(compliance), encoding="utf-8")

    gate = request_approval(
        session, project_id, ApprovalGate.JOURNAL_SELECTION,
        title=f"Select {journal.title} as the outlet for {ms_ref}",
        detail=("The platform has ranked candidates and prepared a package. Choosing the "
                "journal — and then submitting to it — are human decisions. Index membership "
                f"is NOT_CHECKED for: {', '.join(not_checked_indexes) or 'nothing left to check'}."),
        subject_type="journal", subject_id=journal.id,
        payload={"journal_code": journal.code, "submission_code": code,
                 "match_score": journal.match_score, "legitimacy_state": journal.legitimacy_state,
                 "verified_indexes": verified_indexes, "not_checked": not_checked_indexes,
                 "apc_estimate": estimate, "package_path": str(folder)},
        requested_by="journal_shortlist_agent",
        estimated_cost_inr=float(estimate.get("amount_inr") or 0.0),
    )

    submission = models.PublicationSubmission(
        project_id=project_id,
        journal_id=journal.id,
        manuscript_id=manuscript.id,
        code=code,
        package_path=str(folder),
        checklist=checklist,
        cover_letter_markdown=cover_letter,
        formatting_notes=(f"Style recorded on the manuscript: {style}. Journal house style not "
                          f"verified against its own guidelines"
                          f"{'' if journal.author_guidelines_url else ' (no guidelines URL recorded)'}. "
                          f"Anonymisation applied: " + "; ".join(anon_edits)),
        word_limit=word_limit,
        compliance_gaps=gaps,
        status="PREPARED",
        submission_approval_state=ApprovalState.PENDING,
        fees_expected_inr=float(estimate.get("amount_inr") or 0.0),
        notes=(f"Prepared locally by LexResearch AI. Nothing was transmitted, uploaded, emailed or "
               f"paid. {estimate['note']} Remaining project budget: "
               f"INR {remaining_budget_inr(session, project_id):,.2f}."),
    )
    session.add(submission)
    session.flush()

    (folder / "README_DO_NOT_SUBMIT_AUTOMATICALLY.txt").write_text(
        _readme(journal, submission, gate.id, gaps), encoding="utf-8")

    manifest = {
        "submission_code": code,
        "generated_at": utc_now().isoformat(),
        "journal": {"code": journal.code, "title": journal.title, "issn": issn},
        "manuscript": {"id": manuscript.id, "version": int(manuscript.version or 0),
                       "label": ms_ref, "status": str(manuscript.status),
                       "approval_state": str(manuscript.approval_state),
                       "word_count": int(manuscript.word_count or 0)},
        "style": style,
        "files": [{"name": path.name, "bytes": path.stat().st_size,
                   "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                  for path in sorted(folder.iterdir()) if path.is_file()],
        "warnings": docx_warnings + pdf_warnings,
        "compliance": {"requirement_version": compliance["requirement_version"],
                       "captured_from": compliance["captured_from"],
                       "blocking": compliance["blocking"],
                       "unknowns": compliance["unknowns"]},
        "compliance_gaps": gaps,
        "transmitted": False,
        "note": ("manifest for a locally prepared package; no file was uploaded, emailed or "
                 "submitted, and no fee was paid"),
    }
    (folder / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    journal.notes = clean_ws((journal.notes or "") + f" | package {code} prepared at {folder}")[:4000]
    # selected_for_submission is a human decision and is deliberately not set here.
    assert_not_submitted(session, submission.id, action="verify")
    audit(session, project_id, "submission.package_prepared", "publication_submission",
          submission.id,
          after={"code": code, "journal": journal.code, "path": str(folder),
                 "files": sorted(p.name for p in folder.iterdir()),
                 "gate": str(gate.state), "transmitted": False,
                 "note": "no network send of any kind; submission is a human act"},
          actor="journal_shortlist_agent", actor_kind="AGENT")
    return {
        "submission_id": submission.id,
        "code": code,
        "package_path": str(folder),
        "files": sorted(p.name for p in folder.iterdir()),
        "manifest": manifest,
        "warnings": docx_warnings + pdf_warnings,
        "compliance": compliance,
        "checklist": checklist,
        "compliance_gaps": gaps,
        "word_limit": word_limit,
        "fees_expected_inr": submission.fees_expected_inr,
        "fee_note": estimate["note"],
        "anonymisation_edits": anon_edits,
        "approval_gate": {"id": gate.id, "gate": str(gate.gate), "state": str(gate.state)},
        "submission_approval_state": str(submission.submission_approval_state),
        "status": submission.status,
        "auto_submission": "refused by design — nothing was submitted",
    }


UNRESOLVED_MARKER_RE = re.compile(
    r"\[(SOURCE NEEDED|LEGAL VERIFICATION REQUIRED|PINPOINT REQUIRED|"
    r"AUTHOR INPUT NEEDED[^\]]*)\]", re.I)


def mdparse_note_body(plan: references.NotePlan) -> str:
    return mdparse.as_markdown(plan.body)


def bibliography_markdown(grouped: list[tuple[str, list[dict]]]) -> str:
    lines: list[str] = []
    for category, items in grouped:
        lines += [f"### {category}", ""]
        lines += [f"- {item['text']}" for item in items]
        lines.append("")
    return "\n".join(lines)


def _ledger_csv(rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(evidence_ledger.LEDGER_COLUMNS)
    for row in rows:
        writer.writerow([row.get(column, "") for column in evidence_ledger.LEDGER_COLUMNS])
    return buffer.getvalue()


def _source_register_csv(session: Session, project_id: int) -> str:
    rows = session.scalars(
        select(models.ResearchSource)
        .where(models.ResearchSource.project_id == project_id)
        .order_by(models.ResearchSource.code)
    ).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["code", "kind", "source_type", "title", "authors", "year", "venue",
                     "jurisdiction", "url", "doi", "verification_status", "access",
                     "full_text_status", "provider", "is_sample_data"])
    for source in rows:
        writer.writerow([
            source.code, str(source.kind), str(source.source_type), source.title,
            "; ".join(source.authors or []), source.year or "", source.venue,
            source.jurisdiction, source.landing_url or source.url, source.doi,
            str(source.verification_status), str(source.access), source.full_text_status,
            source.provider, bool(source.is_sample_data),
        ])
    return buffer.getvalue()


def _peer_review_report(session: Session, project_id: int) -> str:
    review = session.scalar(
        select(models.ResearchReview)
        .where(models.ResearchReview.project_id == project_id)
        .order_by(models.ResearchReview.id.desc())
    )
    if review is None:
        return ("# Peer-review report\n\nNo independent review is recorded for this project. "
                "This is an absence of a record, not evidence that the manuscript was reviewed.\n")
    def listing(values: list) -> str:
        return "\n".join(f"- {value}" for value in (values or [])) or "- none recorded"
    return (
        f"# Peer-review report — {review.code}\n\n"
        f"- Round: {review.round_no}\n"
        f"- Reviewer role: {review.reviewer_role}\n"
        f"- Recommendation: {review.recommendation}\n"
        f"- Recorded by: {review.model_used}\n"
        f"- Sample data: {bool(review.is_sample_data)}\n"
        f"- Created: {review.created_at}\n\n"
        f"## Summary\n\n{review.summary or '[not recorded]'}\n\n"
        f"## Novelty\n\n{review.novelty_assessment or '[not recorded]'}\n\n"
        f"## Legal significance\n\n{review.legal_significance or '[not recorded]'}\n\n"
        f"## Methodology\n\n{review.methodology_assessment or '[not recorded]'}\n\n"
        f"## Literature coverage\n\n{review.literature_coverage or '[not recorded]'}\n\n"
        f"## Major revisions\n\n{listing(review.major_revisions)}\n\n"
        f"## Minor revisions\n\n{listing(review.minor_revisions)}\n\n"
        f"## Analytical weaknesses\n\n{listing(review.analytical_weaknesses)}\n\n"
        f"## Unsupported propositions\n\n{listing(review.unsupported_propositions)}\n\n"
        f"## Scores\n\n```json\n{json.dumps(review.scores or {}, ensure_ascii=False, indent=2)}\n```\n"
    )


def _revision_history(session: Session, project_id: int) -> str:
    versions = session.scalars(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == project_id)
        .order_by(models.ManuscriptVersion.version)
    ).all()
    lines = ["# Revision history", "",
             "Versions are immutable: a revision creates a new row, never a rewrite.", ""]
    if not versions:
        lines.append("No manuscript version is recorded.")
        return "\n".join(lines) + "\n"
    for version in versions:
        lines.append(
            f"- v{version.version} ({version.label or 'unlabelled'}) — status "
            f"{version.status}, approval {version.approval_state}, "
            f"{version.word_count or 0} words, {len(version.sections or [])} section(s), "
            f"created {version.created_at}"
            + (f", approved by {version.approved_by}" if version.approved_by else "")
            + (" — SAMPLE DATA" if version.is_sample_data else ""))
    return "\n".join(lines) + "\n"


def _citation_report(plan: references.NotePlan, manuscript: models.ManuscriptVersion,
                     style: str) -> str:
    markers = UNRESOLVED_MARKER_RE.findall(manuscript.body_markdown or "")
    unresolved_warnings = [w for w in plan.warnings
                           if "unresolved" in w.lower() or "no supporting" in w.lower()
                           or "does not carry" in w.lower()]
    lines = [
        f"# Citation report ({style})", "",
        f"- Notes resolved: {plan.note_count}",
        f"- Visible unresolved markers in the body: {len(markers)}",
        f"- Citation warnings: {len(plan.warnings)}",
        f"- Claim markers cited: {len(plan.claims)}",
        "",
        "## Notes", "",
    ]
    for note in plan.notes:
        codes = ", ".join(note.get("codes") or []) or "no source code"
        lines.append(f"- [{note['n']}] ({codes}) {note.get('text', '')[:600]}")
    lines += ["", "## Warnings", ""]
    lines += [f"- {warning}" for warning in plan.warnings] or ["- none recorded"]
    lines += ["", "## Visible author-action markers", ""]
    if markers:
        for index, line in enumerate((manuscript.body_markdown or "").splitlines(), start=1):
            found = UNRESOLVED_MARKER_RE.findall(line)
            if found:
                lines.append(f"- line {index}: {', '.join(found)} — {clean_ws(line)[:240]}")
    else:
        lines.append("- none found")
    if unresolved_warnings:
        lines += ["", "The export keeps every unresolved citation visible; nothing was "
                      "silently dropped."]
    lines += ["", "A citation appearing here does not mean a person verified the authority; "
                  "see the source register and evidence ledger."]
    return "\n".join(lines) + "\n"


def _unresolved_report(gaps: list[str], manuscript: models.ManuscriptVersion,
                       plan: references.NotePlan,
                       checklist: list[dict]) -> str:
    markers = []
    for index, line in enumerate((manuscript.body_markdown or "").splitlines(), start=1):
        found = UNRESOLVED_MARKER_RE.findall(line)
        if found:
            markers.append(f"- line {index}: {', '.join(found)} — {clean_ws(line)[:240]}")
    unfinished = [item["text"] for item in checklist if item["id"].startswith(("gap-", "no-issn"))]
    blocking = bool(gaps or markers or unfinished)
    lines = [
        "# Unresolved verification report", "",
        f"**Status:** {'NOT READY — unresolved items remain' if blocking else 'no unresolved item is recorded'}", "",
        "This report lists what the record still lacks. An empty list would not certify the "
        "manuscript; it would only mean no gap was detected by this pass.", "",
        f"**Manuscript approval state:** {manuscript.approval_state}", "",
        "## Publisher/submission gaps", "",
    ]
    lines += [f"- {gap}" for gap in gaps] or ["- none recorded"]
    lines += ["", "## Visible author-action markers", ""]
    lines += markers or ["- none found"]
    lines += ["", "## Citation warnings", ""]
    lines += [f"- {warning}" for warning in plan.warnings] or ["- none recorded"]
    lines += ["", "## Unchecked checklist blockers", ""]
    lines += [f"- {item}" for item in unfinished] or ["- none recorded"]
    lines += ["", "Submission, editor contact and payment remain human acts. This platform "
                  "performs none of them."]
    return "\n".join(lines) + "\n"


def _compliance_markdown(report: dict) -> str:
    lines = [
        f"# Venue compliance — {report['journal_code']}", "",
        f"- Requirement snapshot version: {report['requirement_version']}"
        + (" (journal row only; not read from the venue page)" if report["requirement_version"] == 0 else ""),
        f"- Captured from: {report['captured_from']}",
        f"- Source: {report['requirement_source_url'] or '[not recorded]'}",
        f"- Manuscript: id {report['manuscript_id']}, v{report['manuscript_version']} "
        f"(unchanged by this check)",
        f"- Compliant against recorded requirements: {report['compliant']}",
        "",
        "| Check | State | Finding |",
        "| --- | --- | --- |",
    ]
    for check in report["checks"]:
        finding = str(check["finding"]).replace("|", "/")
        lines.append(f"| {check['check']} | {check['state']} | {finding} |")
    lines += ["", report["note"], ""]
    return "\n".join(lines)


def _recorded_word_limit(journal: models.Journal) -> int | None:
    match = re.search(r"(\d{3,5})\s*(?:\+/-\s*)?(?:words|word)", (journal.notes or "").lower())
    return int(match.group(1)) if match else None


__all__ = [
    "ALLOWED_MACHINE_STATES",
    "NO_AUTO_SUBMISSION",
    "PLACEHOLDER",
    "anonymise_text",
    "assert_not_submitted",
    "prepare_submission_package",
    "rank_shortlist",
    "refuse_auto_submission",
]
