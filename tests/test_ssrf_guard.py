"""The SSRF matrix: schemes, private ranges, redirects and the one allowed local exception.

Two halves. The first is the outbound policy a provider call runs under. The second is the part of
the policy that only exists because a check on a name is not a check on a connection: the answers
that passed validation are the answers that get dialled, the body is read under a bound, and the
calls that are *not* provider traffic -- the local model runtime, the desktop connector, the
diagnostics probe -- are held to the same rule as everything else. A last test reads the tree so
that a module added next year cannot reopen a path this one closed.
"""
from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest
import requests

from legalresearch.config import Settings
from legalresearch.providers import http as http_mod
from legalresearch.providers.http import (
    HttpGateway,
    ProviderUnavailable,
    ResponseTooLarge,
    UnsafeURLError,
    pinned_dns,
    read_capped,
    safe_request,
    validate_local_service_url,
    validate_outbound_url,
)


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


def _resolver(ip_by_host: dict[str, str]):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        ip = ip_by_host.get(host, "93.184.216.34")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, int(port)))]
    return fake_getaddrinfo


def test_a_hostname_resolving_to_a_private_ip_is_refused(monkeypatch):
    monkeypatch.setattr(http_mod.socket, "getaddrinfo",
                        _resolver({"rebind.example": "10.0.0.7"}))
    with pytest.raises(UnsafeURLError, match="private"):
        validate_outbound_url("https://rebind.example/works")


def test_a_hostname_with_any_private_dns_answer_is_refused(monkeypatch):
    def mixed(host, port, *args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port))),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.0.9", int(port))),
        ]
    monkeypatch.setattr(http_mod.socket, "getaddrinfo", mixed)
    with pytest.raises(UnsafeURLError, match="private"):
        validate_outbound_url("https://mixed.example/works")


def test_a_redirect_to_a_hostname_resolving_private_is_never_followed(tmp_path, monkeypatch):
    monkeypatch.setattr(http_mod.socket, "getaddrinfo",
                        _resolver({"evil.example": "169.254.169.254"}))
    calls = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return FakeResponse(302, "", headers={"Location": "https://evil.example/latest"},
                                url=url)
        return FakeResponse(200, "{}", url=url)

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(UnsafeURLError, match="private"):
        gw.get("https://api.openalex.org/redirect", provider="openalex")
    assert len(calls) == 1


def test_a_refused_target_is_recorded_not_only_raised(tmp_path, monkeypatch):
    """The blocked call has to be findable later, or "refused" and "never asked" look identical."""
    monkeypatch.setattr(http_mod.requests, "get",
                        lambda *a, **k: pytest.fail("a request was made to a metadata address"))
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(UnsafeURLError):
        gw.get("https://169.254.169.254/latest/meta-data", provider="openalex")
    assert len(gw.usage_log) == 1
    row = gw.usage_log[0]
    assert row.status == "BLOCKED" and row.blocked is True
    assert "private/loopback" in row.block_reason


def test_a_refused_redirect_hop_is_recorded_against_the_caller_asked_for(tmp_path, monkeypatch):
    """The reason names the hop that was stopped; the row stays attached to the requested URL."""

    def fake_get(url, *args, **kwargs):
        return FakeResponse(302, "", headers={"Location": "https://169.254.169.254/latest"}, url=url)

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(UnsafeURLError, match="private"):
        gw.get("https://api.openalex.org/redirect", provider="openalex")
    row = gw.usage_log[-1]
    assert row.status == "BLOCKED" and row.blocked is True
    assert "169.254.169.254" in row.block_reason
    assert row.endpoint.startswith("https://api.openalex.org/redirect")


# ============================================================== the local-service policy
#
# `LRP_OLLAMA_BASE_URL`, the Zotero probe's base URL and the diagnostics endpoint all take a URL
# from configuration or from a request body, none of which passes the settings validator. The guard
# that matters is the one on the fetch.


