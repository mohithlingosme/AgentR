"""Shared test fixture: one messy project and one clean project.

Kept out of `conftest.py` so nothing else in the repo can change it under these tests,
and deliberately builds rows directly instead of going through the service layer — the
tests are about citation formatting, integrity checking and exports.

The messy project carries a deliberate fault for each of the ten issue codes. The clean
project carries the same subject matter with those faults removed, so the same tests can
prove the checker is not crying wolf.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from sqlalchemy import select

from legalresearch.db import models
from legalresearch.db.base import get_session_factory, init_schema, set_engine_for_url
from legalresearch.domain.enums import (
    AuthorityWeight, LegalStatus, ReviewerStatus, SourceKind, SourceType, VerificationStatus,
)

IT_ACT = "Information Technology Act 2000"
DPDP_ACT = "Digital Personal Data Protection Act 2023"
CASE_NAME = "Sharma v Union of India"
NEUTRAL = "2024 INSC 456"
REPORTER = "(2024) 5 SCC 112"
DOI_A = "10.1000/jipil.2024.011"
DOI_BAD = "10.77/broken-doi"

BODY_DIRTY = f"""# Consent, Compensation and the Uncommenced Statute

Section 10A of the {IT_ACT} shifted the burden of proof in corporate negligence claims,
and the Supreme Court applied it to data harms in {CASE_NAME} [2024] INSC 456 [12]. [[CLM-0001]]

The same logic is said to extend to the {DPDP_ACT}, s 4(1), which governs consent. [[CLM-0002]]

Processing without a recorded consent notice is actionable in tort. [[CLM-0003]]

The RBI directions fix the compliance architecture for lending apps. [[CLM-0004]]

{CASE_NAME} was reported as {REPORTER}, and the Court held that compensation is
statutory rather than discretionary.[^note1]

Sharma and Anr v Union of India decided the same point. [[CLM-0005]]

The doctrinal accounts differ on how far the shift goes. [[CLM-0006]] [[SRC-0007]]

A sentence that rests on a claim this project does not have. [[CLM-0099]]

[^note1]: CLM-0001 — the paragraph relied on is 12.
"""

# The same material with each fault removed: recorded sections only, the commencement
# position stated, one case spelling, one DOI, verified authorities, pinpointed evidence.
BODY_CLEAN = f"""# A Clean Draft

Section 10A of the {IT_ACT} shifted the burden of proof in corporate negligence
claims.[^c1]

In {CASE_NAME} [2024] INSC 456 [12] the Supreme Court held that compensation is
statutory rather than discretionary. [[CLM-0005]]

The {DPDP_ACT} has been notified but is not yet in force: no commencement order has
been located, so s 4 cannot yet be cited as operative law. [[CLM-0002]]

Sharma's account of the consent architecture is the fullest one available. [[CLM-0007]]

