"""An exported footnote may not read as settled when the ledger says it is not.

`LRAI-PRD-003`'s objective is that a material claim either links to inspectable evidence *or is
visibly unresolved*. The first half was already true: `[[CLM-0004]]` resolves to the sources recorded
as supporting it. The second half was not, because "supported" and "verified" are different facts and
only one of them reached the page. `evidence/ledger.py` refuses to let a machine raise a claim into
``HUMAN_ONLY_STATUSES``, so a claim sitting at ``NOT_VERIFIED`` next to a real citation is machine
output that has been *linked* — and a DOCX footnote of the form ``Information Technology Act 2000,
s 10A`` carries no trace of that. A reviewer reading the export cannot tell the two apart, and the
artifact is what gets sent to an editor.

So the rule lives where the note text is built (`manuscript/references.py:supporting_text`), not in
the UI: every path that renders notes — markdown, plain, .docx, the bundle — gets the same sentence
without having to remember to ask for it. The same guarantee is applied where a citation is *born*
(`llm/agents/writing.py:fence_citations`, so machine-drafted prose carries the flag too) and where
one is *submitted* (`manuscript/publication.py:build_footnote_map`, which refuses a footnote linking
a source the project does not hold). These tests pin the wording where it matters (in the file on
disk), the states that must *not* be qualified, and that the qualifier comes from the row rather than
from anything a caller sends.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _citation_fixture as fx  # noqa: E402

from legalresearch.db import base as db_base  # noqa: E402
from legalresearch.db import models  # noqa: E402
from legalresearch.domain.enums import (  # noqa: E402
    HUMAN_ONLY_STATUSES, SourceKind, SourceType, VerificationStatus,
)
from legalresearch.manuscript.docx_export import write_docx  # noqa: E402
from legalresearch.manuscript.references import (  # noqa: E402
    build_note_plan, claim_qualification, notes_markdown, notes_plain,
)

#: One claim per verification state, so the wording each state earns is visible side by side.
STATES = {
    "CLM-1001": VerificationStatus.VERIFIED,
    "CLM-1002": VerificationStatus.PARTIALLY_VERIFIED,
    "CLM-1003": VerificationStatus.NOT_VERIFIED,
    "CLM-1004": VerificationStatus.INACCESSIBLE,
    "CLM-1005": VerificationStatus.CONTRADICTED,
}

BODY = """# Consent and the Uncommenced Statute

The burden argument is in the statute itself. [[CLM-1001]]

The partial reading was checked against the official text. [[CLM-1002]]

This sentence rests on a claim nobody has signed off. [[CLM-1003]]

This one rests on a source that could not be opened. [[CLM-1004]]

And this one on a claim the record contradicts. [[CLM-1005]]