def test_a_local_runtime_url_that_leaves_the_machine_is_refused(monkeypatch):
    monkeypatch.setattr(http_mod.socket, "getaddrinfo",
                        _resolver({"runtime.example": "203.0.113.9"}))
    with pytest.raises(UnsafeURLError, match="stay on this machine"):
        validate_local_service_url("http://runtime.example:11434/api/tags",
                                   field="the local Ollama runtime")


def test_a_local_runtime_on_any_loopback_port_passes():
    assert validate_local_service_url("http://127.0.0.1:54321/api/tags")


def test_a_name_that_reads_as_local_is_resolved_before_it_is_believed(monkeypatch):
    """The charter guardrail, written as a test: a hostname is not evidence of where it points."""
    monkeypatch.setattr(http_mod.socket, "getaddrinfo",
                        _resolver({"localhost": "203.0.113.9"}))
    with pytest.raises(UnsafeURLError, match="stay on this machine"):
        validate_local_service_url("http://localhost:11434/api/tags")
    # The same poisoned name reaches the provider exception for plain http on 23119, which is written
    # as a loopback allowance and is only one if the answer is in fact loopback.
    with pytest.raises(UnsafeURLError, match="local service"):
        validate_outbound_url("http://localhost:23119/zotero")


@pytest.mark.parametrize("url", [
    "https://[::ffff:127.0.0.1]/works",
    "https://[2002:7f00:1::]/works",
    "https://[64:ff9b::7f00:1]/works",
    "https://[::1]/works",
    "https://[fe80::dead:beef]/works",
])
def test_an_address_written_in_another_form_is_still_this_machine(url):
    """6to4, NAT64 and IPv4-mapped literals name this host while reading as global."""
    with pytest.raises(UnsafeURLError, match="private"):
        validate_outbound_url(url)


def test_a_name_that_encodes_an_address_is_checked_by_resolving_it(monkeypatch):
    """`127.0.0.1.nip.io` and its like exist to turn a name into an address at DNS time."""
    monkeypatch.setattr(http_mod.socket, "getaddrinfo",
                        _resolver({"127.0.0.1.nip.io": "127.0.0.1"}))
    with pytest.raises(UnsafeURLError, match="private"):
        validate_outbound_url("https://127.0.0.1.nip.io/works")


# ============================================================================= read bound


class _Stub:
    """A response as the guard sees it: a status, headers, and a body it may not read all of."""

    def __init__(self, status_code=200, body=b"", headers=None, stream=None):
        self.status_code = status_code
        self.content = body
        self.headers = dict(headers or {})
        self.encoding = "utf-8"
        self.closed = False
        if stream is not None:
            # Only a streamed double advertises `iter_content`: the guard reads that attribute to
            # decide whether there is a live socket it can stop early.
            self.iter_content = lambda chunk_size=0: iter(stream)

    def close(self):
        self.closed = True


def test_a_declared_body_over_the_bound_is_refused_before_it_is_read():
    stub = _Stub(headers={"Content-Length": "20000000"})
    with pytest.raises(ResponseTooLarge, match="over the"):
        read_capped(stub, 256 * 1024, url="https://api.example.test/doc")
    assert stub.closed is True, "a refused body still has to release the connection"


def test_a_streamed_body_past_the_bound_stops_at_the_bound():
    stub = _Stub(stream=[b"y" * 4096] * 10)
    with pytest.raises(ResponseTooLarge, match="streamed past"):
        read_capped(stub, 8192, url="https://api.example.test/doc")
    assert stub.closed is True


def test_a_body_under_the_bound_is_returned_whole():
    assert read_capped(_Stub(body=b'{"ok": true}'), 4096, url="https://x.test") == b'{"ok": true}'


def test_a_provider_fetch_reports_an_oversized_answer_as_unavailable(tmp_path, monkeypatch):
    """The bound is enforced on the path that reads the answer, not only inside the helper."""
    monkeypatch.setattr(http_mod.requests, "get",
                        lambda url, **kw: _Stub(200, stream=[b"z" * 4096] * 8))
    gw = HttpGateway(None, None, _settings(tmp_path))
    with pytest.raises(ProviderUnavailable, match="bound"):
        gw.get("https://api.openalex.org/huge", provider="openalex", max_bytes=8192)


