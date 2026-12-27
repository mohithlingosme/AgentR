"""Rendering tests for the Streamlit UI, with no browser.

`streamlit.testing.v1.AppTest` runs the real script in-process against a temp SQLite
database holding the sample dataset (which the seeder labels as sample data everywhere).
Two things are asserted for every view: it completes without raising, and it produces
output. `common.guard` swallows exceptions into an st.error box, so "no exception" is
checked by looking for that box's wording rather than by `AppTest.exception` alone.
"""
from __future__ import annotations

import importlib
import os
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"
APP_PATH = SRC / "legalresearch" / "ui" / "app.py"

# The specification's section 12 list, in order.
SPEC_TABS = [
    "Overview",
    "Research questions",
    "Task management",
    "Academic literature",
    "Legal authorities",
    "Case-law analysis",
    "Comparative research",
    "Evidence ledger",
    "Research-gap assessment",
    "Manuscript",
    "Peer review",
    "Journals",
    "Publication",
]

GUARD_ERROR = "could not be displayed"
TRANSMISSION_LABELS = re.compile(r"(?i)\b(send|transmit|email|notify editor|pay apc|pay fee|submit to journal"
                                 r"|submit now|upload to journal)\b")


# --------------------------------------------------------------------------- fixture


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    """A temp database holding the sample dataset, with the UI pointed at it."""
    root = tmp_path_factory.mktemp("legalresearch_ui")
    saved = {k: os.environ.get(k) for k in ("LRP_DATABASE_PATH", "LRP_UPLOAD_DIR", "LRP_EXPORT_DIR",
                                            "LRP_OUTPUT_DIR", "LRP_DATA_DIR", "LRP_LLM_BACKEND",
                                            "LRP_OFFLINE_MODE")}
    os.environ["LRP_DATABASE_PATH"] = str(root / "legalresearch_ui.sqlite3")
    os.environ["LRP_UPLOAD_DIR"] = str(root / "uploads")
    os.environ["LRP_EXPORT_DIR"] = str(root / "exports")
    os.environ["LRP_OUTPUT_DIR"] = str(root / "outputs")
    os.environ["LRP_DATA_DIR"] = str(root)
    os.environ["LRP_LLM_BACKEND"] = "none"
    os.environ["LRP_OFFLINE_MODE"] = "true"

    from legalresearch.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    settings.ensure_dirs()

    from legalresearch.db.base import init_schema, set_engine_for_url
    from legalresearch.samples.seed import seed

    engine = set_engine_for_url(settings.database_url)
    schema = init_schema(engine)
    assert schema["table_count"] > 10, schema
    summary = seed(engine=engine, verbose=False, plan=True)
    project_id = summary["project"]["id"] if "id" in summary["project"] else None
    if project_id is None:  # pragma: no cover - the seeder reports the row it wrote
        from legalresearch.db.base import get_session_factory
        from legalresearch.services import projects as project_svc
        with get_session_factory()() as db:
            project_id = project_svc.list_projects(db, limit=1)[0].id

    yield {"root": root, "settings": settings, "project_id": project_id, "summary": summary}

    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    from legalresearch.db.base import dispose_engine

    dispose_engine()
    get_settings.cache_clear()


