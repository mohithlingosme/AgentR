"""Area 5 of the brief: claim <-> evidence mapping and the human-only verification rule.

Everything goes through `legalresearch.evidence.ledger`, against a throwaway SQLite file.
No network, no LLM: the ledger's guarantees are structural.
"""
from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import (
    AuthorityWeight, LegalStatus, ProvenanceKind, ReviewerStatus, SourceKind, SourceType,
    VerificationStatus,
)
from legalresearch.evidence.ledger import (
    LEDGER_COLUMNS, RELATIONS, VerificationDenied, attach_evidence, can_verify,
    claims_citation_ready, create_claim, ledger_rows, set_claim_verification,
    set_source_verification, support_summary, unverified_core_claims,
    verify_quote_against_source,
)

QUOTE = "The burden of proof shifts once security procedures are shown to be absent."
PARAPHRASE = "Nothing resembling this sentence appears anywhere in the captured text."


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'evidence.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project(session):
    row = models.ResearchProject(
        code="PRJ-EV", title="Evidence ledger project", jurisdiction="India",
        status="ACTIVE", budget_max_inr=200.0, currency="INR",
    )
    session.add(row)
    session.flush()
    return row


def add_source(session, pid, code, *, kind, source_type, title, official_url="", **kw):
    src = models.ResearchSource(
        project_id=pid, code=code, dedupe_key=f"fixture:{code}", kind=kind,
        source_type=source_type, title=title,
        normalised_title=title.lower(), jurisdiction="India",
        verification_status=VerificationStatus.NOT_VERIFIED,
        landing_url=official_url, **kw,
    )
    session.add(src)
    session.flush()
    return src


def add_authority(session, pid, source, code, *, legal_status=LegalStatus.IN_FORCE,
                  official_url="", voluntary=False, year=2000):
    auth = models.LegalAuthority(
        project_id=pid, source_id=source.id, code=code, full_citation=source.title,
        jurisdiction="India", instrument_year=year, legal_status=legal_status,
        official_url=official_url, is_voluntary_guidance=voluntary,
        binding_weight=AuthorityWeight.BINDING_SUPREME_COURT,
        verification_status=VerificationStatus.NOT_VERIFIED,
    )
    session.add(auth)
    session.flush()
    return auth


def add_document(session, pid, source, *, text=QUOTE, locator="p. 12"):
    doc = models.Document(
        project_id=pid, source_id=source.id, original_filename="x.txt",
        stored_path=f"/tmp/{source.code}.txt", sha256=hashlib.sha256(source.code.encode()).hexdigest(),
        extraction_status="EXTRACTED",
    )
    session.add(doc)
    session.flush()
    session.add(models.DocumentChunk(
        document_id=doc.id, source_id=source.id, ordinal=0, page=12,
        locator=locator, text=text,
    ))
    session.flush()
    return doc


@pytest.fixture
def library(session, project):
    """One primary authority (with official URL + captured text), scholar, policy, comment."""
    pid = project.id
    statute = add_source(session, pid, "SRC-0001", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                         source_type=SourceType.STATUTE, title="Evidence Act 1872", year=1872)
    add_authority(session, pid, statute, "AUTH-0001",
                  official_url="https://indiacode.nic.in/evidence-act")
    add_document(session, pid, statute)

    scholar = add_source(session, pid, "SRC-0002", kind=SourceKind.SCHOLARLY_PUBLICATION,
                         source_type=SourceType.ACADEMIC_ARTICLE,
                         title="Burden Shifts In Tort", year=2020, doi="10.5555/burden.1")
    policy = add_source(session, pid, "SRC-0003", kind=SourceKind.OFFICIAL_POLICY_DOCUMENT,
                        source_type=SourceType.CONSULTATION_PAPER, title="Law Reform Paper",
                        year=2021)
    commentary = add_source(session, pid, "SRC-0004", kind=SourceKind.SECONDARY_COMMENTARY,
                            source_type=SourceType.COMMENTARY, title="A blog post on burden",
                            year=2022)

    # A primary authority with no official text, and one that is voluntary guidance.
    untracked = add_source(session, pid, "SRC-0005", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                           source_type=SourceType.REGULATOR_DIRECTION,
                           title="Unofficial Circular", year=2019)
    add_authority(session, pid, untracked, "AUTH-0005", official_url="")
    voluntary = add_source(session, pid, "SRC-0006", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                           source_type=SourceType.REGULATOR_GUIDANCE,
                           title="Voluntary Code", year=2023)
    add_authority(session, pid, voluntary, "AUTH-0006",
                  official_url="https://example.gov.in/code", voluntary=True)
    return {"project_id": pid, "statute": statute.id, "scholar": scholar.id,
            "policy": policy.id, "commentary": commentary.id, "untracked": untracked.id,
            "voluntary": voluntary.id}


