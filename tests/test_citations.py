"""Area 4 of the brief: citation integrity of the manuscript body.

The body cites claims (`[[CLM-0001]]`) and, occasionally, sources directly
(`[[SRC-0007]]`). This module pins the promise in `legalresearch.manuscript.references`:
every marker turns into a numbered note, an unresolvable marker says so out loud, and
no citation is ever silently dropped or invented.

It reuses tests/_citation_fixture.py, which builds a project carrying exactly one
deliberate fault per integrity issue code, plus a clean control project.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _citation_fixture as fx  # noqa: E402

from legalresearch.db import base as db_base  # noqa: E402
from legalresearch.db import models  # noqa: E402
from legalresearch.manuscript.assembly import MARKER_RE, assemble, coverage  # noqa: E402
from legalresearch.manuscript.references import (  # noqa: E402
    claim_sidebar, notes_markdown, notes_plain, build_note_plan, project_claims,
    project_sources,
)


@pytest.fixture
def dirty(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    session = fx.open_session(tmp_path)
    try:
        info = fx.build_dirty_project(session)
        session.commit()
        yield session, info
    finally:
        session.close()
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def clean(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    session = fx.open_session(tmp_path)
    try:
        info = fx.build_clean_project(session)
        session.commit()
        yield session, info
    finally:
        session.close()
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def marker_codes(body: str) -> list[str]:
    return [m.group(0) for m in MARKER_RE.finditer(body)]


# ------------------------------------------------------------- marker -> note mapping

def test_every_inline_marker_in_the_body_produces_a_note(dirty):
    session, info = dirty
    body = info["body"]
    codes = set(marker_codes(body))
    plan = build_note_plan(session, info["project_id"], body)
    referenced = {c for note in plan.notes for c in note["codes"]}
    # a citation never disappears: each distinct marker contributes at least one note code
    assert referenced, "no notes were generated at all"
    for marker in codes:
        code = marker[2:-2].strip().upper()
        if code == "CLM-0099":          # unresolved on purpose
            assert code in plan.body or "CLM-0099" in "".join(n["text"] for n in plan.notes)
        else:
            assert code in referenced or code in {
                n["claim"] for n in plan.notes}, code
    assert plan.notes, "the note list must not be empty"


def test_marker_tokens_replaced_by_sequential_note_tokens(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    assert MARKER_RE.findall(plan.body) == [], "raw citation markers survived the build"
    tokens = [int(n) for n in re.findall(r"\[\[NOTE:(\d+)\]\]", plan.body)]
    assert tokens, "no note tokens were emitted"
    assert set(tokens) <= set(range(1, len(plan.notes) + 1))
    assert max(tokens) <= len(plan.notes)


def test_notes_are_numbered_from_one_without_gaps(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    assert [n["n"] for n in plan.notes] == list(range(1, len(plan.notes) + 1))


def test_no_note_is_blank(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    assert all(n["text"].strip() for n in plan.notes)


def test_unresolved_marker_is_reported_not_swallowed(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    unresolved = [n for n in plan.notes if "citation unresolved" in n["text"]]
    assert unresolved, "CLM-0099 produced no visible unresolved note"
    assert any("CLM-0099" in n["text"] for n in unresolved)
    assert any("CLM-0099" in w for w in plan.warnings), plan.warnings


def test_claim_without_supporting_evidence_says_so(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    texts = "\n".join(n["text"] for n in plan.notes)
    assert "[CLM-0003: no supporting source on record]" in texts
    assert any("CLM-0003" in w and "no supporting evidence" in w for w in plan.warnings)


def test_a_resolved_claim_note_names_the_supporting_source_code(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    claim_notes = [n for n in plan.notes if n["claim"] == "CLM-0001"]
    assert claim_notes
    assert any("SRC-0001" in n["codes"] for n in claim_notes)
    resolved = next(n for n in claim_notes if "Information Technology Act" in n["text"])
    assert resolved["codes"] == ["SRC-0001"]


def test_direct_source_marker_resolves_through_the_bibliography(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], "The doctrinal split. [[SRC-0005]]")
    assert plan.note_count == 1
    assert plan.notes[0]["codes"] == ["SRC-0005"]
    assert "Consent Architecture in Indian Data Law" in plan.notes[0]["text"]
    assert plan.notes[0]["text"].strip()


def test_direct_source_marker_outside_the_library_is_flagged(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], "Bogus. [[SRC-9999]]")
    assert "[citation unresolved: SRC-9999]" in plan.notes[0]["text"]
    assert any("SRC-9999" in w for w in plan.warnings)


def test_pinpoint_after_a_colour_is_carried_into_the_note(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], "Held. [[CLM-0005:para 12]]")
    text = plan.notes[0]["text"]
    assert "12" in text
    assert "Sharma" in text


def test_repeated_identical_marker_reuses_one_note(dirty):
    session, info = dirty
    body = "First. [[CLM-0001]]\n\nRepeated. [[CLM-0001]]"
    plan = build_note_plan(session, info["project_id"], body)
    claim_notes = [n for n in plan.notes if n["claim"] == "CLM-0001"]
    assert len(claim_notes) == 1
    tokens = re.findall(r"\[\[NOTE:(\d+)\]\]", plan.body)
    assert len(tokens) == 2 and tokens[0] == tokens[1]


# ------------------------------------------------------------------------ footnotes

def test_markdown_footnotes_join_the_same_numbered_sequence(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    labels = re.findall(r"\[\^([^\]\[]+)\]", plan.body)
    assert labels == [], f"unrenumbered footnote references survive: {labels}"
    footnote_notes = [n for n in plan.notes if "CLM-0001" in n["text"] and "12" in n["text"]]
    assert footnote_notes, "the [^note1] definition did not become a note"


def test_footnote_definition_lines_are_stripped_from_the_body(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    assert "[^note1]:" not in plan.body
    assert "[^note1]" not in plan.body


def test_footnote_text_is_augmented_with_the_citation_it_names(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"],
                           "Claim text[^a].\n\n[^a]: See CLM-0001 for the point.\n")
    note = next(n for n in plan.notes if "for the point" in n["text"])
    assert "Information Technology Act" in note["text"]


def test_footnote_without_a_definition_still_produces_a_note(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], "Orphan reference[^zz].\n")
    assert any("has no text" in n["text"] for n in plan.notes), plan.notes


def test_notes_markdown_and_plain_renderings_are_consistent(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    md = notes_markdown(plan.notes)
    plain = notes_plain(plan.notes)
    assert md.count("[^") == len(plan.notes) == len(plain)
    assert md.splitlines()[0].startswith("[^1]: ")
    assert plain[0].startswith("1. ")
    for note in plan.notes:
        assert note["text"] in md and note["text"] in "\n".join(plain)


# ----------------------------------------------------------------------- claim sidebar

def test_sidebar_lists_each_cited_claim_with_its_support(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    sidebar = {row["code"]: row for row in plan.claims}
    assert "CLM-0001" in sidebar and "CLM-0099" in sidebar
    assert sidebar["CLM-0001"]["supporting"] >= 1
    assert sidebar["CLM-0099"]["verification_status"] == "MISSING"
    assert sidebar["CLM-0099"]["note"]


def test_sidebar_matches_the_helper_recomputed_from_scratch(dirty):
    session, info = dirty
    plan = build_note_plan(session, info["project_id"], info["body"])
    again = claim_sidebar(session, project_claims(session, info["project_id"]), plan.notes)
    assert [r["code"] for r in again] == [r["code"] for r in plan.claims]


# --------------------------------------------------------- the clean control is honest

def test_clean_project_produces_no_unresolved_or_unsupported_notes(clean):
    session, info = clean
    plan = build_note_plan(session, info["project_id"], info["body"])
    joined = "\n".join(n["text"] for n in plan.notes)
    assert "citation unresolved" not in joined
    assert "no supporting source on record" not in joined
    assert plan.notes, "the clean draft must still generate notes"


def test_clean_project_warnings_are_only_metadata_gaps(clean):
    session, info = clean
    plan = build_note_plan(session, info["project_id"], info["body"])
    assert not [w for w in plan.warnings if "not a claim" in w]
    assert not [w for w in plan.warnings if "no supporting evidence" in w]


def test_a_body_with_no_markers_produces_no_notes(clean):
    session, info = clean
    plan = build_note_plan(session, info["project_id"], "Just prose, nothing cited.")
    assert plan.notes == [] and plan.warnings == [] and plan.claims == []


def test_empty_body_is_handled(clean):
    session, info = clean
    plan = build_note_plan(session, info["project_id"], "")
    assert plan.body == "" and plan.note_count == 0


# ---------------------------------------------------------------- assembly behaviour

def test_assemble_preserves_markers_verbatim(dirty):
    session, info = dirty
    mv = session.query(models.ManuscriptVersion).filter_by(
        project_id=info["project_id"]).first()
    mv.body_markdown = ""
    mv.sections.append(models.ManuscriptSection(
        ordinal=0, heading="Introduction",
        content_markdown="The Act applies. [[CLM-0001]] And so does this. [[CLM-0005]]"))
    mv.sections.append(models.ManuscriptSection(
        ordinal=1, heading="Notes",
        content_markdown="Direct source cite. [[SRC-0005]]"))
    session.flush()

    report = assemble(session, info["project_id"], mv.id, actor="researcher")
    assert report["assembled"] is True
    assert report["markers"] == 3
    assert report["marker_codes"] == ["[[CLM-0001]]", "[[CLM-0005]]", "[[SRC-0005]]"]
    assert "[[CLM-0001]]" in mv.body_markdown
    assert "## Introduction" in mv.body_markdown
    assert report["changed"] is True
    assert "no text was added" in report["note"]


def test_assemble_is_idempotent_and_reports_no_change(dirty):
    session, info = dirty
    mv = session.query(models.ManuscriptVersion).filter_by(
        project_id=info["project_id"]).first()
    mv.body_markdown = ""
    mv.sections.append(models.ManuscriptSection(
        ordinal=0, heading="Only", content_markdown="Cited. [[CLM-0001]]"))
    session.flush()
    first = assemble(session, info["project_id"], mv.id)
    second = assemble(session, info["project_id"], mv.id)
    assert first["changed"] is True and second["changed"] is False
    assert first["markers"] == second["markers"] == 1


def test_assemble_without_a_manuscript_is_an_explicit_no_op(clean):
    session, info = clean
    for mv in session.query(models.ManuscriptVersion).filter_by(
            project_id=info["project_id"]).all():
        session.delete(mv)
    session.flush()
    report = assemble(session, info["project_id"])
    assert report["assembled"] is False
    assert "no manuscript version exists" in report["reason"]


def test_assemble_leaves_an_unresolvable_marker_visible_for_the_checker(dirty):
    session, info = dirty
    mv = session.query(models.ManuscriptVersion).filter_by(
        project_id=info["project_id"]).first()
    mv.body_markdown = ""
    mv.sections.append(models.ManuscriptSection(
        ordinal=0, heading="Bad cite",
        content_markdown="This rests on nothing. [[CLM-0099]]"))
    session.flush()
    report = assemble(session, info["project_id"], mv.id)
    assert report["markers"] == 1
    assert report["marker_codes"] == ["[[CLM-0099]]"]
    plan = build_note_plan(session, info["project_id"], mv.body_markdown)
    assert "[citation unresolved: CLM-0099]" in plan.notes[0]["text"]


def test_coverage_flags_a_substantive_section_with_no_citation(dirty):
    session, info = dirty
    mv = session.query(models.ManuscriptVersion).filter_by(
        project_id=info["project_id"]).first()
    filler = " ".join(["the argument proceeds without any reference at all"] * 8)
    mv.sections.append(models.ManuscriptSection(
        ordinal=0, heading="Uncited", content_markdown=filler))
    mv.sections.append(models.ManuscriptSection(
        ordinal=1, heading="Cited", content_markdown="Point. [[CLM-0001]]"))
    session.flush()
    cov = coverage(session, mv)
    assert cov["total_markers"] == 1
    assert cov["substantive_without_marker"] == ["Uncited"]
    assert [r["heading"] for r in cov["sections"]] == ["Uncited", "Cited"]


# ------------------------------------------------------------------ integrity checker

def test_project_helpers_key_by_code(dirty):
    session, info = dirty
    sources = project_sources(session, info["project_id"])
    claims = project_claims(session, info["project_id"])
    assert set(sources) >= {"SRC-0001", "SRC-0005", "SRC-0009"}
    assert set(claims) >= {"CLM-0001", "CLM-0006"}
    assert sources["SRC-0001"].title == fx.IT_ACT


def test_assemble_writes_an_audit_row(dirty):
    session, info = dirty
    mv = session.query(models.ManuscriptVersion).filter_by(
        project_id=info["project_id"]).first()
    before = session.query(models.AuditLog).filter_by(
        project_id=info["project_id"], action="manuscript.assembled").count()
    report = assemble(session, info["project_id"], mv.id, actor="researcher")
    assert report["assembled"] is False      # no section rows: nothing to assemble
    after = session.query(models.AuditLog).filter_by(
        project_id=info["project_id"], action="manuscript.assembled").count()
    assert after == before + 1
    row = session.query(models.AuditLog).filter_by(
        project_id=info["project_id"], action="manuscript.assembled").order_by(
        models.AuditLog.id.desc()).first()
    assert row.actor == "researcher"


# ------------------------------------------------- integrity checker: one fault per code

def test_dirty_draft_reports_every_issue_code_exactly_once_each(dirty):
    """The fixture plants one deliberate fault per code; the checker finds all ten."""
    from legalresearch.citation.checks import ISSUE_CODES, check_manuscript

    session, info = dirty
    report = check_manuscript(session, info["project_id"])
    assert set(report.codes) == set(ISSUE_CODES)
    assert len(ISSUE_CODES) == 10


def test_unresolved_marker_surfaces_as_a_missing_reference(dirty):
    from legalresearch.citation.checks import check_manuscript

    session, info = dirty
    report = check_manuscript(session, info["project_id"])
    hits = [i for i in report.for_code("MISSING_REFERENCE") if "CLM-0099" in i["message"]]
    assert hits, report.for_code("MISSING_REFERENCE")
    assert hits[0]["severity"] == "high"
    assert hits[0]["fix_hint"]


def test_report_severity_vocabulary_is_closed(dirty):
    from legalresearch.citation.checks import SEVERITIES, check_manuscript

    session, info = dirty
    report = check_manuscript(session, info["project_id"])
    assert {i["severity"] for i in report.issues} <= set(SEVERITIES)
    summary = report.summary()
    assert summary["total"] == len(report.issues)
    assert summary["blocking"] == summary["critical"] + summary["high"] > 0
    assert summary["codes"] == report.codes


def test_report_is_honest_about_not_verifying_anything(dirty):
    from legalresearch.citation.checks import check_manuscript

    session, info = dirty
    payload = check_manuscript(session, info["project_id"]).as_dict()
    assert "No network lookup was performed" in payload["honesty"]
    assert payload["checked"]["body_supplied"] is False
    assert payload["checked"]["citation_markers"] >= 8
    assert "CLM-0099" in payload["checked"]["cited_claim_codes"]


def test_clean_control_draft_raises_no_issue_at_all(clean):
    from legalresearch.citation.checks import check_manuscript

    session, info = clean
    report = check_manuscript(session, info["project_id"])
    assert report.issues == [], [i["message"] for i in report.issues]


def test_checker_does_not_invent_a_code(dirty):
    from legalresearch.citation.checks import ISSUE_CODES, IntegrityReport

    session, info = dirty
    report = IntegrityReport(project_id=info["project_id"])
    with pytest.raises(ValueError):
        report.add("NOT_A_REAL_CODE", "high", "typo")
    assert report.issues == []
    report.add("BAD_DOI", "high", "fine")
    assert report.codes == ["BAD_DOI"]
    assert len(ISSUE_CODES) == 10


def test_markdown_supplied_directly_is_checked_without_a_manuscript_row(dirty):
    from legalresearch.citation.checks import check_manuscript

    session, info = dirty
    report = check_manuscript(session, info["project_id"], "Nothing cited here at all.")
    assert report.checked["body_supplied"] is True
    assert report.checked["citation_markers"] == 0
    assert "CLM-0099" not in report.checked["cited_claim_codes"]


def test_bibliography_preflight_without_a_body_still_finds_library_defects(dirty, clean):
    from legalresearch.citation.checks import check_bibliography_only

    s_dirty, info = dirty
    codes = check_bibliography_only(s_dirty, info["project_id"]).codes
    assert {"DUPLICATE_BIBLIOGRAPHY", "BAD_DOI", "UNVERIFIED_AUTHORITY"} <= set(codes)

    s_clean, cinfo = clean
    assert check_bibliography_only(s_clean, cinfo["project_id"]).issues == []


def test_a_citation_never_silently_disappears_end_to_end(dirty):
    """Whatever markers the body carries must be accounted for somewhere visible."""
    from legalresearch.citation.checks import check_manuscript

    session, info = dirty
    body = info["body"]
    markers = {m[2:-2].strip().upper() for m in marker_codes(body)}
    plan = build_note_plan(session, info["project_id"], body)
    report = check_manuscript(session, info["project_id"], body)
    flagged = {
        c for i in report.issues for c in markers
        if c in i["message"] or c in i.get("location", "")
    }
    accounted = {n["claim"] for n in plan.notes if n["claim"]}
    accounted |= {c for n in plan.notes for c in (n["codes"] or [])}
    for marker in markers:
        mentioned = marker in accounted or marker in flagged
        assert mentioned, f"{marker} vanished: no note and no finding"
