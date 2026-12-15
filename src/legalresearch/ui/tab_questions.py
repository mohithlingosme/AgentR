"""Tab 2 - Research questions.

There is no question CRUD service in the codebase, so this tab writes the ORM rows
directly and records every change in the audit log. Answers are linked back to what
the synthesis step actually produced; where nothing links, the tab says so.
"""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common

QUESTION_TYPES = ["doctrinal", "comparative", "empirical", "theoretical", "reform", "typology"]


def render_questions(session, project) -> None:
    from legalresearch.db import models

    rows = common.read_rows(session, models.ResearchQuestion, project.id, order="code", limit=300)
    links = _answer_links(session, project)

    st.markdown("### Research questions on record")
    if not rows:
        common.empty_state(
            "No research questions recorded.",
            "The pipeline's question-formulation step has not run, or it produced nothing it could defend. "
            "You can write questions by hand below.",
            "Run S02/A01 from Task management, or add a question here.",
        )
    else:
        table = []
        for q in rows:
            info = links.get(q.code) or {}
            table.append({
                "code": q.code,
                "question": common.clip(q.question, 150),
                "type": q.question_type,
                "jurisdiction": q.jurisdiction,
                "priority": q.priority,
                "status": common.status_phrase(q.status),
                "answer_state": str(getattr(q.answer_state, "value", q.answer_state)),
                "answer_summary": common.clip(q.answer_summary, 120),
                "linked_claims": len(q.linked_claim_ids or []),
                "linked_authorities": len(q.linked_authority_ids or []),
                "synthesis_themes": info.get("themes") or "—",
                "synthesis_text": info.get("excerpt") or "no answer text recorded by the synthesis step",
            })
        common.show_table(table, ["code", "question", "type", "jurisdiction", "priority", "status", "answer_state",
                                  "answer_summary", "linked_claims", "linked_authorities", "synthesis_themes", "synthesis_text"])
        common.download_csv(table, ["code", "question", "type", "jurisdiction", "priority", "status",
                                    "answer_state", "answer_summary"], f"questions_project_{project.id}.csv",
                            "Download questions (CSV)")
        st.caption("`answer_state` is an approval state: an answer is only APPROVED when a named human says so below. "
                   "The synthesis step does not emit a per-question answer object, so the link column reports what "
                   "actually exists in the ledger rather than a paraphrase.")

    for q in rows:
        with st.expander(f"{q.code} · {common.clip(q.question, 90)}", expanded=False):
            common.kv_table([
                ("Rationale", q.rationale),
                ("Methodology hint", q.methodology_hint),
                ("Status", q.status),
                ("Answer state", str(getattr(q.answer_state, "value", q.answer_state))),
                ("Linked claim ids", q.linked_claim_ids or []),
                ("Linked authority ids", q.linked_authority_ids or []),
                ("Created", q.created_at),
                ("Updated", q.updated_at),
            ])
            st.markdown("**Answer as recorded**")
            st.markdown(q.answer_summary or "_No answer recorded._")
            info = links.get(q.code) or {}
            if info.get("themes"):
                st.caption(f"Theme codes touching this question: {info['themes']}")
            if info.get("excerpt"):
                with st.expander("Synthesis text where this question's code appears", expanded=False):
                    st.markdown(info["excerpt"])
            claims = _claims_for(session, project, q.code)
            if claims:
                st.markdown(f"**Claims filed under {q.code}**")
                common.show_table(claims, ["code", "claim_text", "claim_type", "verification_status", "needs_pinpoint"])
            else:
                st.caption(f"No claim in the ledger cites {q.code}.")
            gaps = [g for g in common.read_rows(session, models.ResearchGap, project.id, limit=200)
                    if (g.addressed_by_question or "") == q.code]
            if gaps:
                st.markdown("**Gaps routed to this question**")
                common.show_table([{"title": common.clip(g.title, 90), "gap_type": g.gap_type,
                                    "confidence": g.confidence, "unresolved": common.cell(g.unresolved)} for g in gaps],
                                  ["title", "gap_type", "confidence", "unresolved"])
            _answer_form(session, q)

    _add_form(session, project, rows)


def _claims_for(session, project, code: str) -> list[dict]:
    from legalresearch.db import models

    claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=400)
    return [{"code": c.code, "claim_text": common.clip(c.claim_text, 140), "claim_type": c.claim_type,
             "verification_status": str(getattr(c.verification_status, "value", c.verification_status)),
             "needs_pinpoint": common.cell(c.needs_pinpoint)} for c in claims if (c.question_code or "") == code]