def claim(session, pid, code, text, *, importance="CORE", **kw):
    row = models.ExtractedClaim(
        project_id=pid, code=code, claim_text=text, importance=importance,
        verification_status=VerificationStatus.NOT_VERIFIED, **kw,
    )
    session.add(row)
    session.flush()
    return row


# --------------------------------------------------------------------- creating claims

def test_create_claim_assigns_a_code_and_starts_unverified(session, project):
    c = create_claim(session, project.id,
                     "Section 10A shifts the burden once a security lapse is pleaded.")
    assert c.code == "CLM-0001"
    assert c.verification_status == VerificationStatus.NOT_VERIFIED
    assert c.reviewer_status == ReviewerStatus.UNREVIEWED
    assert c.needs_pinpoint is True
    assert c.created_by == "researcher"
    audit = session.scalar(select(models.AuditLog).where(
        models.AuditLog.action == "claim.created", models.AuditLog.project_id == project.id))
    assert audit and audit.actor == "researcher"


def test_create_claim_refuses_a_non_statement(session, project):
    with pytest.raises(ValueError):
        create_claim(session, project.id, "short")
    assert session.scalars(select(models.ExtractedClaim)).all() == []


def test_create_claim_dedupes_on_trimmed_case_insensitive_text(session, project):
    a = create_claim(session, project.id,
                     "Consent must be free, specific and informed for every operation.")
    b = create_claim(session, project.id,
                     "  consent must be free, specific and informed for every operation.  ")
    assert a.id == b.id
    assert session.scalar(select(models.ExtractedClaim.project_id)) == project.id


def test_create_claim_records_agent_author_kind(session, project):
    c = create_claim(session, project.id,
                     "A claim proposed by the literature agent for later review.",
                     created_by="literature_agent")
    audit = session.scalar(select(models.AuditLog).where(
        models.AuditLog.action == "claim.created"))
    assert audit.actor_kind == "AGENT"
    assert c.created_by == "literature_agent"


# ------------------------------------------------------------------- quote verification

def test_verify_quote_finds_a_real_quote_and_returns_its_locator(session, library):
    result = verify_quote_against_source(session, library["statute"], QUOTE)
    assert result["matched"] is True and result["checked"] is True
    assert result["locator"] == "p. 12"


def test_verify_quote_ignores_case_and_extra_whitespace(session, library):
    noisy = "  the BURDEN of proof    shifts ONCE security procedures are shown to be ABSENT "
    assert verify_quote_against_source(session, library["statute"], noisy)["matched"] is True
    # but it is not a fuzzy matcher: a changed word is a different quote
    altered = QUOTE.replace("absent", "missing")
    assert verify_quote_against_source(session, library["statute"], altered)["matched"] is False


def test_verify_quote_refuses_a_sentence_that_is_not_there(session, library):
    result = verify_quote_against_source(session, library["statute"], PARAPHRASE)
    assert result["matched"] is False
    assert result["checked"] is True
    assert "not found" in result["note"]


def test_verify_quote_is_inconclusive_when_no_text_was_captured(session, library):
    result = verify_quote_against_source(session, library["scholar"], QUOTE)
    assert result["matched"] is False and result["checked"] is False
    assert "no full text" in result["note"]


