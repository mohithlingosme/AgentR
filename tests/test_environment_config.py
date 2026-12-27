"""Environment Configuration Manager: allowlist, validation, atomic file safety and secrecy.

Every test uses a temporary ``.env`` path and dummy values. The operator's real ``.env`` is never
opened, copied, printed or modified.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.api.routes import environment as environment_routes
import legalresearch.config as config_mod
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.services import environment_config as envcfg
from legalresearch.services.environment_config import (
    ConfigError,
    EnvironmentConfigManager,
    _parse_document,
)


def make_settings(**overrides) -> Settings:
    # Match the compiled defaults explicitly so a fresh temporary config reports no pending
    # restart even though the test harness pins LRP_RUN_WORKER_IN_PROCESS=0 in the environment.
    base = dict(run_worker_in_process=True)
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def manager(tmp_path) -> EnvironmentConfigManager:
    return EnvironmentConfigManager(env_path=tmp_path / ".env")


@pytest.fixture
def env_file(tmp_path) -> Path:
    return tmp_path / ".env"


def setting_view(overview: dict, env_name: str) -> dict:
    for group in overview["groups"]:
        for item in group["settings"]:
            if item["env_name"] == env_name:
                return item
    raise AssertionError(f"{env_name} not present in overview")


def test_schema_is_derived_from_settings_without_duplicates(manager):
    metadata = manager.schema_metadata()
    assert metadata["count"] == len(Settings.model_fields)
    assert [g["id"] for g in metadata["groups"]] == [
        "general", "local_llm", "ai_credentials", "academic",
        "legal", "storage", "network", "budget",
    ]
    names: list[str] = []
    for group in metadata["groups"]:
        assert group["settings"], f"group {group['id']} is empty"
        for item in group["settings"]:
            names.append(item["env_name"])
            assert item["env_name"] == "LRP_" + item["field"].upper()
            assert item["restart_required"] is True
            assert item["validation"]["rules"]
            assert item["label"] and item["description"]
            if item["secret"]:
                assert item["input_type"] == "password"
                assert item["default"] is None
                assert "value" not in item
    assert len(names) == len(set(names)) == len(Settings.model_fields)
    expected = {"LRP_" + name.upper() for name in Settings.model_fields}
    assert set(names) == expected
    secret_names = {
        item["env_name"] for group in metadata["groups"]
        for item in group["settings"] if item["secret"]
    }
    assert secret_names == {
        "LRP_OPENALEX_API_KEY", "LRP_DOAJ_API_KEY", "LRP_SEMANTIC_SCHOLAR_API_KEY",
        "LRP_COURTLISTENER_API_TOKEN", "LRP_CONSENSUS_API_KEY", "LRP_ZOTERO_API_KEY",
        "LRP_OPENAI_COMPATIBLE_API_KEY", "LRP_API_ACCESS_KEY",
    }
    for group in metadata["groups"]:
        for item in group["settings"]:
            if not item["secret"]:
                assert item["input_type"] != "password"


def test_secret_values_are_never_returned_in_overview(manager, env_file):
    dummy = "dummy-openalex-secret-4f8a"
    env_file.write_text(f"LRP_OPENALEX_API_KEY={dummy}\n", encoding="utf-8")
    settings = make_settings(openalex_api_key=dummy)
    overview = manager.overview(settings)
    serialized = json.dumps(overview)
    assert dummy not in serialized
    view = setting_view(overview, "LRP_OPENALEX_API_KEY")
    assert view["secret"] is True
    assert view["configured"] is True
    assert view["secret_status"] == "configured"
    assert "value" not in view
    assert view["source"] == "dotenv"
    assert view["status"] == "applied"


def test_blank_secret_entries_are_treated_as_not_configured(manager, env_file, monkeypatch):
    monkeypatch.delenv("LRP_RUN_WORKER_IN_PROCESS", raising=False)
    secret_names = [
        "LRP_OPENALEX_API_KEY", "LRP_DOAJ_API_KEY", "LRP_SEMANTIC_SCHOLAR_API_KEY",
        "LRP_COURTLISTENER_API_TOKEN", "LRP_CONSENSUS_API_KEY", "LRP_ZOTERO_API_KEY",
        "LRP_OPENAI_COMPATIBLE_API_KEY", "LRP_API_ACCESS_KEY",
    ]
    env_file.write_text("".join(f"{name}=\n" for name in secret_names), encoding="utf-8")
    for name in secret_names:
        monkeypatch.delenv(name, raising=False)
    overview = manager.overview(make_settings())
    assert overview["invalid"] == []
    assert overview["restart"]["required"] is False
    for name in secret_names:
        view = setting_view(overview, name)
        assert view["secret"] is True
        assert view["configured"] is False
        assert view["secret_status"] == "missing"
        assert view["status"] == "not_configured"
        assert view["validation_errors"] == []
        assert "value" not in view

    # An empty process-environment value is also absent, never an invalid secret.
    monkeypatch.setenv("LRP_OPENALEX_API_KEY", "")
    view = setting_view(manager.overview(make_settings()), "LRP_OPENALEX_API_KEY")
    assert view["configured"] is False
    assert view["secret_status"] == "missing"
    assert view["status"] == "not_configured"
    assert view["validation_errors"] == []


def test_configured_missing_and_source_precedence(manager, env_file, monkeypatch):
    monkeypatch.delenv("LRP_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("LRP_DOAJ_API_KEY", raising=False)
    monkeypatch.setenv("LRP_OLLAMA_MODEL", "env-model")
    env_file.write_text(
        "LRP_OLLAMA_MODEL=file-model\n"
        "LRP_RESEARCHER_EMAIL=dummy@example.org\n",
        encoding="utf-8",
    )
    settings = make_settings(ollama_model="env-model", researcher_email="dummy@example.org")
    overview = manager.overview(settings)

    env_view = setting_view(overview, "LRP_OLLAMA_MODEL")
    assert env_view["source"] == "environment"
    assert env_view["in_environment"] is True and env_view["in_dotenv"] is True
    assert env_view["status"] == "saved_restart_required"
    assert env_view["pending_restart"] is True
    assert env_view["value"] == "env-model"

    email_view = setting_view(overview, "LRP_RESEARCHER_EMAIL")
    assert email_view["source"] == "dotenv"
    assert email_view["status"] == "applied"

    doaj_view = setting_view(overview, "LRP_DOAJ_API_KEY")
    assert doaj_view["secret"] is True
    assert doaj_view["configured"] is False
    assert doaj_view["secret_status"] == "missing"
    assert doaj_view["source"] == "not_configured"
    assert doaj_view["status"] == "not_configured"
    assert doaj_view["in_environment"] is False and doaj_view["in_dotenv"] is False


def test_saved_secret_before_restart_reports_configured_from_dotenv(manager, env_file, monkeypatch):
    monkeypatch.delenv("LRP_RUN_WORKER_IN_PROCESS", raising=False)
    monkeypatch.delenv("LRP_DOAJ_API_KEY", raising=False)
    dummy = "dummy-saved-only-secret-7c1a"
    env_file.write_text(f"LRP_DOAJ_API_KEY={dummy}\n", encoding="utf-8")
    overview = manager.overview(make_settings())
    view = setting_view(overview, "LRP_DOAJ_API_KEY")
    assert view["configured"] is True
    assert view["secret_status"] == "configured"
    assert view["source"] == "dotenv"
    assert view["status"] == "saved_restart_required"
    assert view["pending_restart"] is True
    assert "value" not in view
    assert dummy not in json.dumps(overview)


def test_replace_secret_and_clear_requires_explicit_confirmation(manager, env_file):
    first = "dummy-secret-first-1a"
    second = "dummy-secret-second-2b"
    env_file.write_text(f"LRP_OPENALEX_API_KEY={first}\nOTHER_VAR=keep-me\n", encoding="utf-8")
    settings = make_settings(openalex_api_key=first)

    replaced = manager.update("LRP_OPENALEX_API_KEY", second, settings)
    assert first not in json.dumps(replaced)
    assert second not in json.dumps(replaced)
    saved_text = env_file.read_text(encoding="utf-8")
    assert first not in saved_text and second in saved_text
    assert "OTHER_VAR=keep-me" in saved_text
    assert replaced["restart_required"] is True
    assert replaced["setting"]["status"] == "saved_restart_required"
    assert replaced["setting"]["configured"] is True
    assert "value" not in replaced["setting"]

    wrong = "not-the-variable-name"
    with pytest.raises(ConfigError) as exc_info:
        manager.clear("LRP_OPENALEX_API_KEY", wrong, settings)
    assert exc_info.value.code == "confirmation_required"
    assert second in env_file.read_text(encoding="utf-8")

    cleared = manager.clear("LRP_OPENALEX_API_KEY", "LRP_OPENALEX_API_KEY", settings)
    assert cleared["cleared"] is True
    clear_text = env_file.read_text(encoding="utf-8")
    assert "LRP_OPENALEX_API_KEY" not in clear_text
    assert "OTHER_VAR=keep-me" in clear_text
    assert first not in json.dumps(cleared) and second not in json.dumps(cleared)

    # A fresh process after the clear sees the secret as not configured.
    after_restart = make_settings(openalex_api_key="")
    view = setting_view(manager.overview(after_restart), "LRP_OPENALEX_API_KEY")
    assert view["configured"] is False
    assert view["status"] == "not_configured"


def test_unknown_or_non_allowlisted_variables_are_rejected(manager, env_file):
    env_file.write_text("LRP_APP_NAME=AgentR\n", encoding="utf-8")
    before = env_file.read_bytes()
    settings = make_settings()
    for name in ["LRP_NOT_A_REAL_SETTING", "DATABASE_URL", "LRP_FOO", "LRP_"]:
        with pytest.raises(ConfigError) as upd:
            manager.update(name, "value", settings)
        assert upd.value.code == "unsupported_setting"
        with pytest.raises(ConfigError) as clr:
            manager.clear(name, name, settings)
        assert clr.value.code == "unsupported_setting"
        with pytest.raises(ConfigError) as val:
            manager.validate(name, "value")
        assert val.value.code == "unsupported_setting"
    assert env_file.read_bytes() == before


def test_unrelated_vars_comments_structure_and_duplicates_are_preserved(manager, env_file):
    env_file.write_text(
        "# top comment\n"
        "\n"
        "LRP_OLLAMA_MODEL=old-one\n"
        "OTHER_VAR=keep me exactly\n"
        "export LRP_OLLAMA_MODEL=old-two\n"
        "# bottom comment\n",
        encoding="utf-8",
    )
    settings = make_settings(ollama_model="old-one")
    result = manager.update("LRP_OLLAMA_MODEL", "new-model", settings)
    assert result["saved"] is True
    text = env_file.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == "# top comment"
    assert lines[1] == ""
    assert lines[2] == "LRP_OLLAMA_MODEL=new-model"
    assert lines[3] == "OTHER_VAR=keep me exactly"
    assert lines[-1] == "# bottom comment"
    assert text.count("LRP_OLLAMA_MODEL=") == 1
    assert "old-two" not in text and "export LRP_OLLAMA_MODEL" not in text

    # Clearing removes every duplicate of that key and nothing else.
    env_file.write_text(
        "LRP_APP_NAME=one\n"
        "# keep\n"
        "LRP_APP_NAME=two\n"
        "LRP_CURRENCY=INR\n",
        encoding="utf-8",
    )
    manager.clear("LRP_APP_NAME", "LRP_APP_NAME", make_settings())
    after = env_file.read_text(encoding="utf-8")
    assert "LRP_APP_NAME" not in after
    assert "# keep" in after and "LRP_CURRENCY=INR" in after


def test_values_are_quoted_and_escaped_safely_and_never_executed(manager, env_file):
    tricky = 'Lex Research "quoted" \\ agent $(touch /tmp/never)'
    manager.update("LRP_USER_AGENT", tricky, make_settings())
    text = env_file.read_text(encoding="utf-8")
    assert "LRP_USER_AGENT=" in text
    doc = _parse_document(text)
    assert doc.entries["LRP_USER_AGENT"][0].value == tricky
    assert "$(touch" in text  # stored as data, never run as a shell command
    # A value containing shell syntax is accepted only as a quoted literal by the parser.
    parsed = _parse_document('LRP_USER_AGENT="literal $(id) ; rm -rf /"\n')
    assert parsed.entries["LRP_USER_AGENT"][0].value == "literal $(id) ; rm -rf /"


@pytest.mark.parametrize(
    "env_name,value,expected_code",
    [
        ("LRP_ALLOW_PAID_APIS", "sometimes", "validation_failed"),
        ("LRP_DEBUG", "2", "validation_failed"),
        ("LRP_DEFAULT_PROJECT_BUDGET_INR", "-5", "validation_failed"),
        ("LRP_SPEND_WARNING_THRESHOLD", "1.5", "validation_failed"),
        ("LRP_HTTP_TIMEOUT_SECONDS", "abc", "validation_failed"),
        ("LRP_DISCOVERY_WORKERS", "0", "validation_failed"),
        ("LRP_OLLAMA_BASE_URL", "http://example.com:11434", "validation_failed"),
        ("LRP_OLLAMA_BASE_URL", "http://127.0.0.1:11434/api", "validation_failed"),
        ("LRP_OPENAI_COMPATIBLE_BASE_URL", "http://example.com/v1", "validation_failed"),
        ("LRP_OPENAI_COMPATIBLE_BASE_URL", "https://user:pass@example.com/v1", "validation_failed"),
        ("LRP_OPENAI_COMPATIBLE_BASE_URL", "https://example.com/v1?key=abc", "validation_failed"),
        ("LRP_ENVIRONMENT", "qa", "validation_failed"),
        ("LRP_LLM_BACKEND", "magic", "validation_failed"),
        ("LRP_LOG_LEVEL", "LOUD", "validation_failed"),
        ("LRP_DATA_DIR", "../escape", "validation_failed"),
        ("LRP_ALLOW_UPLOAD_EXTENSIONS", "../bad", "validation_failed"),
        ("LRP_REQUEST_MIN_INTERVAL_MS", "{not-json}", "validation_failed"),
        ("LRP_REQUEST_MIN_INTERVAL_MS", '{"not_a_provider": 5}', "validation_failed"),
        ("LRP_OPENALEX_API_KEY", "has space", "validation_failed"),
        ("LRP_OPENALEX_API_KEY", "", "validation_failed"),
        ("LRP_APP_NAME", "line\nbreak", "validation_failed"),
        ("LRP_USER_AGENT", "carriage\rreturn", "validation_failed"),
    ],
)
def test_invalid_values_are_rejected_without_touching_the_file(
    manager, env_file, env_name, value, expected_code,
):
    original = "# keep this configuration\nLRP_APP_NAME=AgentR\n"
    env_file.write_text(original, encoding="utf-8")
    with pytest.raises(ConfigError) as exc_info:
        manager.update(env_name, value, make_settings())
    assert exc_info.value.code == expected_code
    if "dummy" in str(value):
        assert str(value) not in exc_info.value.message
    assert env_file.read_text(encoding="utf-8") == original


def test_secret_validation_errors_never_echo_the_secret(manager, env_file, caplog):
    dummy = "dummy-secret-with space-9x"
    original = "LRP_APP_NAME=AgentR\n"
    env_file.write_text(original, encoding="utf-8")
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ConfigError) as exc_info:
            manager.update("LRP_OPENALEX_API_KEY", dummy, make_settings())
    assert dummy not in exc_info.value.message
    assert "dummy-secret" not in caplog.text
    assert env_file.read_text(encoding="utf-8") == original


def test_valid_representations_are_normalized(manager, env_file):
    settings = make_settings()
    out = manager.update("LRP_ALLOW_PAID_APIS", "YES", settings)
    assert out["saved"] is True
    assert "LRP_ALLOW_PAID_APIS=true" in env_file.read_text(encoding="utf-8")
    manager.update("LRP_ALLOW_PAID_APIS", "0", settings)
    assert "LRP_ALLOW_PAID_APIS=false" in env_file.read_text(encoding="utf-8")

    manager.update("LRP_ALLOW_UPLOAD_EXTENSIONS", "PDF, .docx txt", settings)
    assert "LRP_ALLOW_UPLOAD_EXTENSIONS=.docx,.pdf,.txt" in env_file.read_text(encoding="utf-8")

    manager.update("LRP_REQUEST_MIN_INTERVAL_MS", '{"openalex": 250, "crossref": 100}', settings)
    raw = env_file.read_text(encoding="utf-8")
    assert 'LRP_REQUEST_MIN_INTERVAL_MS="{\\"crossref\\":100,\\"openalex\\":250}"' in raw
    doc = _parse_document(raw)
    assert doc.entries["LRP_REQUEST_MIN_INTERVAL_MS"][0].value == '{"crossref":100,"openalex":250}'

    manager.update("LRP_OPENAI_COMPATIBLE_BASE_URL", "https://api.example.com/v1/", settings)
    assert "LRP_OPENAI_COMPATIBLE_BASE_URL=https://api.example.com/v1" in env_file.read_text(
        encoding="utf-8"
    )
    manager.update("LRP_API_CORS_ORIGINS", "http://localhost:5173/, https://app.example.org", settings)
    assert "LRP_API_CORS_ORIGINS=http://localhost:5173,https://app.example.org" in env_file.read_text(
        encoding="utf-8"
    )


def test_atomic_write_failure_leaves_previous_file_unchanged(manager, env_file, monkeypatch):
    original = "# original\nLRP_APP_NAME=AgentR\n"
    env_file.write_text(original, encoding="utf-8")
    before_bytes = env_file.read_bytes()

    def fail_replace(src, dst):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(envcfg.os, "replace", fail_replace)
    with pytest.raises(ConfigError) as exc_info:
        manager.update("LRP_OLLAMA_MODEL", "new-model", make_settings())
    assert exc_info.value.code == "config_write_failed"
    assert env_file.read_bytes() == before_bytes
    assert manager.env_path.parent == env_file.parent
    assert list(env_file.parent.glob(".env.*.tmp")) == []


def test_concurrent_updates_do_not_corrupt_the_file(manager, env_file):
    settings = make_settings()
    updates = {
        "LRP_APP_NAME": "Concurrent AgentR",
        "LRP_OLLAMA_MODEL": "dummy-concurrent-model",
        "LRP_HTTP_TIMEOUT_SECONDS": "45",
        "LRP_DISCOVERY_WORKERS": "2",
        "LRP_MAX_REQUESTS_PER_RUN": "50",
        "LRP_USER_AGENT": "LexResearchConcurrent/1.0",
    }
    barrier = threading.Barrier(len(updates))

    def worker(item: tuple[str, str]):
        name, value = item
        barrier.wait(timeout=10)
        return manager.update(name, value, settings)["saved"]

    with ThreadPoolExecutor(max_workers=len(updates)) as pool:
        results = list(pool.map(worker, updates.items()))
    assert results == [True] * len(updates)
    text = env_file.read_text(encoding="utf-8")
    doc = _parse_document(text)
    for name, value in updates.items():
        assert name in doc.entries, f"{name} missing after concurrent writes"
        assert len(doc.entries[name]) == 1
        assert doc.entries[name][0].value == value


def test_malformed_and_multiline_files_are_rejected(manager, env_file):
    for bad in [
        "NOT AN ASSIGNMENT\nLRP_APP_NAME=AgentR\n",
        'LRP_APP_NAME="unterminated\nOTHER=x\n',
        'LRP_APP_NAME="closed" trailing\n',
        "LRP_APP_NAME=ok\x00bad\n",
    ]:
        env_file.write_text(bad, encoding="utf-8")
        before = env_file.read_bytes()
        with pytest.raises(ConfigError) as exc_info:
            manager.update("LRP_CURRENCY", "INR", make_settings())
        assert exc_info.value.code == "config_file_malformed"
        assert env_file.read_bytes() == before
        overview = manager.overview(make_settings())
        assert overview["config_file_error"]
        assert setting_view(overview, "LRP_APP_NAME")["status"] == "validation_failed"


def test_traversal_non_regular_and_symlink_paths_are_rejected(tmp_path):
    nested = tmp_path / "sub"
    nested.mkdir()
    traversal = EnvironmentConfigManager(env_path=nested / ".." / ".env")
    with pytest.raises(ConfigError) as exc_info:
        traversal.overview(make_settings())
    assert exc_info.value.code == "invalid_config_path"

    wrong_name = EnvironmentConfigManager(env_path=tmp_path / "other.env")
    with pytest.raises(ConfigError) as exc_info:
        wrong_name.schema_metadata()
    assert exc_info.value.code == "invalid_config_path"

    directory_target = tmp_path / "dir" / ".env"
    directory_target.mkdir(parents=True)
    dir_manager = EnvironmentConfigManager(env_path=directory_target)
    with pytest.raises(ConfigError) as exc_info:
        dir_manager.update("LRP_CURRENCY", "INR", make_settings())
    assert exc_info.value.code == "invalid_config_path"

    real_target = tmp_path / "real.env"
    real_target.write_text("LRP_APP_NAME=AgentR\n", encoding="utf-8")
    link_target = tmp_path / "link" / ".env"
    link_target.parent.mkdir()
    try:
        os.symlink(real_target, link_target)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not permitted on this workstation")
    link_manager = EnvironmentConfigManager(env_path=link_target)
    with pytest.raises(ConfigError) as exc_info:
        link_manager.overview(make_settings())
    assert exc_info.value.code == "unsafe_config_path"
    with pytest.raises(ConfigError) as exc_info:
        link_manager.update("LRP_APP_NAME", "Changed", make_settings())
    assert exc_info.value.code == "unsafe_config_path"
    assert real_target.read_text(encoding="utf-8") == "LRP_APP_NAME=AgentR\n"


def test_restart_status_is_accurate_and_never_claims_live_effect(manager, env_file, monkeypatch):
    monkeypatch.delenv("LRP_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("LRP_RUN_WORKER_IN_PROCESS", raising=False)
    settings_before = make_settings(ollama_model="qwen2.5:7b-instruct")
    fresh = manager.overview(settings_before)
    assert fresh["restart"]["required"] is False
    assert setting_view(fresh, "LRP_OLLAMA_MODEL")["status"] == "applied"

    saved = manager.update("LRP_OLLAMA_MODEL", "dummy-model-after-restart", settings_before)
    assert saved["restart_required"] is True
    assert saved["status_label"] == "Saved — restart required"
    status = manager.restart_status(settings_before)
    assert status["restart_required"] is True
    assert "LRP_OLLAMA_MODEL" in status["pending"]
    view_pending = setting_view(manager.overview(settings_before), "LRP_OLLAMA_MODEL")
    assert view_pending["status"] == "saved_restart_required"
    assert view_pending["pending_restart"] is True
    assert view_pending["source"] == "dotenv"

    settings_after = make_settings(ollama_model="dummy-model-after-restart")
    after = manager.overview(settings_after)
    assert after["restart"]["required"] is False
    view_applied = setting_view(after, "LRP_OLLAMA_MODEL")
    assert view_applied["status"] == "applied"
    assert view_applied["pending_restart"] is False
    again = manager.update("LRP_OLLAMA_MODEL", "dummy-model-after-restart", settings_after)
    assert again["restart_required"] is False
    assert again["status_label"] == "Applied"


def test_environment_override_and_clear_behaviour(manager, env_file, monkeypatch):
    monkeypatch.setenv("LRP_OLLAMA_MODEL", "env-wins")
    env_file.write_text("LRP_OLLAMA_MODEL=file-loses\n", encoding="utf-8")
    settings = make_settings(ollama_model="env-wins")
    view = setting_view(manager.overview(settings), "LRP_OLLAMA_MODEL")
    assert view["source"] == "environment"
    assert view["in_environment"] is True and view["in_dotenv"] is True
    assert view["status"] == "saved_restart_required"
    assert view["pending_restart"] is True
    result = manager.update("LRP_OLLAMA_MODEL", "file-other", settings)
    assert result["restart_required"] is True
    assert "takes precedence" in result["message"].lower()
    assert result["setting"]["source"] == "environment"
    cleared = manager.clear("LRP_OLLAMA_MODEL", "LRP_OLLAMA_MODEL", settings)
    assert "process environment" in cleared["message"].lower()
    assert cleared["setting"]["source"] == "environment"
    assert cleared["setting"]["status"] == "applied"
    assert "LRP_OLLAMA_MODEL" not in env_file.read_text(encoding="utf-8")

    # An environment-only value has no .env entry to clear and must not be silently ignored.
    env_file.write_text("LRP_APP_NAME=AgentR\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc_info:
        manager.clear("LRP_OLLAMA_MODEL", "LRP_OLLAMA_MODEL", settings)
    assert exc_info.value.code == "managed_by_environment"


# ------------------------------------------------------------------------- API


@pytest.fixture
def api_env(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "api.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        enable_ssrn=False,
        enable_courtlistener=False,
    )
    settings.ensure_dirs()
    env_path = tmp_path / ".env"
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    app.dependency_overrides[environment_routes.env_config_path] = lambda: env_path
    try:
        with TestClient(app) as client:
            client.headers.update({"X-Actor": "Meera Krishnan"})
            yield client, settings, env_path
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def test_api_overview_schema_and_allowlist(api_env):
    client, _, _ = api_env
    overview = client.get(f"{API_PREFIX}/environment-config")
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert [g["id"] for g in body["groups"]] == [
        "general", "local_llm", "ai_credentials", "academic",
        "legal", "storage", "network", "budget",
    ]
    names = [s["env_name"] for g in body["groups"] for s in g["settings"]]
    assert len(names) == len(set(names)) == len(Settings.model_fields)
    assert body["config_file"] == ".env"
    assert body["policy"] and body["secrets_policy"]
    for group in body["groups"]:
        for item in group["settings"]:
            if item["secret"]:
                assert "value" not in item
                assert item["secret_status"] in {"configured", "missing"}

    schema = client.get(f"{API_PREFIX}/environment-config/schema")
    assert schema.status_code == 200
    assert schema.json()["count"] == len(Settings.model_fields)

    restart = client.get(f"{API_PREFIX}/environment-config/restart-status")
    assert restart.status_code == 200
    assert "pending" in restart.json() and "note" in restart.json()


def test_api_secret_lifecycle_never_returns_or_leaks_the_secret(api_env, caplog):
    client, _, env_path = api_env
    secret_one = "dummy-api-secret-one-5e7c"
    secret_two = "dummy-api-secret-two-9b2d"
    with caplog.at_level(logging.DEBUG):
        put = client.put(
            f"{API_PREFIX}/environment-config/settings/LRP_OPENALEX_API_KEY",
            json={"value": secret_one},
        )
        assert put.status_code == 200, put.text
        assert secret_one not in put.text
        body = put.json()
        assert body["saved"] is True and body["cleared"] is False
        assert body["setting"]["secret"] is True and "value" not in body["setting"]
        assert body["restart_required"] is True
        assert body["setting"]["status"] == "saved_restart_required"
        assert secret_one in env_path.read_text(encoding="utf-8")

        overview = client.get(f"{API_PREFIX}/environment-config")
        assert overview.status_code == 200
        assert secret_one not in overview.text

        replace = client.put(
            f"{API_PREFIX}/environment-config/settings/LRP_OPENALEX_API_KEY",
            json={"value": secret_two},
        )
        assert replace.status_code == 200
        assert secret_one not in replace.text and secret_two not in replace.text
        saved_text = env_path.read_text(encoding="utf-8")
        assert secret_one not in saved_text and secret_two in saved_text

        bad_confirm = client.request(
            "DELETE",
            f"{API_PREFIX}/environment-config/settings/LRP_OPENALEX_API_KEY",
            json={"confirm": "yes"},
        )
        assert bad_confirm.status_code == 400
        assert bad_confirm.json()["error"]["code"] == "confirmation_required"
        assert secret_two in env_path.read_text(encoding="utf-8")

        cleared = client.request(
            "DELETE",
            f"{API_PREFIX}/environment-config/settings/LRP_OPENALEX_API_KEY",
            json={"confirm": "LRP_OPENALEX_API_KEY"},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["cleared"] is True
        assert secret_one not in cleared.text and secret_two not in cleared.text
        assert "LRP_OPENALEX_API_KEY" not in env_path.read_text(encoding="utf-8")

        bad_value = client.post(
            f"{API_PREFIX}/environment-config/settings/LRP_OPENALEX_API_KEY/validate",
            json={"value": "dummy-api-secret\nnewline"},
        )
        assert bad_value.status_code == 200
        assert bad_value.json()["valid"] is False
        assert "dummy-api-secret" not in bad_value.text

    assert secret_one not in caplog.text and secret_two not in caplog.text
    with session_scope() as session:
        rows = session.scalars(select(models.AuditLog)).all()
        assert any(row.action == "http.put" for row in rows)
        assert any(row.action == "http.delete" for row in rows)
        for row in rows:
            audit_text = json.dumps(
                {
                    "action": row.action,
                    "entity_id": row.entity_id,
                    "before": row.before,
                    "after": row.after,
                    "note": row.note,
                }
            )
            assert secret_one not in audit_text and secret_two not in audit_text


def test_api_validation_and_unknown_setting_refusals(api_env):
    client, _, env_path = api_env
    env_path.write_text("# keep\nLRP_APP_NAME=AgentR\n", encoding="utf-8")
    before = env_path.read_bytes()

    unknown = client.put(
        f"{API_PREFIX}/environment-config/settings/LRP_NOT_REAL",
        json={"value": "x"},
    )
    assert unknown.status_code == 400
    assert unknown.json()["error"]["code"] == "unsupported_setting"

    extra_field = client.put(
        f"{API_PREFIX}/environment-config/settings/LRP_APP_NAME",
        json={"value": "AgentR", "path": "C:/Windows/System32/drivers/etc/hosts"},
    )
    assert extra_field.status_code == 422
    assert env_path.read_bytes() == before

    invalid = client.put(
        f"{API_PREFIX}/environment-config/settings/LRP_DEFAULT_PROJECT_BUDGET_INR",
        json={"value": "-1"},
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_failed"
    assert env_path.read_bytes() == before

    invalid_url = client.put(
        f"{API_PREFIX}/environment-config/settings/LRP_OLLAMA_BASE_URL",
        json={"value": "http://192.168.1.10:11434"},
    )
    assert invalid_url.status_code == 422
    assert invalid_url.json()["error"]["code"] == "validation_failed"
    assert env_path.read_bytes() == before

    validate = client.post(
        f"{API_PREFIX}/environment-config/settings/LRP_HTTP_TIMEOUT_SECONDS/validate",
        json={"value": "120"},
    )
    assert validate.status_code == 200
    assert validate.json()["valid"] is True
    assert validate.json()["normalized"] == "120"
    assert env_path.read_bytes() == before


def test_api_mutations_require_human_actor_and_same_origin(api_env):
    client, _, env_path = api_env
    env_path.write_text("LRP_APP_NAME=AgentR\n", encoding="utf-8")
    before = env_path.read_bytes()
    url = f"{API_PREFIX}/environment-config/settings/LRP_APP_NAME"

    machine = client.put(
        url,
        json={"value": "Changed"},
        headers={"X-Actor": "agent-7", "X-Actor-Kind": "USER"},
    )
    assert machine.status_code == 403
    assert machine.json()["error"]["code"] == "human_actor_required"
    assert env_path.read_bytes() == before

    unnamed = client.put(url, json={"value": "Changed"}, headers={"X-Actor": ""})
    assert unnamed.status_code == 403
    assert unnamed.json()["error"]["code"] == "human_actor_required"
    assert env_path.read_bytes() == before

    cross_origin = client.put(
        url,
        json={"value": "Changed"},
        headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER", "Origin": "https://evil.example"},
    )
    assert cross_origin.status_code == 403
    assert cross_origin.json()["error"]["code"] == "cross_origin_refused"
    assert env_path.read_bytes() == before

    cross_site = client.get(
        f"{API_PREFIX}/environment-config",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site.status_code == 403
    assert cross_site.json()["error"]["code"] == "cross_origin_refused"

    same_origin = client.put(
        url,
        json={"value": "Changed"},
        headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER", "Origin": "http://testserver"},
    )
    assert same_origin.status_code == 200, same_origin.text
    assert "LRP_APP_NAME=Changed" in env_path.read_text(encoding="utf-8")


# ---------------------------------------------------------- environment file discovery


def test_development_env_path_is_the_project_dotenv(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert config_mod.env_file_path() == config_mod.PROJECT_ROOT / ".env"


def test_frozen_env_path_prefers_lrp_home_then_localappdata(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    custom = tmp_path / "custom-home"
    monkeypatch.setenv("LRP_HOME", str(custom))
    assert config_mod.env_file_path() == custom / ".env"

    monkeypatch.delenv("LRP_HOME", raising=False)
    local = tmp_path / "local-app-data"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert config_mod.env_file_path() == local / "LexResearch AI" / ".env"


def test_route_and_manager_follow_the_frozen_app_home(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    home = tmp_path / "frozen-home"
    monkeypatch.setenv("LRP_HOME", str(home))

    path = environment_routes.env_config_path()
    assert path == home / ".env"
    assert path.parent.is_dir(), "the desktop app home must exist before the manager validates it"
    assert EnvironmentConfigManager().env_path == home / ".env"


# ------------------------------------------------------ secret confidentiality


def test_secret_mutations_record_audit_metadata_without_values(api_env):
    client, _, env_path = api_env
    first = "dummy-audit-secret-first-4c1a"
    second = "dummy-audit-secret-second-7d2b"
    url = f"{API_PREFIX}/environment-config/settings/LRP_CONSENSUS_API_KEY"

    configured = client.put(url, json={"value": first})
    assert configured.status_code == 200, configured.text
    assert configured.json()["replaced"] is False
    replaced = client.put(url, json={"value": second})
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["replaced"] is True
    cleared = client.request("DELETE", url, json={"confirm": "LRP_CONSENSUS_API_KEY"})
    assert cleared.status_code == 200, cleared.text
    assert "LRP_CONSENSUS_API_KEY" not in env_path.read_text(encoding="utf-8")

    with session_scope() as session:
        rows = session.scalars(
            select(models.AuditLog)
            .where(models.AuditLog.entity_type == "environment_setting")
            .order_by(models.AuditLog.id)
        ).all()
    assert [row.action for row in rows] == [
        "config.secret_replaced", "config.secret_replaced", "config.secret_cleared"]
    assert [row.after["operation"] for row in rows] == ["configure", "replace", "clear"]
    assert all(row.entity_id == "LRP_CONSENSUS_API_KEY" for row in rows)
    assert all(row.actor == "Meera Krishnan" and row.actor_kind == "USER" for row in rows)
    assert all(row.after["secret"] is True for row in rows)
    assert all(row.after["value_recorded"] is False for row in rows)
    assert rows[2].after["confirmed"] is True
    serialized = json.dumps(
        [{"action": r.action, "after": r.after, "note": r.note} for r in rows])
    assert first not in serialized and second not in serialized


def test_seeded_secrets_never_appear_in_api_frontend_or_logs(api_env):
    client, _, _ = api_env
    seeds = {
        "LRP_OPENAI_COMPATIBLE_API_KEY": "dummy-seed-openai-1a2b3c",
        "LRP_API_ACCESS_KEY": "dummy-seed-access-4d5e6f",
        "LRP_COURTLISTENER_API_TOKEN": "dummy-seed-courtlistener-7g8h9i",
    }
    for env_name, value in seeds.items():
        r = client.put(
            f"{API_PREFIX}/environment-config/settings/{env_name}",
            json={"value": value},
        )
        assert r.status_code == 200, r.text
        assert value not in r.text

    paths = [
        f"{API_PREFIX}/settings",
        f"{API_PREFIX}/environment-config",
        f"{API_PREFIX}/environment-config/schema",
        f"{API_PREFIX}/environment-config/restart-status",
        f"{API_PREFIX}/health",
        f"{API_PREFIX}/system/capabilities",
        "/openapi.json",
    ]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, (path, response.status_code, response.text[:200])
        for value in seeds.values():
            assert value not in response.text, f"{path} leaked a seeded secret"

    root = Path(__file__).resolve().parents[1] / "frontend"
    scanned = 0
    for folder in ("dist", "src"):
        base = root / folder
        if not base.is_dir():
            continue
        for candidate in base.rglob("*"):
            if not candidate.is_file() or candidate.stat().st_size > 2_000_000:
                continue
            if candidate.suffix.lower() not in {
                    ".html", ".js", ".mjs", ".css", ".json", ".map", ".svg", ".ts", ".tsx"}:
                continue
            content = candidate.read_text(encoding="utf-8", errors="ignore")
            scanned += 1
            for value in seeds.values():
                assert value not in content, f"{candidate} contains a seeded secret"
    assert scanned > 0


def test_exception_responses_and_log_files_redact_seeded_secrets(tmp_path):
    secret_a = "dummy-openai-exc-seed-9a8b7c"
    secret_b = "dummy-access-exc-seed-6d5e4f"
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'boom.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "boom.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        openai_compatible_api_key=secret_a,
        api_access_key=secret_b,
    )
    settings.ensure_dirs()
    app = create_app(settings=settings)

    @app.get(f"{API_PREFIX}/_test_boom")
    def _boom():
        raise RuntimeError(f"provider failed with key {secret_a} and bearer {secret_b}")

    @app.get(f"{API_PREFIX}/_test_bad")
    def _bad():
        raise ValueError(f"bad configuration value {secret_b}")

    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            boom = client.get(f"{API_PREFIX}/_test_boom")
            assert boom.status_code == 500
            assert secret_a not in boom.text and secret_b not in boom.text
            assert "***redacted***" in boom.text
            bad = client.get(f"{API_PREFIX}/_test_bad")
            assert bad.status_code == 400
            assert secret_b not in bad.text and "***redacted***" in bad.text

        log_path = Path(settings.log_dir) / "lexresearch.log"
        log_text = log_path.read_text(encoding="utf-8")
        assert secret_a not in log_text and secret_b not in log_text
        assert "***redacted***" in log_text
        assert "Traceback" in log_text or "RuntimeError" in log_text
    finally:
        for handler in list(logging.getLogger().handlers):
            if getattr(handler, "_lrp_ops_handler", False):
                logging.getLogger().removeHandler(handler)
                handler.close()
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved
