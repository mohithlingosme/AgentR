"""LexResearch AI — legal research dashboard (Streamlit entry point).

Run with:  PYTHONPATH=src streamlit run src/legalresearch/ui/app.py

The UI never calls a network provider on its own. Retrieval happens only inside a
pipeline run that the operator starts from the Task management tab.
"""
from __future__ import annotations

from datetime import datetime

import streamlit as st

from legalresearch.ui import common
from legalresearch.ui.dashboard import render_dashboard
from legalresearch.ui.documents import render_documents
from legalresearch.ui.workspace import render_workspace

PAGES = ["Dashboard", "Project workspace", "Document management"]


def _new_project_form(session):
    from legalresearch.services import projects as project_svc

    with st.sidebar.expander("New project", expanded=False):
        title = st.text_input("Title", key="np_title", value="")
        problem = st.text_area("Research problem", key="np_problem", height=80, value="")
        jurisdiction = st.text_input("Primary jurisdiction", key="np_jur", value=common.settings().default_jurisdiction)
        comparators = st.text_input("Comparators (comma separated)", key="np_comp", value="")
        keywords = st.text_input("Keywords (comma separated)", key="np_kw", value="")
        budget = st.number_input("Budget ceiling", min_value=0.0, value=float(common.settings().default_project_budget_inr),
                                 step=10.0, key="np_budget", help="In the project currency (INR).")
        if st.button("Create project", key="np_create", disabled=not title.strip()):
            try:
                project = project_svc.create_project(
                    session,
                    title=title.strip(),
                    research_problem=problem.strip(),
                    jurisdiction=jurisdiction.strip() or "India",
                    comparators=[c.strip() for c in comparators.split(",") if c.strip()],
                    keywords=[k.strip() for k in keywords.split(",") if k.strip()],
                    budget_inr=float(budget),
                )
                ok, err = common.commit(session)
                if not ok:
                    st.error(f"Project was drafted but not persisted: {err}")
                    return
                st.session_state[common.PROJECT_KEY] = project.id
                st.success(f"Created {project.code}.")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not create project: {common.exception_text(exc)}")
                try:
                    session.rollback()
                except Exception:
                    pass


def render_page() -> None:
    st.set_page_config(page_title="LexResearch AI", layout="wide", initial_sidebar_state="expanded")

    common.ensure_schema()
    session = common.open_session()

    with st.sidebar:
        st.header("LexResearch AI")
        st.caption(f"{datetime.now():%Y-%m-%d %H:%M} · environment `{common.settings().environment}`")
        project = common.select_project(session)
        page = st.radio("View", PAGES, key="ui_page")
        _new_project_form(session)
        s = common.settings()
        st.caption(f"Database: `{s.database_path}`")
        st.caption(f"Uploads: `{s.upload_dir}`")
        st.caption(f"Exports: `{s.export_dir}`")
        st.caption(f"Budget ceiling (new projects): INR {s.default_project_budget_inr:g}; paid-API ceiling INR {s.default_paid_api_budget_inr:g}")
        if st.button("Re-open database", key="ui_reconnect", help="Close the session and read settings again."):
            common.close_session()
            st.session_state.pop(common.SCHEMA_KEY, None)
            st.rerun()

    st.title("LexResearch AI legal research workspace")
    with st.container(border=True):
        common.status_banner(session, project)

    if page == "Dashboard":
        with common.guard("Dashboard"):
            render_dashboard(session, project)
    elif page == "Document management":
        with common.guard("Document management"):
            render_documents(session, project)
    else:
        if project is None:
            common.empty_state(
                "No project selected",
                "The 13-tab workspace needs a project. Create one in the sidebar; nothing else in this app invents data.",
                "Sidebar ‣ New project ‣ Create project.",
                "Existing seeded projects appear in the 'Active project' selector.",
            )
            return
        with common.guard("Project workspace"):
            render_workspace(session, project)


def main() -> None:
    """Draw the page, then give the pooled database connection back.

    Streamlit reruns this script on every widget interaction. Holding the connection between runs
    is what starves the pool — "QueuePool limit of size 5 overflow 10 reached" — which shows up as
    a page whose project selector has quietly gone empty. ``release_session`` returns the connection
    and keeps the cached Session object, so the next run costs nothing extra.
    """
    try:
        render_page()
    finally:
        common.release_session()


main()