def _app(page: str | None = None):
    """Run app.py headlessly, optionally switching to a named view."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP_PATH), default_timeout=180)
    at.run()
    if page:
        radios = list(at.sidebar.radio)
        assert radios, "the sidebar exposes no view selector"
        radios[0].set_value(page)
        at.run()
    return at


def _assert_rendered(at, *, minimum_elements: int = 5) -> None:
    assert not at.exception, f"the script raised: {[getattr(e, 'value', e) for e in at.exception]}"
    failures = [e.value for e in at.error if GUARD_ERROR in str(e.value)]
    assert not failures, "a view failed inside common.guard: " + " || ".join(failures)
    count = _rendered_count(at)
    assert count >= minimum_elements, f"view produced only {count} element(s)"


#: Element types ``AppTest`` exposes as a list. Counted rather than inspecting
#: ``main.children``, whose entries are node ids: a workspace built out of ``st.tabs`` has three
#: top-level blocks and several hundred elements inside them, and measuring the blocks made a
#: fully rendered page look empty.
_ELEMENT_KINDS = (
    "markdown", "caption", "text", "metric", "button", "dataframe", "table", "error", "info",
    "warning", "success", "expander", "tabs", "checkbox", "radio", "selectbox", "text_input",
    "number_input", "text_area", "date_input", "progress", "code", "json", "divider",
    "subheader", "header", "title", "file_uploader", "select_slider", "slider", "toggle",
)


def _rendered_count(at, root=None) -> int:
    area = root if root is not None else at.main
    total = 0
    for kind in _ELEMENT_KINDS:
        try:
            total += len(getattr(area, kind))
        except Exception:  # pragma: no cover - a type this Streamlit build does not expose
            continue
    return total


# --------------------------------------------------------------------------- wiring


def test_missing_modules_now_exist_and_are_imported():
    assert (SRC / "legalresearch" / "ui" / "documents.py").is_file()
    assert (SRC / "legalresearch" / "ui" / "tab_publication.py").is_file()
    app_source = APP_PATH.read_text(encoding="utf-8")
    workspace_source = (SRC / "legalresearch" / "ui" / "workspace.py").read_text(encoding="utf-8")
    assert "from legalresearch.ui.documents import render_documents" in app_source
    assert "from legalresearch.ui.tab_publication import render_publication" in workspace_source
    documents = importlib.import_module("legalresearch.ui.documents")
    publication = importlib.import_module("legalresearch.ui.tab_publication")
    assert callable(documents.render_documents) and callable(publication.render_publication)


def test_tab_list_matches_the_specification_exactly():
    workspace = importlib.import_module("legalresearch.ui.workspace")
    assert len(workspace.TABS) == 13
    assert [label for label, _ in workspace.TABS] == SPEC_TABS


def test_gap_tab_is_the_register_and_originality_lives_under_publication():
    workspace = importlib.import_module("legalresearch.ui.workspace")
    gaps = importlib.import_module("legalresearch.ui.tab_gaps")
    originality = importlib.import_module("legalresearch.ui.tab_originality")
    publication = importlib.import_module("legalresearch.ui.tab_publication")
    assert workspace.TABS[8][0] == "Research-gap assessment"
    assert workspace.TABS[8][1] is gaps.render_gaps
    assert workspace.TABS[9][1] is publication.render_publication or workspace.TABS[9][0] == "Manuscript"
    # The originality view is kept, and it is wired to the tab its content belongs to.
    assert publication.render_originality is originality.render_originality
    assert not any(fn is originality.render_originality for _, fn in workspace.TABS)


def test_upload_types_are_the_documented_formats():
    documents = importlib.import_module("legalresearch.ui.documents")
    assert set(documents._uploader_types()) == {"pdf", "docx", "txt", "csv", "ris", "bib"}


# --------------------------------------------------------------------------- pages


def test_dashboard_page_renders_the_specified_metrics(seeded):
    at = _app()
    _assert_rendered(at, minimum_elements=15)
    labels = {str(m.label) for m in at.metric}
    required = {"Active projects", "Literature collected", "Verified legal authorities", "Completed tasks",
                "Pending approvals", "Outstanding gaps", "Current stage", "Current spending",
                "Remaining budget", "Publication readiness"}
    assert required <= labels, f"missing metrics: {sorted(required - labels)}"
    text = " ".join(str(getattr(e, "value", "")) for e in at.main.markdown)
    assert "Budget" in text and "Paid APIs" in text, "the standing status banner is missing"


def test_workspace_page_renders_all_thirteen_tabs(seeded):
    at = _app("Project workspace")
    _assert_rendered(at, minimum_elements=40)
    assert [str(t.label) for t in at.tabs] == SPEC_TABS


def test_document_management_page_renders(seeded):
    at = _app("Document management")
    _assert_rendered(at, minimum_elements=15)
    captions = " ".join(str(getattr(c, "value", "")) for c in at.main.caption)
    assert ".pdf" in captions and ".bib" in captions, "the accepted formats are not stated"
    assert "confidential" in captions.lower(), "the default-deny confidentiality state is not stated"


# --------------------------------------------------------------------------- per-tab


def _render_one(fn, project_id: int) -> None:
    import streamlit as st

    from legalresearch.services import projects as project_svc
    from legalresearch.ui import common

    session = common.open_session()
    try:
        project = project_svc.get_project(session, project_id)
        st.title(f"drive {getattr(fn, '__name__', fn)}")
        fn(session, project)
    finally:
        # The suite drives sixteen views against one module-scoped engine. Without this the
        # connections pile up and the pool answers "limit of size 5 overflow 10 reached", which
        # looks like a broken view but is a leaked handle.
        common.release_session(session)


@pytest.mark.parametrize("name", [
    "legalresearch.ui.tab_overview", "legalresearch.ui.tab_questions", "legalresearch.ui.tab_tasks",
    "legalresearch.ui.tab_literature", "legalresearch.ui.tab_authorities", "legalresearch.ui.tab_cases",
    "legalresearch.ui.tab_comparative", "legalresearch.ui.tab_evidence", "legalresearch.ui.tab_gaps",
    "legalresearch.ui.tab_manuscript", "legalresearch.ui.tab_review", "legalresearch.ui.tab_journals",
    "legalresearch.ui.tab_publication", "legalresearch.ui.tab_originality", "legalresearch.ui.documents",
    "legalresearch.ui.dashboard",
])
def test_each_view_renders_standalone_with_seeded_data(seeded, name):
    from streamlit.testing.v1 import AppTest

    module = importlib.import_module(name)
    fn = getattr(module, [n for n in ("render_" + name.rsplit(".", 1)[1].replace("tab_", ""),
                                      "render_documents", "render_dashboard")
                          if hasattr(module, n)][0])
    at = AppTest.from_function(_render_one, args=(fn, seeded["project_id"]), default_timeout=180)
    at.run()
    _assert_rendered(at, minimum_elements=3)


# --------------------------------------------------------------------------- honesty


def test_publication_view_offers_no_transmission_action(seeded):
    at = _app("Project workspace")
    _assert_rendered(at)
    labels = [str(getattr(b, "label", "")) for b in at.button]
    labels += [str(getattr(s, "label", "")) for s in at.main.get("form_submit_button")]
    offending = [label for label in labels if TRANSMISSION_LABELS.search(label)]
    assert not offending, f"the UI offers a transmission action: {offending}"
    assert labels, "no buttons at all were rendered, so this test proved nothing"

    # The standing disclaimer is a caption under the banner, so the check has to read captions too;
    # scanning only markdown made a page that states the disclaimer look like one that omits it.
    text = " ".join(str(getattr(e, "value", "")) for e in
                    list(at.main.markdown) + list(at.main.caption) + list(at.main.error) + list(at.main.info))
    assert "Nothing has been transmitted" in text
    assert "no originality certificate" in text.lower() or "no certificate of originality" in text.lower()
    assert "not a finished manuscript" in text.lower(), "the standing disclaimer is absent"


def test_no_view_presents_machine_output_as_verified(seeded):
    """Every verification control in the workspace has to name a human."""
    at = _app("Project workspace")
    _assert_rendered(at)
    inputs = [str(getattr(i, "label", "")) for i in at.text_input]
    actor_inputs = [label for label in inputs if "name" in label.lower()]
    assert actor_inputs, "the workspace renders decision controls with no named-actor field"
    assert len(actor_inputs) >= len(at.button) // 4, (
        f"suspiciously few actor fields ({len(actor_inputs)}) for {len(at.button)} controls")


def test_seeded_data_is_labelled_as_sample(seeded):
    at = _app("Project workspace")
    _assert_rendered(at)
    text = " ".join(str(getattr(e, "value", ""))
                    for e in list(at.main.markdown) + list(at.main.caption))
    assert "sample" in text.lower(), "sample rows are surfaced without saying they are sample data"


def _drive_originality(project_id: int) -> None:
    """Run the real assessment, persist it, then render the view that has to report it."""
    import streamlit as st

    from legalresearch.originality import engine as orig_engine
    from legalresearch.services import projects as project_svc
    from legalresearch.ui import common, tab_originality

    session = common.open_session()
    try:
        project = project_svc.get_project(session, project_id)
        orig_engine.assess(session, project_id, persist=True)
        ok, err = common.commit(session)
        assert ok, err
        st.title("drive originality")
        tab_originality.render_originality(session, project)
    finally:
        common.release_session(session)


def test_originality_view_shows_the_gap_outcome_beside_the_finding(seeded):
    """LRAI-PRD-007 TASK-04, display half.

    Corpus proximity and a surviving gap claim are two different judgements, so the tab has to show
    two words. A reader who only sees "Strongly Differentiated" would take it for the gap being
    supported, which is the confusion the whole classification exists to prevent.
    """
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(_drive_originality, args=(seeded["project_id"],), default_timeout=180)
    at.run()
    _assert_rendered(at, minimum_elements=10)
    text = " ".join(str(getattr(e, "value", ""))
                    for e in list(at.main.markdown) + list(at.main.caption) + list(at.main.success))
    assert "Gap outcome:" in text, "the tab reports only the overlap grade"
    assert "Provisional until" in text, (
        "the outcome is shown without saying a named human still has to settle it (TASK-05)")


def test_redaction_masks_credential_shaped_keys():
    common = importlib.import_module("legalresearch.ui.common")
    payload = {"OPENAI_API_KEY": "sk-secret", "model": "gpt", "nested": [{"token": "t"}, {"author": "a"}]}
    out = common.redact(payload)
    assert out["OPENAI_API_KEY"] == "***redacted***"
    assert out["nested"][0]["token"] == "***redacted***"
    assert out["model"] == "gpt" and out["nested"][1]["author"] == "a"
    assert "sk-secret" not in str(out)
