"""Tab 9 - Research-gap assessment: the gap register, and every place a gap is recorded.

The register (`ResearchGap`) is a table of findings, not of facts. No service in this
codebase writes it during a run, so this tab says where the platform's gap findings
actually live — the originality report's under-examined authorities and disputed
questions, the evidence-ledger gap report, and the author-input flags the drafting layer
leaves in the manuscript — and lets the researcher record a gap in their own name.
"""
from __future__ import annotations

import re

import streamlit as st

from legalresearch.ui import common


def render_gaps(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.evidence import harvest

    st.markdown("### Gap register")
    gaps = sorted(common.read_rows(session, models.ResearchGap, project.id, order="id", limit=300),
                  key=lambda g: (not g.unresolved, -(g.confidence or 0.0), g.id))
    open_gaps = [g for g in gaps if g.unresolved]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Gaps recorded", len(gaps))
    c2.metric("Unresolved", len(open_gaps), delta="still open" if open_gaps else "all closed",
              delta_color="inverse" if open_gaps else "off")
    c3.metric("Awaiting a human", len([g for g in gaps if g.requires_human_review]))
    c4.metric("Sample data", len([g for g in gaps if g.is_sample_data]), delta_color="off")

    if not gaps:
        common.empty_state(
            "The gap register is empty.",
            "Nothing in this pipeline writes `research_gaps`: the gap *findings* the steps do produce live in the "
            "originality report and in the evidence ledger, both shown below, and neither is a confirmed gap until "
            "you say so. An empty register therefore means nobody has filed one yet — not that the research has no "
            "gaps.",
            "Read 'What the run reported' and 'Claims the ledger cannot support' below.",
            "Use 'Record a gap' at the bottom to file one under your own name, with the codes it rests on.",
        )
    else:
        rows = [{
            "code": g.code, "title": common.clip(g.title, 75), "gap_type": g.gap_type,
            "confidence": g.confidence, "unresolved": common.cell(g.unresolved),
            "needs_human": common.cell(g.requires_human_review), "status": common.status_phrase(g.status),
            "routed_to": g.addressed_by_question or "—", "created_by": g.created_by or "—",
            "sample": common.cell(g.is_sample_data), "id": g.id,
        } for g in gaps]
        common.show_table(rows, ["code", "title", "gap_type", "confidence", "unresolved", "needs_human",
                                 "status", "routed_to", "created_by", "sample", "id"])
        common.download_csv(gaps, ["code", "title", "gap_type", "description", "evidence_basis",
                                  "competing_work", "confidence", "confidence_rationale",
                                  "addressed_by_question", "unresolved", "status", "requires_human_review",
                                  "created_by", "notes"],
                            f"gaps_project_{project.id}.csv", "Download the gap register (CSV)")
        st.caption("Confidence is a calibrated judgement stored by whatever wrote the row, not a probability. A row "
                   "flagged `needs_human` has not been accepted by anyone.")
        for g in gaps[:12]:
            with st.expander(f"{g.code} · {common.clip(g.title, 80)}", expanded=False):
                st.markdown(common.clip(g.description, 3000) or "_No description._")
                common.kv_table([
                    ("Type / status", f"{g.gap_type} · {common.status_phrase(g.status)}"),
                    ("Confidence", f"{g.confidence} — {common.clip(g.confidence_rationale, 300) or 'no rationale recorded'}"),
                    ("Evidence basis", g.evidence_basis or []),
                    ("Competing work", g.competing_work or []),
                    ("Supporting claim ids", g.supporting_claim_ids or []),
                    ("Routed to question", g.addressed_by_question or "—"),
                    ("Recorded by / sample data", f"{g.created_by or '—'} · {common.cell(g.is_sample_data)}"),
                    ("Unresolved / needs a human", f"{common.cell(g.unresolved)} · {common.cell(g.requires_human_review)}"),
                    ("Notes", common.clip(g.notes, 300) or "—"),
                ])
                if g.addressed_by_question:
                    _question_link(session, project, g.addressed_by_question)

    st.markdown("### What the run reported")
    _mirror_section(session, project)

    st.markdown("### Claims the ledger cannot support yet")
    claim_gaps, err = common.attempt("claim_gaps", harvest.claim_gaps, session, project.id, default={})
    if err:
        st.error(f"claim_gaps failed: {err}")
    elif not claim_gaps:
        st.caption("The evidence ledger returned nothing to report — usually because no claims have been registered.")
    else:
        m1, m2, m3 = st.columns(3)
        m1.metric("Distinct claims", claim_gaps.get("claims", 0))
        m2.metric("Ledger rows", claim_gaps.get("ledger_rows", 0))
        m3.metric("Without supporting evidence", len(claim_gaps.get("without_supporting_evidence") or []))
        for label, key, why in (
            ("Claims with no supporting evidence at all", "without_supporting_evidence",
             "nothing in the ledger points at a source for these"),
            ("Claims whose support has no pinpoint", "without_locator",
             "a source is named but no page/section locator, so the quote cannot be checked"),
            ("Claims backed only by commentary", "commentary_backed_only",
             "secondary writing alone: fine for a scholarly proposition, weak for a legal one"),
        ):
            items = claim_gaps.get(key) or []
            st.markdown(f"**{label}: {len(items)}**")
            st.caption(why + ".")
            if items:
                with st.expander(f"{len(items)} claim code(s)", expanded=False):
                    common.show_table(items if isinstance(items[0], dict) else [{"claim": x} for x in items])
        if not any(claim_gaps.get(k) for k in ("without_supporting_evidence", "without_locator",
                                               "commentary_backed_only")):
            st.caption("No unsupported claim was found in the ledger. That is a statement about the rows stored here, "
                       "not a guarantee that the argument is complete.")

    st.markdown("### Gap findings inside the originality report")
    _report_findings(session, project)

    st.markdown("### Places the draft still flags the author")
    _author_input_flags(session, project)

    _record_form(session, project)
    _review_form(session, project, gaps)


# --------------------------------------------------------------------------- run output


def _mirror_section(session, project) -> None:
    mirror = common.pipeline_mirror(project)
    wanted = [
        ("S25-ledger", "Evidence ledger and gap report"),
        ("S24-evidence", "Claims and evidence extraction"),
        ("S05-originality", "Originality / overlap assessment"),
        ("S26-synthesis", "Literature synthesis"),
        ("S27-argument-map", "Counter-arguments"),
    ]
    if not mirror:
        st.caption("No pipeline step has mirrored a summary onto this project, so there is no recorded run output to "
                   "read gaps from. Plan or start a run from Task management; until then the only gap entries here "
                   "are the ones you file yourself.")
        return
    found = 0
    for code, label in wanted:
        row = common.pipeline_mirror_row(project, code)
        if not row:
            continue
        found += 1
        with st.expander(f"{code} — {label}", expanded=False):
            common.json_block(row, collapsed=False, label="Step summary as stored")
            st.caption("The step's own recorded fields, redacted of anything credential-shaped. A gap named in a run "
                       "summary is still a finding, not a verified absence of literature.")
    if not found:
        st.caption("None of the gap-bearing steps (S24, S25, S26, S27, S05) has recorded a summary for this project. "
                   "Other steps have, so the run exists; these findings do not.")
    other = [code for code in mirror if code not in {c for c, _ in wanted}]
    if other:
        with st.expander(f"Every step summary on the project row ({len(mirror)})", expanded=False):
            common.json_block({code: mirror.get(code) for code in sorted(mirror)}, collapsed=False,
                              label="pipeline.steps as stored")


def _report_findings(session, project) -> None:
    from legalresearch.db import models

    reports = sorted(common.read_rows(session, models.OriginalityReport, project.id, order="id", limit=20),
                     key=lambda r: r.id, reverse=True)
    if not reports:
        st.caption("No originality assessment is on record, so the report-derived gap findings below are unavailable. "
                   "The full assessment (and its human gate) lives under Publication ▸ Originality and overlap.")
        return
    rep = reports[0]
    st.markdown(f"Latest report: `{rep.code}` version {rep.version} · "
                 f"{common.status_phrase(rep.finding)} · state `{rep.approval_state}`")
    for attr, label, note in (
        ("underexamined_authorities", "Authorities the collected literature barely touches",
         "derived from what is stored here; an authority nobody cited may simply be one nobody retrieved"),
        ("disputed_questions", "Questions the sources answer differently",
         "a disagreement recorded in the library, not proof the law is unsettled"),
        ("closest_studies", "Closest existing studies",
         "the overlap the gap has to be distinguished from"),
        ("potential_contribution", "Possible contribution",
         "the claim the assessment thinks is still open — needs your defence"),
        ("search_limitations", "Search limitations",
         "the boundary of the comparison; every gap is stated inside it"),
    ):
        value = getattr(rep, attr, None)
        if not value:
            continue
        with st.expander(f"{label} ({len(value) if isinstance(value, list) else 'recorded'})", expanded=False):
            if isinstance(value, list):
                common.show_table(value if (value and isinstance(value[0], dict))
                                  else [{"item": v} for v in value])
            else:
                st.markdown(common.clip(value, 3000))
            st.caption(note + ".")
    if rep.disclaimer:
        st.info(rep.disclaimer)


def _author_input_flags(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.manuscript import assembly

    versions = sorted(common.read_rows(session, models.ManuscriptVersion, project.id, order="version", limit=20),
                      key=lambda m: m.version, reverse=True)
    if not versions:
        st.caption("No manuscript version exists, so the drafting layer has left no author-input flags to read. "
                   "Assemble one from the Manuscript tab to see the gaps it refuses to write around.")
        return
    ms = versions[0]
    body = ms.body_markdown or ""
    flags = sorted({m.group(0) for m in assembly.NEEDS_INPUT_RE.finditer(body)})
    markers = sorted({m.group(0).upper() for m in assembly.MARKER_RE.finditer(body)})
    c1, c2 = st.columns(2)
    c1.metric(f"Author-input flags in v{ms.version}", len(flags))
    c2.metric("Unresolved claim/source markers", len(markers))
    per_section = []
    for section in (ms.sections or []):
        n = len(assembly.NEEDS_INPUT_RE.findall(section.content_markdown or ""))
        if n:
            per_section.append({"ordinal": section.ordinal, "heading": common.clip(section.heading, 60),
                                "flags": n, "status": section.status})
    if per_section:
        common.show_table(per_section, ["ordinal", "heading", "flags", "status"])
    if flags:
        st.warning(", ".join(flags[:20]))
    st.caption("These flags are the drafting layer's own markers of a hole in the argument. They are the most "
               "concrete gap list this platform keeps, and only you can remove them.")


def _question_link(session, project, code: str) -> None:
    from legalresearch.db import models

    question = next((q for q in common.read_rows(session, models.ResearchQuestion, project.id,
                                                 order="code", limit=200) if q.code == code), None)
    if question is None:
        st.caption(f"Routed to {code}, which is not a question on this project — the link is stale.")
        return
    st.markdown(f"**Routed to {code}** ({common.status_phrase(question.status)})")
    st.markdown(common.clip(question.question, 400))
    if question.answer_summary:
        st.caption(f"Answer as recorded: {common.clip(question.answer_summary, 260)}")
    else:
        st.caption("No answer recorded yet.")


# --------------------------------------------------------------------------- human entries


def _record_form(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.services import projects as project_svc

    st.markdown("### Record a gap")
    st.caption("This writes a `research_gaps` row with you as `created_by`, `unresolved=True` and "
               "`requires_human_review=True`. Recording a gap is a claim about the literature; it is not evidence "
               "that the literature is absent, and it stays flagged until you close it yourself below.")
    questions = common.read_rows(session, models.ResearchQuestion, project.id, order="code", limit=200)
    claims = common.read_rows(session, models.ExtractedClaim, project.id, order="code", limit=400)
    with st.form("gap_record_form"):
        title = st.text_input("Gap, in one line", key="gap_title",
                              placeholder="e.g. no Indian study tests §X against the 2023 amendment")
        gap_type = st.text_input("Type", value="doctrinal", key="gap_type",
                                 help="Suggestions: doctrinal, empirical, comparative, theoretical, "
                                      "methodological, evidential. Free text; nothing validates it.")
        description = st.text_area("What exactly is missing, and how you know", key="gap_desc", height=110,
                                   placeholder="Name the search you ran and what came back. An absence you never "
                                               "searched for is not a gap.")
        c1, c2 = st.columns(2)
        basis = c1.text_area("Evidence basis (source/claim codes you checked)", key="gap_basis", height=80)
        competing = c2.text_area("Competing work that comes closest", key="gap_competing", height=80)
        routed = st.selectbox("Routed to which research question?", [""] + [q.code for q in questions],
                              key="gap_route", format_func=lambda c: c or "not routed to a question")
        supporting = st.multiselect("Supporting claim codes", [c.code for c in claims], key="gap_claims")
        confidence = st.slider("Your own confidence in this gap", 0.0, 1.0, 0.5, 0.05, key="gap_conf")
        actor = common.human_actor("gap_record", "Your name (the author of this gap entry)")
        submitted = st.form_submit_button("Record the gap", help="Writes a ResearchGap row and an audit entry.")
    if not submitted:
        return
    if not actor:
        st.error("No name, no entry. A gap is attributed to a person or it is not recorded.")
        return
    if not title.strip():
        st.error("A gap needs a one-line statement before it can be checked against anything.")
        return
    try:
        code = project_svc.next_code(session, models.ResearchGap, project.id, "gap")
        row = models.ResearchGap(
            project_id=project.id, code=code, title=title.strip()[:500],
            description=description.strip(), gap_type=(gap_type.strip() or "doctrinal")[:48],
            evidence_basis=[b.strip() for b in re.split(r"[,\n]", basis) if b.strip()][:60],
            supporting_claim_ids=[str(c) for c in supporting][:200],
            competing_work=[c.strip() for c in competing.splitlines() if c.strip()][:40],
            confidence=float(confidence),
            confidence_rationale=f"self-assessed by {actor} on record from the UI",
            addressed_by_question=routed or "", unresolved=True, status="OPEN",
            created_by=actor[:48], requires_human_review=True, is_sample_data=False,
            notes="Filed from the Research-gap assessment tab. Not a verified absence of literature.",
        )
        session.add(row)
        session.flush()
        project_svc.audit(session, project.id, "ui.gap_recorded", "research_gap", row.id,
                          after={"code": row.code, "title": row.title[:200], "confidence": row.confidence},
                          actor=actor, actor_kind="USER")
        ok, cerr = common.commit(session)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Gap not recorded: {common.exception_text(exc)}")
        session.rollback()
        return
    if not ok:
        st.error(f"Gap drafted but not persisted: {cerr}")
        return
    st.success(f"{row.code} recorded as unresolved, authored by {actor}.")


def _review_form(session, project, gaps) -> None:
    from legalresearch.services import projects as project_svc

    st.markdown("### State a human view of a gap")
    if not gaps:
        st.caption("Nothing to review yet: the register holds no gap. Record one above first.")
        return
    with st.form("gap_review_form"):
        gap_id = st.selectbox("Gap", [g.id for g in gaps], key="gap_review_id",
                              format_func=lambda i: f"{next(g.code for g in gaps if g.id == i)} · "
                                                    f"{common.clip(next(g.title for g in gaps if g.id == i), 60)}")
        gap = next(g for g in gaps if g.id == gap_id)
        st.caption(f"Current: unresolved={common.cell(gap.unresolved)} · status {gap.status} · "
                   f"needs human: {common.cell(gap.requires_human_review)} · recorded by {gap.created_by or '—'}")
        state = st.selectbox("Your position", ["still unresolved", "closed: filled by work now in the ledger",
                                              "closed: not a real gap after all", "reframed: rewrite needed"],
                             key="gap_state")
        note = st.text_area("What you checked, against what", key="gap_note", height=90,
                            placeholder="Name the database, the search string and the date. 'I looked and found "
                                        "nothing' is not a basis for closing a gap.")
        actor = common.human_actor("gap_review", "Your name (required to change a gap's state)")
        submitted = st.form_submit_button("Record this decision")
    if not submitted:
        return
    if not actor:
        st.error("The service-layer rule applies here too: a state change needs a named human. Nothing was written.")
        return
    if not note.strip():
        st.error("A decision without a stated basis is not a decision. Add what you checked.")
        return
    unresolved = state == "still unresolved"
    status = "OPEN" if unresolved else ("CLOSED" if state.startswith("closed") else "REFRAMED")
    try:
        gap.unresolved = unresolved
        gap.status = status
        gap.requires_human_review = unresolved
        gap.notes = common.clip(f"{gap.notes + ' | ' if gap.notes else ''}{status} by {actor}: {note}", 2000)
        session.flush()
        project_svc.audit(session, project.id, "ui.gap_reviewed", "research_gap", gap.id,
                          before={"unresolved": not unresolved, "status": "OPEN" if not unresolved else status},
                          after={"unresolved": unresolved, "status": status},
                          note=common.clip(note, 500), actor=actor, actor_kind="USER")
        ok, cerr = common.commit(session)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Decision not written: {common.exception_text(exc)}")
        session.rollback()
        return
    if not ok:
        st.error(f"Decision not persisted: {cerr}")
        return
    st.success(f"{gap.code} → {status}, recorded by {actor}. "
               "Closing a gap here changes its recorded state; it does not verify anything about the literature.")


__all__ = ["render_gaps"]