A side point with no support at all. [[CLM-1006]]
"""


@pytest.fixture
def world(tmp_path):
    """A project whose claims differ *only* in verification state, so any wording difference is theirs."""
    saved = (db_base._engine, db_base._SessionFactory)
    session = fx.open_session(tmp_path)
    try:
        project = models.ResearchProject(code="PROJ-QUAL", title="Qualification fixture")
        session.add(project)
        session.flush()
        pid = project.id
        statute = fx.add_source(
            session, pid, "SRC-1001", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
            source_type=SourceType.STATUTE, title=fx.IT_ACT, year=2000,
            url="https://indiacode.nic.in/dispfiletype/it-act-2000")
        claims = {}
        for code, state in STATES.items():
            claim = fx.add_claim(session, pid, code,
                                 f"The proposition recorded as {code}.",
                                 statute_ref=fx.IT_ACT, verification=state)
            fx.link(session, claim, statute, locator="s 10A", quote="reasonable security")
            claims[code] = claim
        unsupported = fx.add_claim(session, pid, "CLM-1006", "A claim with nothing behind it.",
                                   verification=VerificationStatus.NOT_VERIFIED)
        unsupported.disputed = True
        fx.link(session, unsupported, statute, relation="CONTEXTUALISES")
        claims["CLM-1006"] = unsupported
        session.flush()
        yield {"session": session, "pid": pid, "claims": claims, "tmp": tmp_path}
    finally:
        session.close()
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def plan_for(world, body: str = BODY):
    return build_note_plan(world["session"], world["pid"], body)


def note(world, code: str):
    """The note text generated for a claim code, or '' when it produced none."""
    plan = plan_for(world)
    matches = [n["text"] for n in plan.notes if n["claim"] == code]
    assert matches, f"{code} generated no note at all: {[n['claim'] for n in plan.notes]}"
    return matches[0]


# ------------------------------------------------- a human sign-off is the only thing that silences it


def test_a_verified_claim_is_cited_without_comment(world):
    """Not every note is a warning label: a person checked these, so saying so again is noise.

    The empty string here is the *other* half of the rule. If the qualifier were emitted for every
    claim, researchers would learn to ignore it and the unverified ones would stop standing out.
    """
    for code in ("CLM-1001", "CLM-1002"):
        text = note(world, code)
        assert fx.IT_ACT in text, text
        assert "verif" not in text.lower(), f"{code} carries human-verified state yet reads: {text}"
        assert "not settled" not in text.lower(), text


def test_an_unverified_claim_with_real_support_is_still_qualified(world):
    """The failure this exists for: a genuine citation next to a claim nobody has checked.

    Before the rule, this note was byte-identical to `CLM-1001`'s — same source, same locator — so
    the export asserted more than the ledger knew.
    """
    text = note(world, "CLM-1003")
    assert fx.IT_ACT in text, "the citation itself must survive; the qualifier is not a refusal"
    assert "claim not yet verified by a named human" in text, text
    assert "does not treat the proposition as settled" in text, text


def test_each_unsettled_state_says_the_thing_the_ledger_actually_knows(world):
    """"Unverified" would be a lie about `INACCESSIBLE` and about `CONTRADICTED` alike.

    These are three different reasons a sentence is not settled, and the row already records which.
    Flattening them into one warning would throw away the distinction that tells the researcher what
    to do next: check it, find the text, or resolve the dispute.
    """
    inaccessible = note(world, "CLM-1004")
    contradicted = note(world, "CLM-1005")
    assert "source recorded as inaccessible" in inaccessible and "never read" in inaccessible
    assert "contradicts this claim" in contradicted and "dispute" in contradicted
    assert inaccessible != contradicted
    assert "not yet verified" not in inaccessible and "inaccessible" not in contradicted


def test_an_unsupported_and_unverified_claim_carries_both_facts(world):
    """No source *and* no sign-off are separate problems; a note may not answer one with the other."""
    text = note(world, "CLM-1006")
    assert "no supporting source on record" in text, text
    assert "claim not yet verified by a named human" in text, text
    assert "marked this claim disputed" in text, "the researcher's own dispute flag belongs in the note too"


# ------------------------------------------------------------------ the rule reaches the whole surface


def test_the_qualifier_is_in_the_warning_list_a_reviewer_is_given(world):
    """The API shows `plan.warnings`; an unqualified note and an unmentioned risk are the same bug."""
    plan = plan_for(world)
    assert any("CLM-1003" in w and "not yet verified" in w for w in plan.warnings), plan.warnings
    assert not any("CLM-1001" in w and "not yet verified" in w for w in plan.warnings), plan.warnings


def test_the_built_file_on_disk_carries_the_qualifier(world):
    """A promise about markdown that the .docx does not honour protects nobody.

    The exporters write `note["text"]` verbatim, so this asserts the sentence survived into the
    artifact a researcher actually sends out, not merely into an intermediate structure.
    """
    from docx import Document

    plan = plan_for(world)
    path = world["tmp"] / "draft.docx"
    caveats = write_docx(path, title="Draft", body_markdown=plan.body, notes=plan.notes)
    assert any("Convert to Footnotes" in c for c in caveats), caveats
    text = "\n".join(p.text for p in Document(str(path)).paragraphs)
    assert "claim not yet verified by a named human" in text
    assert "source recorded as inaccessible" in text
    assert text.count(f"{fx.IT_ACT}, s 10A") >= 1, "the citations themselves made it to the file"


def test_markdown_and_plain_note_renderings_agree_with_the_plan(world):
    """`notes_markdown`/`notes_plain` feed other formats; none may strip the qualification."""
    plan = plan_for(world)
    qualified = [n["text"] for n in plan.notes if "not yet verified" in n["text"]]
    assert qualified, plan.notes
    for rendering in (notes_markdown(plan.notes), "\n".join(notes_plain(plan.notes))):
        for text in qualified:
            assert text in rendering


# ---------------------------------------------------- the same rule at the drafting fence


def test_the_writing_agent_flags_an_unsettled_citation_in_its_own_prose():
    """An export can only qualify what the draft already distinguishes.

    `fence_citations` was a pure existence test: any code in the ledger passed, so machine prose
    cited a `NOT_VERIFIED` claim exactly like a `VERIFIED` one. The researcher then approved a draft
    whose citations carried no trace of which propositions anyone had actually checked.
    """
    from legalresearch.llm.agents.writing import fence_citations

    allowed = {"CLM-0001", "CLM-0002", "CLM-0003"}
    unsettled = {"CLM-0002": "NOT_VERIFIED", "CLM-0003": "INACCESSIBLE"}
    prose = ("A is settled per CLM-0001; B per CLM-0002; C per CLM-0003; "
             "D per CLM-9999.")
    fenced, removed = fence_citations(prose, allowed, unsettled)

    assert removed == ["CLM-9999"], "an unknown code must still be pulled out, not annotated"
    assert "[AUTHOR INPUT NEEDED: no ledger entry for CLM-9999]" in fenced
    assert "CLM-0001 " not in fenced and "CLM-0001;" in fenced, fenced
    assert "CLM-0002 [UNVERIFIED: NOT_VERIFIED" in fenced, fenced
    assert "CLM-0003 [UNVERIFIED: INACCESSIBLE" in fenced, fenced
    assert "not a human sign-off" in fenced


def test_refencing_after_a_sign_off_clears_the_flag_without_leaving_a_duplicate():
    """Revising runs the fence over prose that already carries markers.

    Twice-flagged text would read as noise and teach the researcher to ignore it, and a claim that a
    human has since verified must stop being labelled — the marker reflects the row, not the draft.
    """
    from legalresearch.llm.agents.writing import fence_citations

    prose = "Point CLM-0002, and again CLM-0002."
    once, _ = fence_citations(prose, {"CLM-0002"}, {"CLM-0002": "NOT_VERIFIED"})
    twice, _ = fence_citations(once, {"CLM-0002"}, {"CLM-0002": "NOT_VERIFIED"})
    assert once.count("[UNVERIFIED:") == 2 == twice.count("[UNVERIFIED:")
    assert twice == once
    settled, _ = fence_citations(twice, {"CLM-0002"}, {})
    assert "[UNVERIFIED" not in settled
    assert settled.count("CLM-0002") == 2, settled


def test_the_flag_is_read_from_the_ledger_rows_not_from_the_draft(tmp_path):
    """Nothing a caller types into the prompt or the body can make a citation look checked.

    `unsettled_claims` takes the ledger the service already built, so the states come from the rows;
    this proves the mapping end-to-end against a real database rather than a hand-made dict.
    """
    from legalresearch.domain.enums import SourceKind, SourceType
    from legalresearch.evidence.ledger import ledger_rows
    from legalresearch.llm.agents.writing import unsettled_claims

    saved = (db_base._engine, db_base._SessionFactory)
    session = fx.open_session(tmp_path)
    try:
        project = models.ResearchProject(code="PROJ-FENCE", title="Fence fixture")
        session.add(project)
        session.flush()
        pid = project.id
        statute = fx.add_source(session, pid, "SRC-2001", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                                source_type=SourceType.STATUTE, title=fx.IT_ACT, year=2000)
        checked = fx.add_claim(session, pid, "CLM-2001", "Settled by a person.",
                               verification=VerificationStatus.VERIFIED)
        machine = fx.add_claim(session, pid, "CLM-2002", "Linked by a machine only.",
                               verification=VerificationStatus.NOT_VERIFIED)
        for claim in (checked, machine):
            fx.link(session, claim, statute, locator="s 10A")
        session.flush()

        rows = ledger_rows(session, pid)
        assert {r["claim_id"] for r in rows} == {"CLM-2001", "CLM-2002"}
        flagged = unsettled_claims(rows)
        assert flagged == {"CLM-2002": "NOT_VERIFIED"}, flagged

        machine.verification_status = VerificationStatus.PARTIALLY_VERIFIED
        session.flush()
        assert unsettled_claims(ledger_rows(session, pid)) == {}, \
            "a human-settled claim must leave the flagged set on its own"
    finally:
        session.close()
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved



# ----------------------------------------------------- the same rule in a submitted footnote map


def test_a_footnote_map_refuses_a_link_the_project_cannot_show(world):
    """A footnote map is handed to a venue as proof of what each note rests on.

    Before this, `citation_key` and `source_id` were stored verbatim: `{"citation_key": "Sharma 2024",
    "source_id": 987654}` was accepted for a project holding neither, which is an invented citation
    carried in the artifact that is supposed to be the audit trail.
    """
    from legalresearch.manuscript.publication import PublicationError, build_footnote_map

    session, pid = world["session"], world["pid"]
    with pytest.raises(PublicationError, match="not a source in this project"):
        build_footnote_map(session, pid, [
            {"marker": 1, "text": "See the Act.", "citation_key": "SRC-9999"}])
    with pytest.raises(PublicationError, match="not a claim in this project"):
        build_footnote_map(session, pid, [
            {"marker": 1, "text": "See the Act.", "citation_key": "CLM-9999"}])
    with pytest.raises(PublicationError, match="neither a CLM- nor an SRC-"):
        build_footnote_map(session, pid, [
            {"marker": 1, "text": "See the Act.", "citation_key": "Sharma 2024"}])
    with pytest.raises(PublicationError, match="not a source in this project"):
        build_footnote_map(session, pid, [
            {"marker": 1, "text": "See the Act.", "source_id": 987654}])
    session.expunge_all()


def test_a_resolved_key_stores_the_row_it_points_at(world):
    """Refusing the phantom is only half of it: a genuine key must become a real link."""
    from legalresearch.manuscript.publication import build_footnote_map

    session, pid = world["session"], world["pid"]
    row = build_footnote_map(session, pid, [
        {"marker": 2, "text": "Information Technology Act 2000, s 10A.",
         "citation_key": "src-1001"}])
    note = row.notes[0]
    assert note["citation_key"] == "SRC-1001", "the key is normalised, not stored as typed"
    assert note["source_id"] == fx.source_by_code(session, pid, "SRC-1001").id
    assert note["unresolved"] is False


def test_a_key_and_an_id_that_name_different_sources_are_refused(world):
    """Two identifiers for one footnote must agree, or the map points at whichever is checked later."""
    from legalresearch.manuscript.publication import PublicationError, build_footnote_map

    session, pid = world["session"], world["pid"]
    other = fx.add_source(session, pid, "SRC-1002", kind=SourceKind.PRIMARY_LEGAL_AUTHORITY,
                          source_type=SourceType.STATUTE, title=fx.DPDP_ACT, year=2023)
    with pytest.raises(PublicationError, match="two different sources"):
        build_footnote_map(session, pid, [
            {"marker": 1, "text": "See the Act.", "citation_key": "SRC-1001",
             "source_id": other.id}])


def test_an_unresolved_export_note_is_recorded_as_unresolved(world):
    """The exporter already says `[citation unresolved: CLM-0099]`; the map must carry that forward.

    Otherwise a note with nothing behind it enters the submission package looking like a footnote,
    and `unresolved_markers` — the field a human is supposed to act on — stays empty.
    """
    from legalresearch.manuscript.publication import build_footnote_map, footnote_view

    session, pid = world["session"], world["pid"]
    plan = plan_for(world, "Rests on nothing. [[CLM-9999]]")
    row = build_footnote_map(
        session, pid, [{"marker": n["n"], "text": n["text"]} for n in plan.notes])
    view = footnote_view(row)
    assert view["unresolved_markers"] == [1], view
    assert row.notes[0]["citation_key"] == ""



# ------------------------------------------------------------- it is derived, never supplied


def test_the_qualification_reads_the_row_and_not_a_caller_supplied_status(world):
    """Nothing in the request or the manuscript body can make an unchecked claim look checked.

    `claim_qualification` takes the ORM row: there is no parameter for a caller to pass a friendlier
    state through, which is the guardrail that frontends are not the source of truth for rights.
    """
    claim = world["claims"]["CLM-1003"]
    assert "not yet verified" in claim_qualification(claim)
    claim.verification_status = VerificationStatus.VERIFIED
    session = world["session"]
    session.flush()
    assert claim_qualification(claim) == "", "the same object stops being qualified only when the row changes"
    claim.verification_status = VerificationStatus.NOT_VERIFIED
    session.flush()
    assert "not yet verified" in claim_qualification(claim)


def test_rebuilding_the_plan_after_a_session_refresh_produces_the_same_notes(world):
    """The note is a function of the ledger, so a reopen must not quietly re-qualify or un-qualify.

    Re-deriving after `expire_all` is what loading the project tomorrow does; a qualification that
    drifted between renders would mean the export depends on cache state rather than on the record.
    """
    first = [(n["n"], n["claim"], n["text"]) for n in plan_for(world).notes]
    world["session"].expire_all()
    second = [(n["n"], n["claim"], n["text"]) for n in plan_for(world).notes]
    assert first == second
    assert any("not yet verified" in text for _n, _c, text in second)


def test_the_states_that_must_never_silence_the_qualifier(world):
    """`HUMAN_ONLY_STATUSES` is the whitelist, so a new machine-settable state qualifies by default.

    Written against the enum rather than a literal list: when someone adds a verification state, the
    export must fall on the side of saying so. A state without its own sentence is not exempt — it
    inherits the generic wording, which is why that wording quotes the state back.
    """
    from legalresearch.manuscript.references import NOT_SETTLED_NOTE

    claim = world["claims"]["CLM-1003"]
    settled = {str(member.value) for member in HUMAN_ONLY_STATUSES}
    assert VerificationStatus.NOT_VERIFIED.value not in settled, settled
    for state in VerificationStatus:
        claim.verification_status = state
        qualification = claim_qualification(claim)
        if str(state.value) in settled:
            assert qualification == "", f"{state} is a human sign-off and must not be labelled"
        else:
            assert qualification, f"{state} is not a human sign-off and must not export silently"
            if str(state.value) not in NOT_SETTLED_NOTE:
                assert str(state.value) in qualification, (state, qualification)
