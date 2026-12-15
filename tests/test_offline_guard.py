"""Offline mode as a switch that actually stops traffic (brief §16, §26).

``LRP_OFFLINE_MODE`` is the one setting a researcher relies on to mean *nothing leaves this
machine*. Three separate layers could each be the place that promise breaks, so each is tested
where it is enforced rather than assumed:

* ``config.activate_settings`` — the app's own settings object has to be the one the provider,
  cost and model layers read. Without it, an app built with ``offline_mode=True`` still obeys the
  environment, and a test or a CLI that passes its own object silently gets a different policy;
* ``HttpGateway.get`` — the choke point for every adapter. A forgotten ``is_enabled()`` check must
  not become an outbound request, and the refused attempt has to appear in ``api_usage``;
* ``LLMGateway._gate`` — a model endpoint is a network call too, and the cost controller only
  refuses it when there is a project to charge.

Nothing here touches the network: ``requests.get``/``requests.post`` are replaced with recorders, so
a regression would raise ``AssertionError`` inside the test instead of opening a socket.
"""
from __future__ import annotations

import pytest
import requests
from fastapi.testclient import TestClient

from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings, get_settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.llm.gateway import LLMGateway
from legalresearch.providers import http as http_mod
from legalresearch.providers.http import HttpGateway, ProviderUnavailable

URL = "https://api.openalex.org/works?search=accountability"


@pytest.fixture
def env(tmp_path):
    """A throwaway database plus an offline settings object that no environment variable set."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'offline.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data", database_path=tmp_path / "offline.db",
        upload_dir=tmp_path / "data" / "uploads", cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out", export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True, allow_paid_apis=False, respect_robots_txt=False,
        http_max_retries=1,
    )
    settings.ensure_dirs()
    with session_scope() as db:
        project = models.ResearchProject(
            code="OFFLINE-1", title="Offline guard", jurisdiction="India", status="ACTIVE",
            budget_max_inr=200.0, currency="INR",
        )
        db.add(project)
        db.flush()
        pid = project.id
    try:
        yield settings, pid
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


class Recorder:
    """Counts attempts and fails like an unreachable host, so no socket is ever opened."""

    def __init__(self):
        self.urls: list[str] = []

    def __call__(self, url, *args, **kwargs):
        self.urls.append(str(url))
        raise requests.RequestException("blocked by the offline test recorder")


# ------------------------------------------------------------------ activation


def test_an_app_makes_its_settings_the_ones_the_provider_layer_reads(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'act.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(data_dir=tmp_path / "d", database_path=tmp_path / "act.db",
                        upload_dir=tmp_path / "d/u", cache_dir=tmp_path / "d/c",
                        output_dir=tmp_path / "d/o", export_dir=tmp_path / "d/e",
                        log_dir=tmp_path / "d/l", offline_mode=True)
    settings.ensure_dirs()
    app = create_app(settings=settings)
    try:
        with TestClient(app) as client:
            assert get_settings() is settings, "the app's switches must reach get_settings()"
            assert client.get(f"{API_PREFIX}/health").status_code == 200
        # Leaving the lifespan restores whatever the process had, so one app cannot set policy
        # for a later one.
        assert get_settings() is not settings
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


# ---------------------------------------------------------------- http gateway


def test_offline_mode_refuses_the_request_and_records_it(env, monkeypatch):
    settings, pid = env
    rec = Recorder()
    monkeypatch.setattr(http_mod.requests, "get", rec)
    gate = HttpGateway(None, None, settings)   # no session: no cost controller to lean on
    with pytest.raises(ProviderUnavailable) as exc:
        gate.get(URL, provider="openalex", purpose="test")
    assert "offline mode" in str(exc.value)
    assert rec.urls == [], f"offline mode still reached the network: {rec.urls}"


def test_an_offline_refusal_leaves_an_audit_row(env, monkeypatch):
    settings, pid = env
    monkeypatch.setattr(http_mod.requests, "get", Recorder())
    with session_scope() as db:
        gate = HttpGateway(db, pid, settings)
        with pytest.raises(ProviderUnavailable):
            gate.get(URL, provider="openalex", purpose="test")
        row = db.query(models.ApiUsage).filter_by(provider="openalex").one()
        assert row.status == "BLOCKED" and row.blocked is True
        assert row.cost_inr == 0.0
        assert "offline mode" in row.block_reason
        assert "api.openalex.org" in row.endpoint


def test_the_guard_is_offline_mode_and_not_a_blanket_block(env, monkeypatch):
    """With the switch off the gateway really does try, so the refusal above is the switch's doing."""
    settings, pid = env
    settings.offline_mode = False
    rec = Recorder()
    monkeypatch.setattr(http_mod.requests, "get", rec)
    with session_scope() as db:
        gate = HttpGateway(db, pid, settings)
        with pytest.raises(ProviderUnavailable):
            gate.get(URL, provider="openalex", purpose="test")
        assert rec.urls, "the request never reached the transport"
        assert db.query(models.ApiUsage).filter_by(status="ERROR").count() == 1


# ------------------------------------------------------------------ llm gateway


def test_offline_mode_keeps_the_prompt_on_the_machine(env, monkeypatch):
    settings, pid = env
    settings.llm_backend = "openai_compatible"
    settings.openai_compatible_base_url = "https://models.example.test/v1"
    settings.openai_compatible_api_key = "placeholder-set-by-the-operator"
    calls: list[str] = []

    def boom(url, *args, **kwargs):
        calls.append(str(url))
        raise AssertionError("a prompt was posted while offline")

    monkeypatch.setattr(requests, "post", boom)
    with session_scope() as db:
        result = LLMGateway(db, pid, settings).complete("answer from the material only",
                                                        purpose="test")
    assert result.status == "BLOCKED" and result.fallback_used is True
    assert "offline mode" in result.fallback_reason
    assert calls == []
