"""The API socket is loopback unless an operator deliberately opens it (SEC-02).

One helper decides this for every entry point, so a future route cannot grow a second policy.
A LAN bind is allowed only with both ``api_require_key`` and a non-empty key, because the same
socket exposes every approval, cost record and evidence row.
"""
from __future__ import annotations

import pytest

from legalresearch.api.app import create_app
from legalresearch.config import BindRefused, Settings, effective_bind


@pytest.fixture
def settings(tmp_path):
    s = Settings(data_dir=tmp_path / "d", database_path=tmp_path / "d" / "bind.db",
                 upload_dir=tmp_path / "d/u", cache_dir=tmp_path / "d/c",
                 output_dir=tmp_path / "d/o", export_dir=tmp_path / "d/e",
                 log_dir=tmp_path / "d/l")
    s.ensure_dirs()
    return s


@pytest.mark.parametrize("host", ["", None, "127.0.0.1", "localhost", "::1"])
def test_loopback_and_blank_hosts_resolve_to_the_loopback_default(host, settings):
    assert effective_bind(host, settings) == "127.0.0.1"


def test_the_app_factory_reports_the_loopback_bind(settings):
    app = create_app(settings=settings)
    assert app.state.bind_host == "127.0.0.1"


def test_a_lan_bind_without_a_key_is_refused(settings):
    with pytest.raises(BindRefused) as exc:
        effective_bind("0.0.0.0", settings)
    assert "local research workspace" in str(exc.value)


def test_a_require_key_flag_without_the_key_still_refuses(settings):
    settings.api_require_key = True
    with pytest.raises(BindRefused):
        effective_bind("0.0.0.0", settings)


def test_a_lan_bind_with_flag_and_key_is_allowed(settings):
    settings.api_require_key = True
    settings.api_access_key = "operator-supplied-placeholder"
    assert effective_bind("0.0.0.0", settings) == "0.0.0.0"
