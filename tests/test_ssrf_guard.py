"""The SSRF matrix: schemes, private ranges, redirects and the one allowed local exception."""
from __future__ import annotations

import pytest

from legalresearch.config import Settings
from legalresearch.providers import http as http_mod
from legalresearch.providers.http import HttpGateway, UnsafeURLError, validate_outbound_url


class FakeResponse:
    def __init__(self, status_code=200, body="{}", headers=None, url="https://api.openalex.org/works"):
        self.status_code = status_code
        self.text = body
        self.content = body.encode()
        self.headers = headers or {}
        self.url = url


def _settings(tmp_path):
    return Settings(data_dir=tmp_path, cache_dir=tmp_path / "cache", offline_mode=False,
                    respect_robots_txt=False, http_max_retries=1,
                    request_min_interval_ms={"openalex": 0})


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "ftp://example.org/x",
    "data:text/html,<b>x</b>",
    "gopher://example.org/",
    "javascript:alert(1)",
    "/relative/path",
    "https://",
    "http://example.org/x",
])
def test_non_https_and_hostless_urls_are_refused(url):
    with pytest.raises(UnsafeURLError):
        validate_outbound_url(url)


@pytest.mark.parametrize("url", [
    "https://10.1.2.3/",
    "https://172.16.5.4/",
    "https://172.31.0.9/",
    "https://192.168.1.10/",
    "https://169.254.169.254/latest/meta-data",
    "https://127.0.0.1:8000/",
    "https://[::1]/",
    "https://[fe80::1]/",
    "http://metadata.google.internal/computeMetadata/v1/",
    "https://printer.local/",
])
def test_private_loopback_metadata_and_local_hosts_are_refused(url):
    with pytest.raises(UnsafeURLError):
        validate_outbound_url(url)


def test_the_ollama_loopback_exception_is_the_only_local_http():
    assert validate_outbound_url("http://127.0.0.1:11434/api/tags")
    with pytest.raises(UnsafeURLError):
        validate_outbound_url("http://127.0.0.1:11435/api/tags")


def test_a_public_https_url_passes(tmp_path, monkeypatch):
    seen = []

    def fake_get(url, *args, **kwargs):
        seen.append((url, kwargs.get("allow_redirects")))
        return FakeResponse(200, '{"results": []}', url=url)

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    gw = HttpGateway(None, None, _settings(tmp_path))
    result = gw.get("https://api.openalex.org/works", provider="openalex")
    assert result.status_code == 200
    assert seen and seen[0][1] is False, "redirects must be followed manually, hop by hop"


def test_a_redirect_to_a_private_address_is_refused_before_the_second_call(tmp_path, monkeypatch):
    calls = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return FakeResponse(302, "", headers={"Location": "https://169.254.169.254/latest"},
                                url=url)
        return FakeResponse(200, "{}", url=url)

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(UnsafeURLError):
        gw.get("https://api.openalex.org/redirect", provider="openalex")
    assert len(calls) == 1


def test_redirect_chain_is_capped(tmp_path, monkeypatch):
    def fake_get(url, *args, **kwargs):
        return FakeResponse(302, "", headers={"Location": "https://api.openalex.org/next"},
                            url=url)

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(UnsafeURLError, match="redirects"):
        gw.get("https://api.openalex.org/start", provider="openalex")


def test_gateway_refuses_a_relative_target_without_calling_transport(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(http_mod.requests, "get", lambda *a, **k: calls.append(a))
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(UnsafeURLError):
        gw.get("file:///etc/passwd", provider="openalex")
    assert calls == []
