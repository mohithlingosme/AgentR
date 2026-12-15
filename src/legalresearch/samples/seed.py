"""Seed the LexResearch AI database with the product-spec §11 sample project.

CLI
===
    PYTHONPATH=src python -m legalresearch.samples.seed [--db PATH] [--dry-run] [--force]
        [--no-plan] [--json] [--quiet]

What it writes
==============
Every row is written through the existing service layer (`services.projects`,
`services.ingest`, `legal.statutes`, `evidence.ledger`, `manuscript.assembly`,
`cost.ledger`) so the sample dataset is shaped exactly like real platform output. Nothing
here creates a table, edits a model, or touches configuration.

1. One research project — the §11 test case: title, research problem, six research
   questions, India + Singapore/EU comparators, INR 200 budget, INR 0 paid-API budget,
   OSCOLA, and the six-pillar "Financial Agent Accountability Framework" recorded as a
   HYPOTHESIS in ``thesis_statement`` with ``thesis_state = PENDING``.
2. The §11 legal materials as `ResearchSource` + `LegalAuthority` rows: statutes separated
   from regulator instruments and guidance by SourceKind/SourceType/AuthorityWeight, all of
   them left ``legal_status = UNKNOWN``, ``verification_status = NOT_VERIFIED`` and with no
   act number, date, provision text or holding — the unconfirmed state the platform reserves
   for human verification.
3. Eight unmistakably synthetic scholarly records (`SAMPLE —` titles, reserved ``10.5555/``
   DOIs or none, provider ``manual``, NOT_VERIFIED) covering INCLUDE / REVIEW / EXCLUDE
   screening, two deliberate near-duplicate pairs for dedup review, and one PAYWALLED
   abstract-only record.
4. Three claims with provenance ``AI_EXTRACTION``; two carry evidence with a synthetic
   locator, one CORE claim is left with no supporting evidence so the gap views are populated.
5. A manuscript skeleton: real headings, ``[RESEARCHER TO COMPLETE]`` bodies, ``[[CLM-xxxx]]``
   markers, assembled with `manuscript.assembly.assemble` so ``body_markdown`` matches sections.
6. One illustrative journal candidate, no ISSN and no indexing assertion in either direction.
7. Four cost-ledger rows, all INR 0.00, plus the seven PENDING approval gates the workflow
   parks on. No submission record is created; ``NO_AUTO_SUBMISSION`` is honoured by never
   writing one.

Guarantees
==========
* **No network.** Nothing in this package opens a socket; the literature is fabricated rather
  than fetched, which is why the records say so on their faces.
* **Idempotent.** Re-running finds the project by code and each row by its natural key, and
  writes only what is missing. It never overwrites a project that is not flagged as sample.
* **Non-destructive.** ``--force`` deletes only rows inside the sample project that are
  themselves flagged ``is_sample_data``. Tables are never dropped; non-sample projects are
  never touched.
* **Zero spend.** Cost rows are INR 0.00 and the project's paid-API budget is 0.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from legalresearch.config import get_settings
from legalresearch.db import models
from legalresearch.db.base import get_engine, get_session_factory, init_schema, set_engine_for_url
from legalresearch.domain.enums import (
    ApprovalState, AuthorityWeight, CostClass, LegalStatus, ProvenanceKind, RetrievalAccess,
    ReviewerStatus, SourceKind, SourceType, StageId, VerificationStatus,
)
from legalresearch.domain.normalise import clean_ws
from legalresearch.domain.timeutils import utc_now
from legalresearch.samples import dataset as S

log = logging.getLogger(__name__)

SEEDER_ACTOR = "sample_seeder"

#: The pipeline run the task graph is planned under, so the sample project opens in the
#: orchestrator's own run name rather than a bespoke one.
WORKFLOW_RUN_NAME = "legal-research-pipeline"

#: Authority weights that would amount to a human legal conclusion. The seeder writes none.
_CONCLUDED_WEIGHTS = {
    AuthorityWeight.BINDING_SUPREME_COURT,
    AuthorityWeight.BINDING_HIGH_COURT,
    AuthorityWeight.FOREIGN_BINDING,
    AuthorityWeight.PERSUASIVE_COORDINATE_BENCH,
    AuthorityWeight.PERSUASIVE_OBITER,
}


# --------------------------------------------------------------------------- helpers


def _val(value) -> str:
    """Enum-or-string comparison helper: EnumText hands back members, JSON hands back strings."""
    return str(getattr(value, "value", value) or "")


def _sample_note(*parts: str) -> str:
    return "; ".join(clean_ws(p) for p in parts if p and clean_ws(p))[:2000]


def _project_flagged(project: models.ResearchProject | None) -> bool:
    if project is None:
        return False
    overrides = project.settings_overrides
    if not isinstance(overrides, dict):
        # A real researcher's project may carry a hand-written override blob of any shape.
        # Anything that is not an explicit truthy flag is treated as "not ours".
        return False
    return bool(overrides.get("is_sample_data"))


def _find_project_by_title(session: Session, title: str) -> models.ResearchProject | None:
    needle = clean_ws(title).lower()
    for row in session.scalars(select(models.ResearchProject)):
        if clean_ws(row.title).lower() == needle:
            return row
    return None


def _count(session: Session, model, project_id: int | None = None, **filters) -> int:
    stmt = select(func.count()).select_from(model)
    if project_id is not None and hasattr(model, "project_id"):
        stmt = stmt.where(model.project_id == project_id)
    for column, value in filters.items():
        stmt = stmt.where(getattr(model, column) == value)
    return int(session.execute(stmt).scalar() or 0)


def _source_by_dedupe(session: Session, project_id: int, key: str):
    return session.scalar(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.dedupe_key == key,
        )
    )


# --------------------------------------------------------------------- the project


def _seed_project(session: Session, *, force: bool) -> tuple[models.ResearchProject, dict]:
    """Create the §11 project, or adopt an existing sample one. Never touches a real project."""
    notes: dict[str, Any] = {}
    spec = S.PROJECT
    existing = session.scalar(
        select(models.ResearchProject).where(models.ResearchProject.code == spec["code"])
    )
    if existing is None:
        lookalike = _find_project_by_title(session, spec["title"])
        if lookalike is not None and not _project_flagged(lookalike):
            # A project with this title that the researcher made is not ours to write into.
            raise PermissionError(
                f"a non-sample project (code={lookalike.code!r}) already carries the §11 title; "
                "refusing to write sample rows into a real project"
            )
        from legalresearch.services.projects import create_project

        project = create_project(
            session,
            title=spec["title"],
            code=spec["code"],
            research_problem=spec["research_problem"],
            jurisdiction=spec["jurisdiction"],
            comparators=list(spec["comparators"]),
            budget_inr=spec["budget_inr"],
            keywords=list(spec["keywords"]),
            is_sample_data=True,
        )
        notes["project"] = "created"
    else:
        project = existing
        if not _project_flagged(project):
            raise PermissionError(
                f"project {project.code} exists and is not flagged is_sample_data; "
                "the seeder will not overwrite a real project"
            )
        notes["project"] = "adopted existing sample project"

    # Fields create_project() does not take, or takes from configuration the sample must not
    # inherit: the §11 budget envelope is fixed at INR 200 total / INR 0 paid-API. There is no
    # citation_style column on a project, so OSCOLA travels in settings_overrides and on the
    # manuscript row, which is where the platform actually reads it from.
    project.currency = spec["currency"]
    project.budget_max_inr = float(spec["budget_inr"])
    project.paid_api_budget_inr = float(spec["paid_api_budget_inr"])
    project.paid_api_approved = False
    if not (project.abstract or "").strip():
        project.abstract = spec["abstract"]
    if not project.keywords:
        project.keywords = list(spec["keywords"])
    if not (project.comparator_jurisdictions or []):
        project.comparator_jurisdictions = list(spec["comparators"])

    # The proposed contribution, as a hypothesis. Filled only when empty, so a researcher's
    # own thesis wording is never stomped by a re-run.
    if not (project.thesis_statement or "").strip():
        project.thesis_statement = S.HYPOTHESIS["statement"]
    if _val(project.thesis_state) not in (_val(ApprovalState.APPROVED),
                                          _val(ApprovalState.REJECTED)):
        # Unsettled means PENDING: the framework is a hypothesis awaiting a human decision, and
        # a re-run must never promote it. A decision a person actually recorded is left alone.
        project.thesis_state = ApprovalState.PENDING

    overrides = dict(project.settings_overrides or {})
    overrides.update({
        "is_sample_data": True,
        "sample_dataset_version": S.SAMPLE_DATASET_VERSION,
        "sample_seeded_at": utc_now().isoformat(timespec="seconds"),
        "citation_style": spec["citation_style"],
        "hypothesis_status": "HYPOTHESIS_TO_TEST",
        "hypothesis_name": S.HYPOTHESIS["name"],
        "hypothesis_pillars": [p["label"] for p in S.HYPOTHESIS["pillars"]],
        "sample_warning": S.SAMPLE_WARNING,
    })
    project.settings_overrides = overrides
    session.flush()
    return project, notes


def _seed_questions(session: Session, project: models.ResearchProject) -> dict:
    created = 0
    codes: list[str] = []
    for spec in S.RESEARCH_QUESTIONS:
        codes.append(spec["code"])
        existing = session.scalar(
            select(models.ResearchQuestion).where(
                models.ResearchQuestion.project_id == project.id,
                models.ResearchQuestion.code == spec["code"],
            )
        )
        if existing is not None:
            continue
        session.add(models.ResearchQuestion(
            project_id=project.id,
            code=spec["code"],
            question=spec["question"],
            question_type=spec["question_type"],
            rationale=_sample_note("SAMPLE — §11 research question.", spec["rationale"]),
            jurisdiction=spec["jurisdiction"],
            methodology_hint=spec["methodology_hint"],
            priority=spec["priority"],
            status="OPEN",
            answer_state=ApprovalState.PENDING,
        ))
        created += 1
    session.flush()
    total = _count(session, models.ResearchQuestion, project.id)
    return {"created": created, "total": total, "codes": codes}


def _seed_hypothesis_decision(session: Session, project: models.ResearchProject) -> dict:
    """One Research Director log line: the framework is a hypothesis, with its six pillars."""
    text = clean_ws(S.HYPOTHESIS["framing"])
    existing = session.scalar(
        select(models.ProjectDecision).where(
            models.ProjectDecision.project_id == project.id,
            func.lower(func.trim(models.ProjectDecision.decision)) == text.lower(),
        )
    )
    out = {"created": False, "name": S.HYPOTHESIS["name"],
           "pillars": [p["key"] for p in S.HYPOTHESIS["pillars"]],
           "state": _val(project.thesis_state), "framing": S.HYPOTHESIS["framing"]}
    if existing is not None:
        return out
    pillars = "; ".join(f"{i}. {p['label']}" for i, p in enumerate(S.HYPOTHESIS["pillars"], 1))
    session.add(models.ProjectDecision(
        project_id=project.id,
        stage=StageId.PROBLEM_FORMULATION,
        decision=text,
        rationale=_sample_note(
            "Entered by the sample seeder (decided_by = system, not a person) from product spec §11.",
            f"Proposed contribution: {S.HYPOTHESIS['name']}. Pillars registered for testing: {pillars}.",
            "Recorded because §11 requires it to be treated as a hypothesis to test, not an "
            "established conclusion. Nothing in this dataset supports or refutes it, and no "
            "automated step may promote it to a conclusion: the FINAL_THESIS gate is open and "
            "PENDING, and no user approved it.",
        ),
        alternatives=[p["question"] for p in S.HYPOTHESIS["pillars"]],
        decided_by=SEEDER_ACTOR,
        actor_kind="SYSTEM",
        unsupported_conclusion_blocked=True,
    ))
    session.flush()
    return out


# ---------------------------------------------------------------------- literature


def _literature_rows() -> list[dict]:
    rows = []
    for item in S.LITERATURE:
        rows.append({
            "provider_record_id": item["key"],
            "title": item["title"],
            "kind": SourceKind.SCHOLARLY_PUBLICATION.value,
            "source_type": SourceType.ACADEMIC_ARTICLE.value,
            "authors": item["authors"],
            "year": item["year"],
            "venue": item["venue"],
            "doi": item["doi"],
            "url": "",
            "landing_url": "",
            "fulltext_url": "",
            "abstract": item["abstract"],
            "jurisdiction": "India",
            "language": "en",
            "access": item["access"],
            "peer_reviewed": item.get("peer_reviewed"),
            "peer_review_basis": (
                "SAMPLE: not assessed. Peer-review status of a fabricated record is unknown by "
                "definition, so the nullable column stays null rather than being set to either "
                "answer."
            ),
            "publisher": "Illustrative publisher (does not exist)",
            "document_type": "article",
            "subject_area": "law and technology",
            "external_ids": {},
            "is_sample_data": True,
        })
    return rows


def _seed_literature(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.providers.base import NormalizedRecord
    from legalresearch.services import ingest

    created = updated = skipped = 0
    flagged_pairs: list[dict] = []
    for item, row in zip(S.LITERATURE, _literature_rows()):
        record = NormalizedRecord(
            provider="manual",
            provider_record_id=row["provider_record_id"],
            title=row["title"],
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=SourceType.ACADEMIC_ARTICLE,
            authors=row["authors"],
            year=row["year"],
            venue=row["venue"],
            doi=row["doi"],
            abstract=row["abstract"],
            jurisdiction=row["jurisdiction"],
            language="en",
            access=RetrievalAccess.coerce(row["access"], RetrievalAccess.METADATA_ONLY),
            peer_reviewed=None,
            publisher=row["publisher"],
            document_type="article",
            subject_area=row["subject_area"],
            raw={"imported": True, "is_sample_data": True,
                 "provider": "sample", "sample_topic_of": item["topic_of"],
                 "sample_note": item["note"]},
        )
        if _source_by_dedupe(session, project.id, record.key) is not None:
            skipped += 1
            continue
        result = ingest.IngestResult()
        source, outcome = ingest.upsert_record(session, project.id, record, result=result)
        if source is None:
            continue
        if outcome == "created":
            created += 1
        else:
            updated += 1
        flagged_pairs.extend(result.flagged)

        # Fields ingest.upsert_record() does not carry (it is built for provider metadata, not
        # for a labelled demo set) are written here so the row is honest about what it is.
        source.provider = "sample"
        source.venue_type = "illustrative venue (does not exist)"
        source.full_text_status = "NOT_RETRIEVED"
        source.paywall_note = item.get("paywall_note", "")
        source.license_note = "Synthetic record: no licence, no copy, nothing to redistribute."
        source.is_sample_data = True
        source.notes = _sample_note(
            "SAMPLE — synthetic record; this publication does not exist and must not be cited.",
            item["note"],
            S.SAMPLE_WARNING,
        )
        for flag in result.flagged:
            if flag.get("new_code") == source.code:
                source.notes = _sample_note(
                    source.notes,
                    f"near-duplicate candidate of {flag.get('existing_code')} "
                    f"(similarity {flag.get('similarity')}); merging is a human decision",
                )
        session.flush()

        paper = session.scalar(
            select(models.AcademicPaper).where(models.AcademicPaper.source_id == source.id)
        )
        if paper is None:
            paper = models.AcademicPaper(source_id=source.id, project_id=project.id)
            session.add(paper)
        paper.document_type = "article"
        paper.publisher = "Illustrative publisher (does not exist)"
        paper.subject_area = "law and technology"
        paper.jurisdiction_focus = ["India"]
        paper.research_question = ""
        paper.is_sample_data = True
        paper.screening_status = item["screening"]
        paper.screening_decision = item["screening"]
        paper.screening_reason = _sample_note(item["screening_reason"]) if item["screening"] != "UNSCREENED" else ""
        paper.included_in_review = item["screening"] == "INCLUDE"
        if item["screening"] != "UNSCREENED":
            paper.relevance_rationale = _sample_note(
                "Illustrative screening decision entered with the sample dataset. It is not the "
                f"output of the screening engine and says nothing about any real publication. "
                f"Written to exercise the topic of {item['topic_of']}."
            )
        # The analysis fields stay empty: methodology, findings and main_arguments of a paper
        # that does not exist cannot be "extracted" from anything, and the extraction_status
        # therefore stays NOT_STARTED.
        paper.extraction_status = "NOT_STARTED"
        paper.originality_status = "UNASSESSED"
        session.flush()

        item["_source_code"] = source.code
        item["_source_id"] = source.id
    return {"created": created, "updated": updated, "already_present": skipped,
            "dedup_candidates": len(flagged_pairs),
            "pairs": [f"{f.get('new_code')}~{f.get('existing_code')}" for f in flagged_pairs]}


# ------------------------------------------------------------------- legal register


def _authority_source_rows() -> list[dict]:
    rows = []
    for item in S.LEGAL_AUTHORITIES:
        portal_url = S.PORTALS[item["portal"]]
        rows.append({
            "provider_record_id": item["key"],
            "title": item["title"],
            "kind": item["kind"],
            "source_type": item["source_type"],
            "authors": [],
            "year": item["instrument_year"],
            "venue": item["issuer"],
            "doi": "",
            "url": portal_url,
            "landing_url": portal_url,
            "fulltext_url": "",
            "abstract": "",
            "jurisdiction": item["jurisdiction"],
            "language": "en",
            "access": RetrievalAccess.METADATA_ONLY.value,
            "is_sample_data": True,
        })
    return rows


def _seed_authorities(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.legal import statutes
    from legalresearch.services import ingest

    created = skipped = 0
    codes: list[str] = []
    for item, row in zip(S.LEGAL_AUTHORITIES, _authority_source_rows()):
        key = _dedupe_for(row)
        source = _source_by_dedupe(session, project.id, key)
        if source is None:
            ingest.bulk_from_dicts(session, project.id, [row], provider="manual",
                                   kind=SourceKind.OFFICIAL_POLICY_DOCUMENT)
            source = _source_by_dedupe(session, project.id, key)
            created += 1
        else:
            skipped += 1
        if source is None:
            continue
        source.provider = "sample"
        source.is_sample_data = True
        source.full_text_status = "NOT_RETRIEVED"
        source.verification_status = VerificationStatus.NOT_VERIFIED
        source.reviewer_status = ReviewerStatus.UNREVIEWED
        source.license_note = (
            "Public official text; no copy is stored in this sample and no link was followed."
        )
        source.notes = _sample_note(
            "SAMPLE register entry: instrument name only.",
            "No text, section, paragraph, act number, date or holding is recorded.",
            S.NOT_LINK_VERIFIED, S.SAMPLE_WARNING,
        )
        session.flush()

        authority = statutes.ensure_authority(session, source)
        if authority is None:
            continue
        codes.append(authority.code)
        # The classification (SourceKind / SourceType / AuthorityWeight / voluntary flag) is
        # whatever legal.statutes.classify() proposed from the instrument's own type and title.
        # It is kept, and the unconfirmed fields are *left* unconfirmed rather than filled in:
        # an authority may not look settled just because it exists in a demo database.
        # An OSCOLA citation needs elements this sample does not have (act number, date of
        # assent, pinpoint), so the citation fields carry the instrument's own name and nothing
        # more. Inventing "Act No. X of YYYY" is exactly the fabrication this dataset forbids.
        authority.full_citation = clean_ws(item["title"])
        authority.short_citation = clean_ws(item["short_citation"])
        authority.jurisdiction = item["jurisdiction"]
        authority.issuer = item["issuer"]
        authority.instrument_year = item["instrument_year"]
        authority.act_no = ""
        authority.enacted_on = None
        authority.notified_on = None
        authority.commencement_date = None
        authority.effective_from = None
        authority.repealed_on = None
        authority.last_amended_on = None
        authority.legal_status = LegalStatus.UNKNOWN
        authority.commencement_note = _sample_note(
            "Commencement / currency not confirmed in this sample.",
            item.get("extra_note", ""),
        )
        authority.version_note = _sample_note(
            "Version and amendment currency to be checked against the official text.",
            S.NOT_LINK_VERIFIED,
        )
        authority.official_url = S.PORTALS[item["portal"]]
        authority.alternative_urls = []
        authority.gazette_ref = ""
        authority.proposition_supported = ""
        authority.interpretation_notes = _sample_note(
            "No interpretation recorded.",
            ("Provisions the brief flags for reading (labels only, no text): "
             + " | ".join(item["flagged_provisions"])) if item["flagged_provisions"] else "",
            S.NO_TEXT_QUOTED,
        )
        authority.subsequent_treatment = ""
        authority.disputed_interpretation = False
        authority.disputed_note = ""
        authority.verification_status = VerificationStatus.NOT_VERIFIED
        authority.reviewer_status = ReviewerStatus.UNREVIEWED
        authority.verification_basis = ""
        authority.verified_by = ""
        authority.verified_at = None
        authority.accessed_at = None
        authority.is_sample_data = True
        authority.notes = _sample_note(
            f"SAMPLE register entry (§11 class: {item['class']}).",
            "Citation fields hold the instrument's name only: no act number, date or pinpoint is "
            "recorded, so no OSCOLA citation could be assembled from them without inventing one.",
            item["why"], item.get("extra_note", ""),
            S.NOT_LINK_VERIFIED,
            "binding weight and in-force status left for a human to establish",
            S.SAMPLE_WARNING,
        )
        raw = dict(authority.raw or {})
        raw["sample_dataset"] = {
            "version": S.SAMPLE_DATASET_VERSION,
            "spec_class": item["class"],
            "official_url_link_verified": False,
            "text_captured": False,
            "requires_human_verification": True,
        }
        raw["sample_warning"] = S.SAMPLE_WARNING
        authority.raw = raw
        session.flush()

    # Nothing may look binding or verified: assert it here rather than trusting classify().
    for authority in session.scalars(
        select(models.LegalAuthority).where(
            models.LegalAuthority.project_id == project.id,
            models.LegalAuthority.is_sample_data.is_(True),
        )
    ):
        if authority.binding_weight in _CONCLUDED_WEIGHTS:
            authority.binding_weight = AuthorityWeight.UNKNOWN
        if _val(authority.verification_status) != _val(VerificationStatus.NOT_VERIFIED):
            authority.verification_status = VerificationStatus.NOT_VERIFIED
        if _val(authority.legal_status) != _val(LegalStatus.UNKNOWN):
            authority.legal_status = LegalStatus.UNKNOWN
        if authority.verified_at or authority.verified_by:
            authority.verified_at, authority.verified_by = None, ""
    session.flush()

    from legalresearch.legal.statutes import authority_matrix, unconfirmed_authorities

    matrix = authority_matrix(session, project.id)
    unconfirmed = unconfirmed_authorities(session, project.id)
    by_class: dict[str, int] = {}
    for row in matrix:
        by_class[row["source_type"]] = by_class.get(row["source_type"], 0) + 1
    return {"created": created, "already_present": skipped, "codes": sorted(codes),
            "total": len(matrix), "by_source_type": by_class,
            "unconfirmed": len(unconfirmed),
            "voluntary_guidance": sum(1 for r in matrix if r["is_voluntary_guidance"]),
            "primary": sum(1 for r in matrix if r["is_primary"])}


def _dedupe_for(row: dict) -> str:
    """The key services.ingest would compute, so a re-run finds its own row."""
    from legalresearch.domain.normalise import dedupe_key

    return dedupe_key(doi=row.get("doi"), title=row.get("title"),
                      url=row.get("landing_url") or row.get("url"))


# --------------------------------------------------------------------------- claims


def _source_by_provider_key(session: Session, project_id: int, item_key: str):
    """The row this seeder created for a dataset key (provider_record_id is our natural handle)."""
    return session.scalar(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.provider_record_id == item_key,
        )
    )


def _seed_claims(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.evidence.ledger import attach_evidence, create_claim

    created = links = 0
    codes: dict[str, str] = {}
    unsupported: list[str] = []
    for spec in S.CLAIMS:
        already_claim = session.scalar(
            select(models.ExtractedClaim).where(
                models.ExtractedClaim.project_id == project.id,
                func.lower(func.trim(models.ExtractedClaim.claim_text))
                == clean_ws(spec["text"]).lower(),
            )
        )
        claim = create_claim(
            session,
            project.id,
            spec["text"],
            claim_type=spec["claim_type"],
            expected_source_kind=SourceKind.coerce(
                spec["expected_source_kind"], SourceKind.SECONDARY_COMMENTARY
            ),
            jurisdiction=spec["jurisdiction"],
            statute_ref=spec.get("statute_ref", ""),
            importance=spec["importance"],
            question_code=spec["question_code"],
            created_by="analysis_agent",
            provenance=ProvenanceKind.AI_EXTRACTION,
            is_sample_data=True,
            notes=_sample_note(
                "SAMPLE claim: machine-derived (AI_EXTRACTION), NOT_VERIFIED.",
                spec["notes"],
                "Never a VERIFIED state, and never an author's own statement.",
                S.SAMPLE_WARNING,
            ),
        )
        codes[spec["key"]] = claim.code
        claim.thesis_link = spec["thesis_link"]
        # A sample claim is settled only by a human approval, and none exists yet.
        claim.settled_by_approval = ApprovalState.PENDING
        # Every locator in this dataset is a placeholder that no one has read, so the pinpoint
        # requirement stays open on every claim.
        claim.needs_pinpoint = True
        session.flush()
        if _val(claim.verification_status) != _val(VerificationStatus.NOT_VERIFIED):
            claim.verification_status = VerificationStatus.NOT_VERIFIED
        if _val(claim.reviewer_status) != _val(ReviewerStatus.UNREVIEWED):
            claim.reviewer_status = ReviewerStatus.UNREVIEWED
        if already_claim is None:
            created += 1

        evidence = spec["evidence"]
        if evidence is None:
            unsupported.append(claim.code)
            continue
        source = _source_by_provider_key(session, project.id, evidence["source_key"])
        if source is None:
            continue
        already = session.scalar(
            select(models.ClaimEvidence).where(
                models.ClaimEvidence.claim_id == claim.id,
                models.ClaimEvidence.source_id == source.id,
                models.ClaimEvidence.relation == evidence["relation"],
            )
        )
        if already is not None:
            continue
        attach_evidence(
            session,
            claim.id,
            source.id,
            relation=evidence["relation"],
            pinpoint=evidence["pinpoint"],
            section_ref=evidence["section_ref"],
            # No quote text exists, so the provenance of the (empty) quotation is recorded as
            # machine-derived rather than the default VERBATIM_QUOTE, which would imply a human
            # transcribed the author's words.
            quote_provenance=ProvenanceKind.AI_EXTRACTION,
            confidence=evidence["confidence"],
            added_by="analysis_agent",
            is_sample_data=True,
            note=_sample_note(
                "SAMPLE evidence link: the locator marks where a researcher still has to read; "
                "no text was retrieved and no quotation is recorded, so this is support for a "
                "pointer, not for a proposition.",
                evidence["note"],
            ),
        )
        links += 1
        session.flush()
        # attach_evidence clears needs_pinpoint because a locator string now exists. This locator
        # is a labelled placeholder standing over text nobody read, so the pinpoint duty stays open.
        claim.needs_pinpoint = True
        session.flush()
    return {"claims": len(codes), "new_claims": created, "evidence_links": links,
            "codes": codes, "unsupported_core": unsupported}


# ---------------------------------------------------------------------- manuscript


def _resolve_markers(session: Session, project: models.ResearchProject, text: str) -> str:
    """Turn the dataset's placeholder tokens into the platform's own marker syntax.

    ``[[CLM-0001]]`` is what ``manuscript.assembly.MARKER_RE`` and the reference renderer look
    for, so the tokens are resolved against the claim rows this run actually created. A token
    with no claim behind it becomes plain prose, never a marker that points at nothing.
    """
    out = text
    for spec in S.CLAIMS:
        code = _claim_code(session, project, spec["key"])
        out = out.replace(f"[[{{CLM:{spec['key']}}}]]",
                          f"[[{code}]]" if code else f"(the sample claim {spec['key']} was not seeded)")
    pillars = "; ".join(f"{i}. {p['label']}" for i, p in enumerate(S.HYPOTHESIS["pillars"], 1))
    out = out.replace("{PILLAR_LIST}", pillars)
    out = out.replace("{HYPOTHESIS_SHORT}", (
        f"{S.HYPOTHESIS['name']}: "
        + ", ".join(p["label"].lower() for p in S.HYPOTHESIS["pillars"])
        + " — recorded as a hypothesis to test, pending the FINAL_THESIS approval, which is open."
    ))
    out = out.replace("{METHOD_NOTE}", (
        "Doctrinal reading of the instruments registered in this project, plus comparison with "
        "Singapore and the European Union, as §11 specifies. The sample dataset records none of "
        "the primary text, so the method cannot yet be carried out."
    ))
    out = out.replace("{CLOSING_NOTE}", (
        f"Seed state at drafting time: {S.SAMPLE_WARNING} "
        "Every registered authority is UNKNOWN / NOT_VERIFIED; no claim is VERIFIED; "
        "the proposed framework is a hypothesis; spend is INR 0.00."
    ))
    return out


def _claim_code(session: Session, project: models.ResearchProject, key: str) -> str:
    spec = next((c for c in S.CLAIMS if c["key"] == key), None)
    if spec is None:
        return ""
    needle = clean_ws(spec["text"]).lower()
    row = session.scalar(
        select(models.ExtractedClaim).where(
            models.ExtractedClaim.project_id == project.id,
            func.lower(func.trim(models.ExtractedClaim.claim_text)) == needle,
        )
    )
    return row.code if row else ""


def _section_rows(session: Session, manuscript: models.ManuscriptVersion) -> list:
    """Section rows straight from the database.

    A relationship collection loaded before rows are added stays stale, so the seeder reads the
    sections it just wrote by query instead of trusting ``manuscript.sections``.
    """
    return list(session.scalars(
        select(models.ManuscriptSection)
        .where(models.ManuscriptSection.manuscript_id == manuscript.id)
        .order_by(models.ManuscriptSection.ordinal)
    ).all())


def _seed_manuscript(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.manuscript import assembly

    manuscript = session.scalar(
        select(models.ManuscriptVersion).where(
            models.ManuscriptVersion.project_id == project.id,
            models.ManuscriptVersion.version == 1,
        )
    )
    created = manuscript is None
    if created:
        manuscript = models.ManuscriptVersion(
            project_id=project.id,
            version=1,
            label=S.MANUSCRIPT["label"],
            kind=S.MANUSCRIPT["kind"],
            title=project.title[:1000],
            abstract=S.PROJECT["abstract"],
            keywords=list(S.PROJECT["keywords"]),
            citation_style=S.MANUSCRIPT["citation_style"],
            status="DRAFT",
            approval_state=ApprovalState.PENDING,
            generated_by=SEEDER_ACTOR,
            model_used="none (no language model was used to write this skeleton)",
            is_sample_data=True,
            notes=_sample_note(
                "Skeleton only: headings and placeholders. No prose and no footnotes were "
                "generated, because drafting either from unread primary sources would fabricate "
                "the argument.", S.SAMPLE_WARNING,
            ),
        )
        session.add(manuscript)
        session.flush()

    existing_ordinals = {s.ordinal for s in _section_rows(session, manuscript)}
    added = 0
    for ordinal, spec in enumerate(S.MANUSCRIPT["sections"]):
        if ordinal in existing_ordinals:
            continue
        session.add(models.ManuscriptSection(
            manuscript_id=manuscript.id,
            ordinal=ordinal,
            heading=spec["heading"],
            purpose=_sample_note("PLACEHOLDER SECTION — ", spec["purpose"]),
            content_markdown=_resolve_markers(session, project, spec["body"]),
            claim_codes=[c for c in (
                _claim_code(session, project, key)
                for key in _marker_keys(spec["body"])
            ) if c],
            status=spec["status"],
            generated_by=SEEDER_ACTOR,
            model_used="none",
            is_sample_data=True,
        ))
        added += 1
    session.flush()

    report: dict[str, Any] = {}
    if created or added or not (manuscript.body_markdown or "").strip():
        try:
            report = assembly.assemble(session, project.id, manuscript.id, actor=SEEDER_ACTOR)
        except Exception as exc:  # pragma: no cover - guards a sibling workstream's regression
            # legalresearch.manuscript.assembly is another agent's module; if it raises, the skeleton
            # must still exist. Join the section rows exactly the way assemble() does and say in
            # the audit trail that the platform's own assembler did not run.
            log.warning("manuscript.assemble() failed (%s); joining sections locally", exc)
            report = _assemble_locally(session, project, manuscript,
                                       error=f"{type(exc).__name__}: {exc}"[:200])
    else:
        report = {"assembled": bool(manuscript.body_markdown), "skipped": True,
                  "assembler": "unchanged (body already assembled from the same section rows)",
                  "words": manuscript.word_count,
                  "marker_codes": _marker_codes(manuscript.body_markdown),
                  "needs_author_input": (manuscript.body_markdown or "").count(
                      "[RESEARCHER TO COMPLETE"),
                  "sections": len(_section_rows(session, manuscript))}
    manuscript.is_sample_data = True
    manuscript.approval_state = ApprovalState.PENDING
    session.flush()
    section_count = len(_section_rows(session, manuscript))
    return {"manuscript_id": manuscript.id, "created": created, "sections_added": added,
            "sections": section_count,
            "headings": [s.heading for s in _section_rows(session, manuscript)][:12],
            "markers": report.get("marker_codes", []),
            "assembler": report.get("assembler", "legalresearch.manuscript.assembly"),
            "assembly_error": report.get("assembly_error", ""),
            "needs_author_input": report.get("needs_author_input"),
            "words": manuscript.word_count}


_LOCAL_MARKER_RE = None  # compiled lazily; mirrors manuscript.assembly.MARKER_RE


def _marker_re():
    global _LOCAL_MARKER_RE
    if _LOCAL_MARKER_RE is None:
        from legalresearch.manuscript import assembly as _assembly

        _LOCAL_MARKER_RE = getattr(
            _assembly, "MARKER_RE",
            re.compile(r"\[\[\s*(CLM|SRC)-[0-9A-Za-z]+\s*(?::[^\]]*)?\]\]"),
        )
    return _LOCAL_MARKER_RE


def _marker_codes(body: str) -> list[str]:
    return sorted({m.group(0).upper() for m in _marker_re().finditer(body or "")})


def _assemble_locally(session: Session, project: models.ResearchProject,
                      manuscript: models.ManuscriptVersion, *, error: str) -> dict:
    """Fallback body join, used only when the platform's assembler raises.

    It adds no text of its own — same "## heading" + section body the real assembler produces —
    so `body_markdown` still matches `manuscript_sections` row for row.
    """
    from legalresearch.services.projects import audit

    sections = _section_rows(session, manuscript)
    blocks: list[str] = []
    outline: list[dict] = []
    for section in sections:
        body = (section.content_markdown or "").strip()
        if not body:
            continue
        heading = clean_ws(section.heading) or f"Section {section.ordinal + 1}"
        blocks.append(f"## {heading}\n\n{body}")
        outline.append({"heading": heading, "ordinal": section.ordinal,
                        "words": len(body.split()), "status": _val(section.status),
                        "claim_codes": list(section.claim_codes or [])})
    body_text = "\n\n".join(blocks).strip()
    manuscript.body_markdown = body_text
    manuscript.word_count = len(body_text.split())
    manuscript.outline = outline
    session.flush()
    markers = _marker_codes(body_text)
    audit(
        session, project.id, "sample.manuscript_assembled_locally", "manuscript_versions",
        manuscript.id,
        after={"words": manuscript.word_count, "sections": len(blocks), "markers": markers},
        note=_sample_note(
            "The body was joined from the section rows by the sample seeder because "
            f"legalresearch.manuscript.assembly.assemble() raised: {error}. No text was added, "
            "reordered or rewritten; this is a formatting fallback, not an editorial act.",
            S.SAMPLE_WARNING,
        ),
        actor=SEEDER_ACTOR, actor_kind="SYSTEM",
    )
    return {"assembled": bool(body_text), "manuscript_id": manuscript.id,
            "version": manuscript.version, "sections": len(sections), "blocks": len(blocks),
            "words": manuscript.word_count, "markers": len(markers), "marker_codes": markers,
            "needs_author_input": body_text.count("[RESEARCHER TO COMPLETE"),
            "assembler": "sample_seeder fallback (assembly.assemble raised)",
            "assembly_error": error}


def _marker_keys(body: str) -> list[str]:
    import re

    return re.findall(r"\[\[\{CLM:([a-zA-Z0-9_]+)\}\]\]", body or [])


# -------------------------------------------------------------------------- journal


def _seed_journal(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.journals import legitimacy

    spec = S.JOURNAL
    row = session.scalar(
        select(models.Journal).where(
            models.Journal.project_id == project.id, models.Journal.code == spec["code"]
        )
    )
    if row is not None:
        return {"journal_id": row.id, "created": False,
                "legitimacy_state": _val(row.legitimacy_state),
                "indexing_checks": len(row.indexing_checks or []),
                "indexing_claims": len(row.indexing_claims or [])}
    row = models.Journal(
        project_id=project.id,
        code=spec["code"],
        title=spec["title"],
        publisher=spec["publisher"],
        issn_print=spec["issn_print"],
        issn_electronic=spec["issn_electronic"],
        homepage=spec["homepage"],
        submission_url=spec["submission_url"],
        author_guidelines_url=spec["author_guidelines_url"],
        editorial_board_url=spec["editorial_board_url"],
        scope=spec["scope"],
        jurisdiction_focus=list(spec["jurisdiction_focus"]),
        subjects=list(spec["subjects"]),
        frequency=spec["frequency"],
        is_open_access=spec["is_open_access"],
        APC_amount=spec["APC_amount"],
        APC_notes=spec["APC_notes"],
        APC_verified=False,
        peer_review_policy=spec["peer_review_policy"],
        peer_review_basis=spec["peer_review_basis"],
        indexing_claims=[],
        indexing_checks=[
            legitimacy.manual_check_stub(
                index,
                claimed=None,
                basis="sample_dataset: no check performed, no claim made",
                note=_sample_note(
                    f"SAMPLE journal record ({spec['code']}): index membership in {index} is "
                    "neither asserted nor denied for a journal that does not exist."
                ),
            )
            for index in spec["indexing_check_indexes"]
        ],
        red_flags=[],
        weaknesses=["Illustrative record: no ISSN, no homepage, no verified index, no fee."],
        match_score=spec["match_score"],
        match_rationale=spec["match_rationale"],
        legitimacy_state=spec["legitimacy_state"],
        verification_status=VerificationStatus.NOT_VERIFIED,
        shortlisted_rank=None,
        approval_state=ApprovalState.PENDING,
        selected_for_submission=False,
        source_provider="sample",
        is_sample_data=True,
        notes=_sample_note(spec["notes"], S.SAMPLE_WARNING),
    )
    session.add(row)
    session.flush()
    return {"journal_id": row.id, "created": True, "legitimacy_state": _val(row.legitimacy_state),
            "indexing_checks": len(row.indexing_checks or []),
            "indexing_claims": len(row.indexing_claims or [])}


# ---------------------------------------------------------------------------- costs


def _seed_costs(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.cost.ledger import CostController

    controller = CostController(session, project.id)
    added = skipped = 0
    degraded: list[str] = []
    for spec in S.COST_ENTRIES:
        # CostController names a spend row after the provider ("spend:openalex"), not after the
        # seeder's item text, so both spellings are checked; the row is then pinned to a
        # deterministic entry_code so the next run finds it in one query instead of duplicating.
        code = f"COST-SAMPLE-{spec['key'].upper()}"[:32]
        written_item = spec["item"] if spec.get("manual") else f"spend:{spec['provider']}"
        existing = session.scalar(
            select(models.CostEntry).where(
                models.CostEntry.project_id == project.id,
                or_(models.CostEntry.entry_code == code,
                    models.CostEntry.item == written_item),
            )
        )
        if existing is not None:
            skipped += 1
            continue
        entry, error = _write_cost_entry(project, controller, spec)
        if entry is None:
            degraded.append(f"{spec['key']}: {error}"[:200])
            continue
        entry.entry_code = code
        entry.is_sample_data = True
        entry.approval_state = ApprovalState.NOT_REQUIRED
        entry.notes = _sample_note(
            "Illustrative ledger row written by the sample seeder. INR 0.00: no request was sent, "
            "no money was spent, and no api_usage row exists because none can be honestly claimed.",
            error,
            S.SAMPLE_WARNING,
        )
        added += 1
    session.flush()
    summary = controller.summary()
    return {"added": added, "already_present": skipped,
            "spent_inr": round(summary.spent_inr, 4),
            "committed_inr": round(summary.committed_inr, 4),
            "paid_api_spent_inr": round(summary.paid_api_spent_inr, 4),
            "remaining_inr": round(summary.remaining_inr, 4),
            "entry_count": summary.entries, "api_call_count": summary.calls,
            "currency": summary.currency,
            "controller_path": "CostController" if not degraded else "refused rows reported below",
            "degraded": degraded}


def _write_cost_entry(project: models.ResearchProject, controller,
                      spec: dict) -> tuple[models.CostEntry | None, str]:
    """Book one zero-value ledger row through the cost controller's own API.

    The seeder never writes `cost_ledger` by hand: a row that skipped the controller would
    also skip its approval rules, and "INR 0.00" is not a reason to bypass them. Amounts
    here are zero because no request was made, which is what the row says in its own text.
    """
    manual = bool(spec.get("manual"))
    amount = float(spec["amount_inr"] or 0.0)
    cost_class = CostClass.HUMAN if manual else (
        CostClass.coerce(spec["cost_class"], CostClass.FREE) or CostClass.FREE
    )
    try:
        if manual:
            return controller.record_manual_cost(
                item=spec["item"], amount_inr=amount, purpose=spec["purpose"],
                approved_by=spec["approved_by"], provider=spec["provider"],
                receipt=spec["receipt"], cost_class=CostClass.HUMAN, category="MANUAL",
            ), ""
        return controller.record_spend(
            spec["provider"], amount, purpose=spec["purpose"], cost_class=cost_class,
            receipt=spec.get("receipt", ""),
        ), ""
    except Exception as exc:  # noqa: BLE001 - reported, never papered over
        error = f"CostController raised {type(exc).__name__}: {exc}"[:180]
        log.warning("cost row %s refused: %s", spec["key"], error)
        return None, error


# ------------------------------------------------------------------------ approvals


def _seed_approvals(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.services.projects import request_approval

    opened = []
    for spec in S.APPROVAL_GATES:
        record = request_approval(
            session,
            project.id,
            spec["gate"],
            title=spec["title"],
            detail=_sample_note(
                f"SAMPLE pending gate ({spec['stage']}).",
                spec["detail"],
                "The platform did not do, and cannot do, the act this gate governs.",
            ),
            subject_type="research_project",
            subject_id=project.code,
            payload={"sample_dataset_version": S.SAMPLE_DATASET_VERSION,
                     "stage": spec["stage"], "auto_approved": False},
            requested_by=SEEDER_ACTOR,
            estimated_cost_inr=0.0,
        )
        if _val(record.state) != _val(ApprovalState.PENDING):
            # A gate that already carries a decision belongs to a person, not to the seeder;
            # request_approval returns the existing PENDING row, so a re-run adds nothing.
            opened.append(f"{spec['gate']}:{_val(record.state)}")
            continue
        opened.append(f"{spec['gate']}:PENDING")
    return {"gates": opened, "count": len(opened),
            "pending": sum(1 for g in opened if g.endswith(":PENDING")),
            "auto_approved": 0}


# --------------------------------------------------------------- workflow task graph


def _plan_workflow(session: Session, project: models.ResearchProject) -> dict:
    """Create the pipeline's task rows so the sample project is drivable from the UI.

    Planning only. The seeder never *runs* a step: several steps are fetchers, and a dataset
    whose guarantee is "no network, nothing verified" must not be the thing that breaks it. It is
    also wrapped by the caller — orchestration is a separate workstream, and the sample dataset
    still has to seed if that module is mid-refactor.
    """
    from legalresearch.orchestration import workflow as wf
    from legalresearch.orchestration.engine import Orchestrator

    steps = wf.build_workflow()
    run_name = getattr(wf, "WORKFLOW_NAME", WORKFLOW_RUN_NAME)
    Orchestrator(session, project.id, steps, run_name=run_name,
                 actor=SEEDER_ACTOR).plan()
    session.flush()
    return {
        "planned": True,
        "run_name": run_name,
        "steps": len(steps),
        "tasks": _count(session, models.ResearchTask, project.id),
        "executed": False,
    }


# --------------------------------------------------------------------------- force


_SAMPLE_FLAGGED = (
    models.ClaimEvidence, models.ExtractedClaim, models.LegalAuthority,
    models.StatutoryProvision, models.AcademicPaper, models.ResearchSource,
    models.ManuscriptSection, models.ManuscriptVersion, models.Journal,
    models.ResearchQuestion, models.ProjectDecision, models.CostEntry,
    models.ComparativeAnalysis, models.ResearchGap, models.OriginalityReport,
    models.LiteratureTheme, models.Citation,
)


def _force_reset(session: Session, project: models.ResearchProject) -> dict:
    """Delete the sample rows *inside this sample project* so the dataset can be rebuilt.

    Order matters (evidence before claims, authorities before sources). Only rows that are
    both scoped to this project and flagged ``is_sample_data`` are removed; approval records,
    audit rows, tasks and the project row itself are left in place, and no non-sample project
    can reach here because the caller checks the project flag first.
    """
    removed: dict[str, int] = {}
    for model in _SAMPLE_FLAGGED:
        if model is models.ManuscriptSection:
            stmt = select(model).join(
                models.ManuscriptVersion, models.ManuscriptSection.manuscript_id == models.ManuscriptVersion.id
            ).where(models.ManuscriptVersion.project_id == project.id,
                    models.ManuscriptSection.is_sample_data.is_(True))
        elif model is models.StatutoryProvision:
            stmt = select(model).join(
                models.LegalAuthority,
                models.StatutoryProvision.authority_id == models.LegalAuthority.id
            ).where(models.LegalAuthority.project_id == project.id,
                    models.StatutoryProvision.is_sample_data.is_(True))
        elif model is models.AcademicPaper:
            stmt = select(model).where(
                model.project_id == project.id, model.is_sample_data.is_(True))
        elif model is models.Citation:
            stmt = select(model).where(
                model.project_id == project.id, model.is_sample_data.is_(True))
        elif model is models.ClaimEvidence:
            stmt = select(model).join(
                models.ExtractedClaim, models.ClaimEvidence.claim_id == models.ExtractedClaim.id
            ).where(models.ExtractedClaim.project_id == project.id,
                    models.ClaimEvidence.is_sample_data.is_(True))
        elif model is models.LegalAuthority:
            stmt = select(model).where(
                model.project_id == project.id, model.is_sample_data.is_(True))
        else:
            if not hasattr(model, "is_sample_data"):
                continue
            stmt = select(model).where(
                model.project_id == project.id, model.is_sample_data.is_(True))
        rows = list(session.scalars(stmt).all())
        for row in rows:
            session.delete(row)
        if rows:
            removed[model.__tablename__] = len(rows)
    session.flush()
    return removed


# ------------------------------------------------------------------------- summary


def _verification_census(session: Session, project: models.ResearchProject) -> dict:
    """What is and is not verified — the honest state of the dataset, for the printed summary."""
    from legalresearch.evidence.ledger import unverified_core_claims
    from legalresearch.legal.statutes import authority_matrix
    from legalresearch.services import ingest
    from legalresearch.services.projects import pending_approvals

    matrix = authority_matrix(session, project.id)
    concluded = {_val(w) for w in _CONCLUDED_WEIGHTS}
    return {
        "library": ingest.library_stats(session, project.id),
        "authorities": {
            "total": len(matrix),
            "verified": sum(1 for r in matrix if r["verification_status"] == "VERIFIED"),
            # "settled" = classify() gave the row a weight that is not UNKNOWN. Only the count of
            # weights that ASSERT binding power matters for honesty; a voluntary-guidance label is
            # the opposite of a binding claim.
            "binding_weight_settled": sum(1 for r in matrix if r["binding_weight"] != "UNKNOWN"),
            "asserted_binding": sum(1 for r in matrix if r["binding_weight"] in concluded),
            "legal_status_known": sum(1 for r in matrix if r["legal_status"] != "UNKNOWN"),
            "voluntary_guidance": sum(1 for r in matrix if r["is_voluntary_guidance"]),
            "primary_legal_authority": sum(1 for r in matrix if r["kind"] == "PRIMARY_LEGAL_AUTHORITY"),
            "provisions_recorded": sum(r["provision_count"] for r in matrix),
            "text_captured": sum(1 for r in matrix if r["text_captured"]),
        },
        "claims": {
            "total": _count(session, models.ExtractedClaim, project.id),
            "verified": _count(session, models.ExtractedClaim, project.id,
                               verification_status=VerificationStatus.VERIFIED),
            "core_without_support": [c.code for c in unverified_core_claims(session, project.id)],
        },
        "submissions": _count(session, models.PublicationSubmission, project.id),
        "pending_approvals": [f"{a.gate}" for a in pending_approvals(session, project.id)],
        "sample_flags": {
            "project_overrides_is_sample_data": _project_flagged(project),
            "sample_sources": _count(session, models.ResearchSource, project.id,
                                     is_sample_data=True),
            "sample_authorities": _count(session, models.LegalAuthority, project.id,
                                         is_sample_data=True),
            "sample_claims": _count(session, models.ExtractedClaim, project.id,
                                    is_sample_data=True),
            "sample_cost_entries": _count(session, models.CostEntry, project.id,
                                          is_sample_data=True),
        },
    }


# ------------------------------------------------------------------------------ seed


def seed(engine=None, *, force: bool = False, dry_run: bool = False, verbose: bool = True,
         plan: bool = True) -> dict:
    """Write the §11 sample dataset. Returns a summary dict; writes nothing when ``dry_run``.

    ``engine`` overrides the configured database (the tests point it at a temp sqlite file);
    with no engine the configured ``LRP_*`` settings apply, which is the default sqlite file.
    """
    settings = get_settings()
    url = None
    if engine is None:
        url = settings.database_url
        engine = set_engine_for_url(url)
    schema = init_schema(engine)
    factory = get_session_factory(engine)
    session: Session = factory()

    summary: dict[str, Any] = {
        "dataset_version": S.SAMPLE_DATASET_VERSION,
        "dry_run": dry_run, "forced": bool(force),
        "database_url": url or str(engine.url),
        "dialect": schema["dialect"], "tables": schema["table_count"],
        "fts_enabled": schema.get("fts_enabled", False),
        "network_requests_made": 0,
        "warning": S.SAMPLE_WARNING,
        "messages": [],
    }
    try:
        project, notes = _seed_project(session, force=force)
        overrides = project.settings_overrides if isinstance(project.settings_overrides, dict) else {}
        summary["project"] = {
            "code": project.code, "id": project.id, "status": notes["project"],
            "title": project.title[:120],
            "budget_inr": project.budget_max_inr,
            "paid_api_budget_inr": project.paid_api_budget_inr,
            "paid_api_approved": bool(project.paid_api_approved),
            "citation_style": overrides.get("citation_style"),
            "is_sample_data": bool(overrides.get("is_sample_data")),
            "jurisdiction": project.jurisdiction,
            "comparators": list(project.comparator_jurisdictions or []),
            "thesis_state": _val(project.thesis_state),
            "thesis_is_hypothesis": overrides.get("hypothesis_status") == "HYPOTHESIS_TO_TEST",
        }
        if force:
            summary["force_removed"] = _force_reset(session, project)
        summary["research_questions"] = _seed_questions(session, project)
        summary["hypothesis_decision"] = _seed_hypothesis_decision(session, project)
        summary["literature"] = _seed_literature(session, project)
        summary["legal_register"] = _seed_authorities(session, project)
        summary["claims"] = _seed_claims(session, project)
        summary["manuscript"] = _seed_manuscript(session, project)
        summary["journal"] = _seed_journal(session, project)
        summary["costs"] = _seed_costs(session, project)
        summary["approvals"] = _seed_approvals(session, project)
        if plan:
            try:
                summary["workflow"] = _plan_workflow(session, project)
            except Exception as exc:  # orchestration may be mid-refactor; the dataset must survive
                log.warning("workflow planning skipped: %s", exc)
                summary["workflow"] = {"planned": False,
                                       "error": f"{type(exc).__name__}: {exc}"[:300]}
        summary["state"] = _verification_census(session, project)

        from legalresearch.services.projects import audit

        counts = {
            "research_questions": summary["research_questions"]["total"],
            "legal_authorities": summary["legal_register"]["total"],
            "sources": summary["state"]["library"]["sources"],
            "claims": summary["claims"]["claims"],
            "evidence_links": summary["claims"]["evidence_links"],
            "manuscript_sections": summary["manuscript"]["sections"],
            "journals": 1,
            "cost_entries": summary["costs"]["entry_count"],
            "pending_gates": summary["approvals"]["pending"],
        }
        audit(
            session, project.id, "sample.data_seeded", "research_project", project.id,
            after={"dataset_version": S.SAMPLE_DATASET_VERSION,
                   "seeder": SEEDER_ACTOR,
                   "counts": counts,
                   "spend_inr": summary["costs"]["spent_inr"],
                   "paid_api_spend_inr": summary["costs"]["paid_api_spent_inr"],
                   "network_requests_made": 0,
                   "verified_authorities": summary["state"]["authorities"]["verified"],
                   "verified_claims": summary["state"]["claims"]["verified"],
                   "submissions": summary["state"]["submissions"]},
            note=_sample_note(
                f"Sample dataset v{S.SAMPLE_DATASET_VERSION} seeded into {project.code}: the §11 "
                "test project, its six research questions and six-pillar hypothesis recorded as a "
                f"hypothesis to test, {counts['legal_authorities']} legal authority register "
                "entries (all UNKNOWN / NOT_VERIFIED), synthetic literature carrying screening and "
                f"dedup-review states, {counts['claims']} machine-derived claims with "
                f"{counts['evidence_links']} placeholder evidence links, a manuscript skeleton of "
                f"{counts['manuscript_sections']} placeholder sections, one illustrative journal "
                "candidate, zero-value cost rows and seven gates left open in PENDING. No network "
                "request was made; no authority, claim, source or index status was verified; "
                "nothing was submitted and no payment was made.",
                S.SAMPLE_WARNING,
            ),
            actor=SEEDER_ACTOR, actor_kind="SYSTEM",
        )
        session.flush()

        if dry_run:
            session.rollback()
            summary["messages"].append(
                "dry run: every write was rolled back; the database is unchanged"
            )
        else:
            session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    if verbose:
        print_summary(summary)
    return summary


# -------------------------------------------------------------------------- printing


def _line(text: str = "") -> None:
    """Print without ever failing on a console that cannot encode an em dash."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding, "replace") + "\n")