# ============================================================================ DNS pinning


def _moving(first: str, then: str):
    """A resolver that changes its answer after the first lookup: the rebinding case."""
    seen = {"n": 0}

    def resolve(host, port, *args, **kwargs):
        seen["n"] += 1
        ip = first if seen["n"] == 1 else then
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, int(port)))]

    return resolve


def test_a_name_that_moves_between_validation_and_connection_is_pinned(monkeypatch):
    monkeypatch.setattr(http_mod, "_REAL_GETADDRINFO",
                        _moving("93.184.216.34", "169.254.169.254"))
    with pinned_dns("rebind.example", 443, ("93.184.216.34",)):
        dialed = [a[4][0] for a in socket.getaddrinfo("rebind.example", 443)]
    assert dialed == ["93.184.216.34"], "the validated answer is the address that must be dialled"
    after = [a[4][0] for a in socket.getaddrinfo("rebind.example", 443)]
    assert after == ["169.254.169.254"], "the pin belongs to the call that set it, not the process"


def test_an_unpinned_lookup_goes_to_the_resolver_untouched(monkeypatch):
    monkeypatch.setattr(http_mod, "_REAL_GETADDRINFO",
                        _resolver({"other.example": "169.254.169.254"}))
    with pinned_dns("pinned.example", 443, ("93.184.216.34",)):
        other = [a[4][0] for a in socket.getaddrinfo("other.example", 443)]
    assert other == ["169.254.169.254"], "the shim has to be a pin, not a global resolver cache"


def test_a_pinned_name_that_stops_answering_is_refused(monkeypatch):
    monkeypatch.setattr(http_mod, "_REAL_GETADDRINFO", lambda *a, **k: [])
    with pytest.raises(UnsafeURLError, match="resolved to nothing"):
        with pinned_dns("gone.example", 443, ("93.184.216.34",)):
            socket.getaddrinfo("gone.example", 443)


def test_the_pin_reaches_the_transport_of_a_real_call(monkeypatch):
    """Not a unit test of the shim: the lookup a request would make at socket time."""
    monkeypatch.setattr(http_mod, "_REAL_GETADDRINFO",
                        _moving("93.184.216.34", "169.254.169.254"))
    dialed: list[str] = []

    def fake_get(url, **kwargs):
        dialed.extend(a[4][0] for a in socket.getaddrinfo("models.example.test", 443))
        return _Stub(200, b'{"ok": true}')

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    out = safe_request("get", "https://models.example.test/ping", local_only=False,
                       field="the model endpoint")
    assert out.status_code == 200 and out.json() == {"ok": True}
    assert dialed == ["93.184.216.34"], "the call dialled the answer it validated, not the new one"


# ====================================================================== shared egress call


def test_safe_request_refuses_a_metadata_address_before_any_socket(monkeypatch):
    monkeypatch.setattr(http_mod.requests, "get",
                        lambda *a, **k: pytest.fail("a request was made to a metadata address"))
    with pytest.raises(UnsafeURLError, match="stay on this machine"):
        safe_request("get", "http://169.254.169.254:11434/api/tags")


def test_safe_request_refuses_a_redirect_and_sends_exactly_one_request(monkeypatch):
    sent: list[dict] = []

    def fake_get(url, **kwargs):
        sent.append(kwargs)
        return _Stub(302, b"", {"Location": "http://169.254.169.254/latest/meta-data"})

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    with pytest.raises(UnsafeURLError, match="redirect"):
        safe_request("get", "http://127.0.0.1:11434/api/tags")
    assert len(sent) == 1 and sent[0]["allow_redirects"] is False


def test_safe_request_keeps_the_timeout_and_headers_the_caller_asked_for(monkeypatch):
    sent: list[dict] = []

    def fake_post(url, **kwargs):
        sent.append(kwargs)
        return _Stub(200, b'{"ok": 1}')

    monkeypatch.setattr(http_mod.requests, "post", fake_post)
    out = safe_request("post", "http://127.0.0.1:11434/api/generate", json_body={"a": 1},
                       headers={"X-Test": "1"}, timeout=1.5)
    assert out.status_code == 200
    assert sent[0]["timeout"] == 1.5 and sent[0]["headers"] == {"X-Test": "1"}
    assert sent[0]["json"] == {"a": 1}