def _answer_links(session, project) -> dict[str, dict]:
    """What the pipeline actually recorded against each question code (often nothing)."""
    from legalresearch.db import models

    out: dict[str, dict] = {}
    mirror = common.pipeline_mirror(project)
    synth = {}
    for code, row in mirror.items():
        if isinstance(row, dict) and row.get("themes_covered") is not None:
            synth = row
            break
    themes = synth.get("themes_covered") or []
    theme_text = ", ".join(str(t) for t in themes) if isinstance(themes, list) else str(themes)
    answers = synth.get("question_answers") or {}
    for qcode, payload in answers.items():
        out[str(qcode)] = {"themes": theme_text, "excerpt": clip_blob(payload), "claims": 0}
    try:
        claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=500)
    except Exception:  # noqa: BLE001
        claims = []
    for claim in claims:
        qcode = str(claim.question_code or "")
        if not qcode:
            continue
        entry = out.setdefault(qcode, {"themes": theme_text, "excerpt": "", "claims": 0})
        entry["claims"] += 1
    return out


def clip_blob(payload) -> str:
    import json

    if isinstance(payload, str):
        return common.clip(payload, 300)
    try:
        return common.clip(json.dumps(payload, ensure_ascii=False, default=str), 300)
    except Exception:  # noqa: BLE001
        return common.clip(str(payload), 300)


def _answer_form(session, question) -> None:
    from legalresearch.domain.enums import ApprovalState
    from legalresearch.services import projects as project_svc

    with st.form(f"rq_answer_{question.id}"):
        text = st.text_area("Answer recorded for this question", value=question.answer_summary or "", height=140,
                            key=f"rq_ans_{question.id}",
                            placeholder="What the evidence supports, with claim/source codes.")
        status = st.selectbox("Question status", ["OPEN", "ANSWERED", "ABANDONED", "REFORMULATED"],
                              index=["OPEN", "ANSWERED", "ABANDONED", "REFORMULATED"].index(
                                  str(question.status or "OPEN")) if str(question.status or "OPEN") in
                              ("OPEN", "ANSWERED", "ABANDONED", "REFORMULATED") else 0,
                              key=f"rq_status_{question.id}")
        actor = common.human_actor(f"rq_{question.id}", "Your name (required to mark an answer accepted)")
        c1, c2 = st.columns(2)
        save = c1.form_submit_button("Save answer")
        accept = c2.form_submit_button("Accept answer as the researcher",
                                       help="Writes answer_state=APPROVED under your name.")
    if not (save or accept):
        return
    if accept and not actor:
        st.error("An answer may only be accepted by a named human. Type your name.")
        return
    try:
        before = {"answer_state": str(question.answer_state), "status": question.status}
        question.answer_summary = text.strip()
        question.status = status
        if accept:
            question.answer_state = ApprovalState.APPROVED
        project_svc.audit(session, question.project_id, "question.updated", "research_question", question.id,
                          before=before, after={"answer_state": str(question.answer_state), "status": status,
                                                "chars": len(text.strip())},
                          actor=actor or "researcher", actor_kind="USER",
                          note="accepted by named researcher" if accept else "answer text saved")
        ok, err = common.commit(session)
        (st.success if ok else st.error)(f"{question.code} updated." if ok else f"Not saved: {err}")
        if ok:
            st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Could not save: {common.exception_text(exc)}")


def _add_form(session, project, existing) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import ApprovalState
    from legalresearch.services import projects as project_svc

    st.markdown("### Add a research question")
    with st.form("rq_add"):
        c1, c2, c3 = st.columns(3)
        qtype = c1.selectbox("Type", QUESTION_TYPES, key="rq_new_type")
        jurisdiction = c2.text_input("Jurisdiction", value=project.jurisdiction or "India", key="rq_new_jur")
        priority = c3.number_input("Priority (1 = first)", min_value=1, value=1, step=1, key="rq_new_prio")
        text = st.text_area("Question", key="rq_new_text", height=90)
        rationale = st.text_input("Why this question matters", key="rq_new_rationale")
        hint = st.text_input("Methodology hint", key="rq_new_hint")
        actor = st.text_input("Your name (proposer)", key="rq_new_actor")
        submitted = st.form_submit_button("Add question")
    if not submitted:
        return
    if not text.strip():
        st.error("Write the question first.")
        return
    try:
        code = project_svc.next_code(session, models.ResearchQuestion, project.id, "question")
        row = models.ResearchQuestion(
            project_id=project.id, code=code, question=text.strip(), question_type=qtype,
            rationale=rationale.strip(), jurisdiction=jurisdiction.strip() or "India",
            methodology_hint=hint.strip(), priority=int(priority), status="OPEN",
            answer_state=ApprovalState.NOT_REQUIRED,
        )
        session.add(row)
        session.flush()
        project_svc.audit(session, project.id, "question.created", "research_question", row.id,
                          after={"code": code}, actor=actor.strip() or "researcher", actor_kind="USER")
        ok, err = common.commit(session)
        (st.success if ok else st.error)(f"Added {code}." if ok else f"Not added: {err}")
        if ok:
            st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Could not add the question: {common.exception_text(exc)}")
