"""LRAI-OPP-006: identifier-only folding, a human review queue, reversible merges, derived ageing.

The charter's guardrail on this card is a single sentence — *never deduplicate works by title
alone* — and it is the reason the register has two different mechanisms instead of one. An exact
identifier folds a row automatically because there is nothing to judge. Anything short of that is
evidence for a person, so it is queued, scored and left alone until someone decides.

The assertions below therefore pin the absence of automatic action as much as the presence of the
feature: a near-identical title must not reduce the number of recommendations, a machine actor must
not be able to fold the register, and a merge must be undoable with nothing lost, because a wrong
fold that silently deletes the other row is the failure mode this card exists to prevent.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from legalresearch.db import models
from legalresearch.db.base import session_scope
from legalresearch.opportunities import service as svc


def _now() -> datetime:
    return datetime.now(timezone.utc)


def add(session, **payload):
    """Register an opportunity with a named human behind it, and return the row."""
    payload.setdefault("title", "Call for Papers on Constitutional Change")
    payload.setdefault("opportunity_type", "CFP")
    opp, created = svc.register_opportunity(
        session, payload, intake_engine="B_EXTERNAL_OPPORTUNITY", actor="researcher",
        actor_kind="USER")
    return opp, created


# --------------------------------------------------------------- identity vs similarity


def test_an_exact_identifier_folds_and_keeps_both_provenance_rows():
    with session_scope() as session:
        first, created_a = add(session, title="Rolling CFP", doi="10.1234/abcd.2026",
                               canonical_url="https://x.example/a")
        second, created_b = add(session, title="Rolling CFP renamed",
                                doi="https://doi.org/10.1234/ABCD.2026",
                                canonical_url="https://x.example/b")
        assert created_a is True and created_b is False
        assert first.id == second.id
        sources = session.scalars(select(models.OpportunitySource).where(
            models.OpportunitySource.opportunity_id == first.id)).all()
        assert len(sources) == 2, "the fold must not lose the second sighting"


def test_an_identical_title_without_an_identifier_stays_two_rows():
    """The guardrail: a title is never identity, however confident the wording looks."""
    with session_scope() as session:
        a, created_a = add(session, title="National Conference on Law and Technology")
        b, created_b = add(session, title="National Conference on Law and Technology")
        assert created_a and created_b
        assert a.id != b.id
        assert svc.similarity_signals(a, b)["qualifies"] is False
        assert svc.similarity_signals(a, b)["structural"] == []


def test_title_plus_one_structural_signal_qualifies_for_review_not_for_folding():
    with session_scope() as session:
        a, _ = add(session, title="Access to Justice in Digital Courts",
                   organiser="Faculty of Law, Delhi", canonical_url="https://fld.example/cfp1",
                   deadline=date(_now().year, 12, 31))
        b, _ = add(session, title="Access to Justice in Digital Courts 2027",
                   organiser="Faculty of Law Delhi", canonical_url="https://fld.example/cfp2",
                   deadline=date(_now().year, 12, 20))
        signals = svc.similarity_signals(a, b)
        assert signals["qualifies"] is True
        assert any(s.startswith("same organiser") for s in signals["structural"])
        assert any(s.startswith("same host") for s in signals["structural"])
        assert signals["identical"] is False
        # ...and the register still holds both rows.
        assert a.id != b.id
        assert svc.opportunity_view(a)["status"] == "DISCOVERED"


def test_two_structural_signals_qualify_even_when_the_titles_differ():
    with session_scope() as session:
        a, _ = add(session, title="Emerging Technologies Fellowship",
                   organiser="Indian Council", canonical_url="https://ic.example/fellowship",
                   deadline=date(_now().year + 1, 2, 10))
        b, _ = add(session, title="Junior Research Fellowship in Technology Law",
                   organiser="Indian Council", canonical_url="https://ic.example/jrf",
                   deadline=date(_now().year + 1, 2, 3))
        signals = svc.similarity_signals(a, b)
        assert signals["title_similarity"] < 0.6
        assert len(signals["structural"]) >= 2
        assert signals["qualifies"] is True


def test_a_deadline_far_away_is_not_evidence_of_the_same_call():
    with session_scope() as session:
        a, _ = add(session, title="Comparative Environmental Law Workshop",
                   organiser="South Asian Forum", deadline=date(2026, 3, 1))
        b, _ = add(session, title="Comparative Environmental Law Colloquium",
                   organiser="South Asian Forum", deadline=date(2027, 11, 30))
        signals = svc.similarity_signals(a, b)
        assert signals["deadline_gap_days"] > svc._NEAR_DEADLINE_DAYS
        assert not any(s.startswith("deadlines") for s in signals["structural"])


def test_shared_identifier_scores_one_and_is_reported_as_identity():
    """Identity is the only case where a score of 1.0 is reachable, and the database enforces it.

    Two rows cannot literally share a key — `uq_opportunity_dedup_key` is unique across the whole
    register, which is the mechanical form of "fold on an exact identifier". So the identical case is
    exercised on unsaved rows, and the constraint is asserted separately.
    """
    a = models.Opportunity(id=1, code="OPP-0001-AA", title="Legal History Grants",
                           opportunity_type="GRANT", status="DISCOVERED")
    b = models.Opportunity(id=2, code="OPP-0002-BB", title="History of Law Funding Round",
                           opportunity_type="GRANT", status="DISCOVERED")
    signals = svc.similarity_signals(
        a, b, keys_a=["DOI:10.9999/shared"], keys_b=["DOI:10.9999/shared"])
    assert signals["identical"] is True
    assert signals["score"] == 1.0
    assert signals["structural"][0].startswith("shared identifier")


def test_one_identifier_cannot_belong_to_two_rows():
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with session_scope() as session:
            a, _ = add(session, title="First holder of the id", doi="10.4242/clash")
            b, _ = add(session, title="Second holder of the id")
            session.add(models.OpportunityDedupKey(opportunity_id=b.id, key_type="DOI",
                                                  key_value="10.4242/clash"))
            session.flush()


def test_pair_key_is_stable_whatever_order_the_rows_arrive_in():
    with session_scope() as session:
        a, _ = add(session, title="Law and Society Annual Meeting", organiser="LSA")
        b, _ = add(session, title="Law and Society Annual Meeting", organiser="LSA")
        forward = svc.similarity_signals(a, b)["pair_key"]
        backward = svc.similarity_signals(b, a)["pair_key"]
        assert forward == backward == "|".join(sorted((a.code, b.code)))


# ------------------------------------------------------------- the review queue


def test_the_queue_holds_uncertain_pairs_and_leaves_them_separate():
    with session_scope() as session:
        a, _ = add(session, title="Human Rights Litigation Clinic", organiser="CLF",
                   canonical_url="https://clf.example/clinic", deadline=date(_now().year, 12, 1))
        b, _ = add(session, title="Human Rights Litigation Clinic 2027", organiser="CLF",
                   canonical_url="https://clf.example/clinic2027",
                   deadline=date(_now().year, 12, 8))
        scan = svc.near_duplicate_pairs(session)
        assert any(p["a_id"] == a.id and p["b_id"] == b.id for p in scan["pairs"])
        assert scan["rows_in_register"] >= 2
        assert "title alone" in scan["rule"]


def test_refreshing_the_queue_asks_once_per_pair_and_survives_a_new_session():
    with session_scope() as session:
        a, _ = add(session, title="Constitutional Theory Seminar", organiser="Seminar Trust",
                   canonical_url="https://st.example/a", deadline=date(_now().year, 12, 2))
        b, _ = add(session, title="Constitutional Theory Seminar 2027", organiser="Seminar Trust",
                   canonical_url="https://st.example/b", deadline=date(_now().year, 12, 9))
        pair = svc.similarity_signals(a, b)["pair_key"]
        first = svc.refresh_near_duplicate_queue(session, actor="scheduler")
        assert pair in {p["pair_key"] for p in first["queue"]}
        second = svc.refresh_near_duplicate_queue(session, actor="scheduler")
        assert {p["pair_key"] for p in second["queue"]} == {p["pair_key"] for p in first["queue"]}, (
            "a pair already open is not queued twice")
    with session_scope() as session:
        assert pair in {p["pair_key"] for p in svc.near_duplicate_queue(session)}, (
            "the queue is durable, not in-memory")


def test_resolving_a_flag_needs_a_named_human():
    with session_scope() as session:
        a, _ = add(session, title="Regulatory Arbitration Roundtable", organiser="ADR Centre",
                   canonical_url="https://adr.example/1", deadline=date(_now().year, 12, 3))
        b, _ = add(session, title="Regulatory Arbitration Roundtable 2027", organiser="ADR Centre",
                   canonical_url="https://adr.example/2", deadline=date(_now().year, 12, 10))
        svc.refresh_near_duplicate_queue(session)
        pair = svc.similarity_signals(a, b)["pair_key"]
        with pytest.raises(PermissionError):
            svc.resolve_near_duplicate(session, pair_key=pair, outcome="distinct",
                                       actor="scheduler", actor_kind="SYSTEM")
        out = svc.resolve_near_duplicate(session, pair_key=pair, outcome="distinct",
                                         actor="researcher", note="different cohorts")
        assert out["outcome"] == "distinct"
        assert pair not in {p["pair_key"] for p in svc.near_duplicate_queue(session)}


def test_a_judged_pair_is_not_queued_again_by_a_later_scan():
    with session_scope() as session:
        a, _ = add(session, title="Labour Code Implementation Dialogues", organiser="BLF",
                   canonical_url="https://blf.example/i", deadline=date(_now().year, 12, 4))
        b, _ = add(session, title="Labour Code Implementation Dialogues 2027", organiser="BLF",
                   canonical_url="https://blf.example/ii", deadline=date(_now().year, 12, 11))
        svc.refresh_near_duplicate_queue(session)
        pair = svc.similarity_signals(a, b)["pair_key"]
        assert pair in {p["pair_key"] for p in svc.near_duplicate_queue(session)}
        svc.resolve_near_duplicate(session, pair_key=pair, outcome="distinct", actor="researcher")
        result = svc.refresh_near_duplicate_queue(session)
        assert pair not in {p["pair_key"] for p in result["queue"]}
        assert pair in {str((e.detail or {}).get("pair_key")) for e in session.scalars(
            select(models.OpportunityPipelineEvent).where(
                models.OpportunityPipelineEvent.event_type == "NEAR_DUPLICATE_RESOLVED"))}


def test_resolve_refuses_an_outcome_that_is_not_a_decision_and_an_unknown_pair():
    with session_scope() as session:
        with pytest.raises(svc.IntakeError):
            svc.resolve_near_duplicate(session, pair_key="OPP-0000-AAAA|OPP-0001-BBBB",
                                       outcome="maybe", actor="researcher")


# ------------------------------------------------------------------- reversible merge


def test_a_machine_cannot_fold_the_register():
    with session_scope() as session:
        a, _ = add(session, title="Technology Governance Grants")
        b, _ = add(session, title="Technology Governance Grants 2027")
        with pytest.raises(PermissionError):
            svc.merge_opportunities(session, a.id, b.id, actor="scheduler",
                                    actor_kind="SYSTEM")


def test_merging_rows_with_nothing_in_common_needs_a_reason():
    with session_scope() as session:
        a, _ = add(session, title="Maritime Law Reading Group", organiser="MLRG",
                   canonical_url="https://mlrg.example/a")
        b, _ = add(session, title="Tax Tribunal Annual Survey", organiser="TAS",
                   canonical_url="https://tas.example/b", opportunity_type="GRANT")
        with pytest.raises(svc.IntakeError):
            svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        folded = svc.merge_opportunities(session, a.id, b.id, actor="researcher",
                                         reason="same poster, two spellings of the title")
        assert folded["reversible"] is True
        assert folded["kept"] == a.code and folded["dropped"] == b.code


def test_a_merge_moves_identifiers_but_never_deletes_the_folded_row():
    with session_scope() as session:
        a, _ = add(session, title="Access to Justice Grants", doi="10.5555/kept",
                   organiser="AJF", canonical_url="https://ajf.example/grants")
        b, _ = add(session, title="Access to Justice Grants (round two)",
                   external_id="AJF-2026-9", source_kind="AJF")
        result = svc.merge_opportunities(session, a.id, b.id, actor="researcher",
                                         reason="the same call, republished")
        assert "EXTERNAL_ID:ajf:ajf-2026-9" in result["moved_keys"]
        assert session.get(models.Opportunity, b.id) is not None, "a fold is not a delete"
        moved = session.scalars(select(models.OpportunityDedupKey).where(
            models.OpportunityDedupKey.opportunity_id == a.id)).all()
        assert {f"{k.key_type}:{k.key_value}" for k in moved} >= {
            "DOI:10.5555/kept", "EXTERNAL_ID:ajf:ajf-2026-9"}
        assert svc.lifecycle(b)["merged_into"] == a.code
        assert svc.lifecycle(b)["actionable"] is False


def test_unmerging_restores_exactly_what_the_fold_moved():
    with session_scope() as session:
        a, _ = add(session, title="Digital Evidence Workshops", doi="10.7777/one",
                   organiser="DEW", canonical_url="https://dew.example/w1",
                   deadline=date(_now().year + 1, 4, 1))
        b, _ = add(session, title="Digital Evidence Workshops 2027",
                   external_id="DEW-77", source_kind="DEW", organiser="DEW",
                   canonical_url="https://dew.example/w2",
                   deadline=date(_now().year + 1, 4, 20))
        before = svc._snapshot(session, b)
        merge = svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        undo = svc.unmerge_opportunities(session, a.id, merge["merge_id"],
                                         actor="researcher", reason="they are different cohorts")
        assert undo["restored"] == b.code
        assert undo["restored_keys"] == merge["moved_keys"]
        assert svc.lifecycle(b)["merged_into"] == ""
        assert svc.lifecycle(b)["actionable"] is True
        keys = {f"{k.key_type}:{k.key_value}" for k in session.scalars(
            select(models.OpportunityDedupKey).where(
                models.OpportunityDedupKey.opportunity_id == b.id))}
        assert set(before["dedup_keys"]) <= keys
        keeper = session.get(models.Opportunity, a.id)
        assert keeper.raw.get("merges") == []
        assert [m["dropped"] for m in keeper.raw["unmerged"]] == [b.code]
        assert keeper.raw["unmerged"][0]["restored_keys"] == merge["moved_keys"]


def test_the_history_of_a_wrong_fold_is_kept_after_undoing_it():
    with session_scope() as session:
        a, _ = add(session, title="Legal History Lecture Series", organiser="LH",
                   canonical_url="https://lh.example/1")
        b, _ = add(session, title="Legal History Lecture Series 2027", organiser="LH",
                   canonical_url="https://lh.example/2")
        merge = svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        svc.unmerge_opportunities(session, a.id, merge["merge_id"], actor="researcher",
                                  reason="mistake")
        events = session.scalars(select(models.OpportunityPipelineEvent).where(
            models.OpportunityPipelineEvent.event_type.in_(("MERGED", "UNMERGED")),
            models.OpportunityPipelineEvent.opportunity_id.in_((a.id, b.id)))).all()
        kinds = [e.event_type for e in events]
        assert kinds.count("MERGED") == 2 and kinds.count("UNMERGED") == 2
        assert all(e.actor == "researcher" for e in events)
        assert all((e.detail or {}).get("merge_id") == merge["merge_id"] for e in events)


def test_a_row_already_folded_cannot_be_folded_again():
    with session_scope() as session:
        a, _ = add(session, title="Court Data Transparency Grants", organiser="CDT")
        b, _ = add(session, title="Court Data Transparency Grants 2027", organiser="CDT")
        c, _ = add(session, title="Court Data Transparency Grants 2028", organiser="CDT")
        svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        with pytest.raises(svc.IntakeError):
            svc.merge_opportunities(session, b.id, c.id, actor="researcher")
        with pytest.raises(svc.IntakeError):
            svc.merge_opportunities(session, a.id, b.id, actor="researcher")


def test_merging_closes_the_review_flag_for_that_pair():
    with session_scope() as session:
        a, _ = add(session, title="Environmental Law Moot", organiser="ELM",
                   canonical_url="https://elm.example/moot", deadline=date(_now().year, 12, 5))
        b, _ = add(session, title="Environmental Law Moot 2027", organiser="ELM",
                   canonical_url="https://elm.example/moot2", deadline=date(_now().year, 12, 12))
        svc.refresh_near_duplicate_queue(session)
        pair = svc.similarity_signals(a, b)["pair_key"]
        assert pair in {p["pair_key"] for p in svc.near_duplicate_queue(session)}
        svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        assert pair not in {p["pair_key"] for p in svc.near_duplicate_queue(session)}
        assert pair in {str((e.detail or {}).get("pair_key")) for e in session.scalars(
            select(models.OpportunityPipelineEvent).where(
                models.OpportunityPipelineEvent.event_type == "NEAR_DUPLICATE_RESOLVED"))}


def test_self_merge_and_unknown_ids_are_refused():
    with session_scope() as session:
        a, _ = add(session, title="Constitutional Interpretation Colloquium")
        with pytest.raises(svc.IntakeError):
            svc.merge_opportunities(session, a.id, a.id, actor="researcher")
        with pytest.raises(svc.IntakeError):
            svc.merge_opportunities(session, a.id, a.id + 9999, actor="researcher")
        with pytest.raises(svc.IntakeError):
            svc.unmerge_opportunities(session, a.id, "deadbeef0000", actor="researcher")


# ---------------------------------------------------------------- supersession, ageing


def test_supersession_points_forward_without_rewriting_the_old_row():
    with session_scope() as session:
        old, _ = add(session, title="Doctoral Workshop on Legal Theory", organiser="DWLT",
                     deadline=date(2025, 1, 15))
        svc.set_opportunity_state(session, old.id, "SHORTLISTED", actor="researcher")
        new, _ = add(session, title="Doctoral Workshop on Legal Theory 2027", organiser="DWLT",
                     deadline=date(_now().year + 1, 1, 15))
        result = svc.supersede_opportunity(session, old.id, new.id, actor="researcher",
                                          reason="the 2025 edition was replaced")
        assert result["superseded"] == old.code and result["old_status"] == "SHORTLISTED"
        assert svc.lifecycle(old)["superseded_by"] == new.code
        assert svc.lifecycle(old)["actionable"] is False
        assert svc.lifecycle(new)["supersedes"] == old.code
        assert svc.lifecycle(new)["actionable"] is True, "superseding is not a penalty on the new row"
        with pytest.raises(svc.IntakeError):
            svc.supersede_opportunity(session, old.id, new.id, actor="researcher")


def test_supersession_and_merge_both_need_a_human():
    with session_scope() as session:
        a, _ = add(session, title="Rights Research Network Meeting")
        b, _ = add(session, title="Rights Research Network Meeting 2027")
        with pytest.raises(PermissionError):
            svc.supersede_opportunity(session, a.id, b.id, actor="agent", actor_kind="AGENT")


def test_an_expired_deadline_makes_a_row_inactive_without_changing_its_status():
    with session_scope() as session:
        a, _ = add(session, title="Past CFP on Law and Literature",
                   deadline=_now().date() - timedelta(days=30))
        live = svc.lifecycle(a)
        assert live["expired"] is True
        assert live["days_to_deadline"] == -30
        assert live["actionable"] is False
        assert "deadline passed 30 days ago" in live["why_not_actionable"]
        assert a.status == "DISCOVERED", "ageing is derived, never a silent state change"


def test_a_future_deadline_and_no_marker_leaves_a_row_actionable():
    with session_scope() as session:
        a, _ = add(session, title="Open CFP for Jurisprudence Essays",
                   deadline=_now().date() + timedelta(days=21))
        live = svc.lifecycle(a)
        assert live["expired"] is False and live["actionable"] is True
        assert live["why_not_actionable"] == ""
        assert live["days_to_deadline"] == 21
        assert live["age_days"] == 0


def test_a_row_closed_by_a_human_is_not_actionable_either():
    with session_scope() as session:
        a, _ = add(session, title="Closed Fellowship Cycle")
        svc.set_opportunity_state(session, a.id, "REJECTED", actor="researcher")
        live = svc.lifecycle(session.get(models.Opportunity, a.id))
        assert live["actionable"] is False
        assert "status is REJECTED" in live["why_not_actionable"]


def test_the_view_carries_lifecycle_and_merge_summaries():
    with session_scope() as session:
        a, _ = add(session, title="Access to Justice Grants", doi="10.6666/kept",
                   organiser="AJF", canonical_url="https://ajf.example/a",
                   deadline=_now().date() + timedelta(days=40))
        b, _ = add(session, title="Access to Justice Grants final", organiser="AJF",
                   canonical_url="https://ajf.example/b",
                   deadline=_now().date() + timedelta(days=41))
        merge = svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        view = svc.opportunity_view(session.get(models.Opportunity, a.id))
        folded = svc.opportunity_view(session.get(models.Opportunity, b.id))
        assert view["lifecycle"]["merge_count"] == 1
        assert view["lifecycle"]["actionable"] is True, "the keeper stays in play"
        assert folded["lifecycle"]["merged_into"] == view["code"]
        assert folded["lifecycle"]["actionable"] is False
        assert "merged into" in folded["lifecycle"]["why_not_actionable"]
        assert view["merges"][0]["merge_id"] == merge["merge_id"]
        assert view["merges"][0]["dropped"] == b.code
        assert view["merges"][0]["actor"] == "researcher"
        assert view["unmerged"] == []
        assert view["status"] == "DISCOVERED"


def test_merged_rows_leave_the_near_duplicate_scan_until_included():
    with session_scope() as session:
        a, _ = add(session, title="Comparative Contract Law Forum", organiser="CCLF",
                   canonical_url="https://cclf.example/f", deadline=date(_now().year, 12, 6))
        b, _ = add(session, title="Comparative Contract Law Forum 2027", organiser="CCLF",
                   canonical_url="https://cclf.example/g", deadline=date(_now().year, 12, 13))
        pair = svc.similarity_signals(a, b)["pair_key"]
        svc.merge_opportunities(session, a.id, b.id, actor="researcher")
        assert pair not in {p["pair_key"] for p in svc.near_duplicate_pairs(session)["pairs"]}
        assert pair in {p["pair_key"] for p in
                        svc.near_duplicate_pairs(session, include_merged=True)["pairs"]}