# ============================================================ the three former bypass sites


def test_the_model_gateway_refuses_a_runtime_url_pointing_at_the_metadata_service(monkeypatch):
    """Until this card the gateway opened its own socket, outside every provider guard."""
    from legalresearch.llm.gateway import LLMGateway, ModelUnavailable

    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: pytest.fail("a prompt left for a metadata address"))
    gw = LLMGateway(settings=Settings(llm_backend="ollama", offline_mode=False,
                                      ollama_base_url="http://169.254.169.254:11434"))
    with pytest.raises(ModelUnavailable) as caught:
        gw._call_ollama("write a paragraph", "", None, None)
    assert caught.value.status == "BLOCKED"


def test_the_hosted_model_call_refuses_an_endpoint_resolving_to_a_private_range(monkeypatch):
    from legalresearch.llm.gateway import LLMGateway, ModelUnavailable

    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: pytest.fail("a prompt was posted to a private address"))
    monkeypatch.setattr(http_mod.socket, "getaddrinfo",
                        _resolver({"models.example.test": "10.1.2.3"}))
    gw = LLMGateway(settings=Settings(
        llm_backend="openai_compatible", offline_mode=False,
        openai_compatible_base_url="https://models.example.test/v1",
        openai_compatible_api_key="key-set-by-the-operator", openai_compatible_model="m"))
    with pytest.raises(ModelUnavailable) as caught:
        gw._call_openai_compatible("write a paragraph", "", None, None)
    assert caught.value.status == "BLOCKED"


def test_diagnostics_reports_a_refused_runtime_url_as_refused_not_down():
    """Two different answers, and the operator can only act on the right one."""
    from legalresearch.ops import diagnostics

    out = diagnostics.probe_model(Settings(llm_backend="ollama", offline_mode=False,
                                           ollama_base_url="http://169.254.169.254:11434"))
    assert out["status"] == "refused" and out["tested"] is False and out["reachable"] is False


def test_the_desktop_connector_probe_raises_a_policy_refusal_rather_than_a_health_row():
    """A refused target must not be filed as "the tool is unreachable"."""
    from legalresearch.research_tools.registry import check_zotero_local

    with pytest.raises(UnsafeURLError, match="stay on this machine"):
        check_zotero_local("http://169.254.169.254:23119")


def test_the_model_status_page_says_why_a_base_url_was_refused(monkeypatch):
    from legalresearch.llm.gateway import LLMGateway

    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("a probe was sent"))
    gw = LLMGateway(settings=Settings(llm_backend="ollama", offline_mode=False,
                                      ollama_base_url="http://169.254.169.254:11434"))
    info = gw.installed_models()
    assert info["tested"] is True and info["reachable"] is False
    assert "stay on this machine" in info["error"]


# ================================================================== the audit stays true
#
# TASK-01 asks for every outbound path to be audited; a one-time audit is worth nothing the next
# time someone adds a call. The policy is only a policy if every socket in the product is opened by
# the one module that enforces it, so this test reads the tree and refuses a dial that skips it.


def test_only_the_egress_module_opens_a_socket_in_production_code():
    root = Path(__file__).resolve().parents[1]
    dialling = re.compile(r"\brequests\.(get|post|put|patch|delete|head|request)\s*\("
                          r"|\burlopen\s*\(|\bhttpx\.|\burllib3\.")
    offenders = []
    for folder in ("src", "scripts"):
        for path in sorted((root / folder).rglob("*.py")):
            if path.parent.name == "providers" and path.name == "http.py":
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if line.lstrip().startswith("#"):
                    continue
                if dialling.search(line):
                    offenders.append(f"{path.relative_to(root)}:{lineno}")
    assert offenders == [], (
        "outbound calls must go through legalresearch.providers.http, which validates the target, "
        "pins DNS to the validated answer, refuses redirects and bounds the body: "
        + ", ".join(offenders))