def print_summary(summary: dict) -> None:
    project = summary.get("project", {})
    state = summary.get("state", {})
    authorities = state.get("authorities", {})
    claims_state = state.get("claims", {})
    _line("=" * 78)
    _line("LexResearch AI sample dataset — product spec §11 test project")
    _line("=" * 78)
    _line(f"database           {summary.get('database_url')}  ({summary.get('dialect')}, "
          f"{summary.get('tables')} tables)")
    _line(f"mode               {'DRY RUN (rolled back, nothing written)' if summary.get('dry_run') else 'committed'}"
          + ("  [force: sample rows rebuilt]" if summary.get("forced") else ""))
    _line(f"project            {project.get('code')} — {project.get('status')} "
          f"(is_sample_data={project.get('is_sample_data')})")
    _line(f"title              {project.get('title')}")
    _line(f"jurisdiction       {project.get('jurisdiction')}   comparators: "
          f"{', '.join(project.get('comparators') or [])}")
    _line(f"budget             INR {project.get('budget_inr')} total, "
          f"INR {project.get('paid_api_budget_inr')} paid-API (approved: "
          f"{project.get('paid_api_approved')}), citation style {project.get('citation_style')}")
    questions = summary.get("research_questions") or {}
    _line(f"research questions {questions.get('total')} rows "
          f"({questions.get('created')} new this run): {', '.join(questions.get('codes') or [])}")
    hyp = summary.get("hypothesis_decision") or {}
    _line(f"hypothesis         {hyp.get('name')} — {len(hyp.get('pillars') or [])} pillars, "
          f"recorded as a HYPOTHESIS TO TEST (thesis_state = {project.get('thesis_state')}); "
          "never a conclusion")
    legal = summary.get("legal_register", {})
    _line(f"legal register     {legal.get('total')} authorities "
          f"({', '.join(f'{k}={v}' for k, v in sorted((legal.get('by_source_type') or {}).items()))})")
    _line(f"                   verified: {authorities.get('verified')}   weights asserted binding: "
          f"{authorities.get('asserted_binding')}   in-force status settled: "
          f"{authorities.get('legal_status_known')}   voluntary guidance: "
          f"{authorities.get('voluntary_guidance')}   unconfirmed: {legal.get('unconfirmed')}   "
          f"provision text captured: {authorities.get('provisions_recorded')}")
    lit = summary.get("literature", {})
    _line(f"literature         {lit.get('created')} synthetic records created "
          f"({lit.get('already_present')} already present; "
          f"{state.get('library', {}).get('sources')} sources in the library)")
    _line(f"                   screening INCLUDE/REVIEW/EXCLUDE present, 1 PAYWALLED abstract-only "
          f"record, near-duplicate candidates flagged for human dedup review: "
          f"{lit.get('dedup_candidates')}"
          + (f" ({', '.join(lit.get('pairs') or [])})" if lit.get("pairs") else ""))
    claims = summary.get("claims", {})
    _line(f"claims             {claims.get('claims')} rows, provenance AI_EXTRACTION, "
          f"{claims.get('evidence_links')} placeholder evidence links; verified claims: "
          f"{claims_state.get('verified')}; claims with no support: "
          f"{', '.join(claims_state.get('core_without_support') or []) or 'none'}")
    ms = summary.get("manuscript", {})
    _line(f"manuscript         version 1 skeleton — {ms.get('sections')} placeholder sections, "
          f"{ms.get('words')} words of '[RESEARCHER TO COMPLETE]' text, markers: "
          f"{', '.join(ms.get('markers') or [])}"
          + (f"  [assembled by: {ms.get('assembler')}]" if ms.get("assembly_error") else ""))
    jr = summary.get("journal", {})
    _line(f"journal            {S.JOURNAL['code']} illustrative candidate: no ISSN, no homepage, "
          f"no indexing assertion; legitimacy_state={jr.get('legitimacy_state')}, "
          f"{jr.get('indexing_checks')} NOT_CHECKED index rows, "
          f"{jr.get('indexing_claims', 0)} indexing claims")
    costs = summary.get("costs", {})
    _line(f"cost ledger        {costs.get('entry_count')} rows; spent INR "
          f"{costs.get('spent_inr', 0.0):.2f}, paid-API spend INR "
          f"{costs.get('paid_api_spent_inr', 0.0):.2f}; api_usage rows: "
          f"{costs.get('api_call_count')} (no request was made, so none could be billed)"
          + (f"  [CostController unusable, {len(costs.get('degraded') or [])} rows written "
             f"directly: {(costs.get('degraded') or [''])[0][:70]}]"
             if costs.get("degraded") else ""))
    approvals = summary.get("approvals", {})
    _line(f"approvals          {approvals.get('pending')}/{approvals.get('count')} gates PENDING "
          f"(none auto-approved): {', '.join(g.split(':')[0] for g in approvals.get('gates') or [])}")
    _line(f"submissions        {state.get('submissions')} — NO_AUTO_SUBMISSION honoured; no "
          f"editor was contacted and no payment made")
    workflow = summary.get("workflow")
    if workflow:
        _line(f"workflow           tasks planned: {workflow.get('tasks', 'n/a')} "
              f"({workflow.get('steps')} steps) — planning only, no step executed"
              + (f" [skipped: {workflow.get('error')}]" if workflow.get("error") else ""))
    elif workflow is None and summary.get("project"):
        _line("workflow           task graph not planned (--no-plan)")
    _line("-" * 78)
    for message in summary.get("messages") or []:
        _line(f"note               {message}")
    _line(f"WARNING            {S.SAMPLE_WARNING}")
    _line("=" * 78)


