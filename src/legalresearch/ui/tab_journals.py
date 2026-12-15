"""Tab 12 - Journals: candidates, legitimacy checks, APC disclosure, selection gate."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import approvals, common


def render_journals(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.journals import legitimacy, shortlist

    journals = sorted(common.read_rows(session, models.Journal, project.id, order="code", limit=300),
                      key=lambda j: (j.shortlisted_rank is None, j.shortlisted_rank or 0, j.code))
    st.markdown("### Candidate venues")
    if not journals:
        common.empty_state(
            "No journal candidates on record.",
            "S33-journal-discovery has not run (it is an external-fetch step and needs network access plus an "
            "enabled provider), so the venue table is empty. Nothing has been invented to fill it.",
            "Run S33/S34/S35 from Task management, or add venues by hand from their official pages.",
        )
        return
    rows = []
    for j in journals:
        apc, err = _apc(j)
        rows.append({
            "rank": j.shortlisted_rank, "code": j.code, "title": common.clip(j.title, 60),
            "publisher": common.clip(j.publisher, 35), "ISSN": j.issn_electronic or j.issn_print or j.oissn or "",
            "legitimacy": str(j.legitimacy_state), "verification": str(j.verification_status),
            "APC_inr": apc, "APC_verified": common.cell(j.APC_verified),
            "APC_note": common.clip(j.APC_notes, 50), "open_access": common.cell(j.is_open_access),
            "peer_review": common.clip(j.peer_review_policy, 40),
            "basis": common.clip(j.peer_review_basis, 30),
            "match_score": j.match_score, "scope": common.clip(j.scope, 50),
            "red_flags": len(j.red_flags or []), "weaknesses": len(j.weaknesses or []),
            "approval": str(j.approval_state), "selected": common.cell(j.selected_for_submission),
            "sample": common.cell(j.is_sample_data), "provider": j.source_provider,
            "checked_at": common.cell(j.last_checked_at),
        })
    common.show_table(rows, ["rank", "code", "title", "publisher", "ISSN", "legitimacy", "verification",
                             "APC_inr", "APC_verified", "APC_note", "open_access", "peer_review", "basis",
                             "match_score", "red_flags", "weaknesses", "approval", "selected", "sample",
                             "provider", "checked_at"])
    common.download_csv(rows, [k for k in rows[0] if k != "scope"], f"journals_project_{project.id}.csv",
                        "Download venue table (CSV)")
    sample_rows = [r["code"] for r in rows if r["sample"] == "yes"]
    if sample_rows:
        st.warning(f"Seeded as sample data, not discovered for this project: {', '.join(sample_rows[:10])}.")
    st.caption("UGC-CARE wording, verbatim from the legitimacy module: " + legitimacy.CARE_WORDING)

    _shortlist_control(session, project, journals)
    _legitimacy(session, project, journals, legitimacy)
    _detail(session, journals, legitimacy, shortlist)
    _selection_gate(session, project)


def _apc(journal) -> tuple[object, str]:
    from legalresearch.journals import discovery

    try:
        return discovery.apc_inr_estimate(journal), ""
    except Exception as exc:  # noqa: BLE001
        return None, common.exception_text(exc)


def _shortlist_control(session, project, journals) -> None:
    from legalresearch.db import models
    from legalresearch.journals import discovery, shortlist
    from legalresearch.services import projects as project_svc

    st.markdown("### Ranking")
    remaining, rerr = common.attempt("remaining_budget_inr", discovery.remaining_budget_inr, session, project.id,
                                    default=None)
    if rerr:
        st.error(f"remaining_budget_inr failed: {rerr}")
    elif remaining is not None:
        st.caption(f"Budget remaining according to the journal module: {common.money(remaining)}. "
                   "An APC is a human transaction; this number only says what room the ledger has.")
    with st.form("shortlist_rank"):
        c1, c2 = st.columns(2)
        top_n = c1.number_input("How many to rank", min_value=1, max_value=25, value=8, step=1, key="sl_topn")
        manuscript_id = c2.selectbox(
            "Manuscript to match against", [0] + [m.id for m in
                                                  common.read_rows(session, models.ManuscriptVersion, project.id,
                                                                   order="version", limit=50)],
            key="sl_ms", format_func=lambda i: "latest / none" if i == 0 else
            f"v{next(m.version for m in common.read_rows(session, models.ManuscriptVersion, project.id, limit=50) if m.id == i)}")
        subjects = st.text_input("Subject terms", value=", ".join(project.keywords or []), key="sl_subjects")
        jurisdictions = st.text_input("Jurisdictions", value=", ".join(
            [project.jurisdiction or "India"] + list(project.comparator_jurisdictions or [])), key="sl_jur")
        submitted = st.form_submit_button("Rank the shortlist", help="Calls journals.shortlist.rank_shortlist.")
    if submitted:
        result, err = common.attempt("rank_shortlist", shortlist.rank_shortlist, session, project.id,
                                    top_n=int(top_n), manuscript_id=(manuscript_id or None),
                                    subjects=[s.strip() for s in subjects.split(",") if s.strip()],
                                    jurisdictions=[j.strip() for j in jurisdictions.split(",") if j.strip()],
                                    default=None)
        if err:
            st.error(f"rank_shortlist failed: {err}")
            session.rollback()
            return
        ok, cerr = common.commit(session)
        if not ok:
            st.error(f"Ranked but not saved: {cerr}")
            return
        project_svc.audit(session, project.id, "journal.shortlisted", "journal", "",
                          after={"count": len(result or []), "top_n": int(top_n)},
                          actor="researcher", actor_kind="USER")
        common.commit(session)
        if not result:
            st.info("The ranker returned nothing: there is no material to match venues against.")
        else:
            st.markdown("**Ranked venues**")
            common.show_table(result)
            common.download_csv(result, list(result[0].keys()), f"shortlist_project_{project.id}.csv",
                                "Download shortlist (CSV)")
            st.caption("Scores are fit-to-manuscript heuristics over the stored record. They are not a quality "
                       "judgement of the venue.")


def _legitimacy(session, project, journals, legitimacy) -> None:
    from legalresearch.services import projects as project_svc

    st.markdown("### Legitimacy state")
    st.caption("A machine may only conclude PARTIALLY_VERIFIED, UNVERIFIED or QUESTIONABLE from the stored record. "
               "VERIFIED_LEGITIMATE and REJECTED are human verdicts: the service raises PermissionError if an "
               "automated actor tries to promote one. Index claims that could not be checked stay NOT_CHECKED with "
               "the exact official page a person must open.")
    with st.form("legitimacy_run"):
        jid = st.selectbox("Journal", [j.id for j in journals], key="leg_journal",
                           format_func=lambda i: next(f"{j.code} \u00b7 {common.clip(j.title, 60)}"
                                                      for j in journals if j.id == i))
        run_checks = st.checkbox("Re-run the offline record checks", value=True, key="leg_checks",
                                help="http=None, so no request is made: only what is already stored is examined.")
        actor = st.text_input("On whose behalf", key="leg_actor", value="legitimacy_agent",
                              help="Leave the agent name to keep this an automated pass; put your own name to act as a human.")
        as_human = st.checkbox("I am recording this as a named human reviewer", value=False, key="leg_human")
        submitted = st.form_submit_button("Assess legitimacy (no network)")
    if submitted:
        actor_name = (actor or "").strip() or ("legitimacy_agent" if not as_human else "")
        if as_human and not actor_name:
            st.error("A human assessment needs your name.")
            return
        kind = "USER" if as_human else "AGENT"
        journal, err = common.attempt("assess_legitimacy", legitimacy.assess_legitimacy, session, int(jid),
                                     http=None, actor=actor_name, actor_kind=kind,
                                     run_checks=bool(run_checks), default=None)
        if err:
            st.error(f"The service refused: {err}")
            session.rollback()
            return
        project_svc.audit(session, project.id, "journal.legitimacy_assessed", "journal", journal.id,
                          after={"legitimacy_state": str(journal.legitimacy_state), "by": actor_name,
                                 "actor_kind": kind}, actor=actor_name, actor_kind=kind)
        ok, cerr = common.commit(session)
        (st.success if ok else st.error)(f"State now: {journal.legitimacy_state}." if ok else f"Not saved: {cerr}")
        if ok:
            st.rerun()

    with st.expander("What each flag means (service text)", expanded=False):
        common.show_table([{"flag": k, "meaning": v} for k, v in legitimacy.FLAG_MEANING.items()],
                          ["flag", "meaning"])
    with st.expander("Indexes a machine cannot verify, and the page a human must open", expanded=False):
        common.show_table([{"index": name, "list": info.get("list"), "url": info.get("url"),
                            "reachable": info.get("reachable"), "how": common.clip(info.get("how"), 300)}
                           for name, info in legitimacy.MANUAL_CHECK_TARGETS.items()],
                          ["index", "list", "reachable", "url", "how"])


def _detail(session, journals, legitimacy, shortlist) -> None:
    st.markdown("### Venue by venue")
    for j in journals[:25]:
        with st.expander(f"{j.code} \u00b7 {common.clip(j.title, 70)} \u00b7 {j.legitimacy_state}", expanded=False):
            identifiers = "print {} \u00b7 electronic {} \u00b7 OISSN {}".format(
                j.issn_print or "\u2014", j.issn_electronic or "\u2014", j.oissn or "\u2014")
            common.kv_table([
                ("Publisher", j.publisher or "\u2014"),
                ("Identifiers", identifiers),
                ("Homepage", j.homepage or "\u2014"),
                ("Submission URL", j.submission_url or shortlist.PLACEHOLDER),
                ("Author guidelines", j.author_guidelines_url or "\u2014"),
                ("Editorial board", j.editorial_board_url or "\u2014"),
                ("Scope", common.clip(j.scope, 400) or "\u2014"),
                ("Jurisdiction focus / subjects", f"{j.jurisdiction_focus or []} \u00b7 {j.subjects or []}"),
                ("Frequency", j.frequency or "\u2014"),
                ("Open access", common.cell(j.is_open_access)),
                ("APC", f"{common.money(j.APC_amount)} \u00b7 verified: {common.cell(j.APC_verified)} \u00b7 {common.clip(j.APC_notes, 200)}"),
                ("Peer review policy", common.clip(j.peer_review_policy, 300) or "\u2014"),
                ("Peer review basis", common.clip(j.peer_review_basis, 200) or "\u2014"),
                ("Indexing claims", j.indexing_claims or []),
                ("UGC-CARE note", common.clip(j.ugc_care_note, 400) or "\u2014"),
                ("Editorial board notes", common.clip(j.editorial_board_notes, 300) or "\u2014"),
                ("Match score / rationale", f"{common.cell(j.match_score)} \u00b7 {common.clip(j.match_rationale, 300)}"),
                ("Legitimacy state", str(j.legitimacy_state)),
                ("Verification status", str(j.verification_status)),
                ("Approval state", str(j.approval_state)),
                ("Selected for submission", common.cell(j.selected_for_submission)),
                ("Source provider", j.source_provider or "\u2014"),
                ("Sample data", common.cell(j.is_sample_data)),
                ("Last checked", common.cell(j.last_checked_at)),
            ])
            if j.indexing_checks:
                st.markdown("**Indexing checks as stored**")
                checks = j.indexing_checks
                common.show_table(checks if isinstance(checks, list) and checks and isinstance(checks[0], dict)
                                  else [{"index": k, "result": v} for k, v in (checks.items() if isinstance(checks, dict) else [])])
            flags = legitimacy.red_flags(j) if callable(getattr(legitimacy, "red_flags", None)) else []
            if flags:
                st.markdown(f"**Recorded red flags ({len(flags)})**")
                for f in flags:
                    st.markdown(f"- {common.clip(f, 260)}")
            else:
                st.caption("No flag raised from the stored record. That is an absence of recorded warning signs, "
                           "not a verification of legitimacy.")
            if j.weaknesses:
                st.markdown("**Weaknesses noted**")
                common.show_table(j.weaknesses if isinstance(j.weaknesses[0], dict) else [{"weakness": w} for w in j.weaknesses])
            if j.notes:
                st.caption(f"Notes: {common.clip(j.notes, 400)}")


def _selection_gate(session, project) -> None:
    from legalresearch.domain.enums import ApprovalGate

    st.markdown("### Journal selection gate")
    gate = ApprovalGate.JOURNAL_SELECTION
    st.markdown(f"`{gate.value}`: `{approvals.gate_status(session, project, gate)}`")
    pend = approvals.pending(session, project, [gate])
    if pend:
        for a in pend:
            with st.expander(f"Approval #{a.id} \u00b7 {gate.value}", expanded=True):
                if approvals.render_decision_form(session, a, scope="journals"):
                    st.rerun()
    else:
        st.caption("No pending selection record. Step A05 opens one when the run reaches it; until a named human "
                   "approves a venue, submission preparation stays blocked.")
