"""Tab 8 - Evidence ledger: claims, the sources attached to them, and who verified what."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common

RELATIONS = ["SUPPORTS", "CONTRADICTS", "CONTEXTUALISES", "DISTINGUISHES"]


def render_evidence(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.evidence import ledger as ledger_svc

    rows, err = common.attempt("ledger_rows", ledger_svc.ledger_rows, session, project.id, default=[])
    st.markdown("### Ledger")
    if err:
        st.error(f"`evidence.ledger.ledger_rows` could not run: {err}")
        return
    claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=500)
    if not claims:
        common.empty_state(
            "The ledger is empty.",
            "No claim has been extracted or written by hand, so nothing in the manuscript can be traced to a source.",
            "Run the harvesting steps in Task management, or add a claim below (it will be marked as yours).",
        )
    else:
        if rows:
            common.show_table(rows, ledger_svc.LEDGER_COLUMNS)
            common.download_csv(rows, ledger_svc.LEDGER_COLUMNS, f"evidence_ledger_project_{project.id}.csv",
                                "Download the ledger (CSV)")
            st.caption(f"{len(rows)} ledger row(s) covering {len(claims)} claim(s). This is the same flat view the "
                       "export bundle writes.")
        _support_blocks(session, project, claims)

    _core_blockers(session, project)
    _citation_readiness(session, project)
    _create_claim(session, project)
    _attach_form(session, project)
    _verification_form(session, project)


def _support_blocks(session, project, claims: list) -> None:
    from legalresearch.db import models
    from legalresearch.evidence import ledger as ledger_svc

    st.markdown("### Claim by claim")
    sources = {s.id: s for s in common.read_rows(session, models.ResearchSource, project.id, order="code", limit=2000)}
    for claim in claims[:40]:
        summary = None
        try:
            summary = ledger_svc.support_summary(session, claim.id)
        except Exception as exc:  # noqa: BLE001
            st.error(f"support_summary failed for {claim.code}: {common.exception_text(exc)}")
        can, blockers = (False, ["support_summary unavailable"])
        try:
            can, blockers = ledger_svc.can_verify(session, claim.id)
        except Exception as exc:  # noqa: BLE001
            can, blockers = False, [common.exception_text(exc)]
        with st.expander(f"{claim.code} · {common.clip(claim.claim_text, 90)}", expanded=False):
            common.kv_table([
                ("Claim type / importance", f"{claim.claim_type} · {claim.importance}"),
                ("Expected source kind", str(claim.expected_source_kind)),
                ("Jurisdiction", claim.jurisdiction),
                ("Statute / case reference", f"{claim.statute_ref or '—'} / {claim.case_ref or '—'}"),
                ("Research question", claim.question_code or "—"),
                ("Thesis link", common.clip(claim.thesis_link, 200) or "—"),
                ("Verification", f"{claim.verification_status} · reviewer {claim.reviewer_status}"),
                ("Needs pinpoint", common.cell(claim.needs_pinpoint)),
                ("Disputed", common.cell(claim.disputed)),
                ("Settled by approval", common.cell(claim.settled_by_approval)),
                ("Provenance", claim.provenance),
                ("Created by", claim.created_by),
                ("Manuscript references", claim.manuscript_refs or []),
                ("Risk note", common.clip(claim.risk_note, 250) or "—"),
            ])
            if summary is not None:
                d = summary.as_dict()
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Supporting", d["supporting"])
                c2.metric("Contradicting", d["contradicting"])
                c3.metric("Primary legal", d["primary_legal"])
                c4.metric("Quotable", common.cell(d["quotable"]))
                st.caption("Commentary-only support: " + common.cell(getattr(summary, "commentary_only", "n/a"))
                           + " · reasons: " + ("; ".join(d.get("reasons") or []) or "none given"))
            st.markdown(f"**May be marked VERIFIED right now:** {common.cell(can)}")
            if blockers:
                st.caption("Blockers reported by `can_verify`: " + "; ".join(blockers))
            from sqlalchemy import select

            evid = list(session.scalars(select(models.ClaimEvidence)
                                        .where(models.ClaimEvidence.claim_id == claim.id)
                                        .order_by(models.ClaimEvidence.id)).all())
            if evid:
                common.show_table([{
                    "source": sources[e.source_id].code if e.source_id in sources else e.source_id,
                    "relation": e.relation, "pinpoint": common.clip(e.pinpoint, 60), "locator": e.locator,
                    "quote": common.clip(e.quote_text, 120), "provenance": str(e.quote_provenance),
                    "verification": str(e.verification_status), "confidence": round(float(e.confidence or 0), 2),
                    "added_by": e.added_by, "sample": common.cell(e.is_sample_data), "note": common.clip(e.note, 80),
                } for e in evid], ["source", "relation", "pinpoint", "locator", "quote", "provenance",
                                   "verification", "confidence", "added_by", "sample", "note"])
            else:
                st.caption("No source attached. In the manuscript this claim will appear as `[[CLM-...]]` with no "
                           "footnote to resolve to.")


def _core_blockers(session, project) -> None:
    from legalresearch.evidence import ledger as ledger_svc

    st.markdown("### What is blocking the manuscript")
    core, err = common.attempt("unverified_core_claims", ledger_svc.unverified_core_claims, session, project.id, default=[])
    if err:
        st.error(f"unverified_core_claims failed: {err}")
        return
    if not core:
        st.caption("No core claim is without support right now.")
    else:
        common.show_table([{"code": c.code, "claim": common.clip(c.claim_text, 120), "importance": c.importance,
                            "expected_source_kind": str(c.expected_source_kind),
                            "verification": str(c.verification_status)} for c in core],
                          ["code", "claim", "importance", "expected_source_kind", "verification"])
        st.warning(f"{len(core)} substantive claim(s) have no supporting source. The citation check treats these as "
                   "unsupported propositions.")
def _citation_readiness(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.evidence import ledger as ledger_svc

    claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=500)
    ready = [c for c in claims if ledger_svc.claims_citation_ready(session, c.id)]
    st.caption(f"{len(ready)} of {len(claims)} claim(s) are citation-ready (a supporting source with a locator).")


def _create_claim(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import ProvenanceKind, SourceKind
    from legalresearch.evidence import ledger as ledger_svc
    from legalresearch.services import projects as project_svc

    st.markdown("### Add a claim")
    with st.form("claim_add"):
        text = st.text_area("Claim as you would defend it", key="cl_text", height=90)
        c1, c2, c3 = st.columns(3)
        ctype = c1.text_input("Claim type", value="legal_proposition", key="cl_type")
        importance = c2.selectbox("Importance", ["CORE", "SUPPORTING", "CONTEXT"], index=1, key="cl_imp")
        expected = c3.selectbox("Kind of source needed", [k.value for k in SourceKind],
                                index=[k.value for k in SourceKind].index(SourceKind.PRIMARY_LEGAL_AUTHORITY.value),
                                key="cl_kind")
        c4, c5, c6 = st.columns(3)
        jurisdiction = c4.text_input("Jurisdiction", value=project.jurisdiction or "India", key="cl_jur")
        statute_ref = c5.text_input("Statute reference", key="cl_statute")
        case_ref = c6.text_input("Case reference", key="cl_case")
        qcode = st.selectbox("Research question", [""] + [q.code for q in
                                   common.read_rows(session, models.ResearchQuestion, project.id, order="code", limit=100)],
                             key="cl_q", format_func=lambda c: "unlinked" if not c else c)
        actor = common.human_actor("claim_add", "Your name")
        submitted = st.form_submit_button("Add claim to the ledger")
    if not submitted:
        return
    if not actor:
        st.error("A claim needs an author. Type your name.")
        return
    claim, err = common.attempt(
        "create_claim", ledger_svc.create_claim, session, project.id, text,
        claim_type=ctype.strip() or "legal_proposition",
        expected_source_kind=SourceKind.coerce(expected, SourceKind.PRIMARY_LEGAL_AUTHORITY),
        jurisdiction=jurisdiction.strip() or "India", statute_ref=statute_ref.strip(), case_ref=case_ref.strip(),
        importance=importance, question_code=qcode, created_by=actor,
        provenance=ProvenanceKind.RESEARCHER_INPUT, default=None)
    if err:
        st.error(f"Claim refused: {err}")
        session.rollback()
        return
    ok, cerr = common.commit(session)
    if not ok:
        st.error(f"Not saved: {cerr}")
        return
    project_svc.audit(session, project.id, "claim.created_manual", "extracted_claim", claim.id,
                      after={"code": claim.code, "by": actor}, actor=actor, actor_kind="USER")
    common.commit(session)
    st.success(f"Added {claim.code} as NOT_VERIFIED — yours, and awaiting a source.")


def _attach_form(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import ProvenanceKind
    from legalresearch.evidence import ledger as ledger_svc

    st.markdown("### Attach a source to a claim")
    claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=500)
    sources = common.read_rows(session, models.ResearchSource, project.id, order="code", limit=2000)
    if not claims or not sources:
        st.caption("Both a claim and a library record must exist before evidence can be attached.")
        return
    with st.form("evidence_attach"):
        cid = st.selectbox("Claim", [c.id for c in claims], key="ev_claim",
                           format_func=lambda i: next(f"{c.code} · {common.clip(c.claim_text, 70)}"
                                                      for c in claims if c.id == i))
        sid = st.selectbox("Source", [s.id for s in sources], key="ev_source",
                           format_func=lambda i: next(f"{s.code} · {common.clip(s.title, 70)} · {s.kind}"
                                                      for s in sources if s.id == i))
        c1, c2, c3 = st.columns(3)
        relation = c1.selectbox("Relation", RELATIONS, key="ev_relation")
        provenance = c2.selectbox("Provenance of the quote", [p.value for p in ProvenanceKind],
                                  index=[p.value for p in ProvenanceKind].index(ProvenanceKind.VERBATIM_QUOTE.value),
                                  key="ev_prov")
        confidence = c3.slider("Confidence", 0.0, 1.0, 0.6, 0.05, key="ev_conf")
        pinpoint = st.text_input("Pinpoint (section, ¶, page)", key="ev_pinpoint")
        quote = st.text_area("Quoted text", key="ev_quote", height=80,
                             placeholder="Copy the words exactly as they appear in the captured text.")
        actor = common.human_actor("evidence_attach", "Your name")
        submitted = st.form_submit_button("Attach evidence")
    if not submitted:
        return
    if not actor:
        st.error("Evidence is attached by a named person, not anonymously.")
        return
    if quote.strip():
        check, cerr = common.attempt("verify_quote_against_source", ledger_svc.verify_quote_against_source,
                                     session, int(sid), quote, default={})
        if cerr:
            st.error(f"Quote check could not run: {cerr}")
        else:
            if check.get("matched"):
                st.success(f"Quote located in the captured text at `{check.get('locator')}`.")
            elif check.get("checked"):
                st.error("The text was available and this quote is not in it. `attach_evidence` will record it as "
                         "AI inference rather than the author's words.")
            else:
                st.warning(f"No captured text to check against ({check.get('note') or 'nothing stored'}): the quote "
                           "will be stored unverified.")
    ev, err = common.attempt(
        "attach_evidence", ledger_svc.attach_evidence, session, int(cid), int(sid),
        relation=relation, pinpoint=pinpoint.strip(), quote_text=quote.strip(),
        quote_provenance=ProvenanceKind.coerce(provenance, ProvenanceKind.VERBATIM_QUOTE),
        confidence=float(confidence), added_by=actor, default=None)
    if err:
        st.error(f"Evidence not attached: {err}")
        session.rollback()
        return
    ok, cerr2 = common.commit(session)
    if not ok:
        st.error(f"Attached but not saved: {cerr2}")
        return
    claim = next((c for c in claims if c.id == cid), None)
    st.success(f"Linked {claim.code if claim else cid} to the source as {ev.relation}. "
               f"Locator stored as `{ev.locator or '—'}`; provenance `{ev.quote_provenance}`.")
    st.caption("`attach_evidence` always writes the evidence row as NOT_VERIFIED. Verification is a separate "
               "human act below.")


def _verification_form(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import ReviewerStatus, VerificationStatus
    from legalresearch.evidence import ledger as ledger_svc

    st.markdown("### Set a claim's verification status")
    claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=500)
    if not claims:
        st.caption("No claims to verify.")
        return
    with st.form("claim_verify"):
        cid = st.selectbox("Claim", [c.id for c in claims], key="vf_claim",
                           format_func=lambda i: next(f"{c.code} · {common.clip(c.claim_text, 70)} · {c.verification_status}"
                                                      for c in claims if c.id == i))
        claim = next(c for c in claims if c.id == cid)
        c1, c2 = st.columns(2)
        status = c1.selectbox("Verification status", [v.value for v in VerificationStatus],
                              index=[v.value for v in VerificationStatus].index(str(claim.verification_status)),
                              key="vf_status")
        reviewer = c2.selectbox("Reviewer status", [r.value for r in ReviewerStatus],
                                index=[r.value for r in ReviewerStatus].index(str(claim.reviewer_status)),
                                key="vf_reviewer")
        note = st.text_area("Reason / what you checked", key="vf_note", height=70)
        actor = common.human_actor("claim_verify", "Your name (required for any human-only status)")
        disputed = st.checkbox("This reading is disputed (needed before contradicting evidence can sit openly)",
                               value=bool(claim.disputed), key="vf_disputed")
        submitted = st.form_submit_button("Apply status")
    if not submitted:
        return
    try:
        if disputed != bool(claim.disputed):
            from legalresearch.services import projects as project_svc

            claim.disputed = disputed
            project_svc.audit(session, project.id, "claim.disputed_flag", "extracted_claim", claim.id,
                              after={"disputed": disputed}, actor=actor or "researcher", actor_kind="USER")
        result, err = common.attempt(
            "set_claim_verification", ledger_svc.set_claim_verification, session, int(cid), status,
            actor=actor, actor_kind="USER", note=note.strip(),
            reviewer_status=ReviewerStatus.coerce(reviewer, None), default=None)
        if err:
            st.error(f"Refused by the ledger: {err}")
            session.rollback()
            return
        ok, cerr = common.commit(session)
        (st.success if ok else st.error)(f"{claim.code} → {result.verification_status} (reviewer "
                                         f"{result.reviewer_status}) under the name {actor}." if ok else cerr)
        if ok:
            st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Refused: {common.exception_text(exc)}")
