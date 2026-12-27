"""Phase 1.2: profile defaults/reset, read-only capability snapshot and zero-budget display."""
from __future__ import annotations

import json

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from legalresearch.api import deps
from legalresearch.api.app import create_app
from legalresearch.api.routes import environment as environment_routes
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url

API_PREFIX = "/api/v1"
HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}


@pytest.fixture
def api(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'visibility.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "visibility.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        backup_dir=tmp_path / "data" / "backups",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        default_project_budget_inr=0.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        enable_scheduler=False,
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


def _new_project(client, code: str) -> str:
    response = client.post(f"{API_PREFIX}/projects", json={
        "title": "Capability and Budget Visibility Test Project",
        "research_problem": "Does the snapshot show zero budgets as zero?",
        "jurisdiction": "India",
        "comparators": ["Singapore"],
        "keywords": ["budget", "capabilities"],
        "code": code,
    })
    assert response.status_code == 201, response.text
    return response.json()["project"]["code"]


def test_profile_defaults_and_reset_are_versioned_and_keep_history(api):
    client, _, _ = api

    defaults = client.get(f"{API_PREFIX}/profile/defaults")
    assert defaults.status_code == 200, defaults.text
    shipped = defaults.json()
    assert shipped["status"] == "ok"
    assert len(shipped["profile"]["research_areas"]) == 4
    assert shipped["profile"]["weekly_hours"] == 0.0
    assert shipped["profile"]["budget_inr"] == 0.0
    assert shipped["profile"]["version"] == 0

    saved = client.put(f"{API_PREFIX}/profile", json={
        "display_name": "Asha Rao",
        "affiliation": "Example Law School",
        "interests": ["platform accountability"],
        "research_areas": [{"name": "Platform law", "weight": 9,
                            "sub_interests": ["intermediary liability"]}],
        "avoid_areas": ["tax"],
        "publication_preferences": {"open_access": True, "max_apc_inr": 5000},
        "weekly_hours": 18,
        "budget_inr": 900,
        "actor": "Asha Rao",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 1

    second = client.put(f"{API_PREFIX}/profile", json={"budget_inr": 450, "actor": "Asha Rao"})
    assert second.status_code == 200, second.text
    assert second.json()["version"] == 2

    reset = client.post(f"{API_PREFIX}/profile/reset", json={"actor": "Asha Rao"})
    assert reset.status_code == 200, reset.text
    body = reset.json()
    assert body["status"] == "reset"
    assert body["version"] == 3
    profile = body["profile"]
    assert len(profile["research_areas"]) == 4
    assert [a["key"] for a in profile["research_areas"]] == [
        "corporate_commercial", "automobile_mobility", "ai_technology", "financial_regulatory",
    ]
    assert profile["interests"] == []
    assert profile["avoid_areas"] == []
    assert profile["publication_preferences"] == {}
    assert profile["weekly_hours"] == 0.0
    assert profile["budget_inr"] == 0.0
    # Identity fields survive a reset; only research preferences return to shipped defaults.
    assert profile["display_name"] == "Asha Rao"
    assert profile["affiliation"] == "Example Law School"

    history = client.get(f"{API_PREFIX}/profile/history").json()
    assert history["version"] == 3
    assert [entry["version"] for entry in history["history"]] == [3, 2, 1]
    reset_entry = history["history"][0]
    assert reset_entry["note"] == "reset to shipped default profile"
    assert "research_areas" in reset_entry["changed_fields"]
    assert "budget_inr" in reset_entry["changed_fields"]

    # Resetting again is another recorded version, never a deletion.
    again = client.post(f"{API_PREFIX}/profile/reset", json={"actor": "Asha Rao"})
    assert again.status_code == 200, again.text
    assert again.json()["version"] == 4
    assert len(again.json()["history"]) == 4

    # An earlier version can still be restored after a reset (history is complete).
    reverted = client.post(f"{API_PREFIX}/profile/revert",
                           json={"version": 1, "actor": "Asha Rao"})
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["version"] == 5
    assert reverted.json()["profile"]["interests"] == ["platform accountability"]
    assert reverted.json()["profile"]["budget_inr"] == 900


def test_capabilities_snapshot_is_read_only_and_shows_zero_budget(api):
    client, _, _ = api
    code = _new_project(client, "VISIBILITY-TEST")

    with session_scope() as session:
        before = {
            "cost_entries": int(session.scalar(
                select(func.count()).select_from(models.CostEntry)) or 0),
            "api_usage": int(session.scalar(
                select(func.count()).select_from(models.ApiUsage)) or 0),
            "approvals": int(session.scalar(
                select(func.count()).select_from(models.ApprovalRecord)) or 0),
        }

    response = client.get(f"{API_PREFIX}/system/capabilities")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["read_only"] is True
    assert "no provider requests" in body["note"]

    providers_view = client.get(f"{API_PREFIX}/providers").json()
    registry_ids = [row["id"] for row in providers_view["providers"]]
    snapshot_ids = [row["id"] for row in body["providers"]["providers"]]
    assert snapshot_ids == registry_ids
    assert body["providers"]["count"] == len(registry_ids) == 21
    assert body["providers"]["credential_values_included"] is False
    for row in body["providers"]["providers"]:
        assert isinstance(row.get("key_configured"), bool)
        assert not any("key" in key and key != "key_configured" and "requires" not in key
                       and "offline" not in key for key in row)

    assert body["network"] == {"offline_mode": True, "allow_paid_apis": False}
    budget = body["budget"]
    assert budget["network"]["allow_paid_apis"] is False
    assert budget["defaults"]["paid_api_budget_inr"] == 0.0
    assert budget["project_count"] == 1
    row = budget["projects"][0]
    assert row["code"] == code
    assert row["budget_max_inr"] == 0.0
    assert row["paid_api_budget_inr"] == 0.0
    assert row["paid_api_spent_inr"] == 0.0
    assert row["zero_budget"] is True
    assert budget["zero_budget_projects"] == 1

    environment = body["environment"]
    assert environment["status"] == "ok"
    assert environment["setting_count"] == len(Settings.model_fields)
    assert environment["group_count"] == 8
    assert environment["values_included"] is False
    assert environment["secrets_exposed"] is False
    assert "value" not in json.dumps(environment.get("pending", []))

    assert body["backups"]["count"] == 0
    assert body["backups"]["healthy"] is False

    # A snapshot is read-only: it cannot be POSTed and it leaves the ledger untouched.
    assert client.post(f"{API_PREFIX}/system/capabilities", json={}).status_code == 405
    with session_scope() as session:
        after = {
            "cost_entries": int(session.scalar(
                select(func.count()).select_from(models.CostEntry)) or 0),
            "api_usage": int(session.scalar(
                select(func.count()).select_from(models.ApiUsage)) or 0),
            "approvals": int(session.scalar(
                select(func.count()).select_from(models.ApprovalRecord)) or 0),
        }
    assert after == before


def test_capabilities_never_return_saved_secret_values(api):
    client, _, env_path = api
    secret_one = "dummy-capability-secret-one-91ab"
    secret_two = "dummy-capability-secret-two-44cd"
    env_path.write_text(
        f"LRP_API_ACCESS_KEY={secret_one}\nLRP_OPENAI_COMPATIBLE_API_KEY={secret_two}\n",
        encoding="utf-8",
    )

    response = client.get(f"{API_PREFIX}/system/capabilities")
    assert response.status_code == 200, response.text
    text = response.text
    assert secret_one not in text
    assert secret_two not in text
    environment = response.json()["environment"]
    assert environment["status"] == "ok"
    assert environment["secrets_exposed"] is False
    assert environment["values_included"] is False
    assert "LRP_API_ACCESS_KEY" in environment["pending"]
    assert all(item.startswith("LRP_") for item in environment["pending"])


def test_backup_and_config_validation_controls_exist_without_secrets(api):
    client, _, env_path = api
    backup = client.post(f"{API_PREFIX}/ops/backups", json={"label": "phase1"})
    assert backup.status_code == 201, backup.text
    name = backup.json()["backup"]["name"]
    verified = client.post(f"{API_PREFIX}/ops/backups/{name}/verify")
    assert verified.status_code == 200, verified.text
    assert verified.json().get("ok") is True

    secret = "dummy-validation-secret-77ef"
    validated = client.post(
        f"{API_PREFIX}/environment-config/settings/LRP_OPENAI_COMPATIBLE_API_KEY/validate",
        json={"value": secret}, headers=HUMAN,
    )
    assert validated.status_code == 200, validated.text
    assert secret not in validated.text
    schema = client.get(f"{API_PREFIX}/environment-config/schema")
    assert schema.status_code == 200
    assert "value" not in schema.text
    assert env_path.exists() is False, "validation must not write .env"