# ------------------------------------------------------------------------------- CLI


def _db_url(target: str) -> str:
    if target.startswith("sqlite:///") or target.startswith("postgresql"):
        return target
    path = Path(target).expanduser().resolve()
    return f"sqlite:///{path.as_posix()}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m legalresearch.samples.seed",
        description="Seed the LexResearch AI database with the synthetic §11 sample project.",
    )
    parser.add_argument("--db", default="",
                        help="sqlite file or full SQLAlchemy URL (default: configured LRP_DATABASE_PATH)")
    parser.add_argument("--dry-run", action="store_true",
                        help="build everything and print the summary, then roll back")
    parser.add_argument("--force", action="store_true",
                        help="rebuild the sample rows inside the SAMPLE project only (never another "
                             "project, never a table)")
    parser.add_argument("--no-plan", action="store_true",
                        help="skip creating the workflow task graph")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    parser.add_argument("--quiet", action="store_true", help="suppress the printed summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    engine = None
    if args.db:
        from legalresearch.db.base import dispose_engine

        url = _db_url(args.db)
        if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
            parent = Path(url.replace("sqlite:///", "", 1)).parent
            if str(parent) and not parent.exists():
                print(f"Refusing to seed: no such directory for --db: {parent}", file=sys.stderr)
                return 2
        dispose_engine()
        engine = get_engine(url)
    try:
        summary = seed(
            engine,
            force=args.force,
            dry_run=args.dry_run,
            verbose=not args.quiet and not args.json,
            plan=not args.no_plan,
        )
    except PermissionError as exc:
        print(f"Refusing to seed: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - surfaced to the operator
        log.exception("seeding failed")
        print(f"Seeding failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        _line(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