def test_verify_quote_rejects_an_empty_quote(session, library):
    result = verify_quote_against_source(session, library["statute"], "   ")
    assert result == {"matched": False, "locator": "", "checked": False, "note": "empty quote"}


def test_an_unlocatable_quote_is_never_stored_as_verbatim(session, library):
    """A quote the machine invented must not masquerade as the author's own words."""
    c = claim(session, library["project_id"], "CLM-0001",
              "The statute imposes a strict evidentiary reversal in every claim.")
    ev = attach_evidence(session, c.id, library["statute"], quote_text=PARAPHRASE,
                         pinpoint="p. 3", added_by="researcher",
                         quote_provenance=ProvenanceKind.VERBATIM_QUOTE)
    assert ev.quote_provenance == ProvenanceKind.AI_INFERENCE
    assert "could not be located" in ev.note


def test_a_located_quote_becomes_the_pinpoint(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "The statute imposes a strict evidentiary reversal in every claim.")
    ev = attach_evidence(session, c.id, library["statute"], quote_text=QUOTE,
                         added_by="researcher")
    assert ev.quote_provenance == ProvenanceKind.VERBATIM_QUOTE
    assert ev.pinpoint == "p. 12"
    assert c.needs_pinpoint is False


def test_a_model_quote_is_demoted_before_it_is_even_checked(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "The statute imposes a strict evidentiary reversal in every claim.")
    ev = attach_evidence(session, c.id, library["statute"], quote_text=QUOTE,
                         added_by="drafting_agent")
    assert ev.quote_provenance == ProvenanceKind.AI_EXTRACTION
    assert ev.verification_status == VerificationStatus.NOT_VERIFIED


# ---------------------------------------------------------------------- attaching rows

