"""Tab 4 - Academic literature: library, screening, dedup review, themes, citation graph."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common


def render_literature(session, project) -> None:
    from legalresearch.services import ingest

    stats, err = common.attempt("library_stats", ingest.library_stats, session, project.id, default={})
    st.markdown("### Library")
    if err:
        st.error(f"Library statistics unavailable: {err}")
    elif stats:
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("Sources", stats.get("sources", 0))
        c2.metric("Papers", stats.get("papers", 0))
        c3.metric("Screened", stats.get("screened", 0))
        c4.metric("Full text extracted", stats.get("full_text_extracted", 0))
        c5.metric("Open access", stats.get("open_access", 0))
        c6.metric("Verified sources", stats.get("verified_sources", 0))
        by_kind = stats.get("by_kind") or {}
        if by_kind:
            st.caption("Sources by class: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_kind.items())))

    _papers_table(session, project)
    _screening_block(session, project)
    _dedup_block(session, project)
    _themes_block(session, project)
    _network_block(session, project)


def _papers_table(session, project) -> None:
    from sqlalchemy import select

    from legalresearch.db import models

    st.markdown("### Records and screening state")
    try:
        pairs = session.execute(
            select(models.AcademicPaper, models.ResearchSource)
            .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
            .where(models.AcademicPaper.project_id == project.id)
            .order_by(models.ResearchSource.code)
        ).all()
    except Exception as exc:  # noqa: BLE001
        st.error(f"Papers could not be read: {common.exception_text(exc)}")
        return
    if not pairs:
        common.empty_state(
            "No scholarly records in the library.",
            "Nothing has been ingested for this project: no retrieval run, and no uploaded reference list.",
            "Run the discovery steps from Task management, or upload a RIS/BibTeX/CSV list under Document management.",
        )
        return
    rows = []
    for paper, source in pairs:
        rows.append({
            "code": source.code,
            "title": common.clip(source.title, 110),
            "year": source.year,
            "venue": common.clip(source.venue, 45),
            "kind": str(source.kind),
            "access": str(source.access),
            "full_text": source.full_text_status,
            "peer_reviewed": common.cell(source.peer_reviewed),
            "screening": paper.screening_decision or paper.screening_status,
            "relevance": round(float(source.relevance_score or 0.0), 3),
            "methodology": str(paper.methodology or ""),
            "extraction": paper.extraction_status,
            "originality": paper.originality_status,
            "included": common.cell(paper.included_in_review),
            "verification": str(source.verification_status),
            "sample_data": common.cell(paper.is_sample_data),
            "doi": source.doi,
        })
    decisions = sorted({r["screening"] for r in rows})
    picks = st.multiselect("Screening decision", decisions, default=decisions, key="lit_decision_filter")
    shown = [r for r in rows if r["screening"] in picks]
    common.show_table(shown, ["code", "title", "year", "venue", "kind", "access", "full_text", "peer_reviewed",
                              "screening", "relevance", "methodology", "extraction", "originality", "included",
                              "verification", "sample_data", "doi"])
    common.download_csv(rows, ["code", "title", "year", "venue", "kind", "access", "full_text", "peer_reviewed",
                               "screening", "relevance", "methodology", "doi"],
                        f"library_project_{project.id}.csv", "Download library (CSV)")
    if any(r["sample_data"] == "yes" for r in rows):
        st.caption("Records flagged `sample_data` were seeded as examples, not retrieved for this project. "
                   "They must not be cited as evidence.")

    for paper, source in pairs[:40]:
        with st.expander(f"{source.code} · {common.clip(source.title, 80)}", expanded=False):
            common.kv_table([
                ("Authors", source.authors or []),
                ("Identifiers", ", ".join(filter(None, [
                    f"openalex:{paper.openalex_id}" if paper.openalex_id else "",
                    f"crossref:{paper.crossref_id}" if paper.crossref_id else "",
                    f"sem:{paper.sem_scholar_id}" if paper.sem_scholar_id else "",
                    f"doaj:{paper.doaj_article_id}" if paper.doaj_article_id else "",
                    f"arxiv:{paper.arxiv_id}" if paper.arxiv_id else "",
                    f"ssrn:{paper.ssrn_id}" if paper.ssrn_id else ""])) or "—"),
                ("Volume / issue / pages", f"{paper.volume} {paper.issue} {paper.first_page}-{paper.last_page}"),
                ("Document type", paper.document_type),
                ("Research question (as recorded)", common.clip(paper.research_question, 400) or "—"),
                ("Methodology", f"{paper.methodology} — {common.clip(paper.methodology_note, 200)}"),
                ("Main arguments", paper.main_arguments or []),
                ("Findings", common.clip(paper.findings, 500) or "—"),
                ("Legal authorities cited (by the paper)", paper.legal_authorities_cited or []),
                ("Limitations", common.clip(paper.limitations, 300) or "—"),
                ("Stated research gap", common.clip(paper.research_gap_stated, 300) or "—"),
                ("Screening reason", common.clip(paper.screening_reason, 300) or "—"),
                ("Relevance rationale", common.clip(paper.relevance_rationale, 200) or "—"),
                ("Overlap notes", common.clip(paper.overlap_notes, 300) or "—"),
                ("Analysis provenance", paper.analysis_provenance or {}),
                ("Extracted by", paper.extracted_by or "—"),
                ("Provider", source.provider),
                ("URL", source.landing_url or source.url or "—"),
            ])
            st.caption("Fields marked by `analysis_provenance` are machine inference, not the author's words. "
                       "The paper's own stated gap is quoted separately from any inferred gap above.")


def _screening_block(session, project) -> None:
    from legalresearch.literature.screening import ScreeningCriteria, run_screening

    st.markdown("### Screening")
    with st.form("screening_form"):
        c1, c2, c3 = st.columns(3)
        year_from = c1.number_input("Year from", min_value=1900, max_value=2100, value=2015, step=1, key="scr_from")
        min_score = c2.slider("Minimum inclusion score", 0.0, 1.0, 0.35, 0.05, key="scr_min")
        only_un = c3.checkbox("Only unscreened records", value=False, key="scr_unscreened")
        include_terms = st.text_input("Include terms (comma separated)", key="scr_include")
        exclude_terms = st.text_input("Exclude terms (comma separated)", key="scr_exclude")
        jurisdictions = st.text_input("Jurisdictions of interest", value=project.jurisdiction or "India", key="scr_jur")
        run = st.form_submit_button("Run screening", help="Calls literature.screening.run_screening.")
    if run:
        criteria = ScreeningCriteria(
            include_terms=[t.strip() for t in include_terms.split(",") if t.strip()],
            exclude_terms=[t.strip() for t in exclude_terms.split(",") if t.strip()],
            year_from=int(year_from) or None,
            jurisdictions_of_interest=[j.strip() for j in jurisdictions.split(",") if j.strip()],
            min_score=float(min_score),
        )
        result, err = common.attempt("run_screening", run_screening, session, project.id, criteria,
                                    only_unscreened=bool(only_un), default=None)
        if err:
            st.error(f"Screening failed: {err}")
            session.rollback()
        else:
            ok, cerr = common.commit(session)
            if not ok:
                st.error(f"Screening ran but was not saved: {cerr}")
            else:
                counts = result.get("counts") or {}
                st.success(f"Screened {result.get('screened')} records · "
                           + " · ".join(f"{k}: {v}" for k, v in counts.items()))
                st.caption(f"Focus terms used (derived from the project and its questions): "
                           f"{', '.join(result.get('focus_terms') or []) or 'none'} · min_score {result.get('min_score')}")
                st.rerun()


def _dedup_block(session, project) -> None:
    from legalresearch.literature.screening import merge_duplicates, possible_duplicates

    st.markdown("### Possible duplicates (human decision only)")
    threshold = st.slider("Title similarity threshold", 0.60, 1.00, 0.86, 0.02, key="dedup_threshold",
                          help="Passed to screening.possible_duplicates.")
    pairs, err = common.attempt("possible_duplicates", possible_duplicates, session, project.id,
                                threshold=float(threshold), default=[])
    if err:
        st.error(f"Duplicates could not be checked: {err}")
        return
    if not pairs:
        st.caption("No near-duplicate pairs at this threshold.")
        return
    common.show_table([{"reason": p["reason"], "keep?": p["a"], "merge?": p["b"], "similarity": p["similarity"],
                        "title_a": common.clip(p["title_a"], 70), "title_b": common.clip(p["title_b"], 70)} for p in pairs],
                      ["reason", "keep?", "merge?", "similarity", "title_a", "title_b"])
    st.warning("Duplicates are never merged automatically. Merging re-points evidence, citations and documents, "
               "so it needs your two codes and your name.")
    with st.form("dedup_merge"):
        c1, c2 = st.columns(2)
        keep = c1.text_input("Source code to keep", key="dedup_keep", placeholder="SRC-0003")
        drop = c2.text_input("Source code to merge away", key="dedup_drop", placeholder="SRC-0011")
        actor = common.human_actor("dedup", "Your name")
        go = st.form_submit_button("Merge these two records")
    if go:
        if not actor:
            st.error("Merging requires a named human.")
        else:
            result, err2 = common.attempt("merge_duplicates", merge_duplicates, session, project.id,
                                          keep.strip(), drop.strip(), actor=actor, default=None)
            if err2:
                st.error(f"Merge refused by the service: {err2}")
                session.rollback()
            else:
                ok, cerr = common.commit(session)
                (st.success if ok else st.error)(f"Merged: {result}" if ok else cerr)
                if ok:
                    st.rerun()


def _themes_block(session, project) -> None:
    from sqlalchemy import select

    from legalresearch.db import models
    from legalresearch.literature import synthesis

    st.markdown("### Themes and synthesis")
    themes = common.read_rows(session, models.LiteratureTheme, project.id, order="code", limit=100)
    if not themes:
        st.caption("No theme taxonomy exists: the taxonomy step has not run.")
    else:
        counts = {}
        try:
            for paper in session.scalars(select(models.AcademicPaper)
                                         .where(models.AcademicPaper.project_id == project.id)):
                for th in (paper.themes or []):
                    counts[th.code] = counts.get(th.code, 0) + 1
        except Exception:  # noqa: BLE001
            pass
        common.show_table([{"code": t.code, "name": t.name, "papers": counts.get(t.code, ""),
                            "keywords": t.keywords or [], "synthesis": common.clip(t.synthesis, 120),
                            "gap_notes": common.clip(t.gap_notes, 120), "sample": common.cell(t.is_sample_data)}
                           for t in themes], ["code", "name", "papers", "keywords", "synthesis", "gap_notes", "sample"])

    summary, err = common.attempt("synthesize", synthesis.synthesize, session, project.id, default=None)
    if err:
        st.error(f"Synthesis could not be computed: {err}")
        return
    if not summary:
        st.caption("Synthesis returned nothing.")
        return
    c1, c2 = st.columns(2)
    c1.metric("Records considered", summary.get("total_records", 0))
    c2.metric("Included after screening", summary.get("included", 0))
    with st.expander("Synthesis skeleton (recomputed from the library now)", expanded=False):
        common.json_block(summary, collapsed=False, label="synthesize() output")
        try:
            md = synthesis.synthesis_markdown(summary)
            st.download_button("Download synthesis skeleton (markdown)", data=md.encode("utf-8"),
                               file_name=f"synthesis_project_{project.id}.md", mime="text/markdown",
                               key="dl_synthesis")
        except Exception as exc:  # noqa: BLE001
            st.error(f"synthesis_markdown failed: {common.exception_text(exc)}")
    gaps = summary.get("coverage_gaps") or []
    if gaps:
        st.markdown("**Coverage gaps the synthesis reports**")
        common.show_table(gaps if isinstance(gaps[0], dict) else [{"gap": g} for g in gaps])
    meth = summary.get("methodology_coverage") or {}
    if meth:
        st.caption("Methodology coverage: " + ", ".join(f"{k}: {v}" for k, v in sorted(meth.items())))


def _network_block(session, project) -> None:
    from legalresearch.graph import citations

    st.markdown("### Citation network (from captured reference lists)")
    snap, err = common.attempt("graph.analyse", citations.analyse, session, project.id, top_n=10, default=None)
    if err:
        st.error(f"The citation graph could not be analysed: {err}")
        return
    if snap is None:
        return
    data = snap.as_dict() if hasattr(snap, "as_dict") else dict(snap)
    if not data.get("nodes"):
        st.caption("No citation edges yet: the harvest step has not linked any references between records. "
                   "This is an empty graph, not a broken one.")
        return
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Nodes", data.get("nodes", 0))
    c2.metric("Edges", data.get("edges", 0))
    c3.metric("Resolved edges", data.get("resolved_edges", 0))
    c4.metric("Unresolved references", data.get("unresolved_references", 0))
    c5.metric("Isolated records", len(data.get("isolated") or []))

    def _as_rows(value):
        if not isinstance(value, list):
            return []
        if value and not isinstance(value[0], dict):
            return [{"item": v} for v in value]
        return value

    for key, label in (("foundational", "Foundational works"), ("most_cited_local", "Most cited inside the library"),
                       ("bridges", "Bridge works"), ("clusters", "Clusters")):
        rows = _as_rows(data.get(key))
        if rows:
            with st.expander(f"{label} ({len(rows)})", expanded=False):
                common.show_table(rows)
    notes = data.get("notes") or []
    if notes:
        st.caption("Notes from the graph module: " + "; ".join(str(n) for n in notes))
    targets, terr = common.attempt("suggest_retrieval_targets", citations.suggest_retrieval_targets, session,
                                   project.id, limit=20, default=[])
    if terr:
        st.error(f"Retrieval suggestions unavailable: {terr}")
    elif targets:
        with st.expander("Records the graph suggests retrieving in full", expanded=False):
            common.show_table(_as_rows(targets))
            st.caption("These are suggestions only. Retrieval happens inside a pipeline run, never from this page.")