[^c1]: See CLM-0001 for the burden argument.
"""

# A Bluebook statutory row sitting in an OSCOLA bibliography: STYLE_INCONSISTENCY.
STORED_MIXED_BIBLIOGRAPHY = [
    {"code": "SRC-0001", "category": "Primary legal sources — statutes",
     "text": "Information Technology Act, 2000 § 10A (India)."},
]


def open_session(tmp_path: Path):
    """A file-backed SQLite session with the schema created; the caller closes it."""
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'fixture.sqlite3').as_posix()}")
    init_schema(engine, with_fts=False)
    return get_session_factory()()


def add_source(session, project_id: int, code: str, *, kind, source_type, title, authors=(),
               year=None, venue="", doi="", url="", verification=VerificationStatus.VERIFIED,
               paper: dict | None = None, raw: dict | None = None) -> models.ResearchSource:
    row = models.ResearchSource(
        project_id=project_id, code=code, dedupe_key=f"fixture:{code}", kind=kind,
        source_type=source_type, title=title,
        normalised_title=title.lower(), authors=list(authors), year=year, venue=venue, doi=doi,
        url=url, verification_status=verification, reviewer_status=ReviewerStatus.ACCEPTED,
        raw_metadata=raw or {}, jurisdiction="India",
    )
    session.add(row)
    session.flush()
    if paper:
        session.add(models.AcademicPaper(source_id=row.id, project_id=project_id, **paper))
        session.flush()
    return row


def add_authority(session, project_id: int, source, code: str, *, full_citation, legal_status,
                  year, provisions=(), commencement=None, notified=None, repealed=None,
                  verification=VerificationStatus.VERIFIED, short_citation="", gazette="",
                  issuer="", commencement_note="", case: dict | None = None):
    authority = models.LegalAuthority(
        project_id=project_id, source_id=source.id, code=code, full_citation=full_citation,
        short_citation=short_citation, jurisdiction="India", issuer=issuer, instrument_year=year,
        legal_status=legal_status, commencement_date=commencement, notified_on=notified,
        repealed_on=repealed, gazette_ref=gazette, commencement_note=commencement_note,
        verification_status=verification, binding_weight=AuthorityWeight.BINDING_SUPREME_COURT,
    )
    session.add(authority)
    session.flush()
    for ref in provisions:
        session.add(models.StatutoryProvision(
            authority_id=authority.id, provision_ref=ref, heading=ref, is_current=True,
            verification_status=verification,
        ))
    if case:
        session.add(models.Case(project_id=project_id, authority_id=authority.id, **case))
    session.flush()
    return authority


def add_claim(session, project_id: int, code: str, text: str, *, statute_ref="", case_ref="",
              importance="SUPPORTING", needs_pinpoint=True,
              expected=SourceKind.PRIMARY_LEGAL_AUTHORITY,
              verification=VerificationStatus.PARTIALLY_VERIFIED):
    claim = models.ExtractedClaim(
        project_id=project_id, code=code, claim_text=text, claim_type="LEGAL_PROPOSITION",
        expected_source_kind=expected, statute_ref=statute_ref, case_ref=case_ref,
        importance=importance, needs_pinpoint=needs_pinpoint,
        verification_status=verification, reviewer_status=ReviewerStatus.ACCEPTED,
    )
    session.add(claim)
    session.flush()
    return claim


def link(session, claim, source, *, relation="SUPPORTS", pinpoint="", locator="", page=None,
         quote="", legal_status=""):
    ev = models.ClaimEvidence(
        claim_id=claim.id, source_id=source.id, relation=relation, pinpoint=pinpoint,
        locator=locator, page=page, quote_text=quote, legal_status=legal_status,
        verification_status=VerificationStatus.VERIFIED,
    )
    session.add(ev)
    session.flush()
    return ev


def manuscript(session, project_id: int, body: str, *, version=1, style="OSCOLA",
               bibliography=None, title="Consent, Compensation and the Uncommenced Statute"):
    mv = models.ManuscriptVersion(
        project_id=project_id, version=version, kind="LAW_REVIEW_ARTICLE", title=title,
        abstract="A short abstract about consent architecture in Indian data law.",
        keywords=["data protection", "consent"], body_markdown=body, citation_style=style,
        bibliography=bibliography or [], status="DRAFT",
    )
    session.add(mv)
    session.flush()
    return mv


def build_dirty_project(session, code="PROJ-DIRTY") -> dict:
    """One deliberate fault per issue code, listed in the comments below."""
    project = models.ResearchProject(code=code, title="Consent Architecture in Indian Data Law")
    session.add(project)
    session.flush()
    pid = project.id

    it_act = add_source(session, pid, "SRC-0001", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                        source_type=SourceType.STATUTE, title=IT_ACT, year=2000,
                        url="https://indiacode.nic.in/dispfiletype/it-act-2000")
    add_authority(session, pid, it_act, "AUTH-0001", full_citation=IT_ACT,
                  legal_status=LegalStatus.IN_FORCE, year=2000, commencement=date(2000, 10, 17),
                  provisions=("s 43A", "s 69", "s 10A"))

    # Notified, never commenced — cited in the text as though it were operative.
    dpdp = add_source(session, pid, "SRC-0002", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                      source_type=SourceType.STATUTE, title=DPDP_ACT, year=2023,
                      verification=VerificationStatus.PARTIALLY_VERIFIED)
    add_authority(session, pid, dpdp, "AUTH-0002", full_citation=DPDP_ACT,
                  legal_status=LegalStatus.NOT_YET_IN_FORCE, year=2023, notified=date(2023, 8, 9),
                  provisions=("s 4", "s 8"), verification=VerificationStatus.PARTIALLY_VERIFIED,
                  commencement_note="The Board-building sections have not been appointed.")

    case_src = add_source(session, pid, "SRC-0003", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                          source_type=SourceType.JUDGMENT, title=CASE_NAME, year=2024)
    add_authority(session, pid, case_src, "AUTH-0003", full_citation=CASE_NAME,
                  legal_status=LegalStatus.IN_FORCE, year=2024,
                  case={"case_name": CASE_NAME, "neutral_citation": NEUTRAL,
                        "indian_citations": [REPORTER], "court": "Supreme Court of India",
                        "decided_on": date(2024, 3, 15), "bench_strength": 5})
    # The same judgment under a second cause-title spelling: INCONSISTENT_CASE_NAME.
    twin = add_source(session, pid, "SRC-0008", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                      source_type=SourceType.JUDGMENT, title="Sharma and Anr v Union of India",
                      year=2024)
    add_authority(session, pid, twin, "AUTH-0008", full_citation="Sharma and Anr v Union of India",
                  legal_status=LegalStatus.IN_FORCE, year=2024,
                  case={"case_name": "Sharma and Anr v Union of India",
                        "neutral_citation": NEUTRAL, "indian_citations": [REPORTER],
                        "court": "Supreme Court of India", "decided_on": date(2024, 3, 15)})

    # An authority nobody has verified against the official text: UNVERIFIED_AUTHORITY.
    rbi = add_source(session, pid, "SRC-0004", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                     source_type=SourceType.REGULATOR_DIRECTION,
                     title="RBI Directions on Digital Lending", year=2022,
                     verification=VerificationStatus.NOT_VERIFIED)
    add_authority(session, pid, rbi, "AUTH-0004",
                  full_citation="Reserve Bank of India Directions on Digital Lending 2022",
                  legal_status=LegalStatus.IN_FORCE, year=2022, issuer="Reserve Bank of India",
                  verification=VerificationStatus.NOT_VERIFIED, provisions=("para 3",))

    scholarly = add_source(session, pid, "SRC-0005", kind=SourceKind.SCHOLARLY_PUBLICATION,
                           source_type=SourceType.ACADEMIC_ARTICLE,
                           title="Consent Architecture in Indian Data Law",
                           authors=["Meghna Sharma", "Aarav Gupta", "Rhea Iyer"], year=2024,
                           venue="Journal of Intellectual Property Law", doi=DOI_A,
                           paper={"volume": "31", "issue": "2", "first_page": "112",
                                  "last_page": "140", "methodology": "doctrinal",
                                  "findings": "The shift is evidentiary, not substantive.",
                                  "research_gap_stated": "No empirical study of s 10A awards.",
                                  "screening_status": "INCLUDED", "included_in_review": True,
                                  "relevance_rationale": "Core to the burden-of-proof argument."})
    # Same DOI as SRC-0005 (DUPLICATE_BIBLIOGRAPHY) and a doi.org link that contradicts it
    # (BAD_DOI).
    dup = add_source(session, pid, "SRC-0006", kind=SourceKind.SCHOLARLY_PUBLICATION,
                     source_type=SourceType.ACADEMIC_ARTICLE,
                     title="Data Fiduciaries and the Consent Contract", authors=["Nikhil Rao"],
                     year=2023, venue="Economic and Political Weekly", doi=DOI_A,
                     url="https://doi.org/10.1000/some.other.999",
                     paper={"volume": "58", "issue": "12", "first_page": "44",
                            "screening_status": "INCLUDED", "included_in_review": True})
    add_source(session, pid, "SRC-0007", kind=SourceKind.SCHOLARLY_PUBLICATION,
                     source_type=SourceType.ACADEMIC_ARTICLE, title="Compensation Without Proof",
                     authors=["Ira Sen"], year=2022, venue="National Law School Review",
                     doi=DOI_BAD,
                     paper={"volume": "9", "first_page": "1", "screening_status": "EXCLUDED"})
    # In the library but cited by nothing: UNREFERENCED_BIBLIOGRAPHY.
    add_source(session, pid, "SRC-0009", kind=SourceKind.OFFICIAL_POLICY_DOCUMENT,
               source_type=SourceType.CONSULTATION_PAPER,
               title="Consultation Paper on Non-Personal Data", authors=["MeitY"], year=2020)

    c1 = add_claim(session, pid, "CLM-0001", "Section 10A shifts the burden of proof.",
                   statute_ref=IT_ACT, importance="CORE")
    link(session, c1, it_act, locator="s 10A", quote="reasonable security")
    c2 = add_claim(session, pid, "CLM-0002", "s 4(1) of the DPDP Act governs consent.",
                   statute_ref=DPDP_ACT)
    link(session, c2, dpdp)                       # support without any locator
    c3 = add_claim(session, pid, "CLM-0003", "Consent-notice failure is actionable in tort.",
                   importance="CORE", needs_pinpoint=False)
    link(session, c3, rbi, relation="CONTEXTUALISES")   # nothing supports it
    c4 = add_claim(session, pid, "CLM-0004", "The RBI directions fix the compliance architecture.",
                   statute_ref="RBI Directions on Digital Lending 2022", importance="CORE")
    link(session, c4, rbi, locator="para 3")
    c5 = add_claim(session, pid, "CLM-0005", "Compensation under s 10A is statutory.",
                   case_ref=CASE_NAME, importance="CORE")
    link(session, c5, case_src, pinpoint="para 12", locator="12")
    c6 = add_claim(session, pid, "CLM-0006", "The literature differs on how far the shift goes.",
                   expected=SourceKind.SCHOLARLY_PUBLICATION, needs_pinpoint=False)
    link(session, c6, scholarly, locator="112-140")
    link(session, c6, dup, locator="44")

    manuscript(session, pid, BODY_DIRTY, bibliography=STORED_MIXED_BIBLIOGRAPHY)
    session.flush()
    return {
        "project_id": pid, "code": code, "body": BODY_DIRTY, "clean_body": BODY_CLEAN,
        "sources": {"it_act": it_act.id, "dpdp": dpdp.id, "case": case_src.id, "rbi": rbi.id},
    }


def build_clean_project(session, code="PROJ-CLEAN") -> dict:
    """The control: same subject, no fault of any of the ten kinds."""
    project = models.ResearchProject(code=code, title="Clean Control Project")
    session.add(project)
    session.flush()
    pid = project.id

    it_act = add_source(session, pid, "SRC-0001", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                        source_type=SourceType.STATUTE, title=IT_ACT, year=2000)
    add_authority(session, pid, it_act, "AUTH-0001", full_citation=IT_ACT,
                  legal_status=LegalStatus.IN_FORCE, year=2000, commencement=date(2000, 10, 17),
                  provisions=("s 10A", "s 43A"))
    dpdp = add_source(session, pid, "SRC-0002", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                      source_type=SourceType.STATUTE, title=DPDP_ACT, year=2023)
    add_authority(session, pid, dpdp, "AUTH-0002", full_citation=DPDP_ACT,
                  legal_status=LegalStatus.NOT_YET_IN_FORCE, year=2023, notified=date(2023, 8, 9),
                  provisions=("s 4",))
    case_src = add_source(session, pid, "SRC-0003", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                          source_type=SourceType.JUDGMENT, title=CASE_NAME, year=2024)
    add_authority(session, pid, case_src, "AUTH-0003", full_citation=CASE_NAME,
                  legal_status=LegalStatus.IN_FORCE, year=2024,
                  case={"case_name": CASE_NAME, "neutral_citation": NEUTRAL,
                        "indian_citations": [REPORTER], "court": "Supreme Court of India",
                        "decided_on": date(2024, 3, 15)})
    scholarly = add_source(session, pid, "SRC-0005", kind=SourceKind.SCHOLARLY_PUBLICATION,
                           source_type=SourceType.ACADEMIC_ARTICLE,
                           title="Consent Architecture in Indian Data Law",
                           authors=["Meghna Sharma"], year=2024,
                           venue="Journal of Intellectual Property Law", doi=DOI_A,
                           paper={"volume": "31", "issue": "2", "first_page": "112",
                                  "screening_status": "INCLUDED", "included_in_review": True})

    c1 = add_claim(session, pid, "CLM-0001", "Section 10A shifts the burden of proof.",
                   statute_ref=IT_ACT, importance="CORE")
    link(session, c1, it_act, locator="s 10A")
    c2 = add_claim(session, pid, "CLM-0002", "s 4 is notified but not yet operative.",
                   statute_ref=DPDP_ACT)
    link(session, c2, dpdp, locator="s 4")
    c5 = add_claim(session, pid, "CLM-0005", "Compensation under s 10A is statutory.",
                   case_ref=CASE_NAME, importance="CORE")
    link(session, c5, case_src, pinpoint="para 12", locator="12")
    c7 = add_claim(session, pid, "CLM-0007", "The consent-notice debate is doctrinal only.",
                   expected=SourceKind.SCHOLARLY_PUBLICATION, needs_pinpoint=False)
    link(session, c7, scholarly, locator="112")
    # Deliberately never cited: its sources are cited through other claims, so it should
    # not create an unreferenced bibliography entry.
    c6 = add_claim(session, pid, "CLM-0006", "An uncited side observation.",
                   expected=SourceKind.SCHOLARLY_PUBLICATION, needs_pinpoint=False)
    link(session, c6, it_act, relation="CONTEXTUALISES")

    manuscript(session, pid, BODY_CLEAN, title="A Clean Draft")
    session.flush()
    return {"project_id": pid, "code": code, "body": BODY_CLEAN, "uncited_claim": "CLM-0006"}


def source_by_code(session, project_id: int, code: str):
    return session.scalar(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == project_id, models.ResearchSource.code == code
        )
    )
