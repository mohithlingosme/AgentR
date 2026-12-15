"""The Zotero adapter, its service, and the two routes that expose it — all without a library.

Brief §3 asks for Zotero integration and §26 forbids claiming an integration works when it has not
been tested. Neither a Zotero account nor the desktop app exists in this environment, so what can be
proved here is proved, and the rest is written down rather than implied:

* a documented-shape item payload maps onto this platform's real enum vocabulary, arrives
  ``METADATA_ONLY`` and stays ``NOT_VERIFIED`` — saving an item is not verification;
* an unconfigured, keyless or offline adapter issues **zero** requests and writes zero rows;
* the library is never swept as a discovery source, so saved items cannot masquerade as findings;
* the Web API key travels only to the Web API, never to the desktop port and never into a response.

What these tests cannot show is that the live API's field names match the documented ones. The
module docstring in :mod:`legalresearch.providers.zotero` says so, and a first real import is
expected to be checked against the library it came from.
"""
from __future__ import annotations

import json

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.providers import http as http_module
from legalresearch.providers.base import SearchFilters, SearchRequest
from legalresearch.providers.http import ProviderUnavailable
from legalresearch.providers.registry import all_adapters, enabled_adapters, provider_status
from legalresearch.providers.zotero import DESKTOP_API, WEB_API, ZoteroAdapter
from legalresearch.services import discovery
from legalresearch.services import library as library_service


# --------------------------------------------------------------------- harness