def test_attach_evidence_rejects_an_unknown_relation(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A proposition whose evidence relation must be validated.")
    with pytest.raises(ValueError):
        attach_evidence(session, c.id, library["statute"], relation="PROVES")
    assert session.scalars(select(models.ClaimEvidence)).all() == []


def test_attach_evidence_requires_both_sides_to_exist(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A proposition whose endpoints must both resolve.")
    with pytest.raises(ValueError):
        attach_evidence(session, c.id, 999999)
    with pytest.raises(ValueError):
        attach_evidence(session, 999999, library["statute"])


def test_attach_evidence_copies_source_provenance_onto_the_link(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "The burden reversal is recorded in the statute itself.")
    ev = attach_evidence(session, c.id, library["scholar"], pinpoint="p. 7",
                         page=7, section_ref="s 3", paragraph="14")
    assert ev.doi == "10.5555/burden.1"
    assert ev.url == ""
    assert ev.locator == "s 3, ¶ 14, p. 7"
    assert ev.verification_status == VerificationStatus.NOT_VERIFIED


def test_attach_evidence_is_idempotent_per_relation_and_pinpoint(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Re-attaching the same evidence must not duplicate the row.")
    a = attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    b = attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    assert a.id == b.id
    assert len(session.scalars(select(models.ClaimEvidence)).all()) == 1
    c2 = attach_evidence(session, c.id, library["statute"], pinpoint="p. 99")
    assert c2.id != a.id
    assert len(session.scalars(select(models.ClaimEvidence)).all()) == 2


def test_attach_evidence_never_arrives_pre_verified(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Evidence attached by a machine cannot self-verify.")
    for actor in ("system", "orchestrator", "analysis_agent", "literature_agent"):
        ev = attach_evidence(session, c.id, library["statute"], pinpoint=f"p.{actor[:2]}",
                             added_by=actor)
        assert ev.verification_status == VerificationStatus.NOT_VERIFIED, actor


def test_attach_evidence_records_legal_status_for_primary_authorities(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "The primary authority carries its legal status into the ledger row.")
    ev = attach_evidence(session, c.id, library["statute"], pinpoint="p. 1")
    assert str(LegalStatus.IN_FORCE) in str(ev.legal_status)


# ------------------------------------------------------------------- support tallies

def test_support_summary_counts_relations_and_source_kinds(session, library):
    pid = library["project_id"]
    c = claim(session, pid, "CLM-0001", "The tallied claim under test here today.")
    attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    attach_evidence(session, c.id, library["scholar"])
    attach_evidence(session, c.id, library["policy"], relation="CONTEXTUALISES")
    attach_evidence(session, c.id, library["commentary"], relation="DISTINGUISHES")
    attach_evidence(session, c.id, library["untracked"], relation="CONTRADICTS",
                    pinpoint="p. 4")
    s = support_summary(session, c.id)
    assert (s.supporting, s.contradicting, s.contextual) == (2, 1, 2)
    assert s.primary_legal == 2 and s.scholarly == 1 and s.policy == 1 and s.commentary == 1
    assert s.has_pinpoint_support is True
    assert s.quotable is True
    assert s.as_dict()["supporting"] == 2


def test_support_summary_flags_a_claim_with_nothing_supporting_it(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A claim with only contextualising material attached.")
    attach_evidence(session, c.id, library["policy"], relation="CONTEXTUALISES")
    s = support_summary(session, c.id)
    assert s.supporting == 0 and s.quotable is False
    assert "no supporting evidence attached" in s.reasons


def test_support_summary_marks_commentary_only_support(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A proposition resting entirely on a blog post.")
    attach_evidence(session, c.id, library["commentary"], pinpoint="para 2")
    s = support_summary(session, c.id)
    assert s.commentary_only is True
    assert "supported only by secondary commentary" in s.reasons


def test_support_summary_flags_missing_pinpoint(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Support exists but nobody recorded where to find it.")
    attach_evidence(session, c.id, library["statute"])
    s = support_summary(session, c.id)
    assert s.has_pinpoint_support is False
    assert any("pinpoint" in r for r in s.reasons)


# ------------------------------------------------------------------- verification rules

def test_can_verify_blocks_a_claim_with_no_support(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Nothing is attached, so nothing can be verified.")
    ok, blockers = can_verify(session, c.id)
    assert ok is False
    assert blockers[0] == "no supporting source is attached"
    assert any("primary legal authority" in b for b in blockers)


def test_can_verify_blocks_when_support_lacks_a_pinpoint(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Support without a locator cannot reach VERIFIED status.")
    attach_evidence(session, c.id, library["statute"])
    ok, blockers = can_verify(session, c.id)
    assert ok is False
    assert "supporting source lacks a pinpoint" in blockers


def test_can_verify_blocks_contradicting_evidence_until_disputed(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A claim contradicted somewhere must be flagged disputed first.")
    attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    attach_evidence(session, c.id, library["untracked"], relation="CONTRADICTS",
                    pinpoint="p. 4")
    ok, blockers = can_verify(session, c.id)
    assert ok is False
    assert any("contradicting evidence" in b for b in blockers)
    c.disputed = True
    session.flush()
    ok2, _ = can_verify(session, c.id)
    assert ok2 is True


def test_can_verify_blocks_a_legal_proposition_backed_only_by_scholarship(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A legal proposition supported only by a journal article.")
    attach_evidence(session, c.id, library["scholar"], pinpoint="p. 7")
    ok, blockers = can_verify(session, c.id)
    assert ok is False
    assert any("primary legal authority" in b for b in blockers)


def test_can_verify_blocks_an_authority_without_an_official_url(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "An authority with no official text cannot anchor a proposition.")
    attach_evidence(session, c.id, library["untracked"], pinpoint="p. 1")
    ok, blockers = can_verify(session, c.id)
    assert ok is False
    assert any("no official URL" in b for b in blockers)


def test_can_verify_blocks_voluntary_guidance(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Voluntary guidance cannot establish a binding proposition.")
    attach_evidence(session, c.id, library["voluntary"], pinpoint="p. 1")
    ok, blockers = can_verify(session, c.id)
    assert ok is False
    assert any("voluntary guidance" in b for b in blockers)


def test_an_unverifiable_claim_can_stay_unverified(session, library):
    """An unverifiable claim stays NOT_VERIFIED rather than being dressed up as true."""
    c = claim(session, library["project_id"], "CLM-0001",
              "A bare assertion with no supporting source on record.")
    assert c.verification_status == VerificationStatus.NOT_VERIFIED
    set_claim_verification(session, c.id, VerificationStatus.NOT_VERIFIED, actor="Prof. Rao")
    assert c.verification_status == VerificationStatus.NOT_VERIFIED
    assert c.reviewer_status == ReviewerStatus.UNREVIEWED


def test_machine_actor_cannot_verify_a_claim(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A fully supported claim that a machine must still not verify.")
    attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    ok, blockers = can_verify(session, c.id)
    assert ok is True, blockers
    with pytest.raises(VerificationDenied):
        set_claim_verification(session, c.id, VerificationStatus.VERIFIED,
                               actor="drafting_agent", actor_kind="AGENT")
    assert c.verification_status == VerificationStatus.NOT_VERIFIED
    with pytest.raises(VerificationDenied):
        set_claim_verification(session, c.id, VerificationStatus.PARTIALLY_VERIFIED,
                               actor="researcher", actor_kind="SYSTEM")
    assert c.verification_status == VerificationStatus.NOT_VERIFIED


def test_an_anonymous_or_system_name_is_refused_even_for_a_human(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A named reviewer is required even when the actor kind is USER.")
    attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    for actor in ("", "system", "orchestrator", "drafting_agent", "analysis_agent"):
        with pytest.raises(VerificationDenied):
            set_claim_verification(session, c.id, VerificationStatus.VERIFIED, actor=actor)
    assert c.verification_status == VerificationStatus.NOT_VERIFIED


def test_a_named_human_can_verify_a_fully_supported_claim(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Supported, pinpointed and backed by an official primary authority.")
    ev = attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    out = set_claim_verification(session, c.id, VerificationStatus.VERIFIED,
                                 actor="Prof. Meera Rao", note="Checked against the gazette.")
    assert out.verification_status == VerificationStatus.VERIFIED
    assert out.reviewer_status == ReviewerStatus.ACCEPTED
    assert out.risk_note == "Checked against the gazette."
    assert ev.verification_status == VerificationStatus.VERIFIED
    audit = session.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "claim.verification_changed")).all()
    assert audit and audit[-1].actor_kind == "USER"
    assert audit[-1].actor == "Prof. Meera Rao"


def test_verification_is_refused_while_preconditions_are_unmet(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "A human still cannot verify a claim the ledger says is unsupported.")
    with pytest.raises(VerificationDenied) as exc:
        set_claim_verification(session, c.id, VerificationStatus.VERIFIED,
                               actor="Prof. Meera Rao")
    assert "cannot be verified yet" in str(exc.value)
    assert c.verification_status == VerificationStatus.NOT_VERIFIED


def test_partial_verification_is_also_human_only(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Partial verification is still a promotion and still needs a human.")
    with pytest.raises(VerificationDenied):
        set_claim_verification(session, c.id, VerificationStatus.PARTIALLY_VERIFIED,
                               actor="analysis_agent", actor_kind="AGENT")
    set_claim_verification(session, c.id, VerificationStatus.PARTIALLY_VERIFIED,
                           actor="Prof. Meera Rao")
    assert c.verification_status == VerificationStatus.PARTIALLY_VERIFIED


def test_a_promotion_cannot_be_walked_back_into_a_lie(session, library):
    c = claim(session, library["project_id"], "CLM-0001",
              "Verified records may only be demoted, never sideways rewritten.")
    attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    set_claim_verification(session, c.id, VerificationStatus.VERIFIED, actor="Prof. Rao")
    with pytest.raises(ValueError):
        set_claim_verification(session, c.id, "NOT_A_STATUS", actor="Prof. Rao")
    set_claim_verification(session, c.id, VerificationStatus.CONTRADICTED, actor="Prof. Rao")
    assert c.verification_status == VerificationStatus.CONTRADICTED


def test_set_source_verification_refuses_a_machine_promotion(session, library):
    src = session.get(models.ResearchSource, library["scholar"])
    with pytest.raises(VerificationDenied):
        set_source_verification(session, src.id, VerificationStatus.VERIFIED,
                                actor="orchestrator", actor_kind="AGENT")
    assert src.verification_status == VerificationStatus.NOT_VERIFIED
    set_source_verification(session, src.id, VerificationStatus.VERIFIED,
                            actor="Prof. Rao", note="Read the paper.")
    assert src.verification_status == VerificationStatus.VERIFIED
    assert src.verified_by == "Prof. Rao"
    assert src.reviewer_status == ReviewerStatus.ACCEPTED


def test_source_can_be_marked_unverified_by_anyone(session, library):
    src = session.get(models.ResearchSource, library["scholar"])
    out = set_source_verification(session, src.id, VerificationStatus.INACCESSIBLE,
                                  actor="orchestrator", actor_kind="SYSTEM")
    assert out.verification_status == VerificationStatus.INACCESSIBLE
    assert out.verified_by == ""


# ------------------------------------------------------------------------ ledger views

def test_unverified_core_claims_lists_only_unsupported_ones(session, library):
    pid = library["project_id"]
    bare = claim(session, pid, "CLM-0001", "A core claim with no evidence attached yet.")
    held = claim(session, pid, "CLM-0002", "A core claim that does have real support.")
    attach_evidence(session, held.id, library["statute"], pinpoint="p. 12")
    trivial = claim(session, pid, "CLM-0003", "A peripheral claim of minor importance.",
                    importance="MINOR")
    out = unverified_core_claims(session, pid)
    assert [c.code for c in out] == ["CLM-0001"]
    assert bare.id in [c.id for c in out]
    assert trivial not in out and held not in out


def test_a_verified_claim_leaves_the_blocker_list(session, library):
    pid = library["project_id"]
    c = claim(session, pid, "CLM-0001", "A core claim the researcher has signed off on.")
    attach_evidence(session, c.id, library["statute"], pinpoint="p. 12")
    set_claim_verification(session, c.id, VerificationStatus.VERIFIED, actor="Prof. Rao")
    assert unverified_core_claims(session, pid) == []


def test_claims_citation_ready_needs_support_with_a_locator(session, library):
    pid = library["project_id"]
    naked = claim(session, pid, "CLM-0001", "A claim that has no evidence at all today.")
    vagued = claim(session, pid, "CLM-0002", "A claim with support but no locator at all.")
    attach_evidence(session, vagued.id, library["scholar"])
    pinned = claim(session, pid, "CLM-0003", "A claim with pinpointed scholarly support.")
    attach_evidence(session, pinned.id, library["scholar"], pinpoint="p. 7")
    assert claims_citation_ready(session, naked.id) is False
    assert claims_citation_ready(session, vagued.id) is False
    assert claims_citation_ready(session, pinned.id) is True


def test_ledger_rows_are_one_per_link_and_match_the_column_contract(session, library):
    pid = library["project_id"]
    c1 = claim(session, pid, "CLM-0001", "First ledger claim with two supporting rows.")
    attach_evidence(session, c1.id, library["statute"], pinpoint="p. 12")
    attach_evidence(session, c1.id, library["scholar"], pinpoint="p. 7")
    claim(session, pid, "CLM-0002", "Second ledger claim with nothing attached to it.")
    rows = ledger_rows(session, pid)
    assert len(rows) == 3
    for row in rows:
        assert set(row) == set(LEDGER_COLUMNS)
    assert [r["claim_id"] for r in rows] == ["CLM-0001", "CLM-0001", "CLM-0002"]
    assert rows[0]["supporting_count"] == 2
    assert rows[2]["source_code"] == ""
    assert rows[2]["relation"] == ""


def test_relations_are_a_closed_vocabulary():
    assert RELATIONS == {"SUPPORTS", "CONTRADICTS", "CONTEXTUALISES", "DISTINGUISHES"}
    assert issubclass(VerificationDenied, PermissionError)
