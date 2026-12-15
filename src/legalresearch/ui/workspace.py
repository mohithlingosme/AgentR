"""The 13-tab project workspace, in the order the specification names them."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common
from legalresearch.ui.tab_authorities import render_authorities
from legalresearch.ui.tab_cases import render_cases
from legalresearch.ui.tab_comparative import render_comparative
from legalresearch.ui.tab_evidence import render_evidence
from legalresearch.ui.tab_gaps import render_gaps
from legalresearch.ui.tab_journals import render_journals
from legalresearch.ui.tab_literature import render_literature
from legalresearch.ui.tab_manuscript import render_manuscript
from legalresearch.ui.tab_overview import render_overview
from legalresearch.ui.tab_publication import render_publication
from legalresearch.ui.tab_questions import render_questions
from legalresearch.ui.tab_review import render_review
from legalresearch.ui.tab_tasks import render_tasks

# Labels and order are fixed by the specification (section 12).
TABS: list[tuple[str, object]] = [
    ("Overview", render_overview),
    ("Research questions", render_questions),
    ("Task management", render_tasks),
    ("Academic literature", render_literature),
    ("Legal authorities", render_authorities),
    ("Case-law analysis", render_cases),
    ("Comparative research", render_comparative),
    ("Evidence ledger", render_evidence),
    # Tab 9 is the research-gap register. The originality/overlap assessment is a
    # pre-submission judgement and is rendered inside Publication (tab 13).
    ("Research-gap assessment", render_gaps),
    ("Manuscript", render_manuscript),
    ("Peer review", render_review),
    ("Journals", render_journals),
    ("Publication", render_publication),
]


def render_workspace(session, project) -> None:
    st.subheader(f"{project.code} · {project.title}")
    st.caption(
        "Machine output is never treated as verified. Anything that needs a human says so, and the "
        "reason a verification was refused is shown verbatim from the service layer."
    )
    tabs = st.tabs([label for label, _ in TABS])
    for (label, fn), tab in zip(TABS, tabs):
        with tab:
            with common.guard(label):
                fn(session, project)