class FakeGateway:
    """Replays a canned library page and records every call the adapter *would* have made."""

    def __init__(self, payload=None, error: Exception | None = None):
        self.payload = payload
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def get_json(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return self.payload

    def note_records(self, count: int) -> None:
        self.calls.append(("note_records", {"count": count}))


def settings(**over) -> Settings:
    base = dict(offline_mode=False, respect_robots_txt=False)
    base.update(over)
    return Settings(**base)


DESKTOP_ITEMS = f"{DESKTOP_API}/users/@me/items"

JOURNAL_ITEM = {
    "key": "MEERA01",
    "itemType": "journalArticle",
    "title": "Attribution of Liability for Autonomous AI Agents in Indian Digital Lending",
    "creators": [
        {"creatorType": "author", "firstName": "Meera", "lastName": "Krishnan"},
        {"creatorType": "editor", "firstName": "Rakesh", "lastName": "Desai"},
    ],
    "date": "2024-06-14",
    "publicationTitle": "National Law School Review",
    "volume": "11", "issue": "2", "pages": "45-78",
    "DOI": "10.1000/nlsr.2024.0011",
    "url": "https://example.org/nlsr/11-2",
    "abstractNote": "Examines who answers when an agent acts inside a lending chain.",
    "language": "en",
    "publisher": "NLS Press",
    "tags": [{"tag": "AI liability"}, {"tag": "digital lending"}],
    "extra": "Library catalog: NLS\nOriginal URL: https://example.org/nlsr/11-2",
    "meta": {"numChildren": 2, "uri": "https://api.zotero.org/users/999/items/MEERA01"},
}

#: Zotero also serves the flat form, so both shapes are covered.
CASE_ITEM = {
    "data": {
        "key": "CASE77",
        "itemType": "case",
        "title": "XYZ Finance Pvt Ltd v. Reserve Bank of India",
        "creators": [{"creatorType": "author", "name": "Delhi High Court"}],
        "date": "2023",
        "url": "https://example.org/judgments/xyz-finance",
        "abstractNote": "",
    },
    "meta": {"numChildren": 0},
}

UNTITLED_ITEM = {"data": {"key": "BLANK1", "itemType": "webpage", "url": "https://example.org"}}


def adapter(**over) -> ZoteroAdapter:
    base = dict(enable_zotero=True, zotero_library_id="@me", zotero_api_key="key-from-the-operator")
    base.update(over)
    return ZoteroAdapter(settings(**base))


# ------------------------------------------------------------------ the switches


def test_zotero_is_off_until_the_operator_switches_it_on():
    a = ZoteroAdapter(settings())
    assert a.is_enabled() is False
    assert "LRP_ENABLE_ZOTERO" in a.availability_note()

    gw = FakeGateway([])
    response = a.search(gw, SearchRequest(query="anything"))
    assert gw.calls == [], "a disabled adapter must not touch the network"
    assert response.status == "DISABLED" and response.records == []


def test_the_web_api_needs_a_key_and_a_library():
    switched = ZoteroAdapter(settings(enable_zotero=True))
    assert switched.is_enabled() is False
    assert "LRP_ZOTERO_LIBRARY_ID" in switched.availability_note()

    no_key = ZoteroAdapter(settings(enable_zotero=True, zotero_library_id="@me", zotero_api_key=""))
    assert no_key.is_enabled() is False
    assert "LRP_ZOTERO_API_KEY" in no_key.availability_note()

    both = ZoteroAdapter(settings(enable_zotero=True, zotero_library_id="@me", zotero_api_key="k"))
    assert both.is_enabled() is True


def test_the_desktop_transport_needs_no_key_but_does_need_the_app():
    a = ZoteroAdapter(settings(enable_zotero=True, zotero_library_id="@me",
                               zotero_base_url=DESKTOP_API, zotero_api_key=""))
    assert a.is_enabled() is True
    assert a.is_desktop is True
    assert "has to be running" in a.availability_note()
    assert a.headers() == {"Zotero-API-Version": "3"}, "no key is sent to a loopback port"


def test_offline_mode_leaves_the_library_untouched():
    a = ZoteroAdapter(settings(enable_zotero=True, zotero_library_id="@me",
                               zotero_api_key="k", offline_mode=True))
    assert a.is_enabled() is False
    assert "offline mode" in a.availability_note()
    gw = FakeGateway([JOURNAL_ITEM])
    assert a.search(gw, SearchRequest(query="x")).status == "DISABLED"
    assert gw.calls == []


@pytest.mark.parametrize("library,expected", [
    ("@me", f"{WEB_API}/users/@me/items"),
    ("9991234", f"{WEB_API}/users/9991234/items"),
    ("A1b2C3d4", f"{WEB_API}/groups/A1b2C3d4/items"),
])
def test_a_personal_library_and_a_group_library_are_addressed_differently(library, expected):
    a = ZoteroAdapter(settings(enable_zotero=True, zotero_library_id=library, zotero_api_key="k"))
    assert a.items_url() == expected


def test_the_key_reaches_the_web_api_and_nowhere_else():
    a = adapter()
    gw = FakeGateway([JOURNAL_ITEM])
    a.search(gw, SearchRequest(query=""))
    url, kwargs = gw.calls[0]
    assert url == f"{WEB_API}/users/@me/items"
    assert kwargs["headers"]["Zotero-API-Key"] == "key-from-the-operator"
    assert kwargs["cost_class"] is CostClass.LOCAL


def test_the_page_asked_for_is_the_page_requested():
    gw = FakeGateway([])
    adapter().search(gw, SearchRequest(query="digital lending",
                                       filters=SearchFilters(limit=4000)))
    params = gw.calls[0][1]["params"]
    assert params["format"] == "json"
    assert params["limit"] == 100, "a Zotero page holds 100 items at most; asking for more is a bug"
    assert params["q"] == "digital lending"


# ------------------------------------------------------------------- the mapping


def records_from(payload) -> list:
    response = adapter().search(FakeGateway(payload), SearchRequest(query=""))
    return response.records


def test_a_saved_journal_article_becomes_metadata_only():
    journal = records_from([JOURNAL_ITEM])[0]

    assert journal.provider == "zotero"
    assert journal.cost_class is CostClass.LOCAL
    assert journal.kind is SourceKind.SCHOLARLY_PUBLICATION
    assert journal.source_type is SourceType.ACADEMIC_ARTICLE
    assert journal.document_type == "journalArticle", "Zotero's own word is preserved"
    assert journal.doi == "10.1000/nlsr.2024.0011"
    assert journal.year == 2024
    assert journal.authors == ["Krishnan, Meera"], "editors and translators are not authors"
    assert journal.venue == "National Law School Review"
    assert journal.volume == "11" and journal.issue == "2" and journal.pages == "45-78"
    assert "AI liability" in journal.subject_area
    assert journal.external_ids == {"zotero_key": "MEERA01", "attachments": "2"}

    # The three claims this adapter refuses to make.
    assert journal.access is RetrievalAccess.METADATA_ONLY
    assert journal.fulltext_url == "", "attachments are child items and are not fetched here"
    assert journal.peer_reviewed is None, "a venue on a saved item is not proof of review"
    assert "not evidence" in journal.peer_review_basis


def test_an_item_that_names_no_venue_reports_review_as_false():
    case = records_from([CASE_ITEM])[0]
    assert case.kind is SourceKind.PRIMARY_LEGAL_AUTHORITY
    assert case.source_type is SourceType.JUDGMENT
    assert case.peer_reviewed is False
    assert case.year == 2023
    assert case.authors == ["Delhi High Court"], "an institutional creator keeps its single name"


def test_a_type_outside_this_taxonomy_is_not_silently_recategorised():
    thesis = records_from([{"data": {"key": "PHD9", "itemType": "thesis",
                                     "title": "Regulating Machine Creditors"}}])[0]
    assert thesis.source_type is SourceType.OTHER
    assert thesis.document_type == "thesis", "the mapping loses nothing Zotero itself said"


def test_an_untitled_item_is_dropped_and_the_count_says_so():
    a = adapter()
    response = a.search(FakeGateway([UNTITLED_ITEM, JOURNAL_ITEM]), SearchRequest(query=""))
    assert response.count == 1
    assert "1 item(s) had no usable title" in response.access_limitations


def test_an_unreadable_library_reports_instead_of_raising():
    response = adapter().search(
        FakeGateway(error=ProviderUnavailable("zotero", "connection refused")),
        SearchRequest(query=""))
    assert response.status == "UNAVAILABLE"
    assert response.records == []
    assert "connection refused" in response.error
    assert "nothing was imported" in response.access_limitations


def test_an_empty_library_is_empty_and_not_an_error():
    response = adapter().search(FakeGateway([]), SearchRequest(query=""))
    assert response.status == "EMPTY" and response.records == []


def test_the_status_service_leaks_no_key():
    row = library_service.zotero_status(
        settings(enable_zotero=True, zotero_library_id="@me", zotero_api_key="a-secret-value"))
    assert row["enabled"] is True and row["key_configured"] is True
    assert "a-secret-value" not in json.dumps(row)
    assert library_service.import_zotero.__doc__ is not None


# ---------------------------------------------------------------- the registry


def test_zotero_is_registered_as_a_local_non_discovery_provider():
    assert "zotero" in [a.id for a in all_adapters(settings())]
    row = next(r for r in provider_status(settings()) if r["id"] == "zotero")
    assert row["enabled"] is False, "off until the operator says otherwise"
    assert row["cost_class"] == CostClass.LOCAL.value
    assert "library_import" in row["capabilities"]


def test_enabled_adapters_honour_the_switch():
    assert "zotero" not in [a.id for a in enabled_adapters(settings())]
    assert "zotero" in [a.id for a in enabled_adapters(
        settings(enable_zotero=True, zotero_library_id="@me", zotero_api_key="k"))]


# ------------------------------------------------------- the app-level behaviour


@pytest.fixture
def env(tmp_path):
    """A fresh offline database — the state a new install boots into."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'zotero.db').as_posix()}")
    init_schema(engine, with_fts=False)
    s = Settings(
        data_dir=tmp_path / "data", database_path=tmp_path / "zotero.db",
        upload_dir=tmp_path / "data" / "uploads", cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out", export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True, allow_paid_apis=False, default_paid_api_budget_inr=0.0,
        respect_robots_txt=False,
    )
    s.ensure_dirs()
    app = create_app(settings=s)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as c:
            c.headers.update({"X-Actor": "Meera Krishnan"})
            yield c, s
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def client(env):
    return env[0]


@pytest.fixture
def app_settings(env):
    """The same object the routes receive through ``deps.settings_dep``."""
    return env[1]


@pytest.fixture
def project(client):
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Attribution for Agentic AI in Indian Digital Lending",
        "research_problem": "Who is answerable when an AI agent acts inside a lending chain?",
        "jurisdiction": "India", "code": "ZOT-1",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def library_counts() -> dict[str, int]:
    with session_scope() as db:
        return {
            "sources": db.query(models.ResearchSource).count(),
            "usage": db.query(models.ApiUsage).count(),
            "searches": db.query(models.SearchQueryLog).count(),
            "audits": db.query(models.AuditLog).count(),
        }


def enable_library(s: Settings) -> None:
    s.offline_mode = False
    s.enable_zotero = True
    s.zotero_base_url = DESKTOP_API
    s.zotero_library_id = "@me"
    s.zotero_api_key = ""


class _Page:
    """The minimum ``requests`` response surface the gateway touches."""

    status_code = 200
    url = DESKTOP_ITEMS

    def __init__(self, items):
        self.text = json.dumps(items)

    @property
    def content(self) -> bytes:
        return self.text.encode("utf-8")

    def close(self) -> None:
        pass


def test_the_status_route_answers_without_contacting_anything(client, project):
    body = client.get(f"{API_PREFIX}/projects/{project}/library/zotero").json()
    assert body["status"] == "ok"
    assert body["zotero"]["enabled"] is False
    assert body["zotero"]["endpoint"] == WEB_API
    assert body["network"]["allowed"] is False, "offline mode is on in this fixture"
    assert library_counts()["sources"] == 0 and library_counts()["usage"] == 0


def test_an_import_with_nothing_configured_writes_nothing(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/library/zotero/import",
                    json={"query": "liability", "limit": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] is False
    assert body["status"] in ("OFFLINE", "DISABLED"), body
    assert body["result"]["created"] == 0
    after = library_counts()
    assert (after["sources"], after["usage"], after["searches"]) == (0, 0, 0)


def test_an_unknown_field_in_the_body_is_refused_not_ignored(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/library/zotero/import",
                    json={"limit": 5, "write_back": True})
    assert r.status_code == 422, r.text


def test_a_configured_library_imports_as_unverified_metadata(client, project, app_settings,
                                                             monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(http_module.requests, "get",
                        lambda url, **kw: sent.append(
                            {"url": url, "headers": kw.get("headers") or {}}) or _Page(
                            [JOURNAL_ITEM, CASE_ITEM]))
    enable_library(app_settings)

    r = client.post(f"{API_PREFIX}/projects/{project}/library/zotero/import", json={"limit": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] is True, body
    assert body["result"]["created"] == 2
    assert len(sent) == 1 and sent[0]["url"].startswith(DESKTOP_API)
    assert "Zotero-API-Key" not in sent[0]["headers"], "the loopback transport gets no key"

    with session_scope() as db:
        rows = db.query(models.ResearchSource).filter(
            models.ResearchSource.provider == "zotero").all()
        assert len(rows) == 2
        assert {str(r.verification_status) for r in rows} == {"NOT_VERIFIED"}
        assert {r.fulltext_url for r in rows} == {""}
        usage = db.query(models.ApiUsage).filter(models.ApiUsage.provider == "zotero").all()
        assert usage and all(u.cost_inr == 0.0 for u in usage)
        assert db.query(models.SearchQueryLog).filter(
            models.SearchQueryLog.provider == "zotero").count() == 1
        assert {"library.zotero_imported", "api.zotero_import"} <= {
            a.action for a in db.query(models.AuditLog).all()}


def test_a_project_with_network_disabled_is_not_read_through(client, project, app_settings,
                                                             monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(http_module.requests, "get",
                        lambda url, **kw: sent.append(url) or _Page([JOURNAL_ITEM]))
    enable_library(app_settings)
    with session_scope() as db:
        db.query(models.ResearchProject).filter(
            models.ResearchProject.code == project).update({"allow_network": False})

    body = client.post(f"{API_PREFIX}/projects/{project}/library/zotero/import",
                       json={}).json()
    assert body["status"] == "OFFLINE" and body["imported"] is False
    assert sent == [] and library_counts()["sources"] == 0


def test_discovery_never_counts_the_researchers_own_shelf_as_findings(client, project,
                                                                      app_settings, monkeypatch):
    """:func:`services.discovery.run_discovery` drops Zotero even when it is enabled."""
    sent: list[str] = []
    monkeypatch.setattr(http_module.requests, "get",
                        lambda url, **kw: sent.append(url) or _Page([JOURNAL_ITEM]))
    enable_library(app_settings)
    assert "zotero" in [a.id for a in enabled_adapters(app_settings)], \
        "the exclusion below only means something if it would otherwise run"

    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter(
            models.ResearchProject.code == project).first().id
        report = discovery.run_discovery(
            db, pid, specs=[discovery.QuerySpec(label="Q1", query="digital lending",
                                                providers=("zotero",))],
            provider_ids=("zotero",))
    assert report["status"] == "NO_PROVIDERS"
    assert report["new"] == 0
    assert sent == [] and library_counts()["sources"] == 0
