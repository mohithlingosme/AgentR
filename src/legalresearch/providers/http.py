"""Polite, budget-aware HTTP gateway shared by every provider adapter.

Responsibilities:
  * per-host minimum interval (polite pool) and Retry-After handling;
  * robots.txt respect, with an explicit recorded decision either way;
  * on-disk response cache so re-runs cost nothing and do not re-hit a provider;
  * one ApiUsage row per attempt, with secrets masked;
  * a cost-controller precheck before anything leaves the machine.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import socket
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib import robotparser
from urllib.parse import urlencode, urljoin, urlparse

import requests
from sqlalchemy.orm import Session

from legalresearch import deadline as step_deadline
from legalresearch.cancellation import checkpoint as check_cancelled
from legalresearch.config import get_settings
from legalresearch.cost import task_budget
from legalresearch.cost.ledger import CostController
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalState, CostClass
from legalresearch.domain.timeutils import utc_now

log = logging.getLogger(__name__)

_SECRET_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|authorization|key)", re.I)
_RETRYABLE = {429, 500, 502, 503, 504}
_HOST_LOCK = threading.Lock()
_LAST_HIT: dict[str, float] = {}
_ROBOTS: dict[str, Any] = {}

#: A body beginning with a tag is a markup document, not the JSON an adapter asked for.
_MARKUP_BOM = "\ufeff \t\r\n"


def _looks_like_html(body: Any) -> bool:
    """True for a markup document, judged on its first bytes only.

    Deliberately narrow: no valid JSON begins with ``<``, so a leading tag is enough to know the
    payload is a page. Reading only the head keeps the check cheap on a large document.
    """
    if not isinstance(body, str):
        return False
    head = body.lstrip(_MARKUP_BOM)[:512]
    return head.startswith("<") and ">" in head


class BlockedByBudget(RuntimeError):
    """A request was refused before it left the machine."""

    def __init__(self, reason: str, approval_id: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.approval_id = approval_id


class ProviderUnavailable(RuntimeError):
    def __init__(self, provider: str, detail: str, *, deferred: bool = False):
        super().__init__(f"{provider}: {detail}")
        self.provider = provider
        self.detail = detail
        #: The call was not made because the per-run ceiling is spent; resuming can still run it.
        #: Callers use this to checkpoint a stop without recording the job as failed/done.
        self.deferred = deferred


class UnsafeURLError(ValueError):
    """An outbound address failed the SSRF policy; nothing was sent."""


class ResponseTooLarge(RuntimeError):
    """A body crossed the read bound; the connection was closed and nothing was returned."""


#: Explicit loopback exceptions: the local Ollama server and the Zotero desktop connector,
#: both of which listen only on this machine. Everything else plain http is refused.
_LOCAL_HTTP = {("127.0.0.1", 11434), ("localhost", 11434), ("::1", 11434),
               ("127.0.0.1", 23119), ("localhost", 23119), ("::1", 23119)}
_LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
_BLOCKED_HOSTS = {"metadata.google.internal", "metadata", "instance-data", "instance-data.ec2.internal"}
_MAX_REDIRECTS = 5

#: Read bounds for one response. The provider gateway used to buffer whatever arrived, so a
#: hostile or mistaken endpoint could make a research run spend unbounded memory on a single
#: document; ``_cache_put`` capping at 4 MB is a cache rule, not a network defence.
MAX_TEXT_BYTES = 12 * 1024 * 1024
MAX_BINARY_BYTES = 64 * 1024 * 1024
#: A local-service probe answers with a few kilobytes of JSON. Anything larger is not the answer.
MAX_LOCAL_BYTES = 256 * 1024


def _embedded_ipv4(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """Every IPv4 address an IPv6 literal carries inside itself, for the forms that do.

    ``::ffff:127.0.0.1`` is already reported private by the standard library, but ``2002:7f00:1::``
    (6to4) and ``64:ff9b::7f00:1`` (NAT64) look global while naming this machine to any relay that
    translates them, and a Teredo address hides one host behind two.
    """
    if not isinstance(ip, ipaddress.IPv6Address):
        return []
    out: list[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped is not None:
        out.append(ip.ipv4_mapped)
    packed = ip.packed
    if packed[:2] == b"\x20\x02":
        out.append(ipaddress.IPv4Address(packed[2:6]))
    if packed[:3] == b"\x64\xff\x9b":
        out.append(ipaddress.IPv4Address(packed[12:16]))
    teredo = ip.teredo
    if teredo is not None:
        client, server = teredo
        out.extend([client, server])
    return [a for a in out if isinstance(a, ipaddress.IPv4Address)]


def _blocked_as(ip: ipaddress.IPv4Address | ipaddress.IPv6Address
                ) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address form that makes this destination machine-local, or ``None`` when it is public.

    Returns the offending address rather than a boolean so the refusal can name it: a 6to4 literal is
    refused because of the IPv4 inside it, and saying which is the difference between an operator
    understanding the block and working around it.
    """
    if (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified):
        return ip
    for inner in _embedded_ipv4(ip):
        hit = _blocked_as(inner)
        if hit is not None:
            return hit
    return None


# ------------------------------------------------------------------ DNS pinning
#
# Validating a name and then handing the name to the transport leaves a window: the second
# resolution -- the one that actually chooses the socket -- can answer differently (TTL 0, or a
# resolver an attacker influences). The guard is only real if the address that was checked is the
# address that is connected to. `_PINNED` holds, per thread, the answers that passed validation for
# the host+port currently being fetched, and the shim below substitutes them for the resolver's.
# The shim is installed once, on import, and forwards every lookup that this thread has not pinned.

_PINNED: threading.local = threading.local()
#: What the most recent successful validation saw for a name, so the gateway can pin the answers it
#: checked without resolving a second time. Tests that stub the validator leave this empty, which
#: turns the pin into a no-op rather than a hidden DNS dependency.
_VERIFIED: threading.local = threading.local()
_REAL_GETADDRINFO = socket.getaddrinfo


def _host_port(url: str, parsed=None) -> tuple[str, int]:
    parsed = parsed or urlparse(url or "")
    host = (parsed.hostname or "").lower().strip(".")
    scheme = (parsed.scheme or "").lower()
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        port = 0
    return host, port


def _remember(host: str, port: int, addresses: Sequence[str]) -> None:
    pins = getattr(_VERIFIED, "pins", None)
    if pins is None:
        pins = {}
        _VERIFIED.pins = pins
    pins[(host, port)] = tuple(addresses)


def _remembered(host: str, port: int) -> tuple[str, ...]:
    return getattr(_VERIFIED, "pins", {}).get((host, port), ())


def _pinned_getaddrinfo(host, port, *args, **kwargs):
    answers = _REAL_GETADDRINFO(host, port, *args, **kwargs)
    pins = getattr(_PINNED, "pins", None)
    if not pins:
        return answers
    try:
        key = (str(host).lower().strip("."), int(port))
    except (TypeError, ValueError):
        return answers
    pinned = pins.get(key)
    if pinned is None:
        return answers
    if not answers:
        raise UnsafeURLError(f"{host} resolved to nothing while pinned to {', '.join(pinned)}")
    kept = [a for a in answers if a[4][0].lower().strip(".") in pinned]
    if kept:
        return kept
    # The name moved between validation and connection. Rebind to the validated address rather than
    # following the new answer: that is the whole point of pinning.
    family, socktype, proto, _canon = answers[0][:4]
    return [(family, socktype, proto, "", (ip, 0, 0, 0)) for ip in pinned
            if (family == socket.AF_INET6) == (":" in ip)]


if getattr(socket, "getaddrinfo", None) is not _pinned_getaddrinfo:
    socket.getaddrinfo = _pinned_getaddrinfo


@contextmanager
def pinned_dns(host: str, port: int, addresses: Sequence[str]) -> Iterator[None]:
    """Force this thread's connections to ``host:port`` to use only these validated addresses."""
    if not addresses:
        yield
        return
    found = getattr(_PINNED, "pins", None)
    pins: dict = {} if found is None else found
    fresh = found is None
    if fresh:
        _PINNED.pins = pins
    key = (str(host).lower().strip("."), int(port))
    previous = pins.get(key)
    pins[key] = {a.lower().strip(".") for a in addresses}
    try:
        yield
    finally:
        if previous is None:
            pins.pop(key, None)
        else:
            pins[key] = previous
        if fresh:
            pins.clear()
            _PINNED.pins = None


def _resolve(host: str, port: int) -> list[str]:
    try:
        # The module attribute, not the reference captured above: a resolver stub installed by a test
        # or by another guard has to be the one the policy actually sees, otherwise the policy is
        # checking answers nobody else would use.
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return []
    out: list[str] = []
    for info in infos:
        addr = str(info[4][0]).lower().strip(".")
        if addr not in out:
            out.append(addr)
    return out


def _checked_target(url: str, *, loopback_only: bool,
                    field: str) -> tuple[str, str, int, tuple[str, ...]]:
    """Validate one URL against the outbound policy and return ``(url, host, port, addresses)``.

    ``addresses`` is every answer the resolver gave for the name at validation time, which the
    caller pins for the connection. A name that does not resolve comes back empty and is allowed
    through: nothing can be connected to, and the transport will fail on it honestly.
    """
    parsed = urlparse(url or "")
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().strip(".")
    if not scheme or not parsed.netloc:
        raise UnsafeURLError(f"relative or hostless URL refused: {url[:120]}")
    if scheme not in ("https", "http"):
        raise UnsafeURLError(f"scheme {scheme!r} is not allowed")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURLError(f"invalid port in URL: {url[:120]}") from exc
    if host in _BLOCKED_HOSTS or host.endswith(".local"):
        raise UnsafeURLError(f"metadata/local hostname refused: {host}")
    if parsed.username or parsed.password:
        raise UnsafeURLError(f"credentials embedded in a URL are refused: {host}")

    addresses = _resolve(host, port)
    if loopback_only:
        named = host in _LOOPBACK_NAMES or _is_ip_literal(host)
        if not named and not addresses:
            # Unresolvable: the connection will fail on its own, and saying so is more useful here
            # than claiming a local-service verdict about a host we cannot see.
            return url, host, port, ()
        if not addresses or any(not ipaddress.ip_address(a).is_loopback for a in addresses):
            reached = ", ".join(addresses) or host
            raise UnsafeURLError(
                f"{field} must stay on this machine; {host} is not loopback ({reached})")
        if not 1 <= port <= 65535:
            raise UnsafeURLError(f"{field} names an invalid port: {port}")
        _remember(host, port, addresses)
        return url, host, port, tuple(addresses)

    local = (host, port) in _LOCAL_HTTP
    if scheme == "http" and not local:
        raise UnsafeURLError(f"only https is allowed (http refused): {host}")
    if local:
        # The plain-http exception is for a server on this machine, so the name has to answer with a
        # machine-local address. `localhost` in a hosts file, or a name that moved since the file was
        # written, must not turn the exception into a route out to the internet.
        for addr in addresses:
            try:
                ip = ipaddress.ip_address(addr)
            except ValueError:  # pragma: no cover - a non-IP answer cannot be dialled
                continue
            if not ip.is_loopback:
                raise UnsafeURLError(
                    f"{host}:{port} is allowed as a local service but resolves to {ip}")
        _remember(host, port, addresses)
        return url, host, port, tuple(addresses)
    for addr in addresses:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:  # pragma: no cover - non-IP answer cannot reach a private range
            continue
        hit = _blocked_as(ip)
        if hit is not None:
            where = str(ip) if hit == ip else f"{ip}, which carries {hit}"
            raise UnsafeURLError(f"{host} resolves to a private/loopback address ({where})")
    _remember(host, port, addresses)
    return url, host, port, tuple(addresses)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def validate_outbound_url(url: str) -> str:
    """Refuse local, private and non-https destinations before a socket is opened.

    A hostname that does not resolve is allowed through: it cannot be connected to, and the
    transport will fail on it. What is blocked is every address that *could* reach this machine,
    its LAN or a cloud metadata service, plus every scheme other than https.
    """
    return _checked_target(url, loopback_only=False, field="provider endpoint")[0]


def validate_local_service_url(url: str, *, field: str = "local service") -> str:
    """Refuse a local-runtime endpoint that is not in fact local.

    ``environment_config`` applies the same rule when a setting is *written*, but a base URL can
    also arrive from ``LRP_OLLAMA_BASE_URL`` or a direct ``Settings`` construction, so the fetch
    itself has to check. The guardrail is the charter's: a hostname that looks local is not proof,
    so the name is resolved and every answer has to be a loopback address.
    """
    return _checked_target(url, loopback_only=True, field=field)[0]


def _close(resp: Any) -> None:
    """Hand a response back so its socket is released.

    Stubbed responses in this repository's tests carry ``status_code`` and ``content`` but no
    ``close``; a guard that crashes on the double would be a guard nobody can test.
    """
    closer = getattr(resp, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception:  # noqa: BLE001 - releasing a socket must not fail the read
            pass


def read_capped(resp: Any, max_bytes: int, *, url: str) -> bytes:
    """Read a response body, closing the connection the moment it crosses the bound.

    Streamed responses stop at the bound instead of buffering past it. A stubbed response without
    ``iter_content`` (the test doubles and replay objects this repository uses) is measured after the
    fact, which still refuses an oversized body -- it just cannot save the memory.
    """
    declared = str((getattr(resp, "headers", None) or {}).get("Content-Length") or "")
    if declared.isdigit() and int(declared) > max_bytes:
        _close(resp)
        raise ResponseTooLarge(f"{mask_url(url)} declares {declared} bytes, over the {max_bytes} bound")
    if not hasattr(resp, "iter_content"):
        # A response double or a replay object carries its body already. Measure what it holds: that
        # still refuses an oversized answer, it just cannot save the memory on the way in.
        raw = getattr(resp, "content", None)
        if raw is None:
            raw = getattr(resp, "text", "") or ""
        if not isinstance(raw, bytes):
            raw = str(raw).encode("utf-8", "replace")
        if len(raw) > max_bytes:
            raise ResponseTooLarge(f"{mask_url(url)} returned {len(raw)} bytes, over the {max_bytes} bound")
        return raw
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_content(chunk_size=65_536):
        total += len(chunk)
        if total > max_bytes:
            _close(resp)
            raise ResponseTooLarge(
                f"{mask_url(url)} streamed past the {max_bytes}-byte bound; the body was discarded")
        chunks.append(chunk)
    return b"".join(chunks)


def _decode(resp: Any, raw: bytes) -> str:
    """Decode with the charset the endpoint declared, falling back to what requests inferred."""
    charset = getattr(resp, "encoding", None)
    if not charset:
        return raw.decode("utf-8", "replace")
    try:
        return raw.decode(charset, "replace")
    except (LookupError, TypeError, ValueError):  # pragma: no cover - a bogus charset header
        return raw.decode("utf-8", "replace")


@dataclass
class EgressResponse:
    """What a policy-checked call returned: status, the bounded body, and the declared type."""

    status_code: int
    body: bytes
    content_type: str

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8", "replace"))


def safe_request(method: str, url: str, *, json_body: Any = None, headers: dict | None = None,
                 timeout: float = 5.0, max_bytes: int = MAX_LOCAL_BYTES,
                 local_only: bool = True, field: str = "local service") -> EgressResponse:
    """One request that the outbound policy has to survive, wherever in the code it is made from.

    The provider path has its own budgeted, cached, audited gateway. This is the rule that has to
    hold for the calls that are *not* provider traffic -- the local model runtime, the desktop
    connector probe, the diagnostics endpoint -- which until now each opened their own socket with
    ``requests`` or ``urllib`` defaults: redirect-following (so one hop moved the request to any
    host the first one named) and unbounded reads. Same scheme/port/IP policy, DNS pinned to the
    validated answers, no redirects, capped body.

    Transport errors come back as ``requests`` exceptions for the caller to classify; a policy
    refusal is :class:`UnsafeURLError` and nothing is sent.
    """
    _checked, host, port, addresses = _checked_target(url, loopback_only=local_only, field=field)
    verb = (method or "get").upper()
    with pinned_dns(host, port, addresses):
        # Dispatched through requests.get/requests.post rather than requests.request because the
        # recorders in tests/test_offline_guard.py and tests/test_step_deadline.py replace those two
        # names; a call they cannot see would be a real socket in a test suite.
        if verb == "GET":
            resp = requests.get(url, headers=headers or {}, timeout=timeout,
                                allow_redirects=False)
        elif verb == "POST":
            resp = requests.post(url, json=json_body, headers=headers or {}, timeout=timeout,
                                 allow_redirects=False)
        else:
            resp = requests.request(verb, url, json=json_body, headers=headers or {},
                                    timeout=timeout, allow_redirects=False)
    try:
        if resp.status_code in (301, 302, 303, 307, 308):
            raise UnsafeURLError(
                f"{field} answered {resp.status_code} with a redirect, which is refused: "
                "a redirected local-service call can land on any host the first one names")
        return EgressResponse(
            status_code=resp.status_code,
            body=read_capped(resp, max_bytes, url=url),
            content_type=str((getattr(resp, "headers", None) or {}).get("Content-Type") or ""))
    finally:
        _close(resp)


@dataclass
class FetchResult:
    url: str
    status_code: int
    body: str
    from_cache: bool
    elapsed_ms: int
    bytes_in: int
    provider: str
    robots_checked: bool
    #: What the endpoint said it returned. Recorded rather than assumed, so an audit can tell a JSON
    #: API from a portal that answers 200 with a page (see `get_json`).
    content_type: str = ""

    def json(self) -> Any:
        return json.loads(self.body)


def mask_url(url: str) -> str:
    """Redact credential-shaped query values before anything is logged or stored."""
    if "?" not in url:
        return url
    base, _, query = url.partition("?")
    kept = []
    for pair in query.split("&"):
        key, sep, value = pair.partition("=")
        if sep and _SECRET_KEY_RE.search(key):
            kept.append(f"{key}=***")
        else:
            kept.append(pair)
    return f"{base}?{'&'.join(kept)}"


_URL_IN_TEXT_RE = re.compile(r"https?://[^\s'\")\]]+")


def mask_text(text: str) -> str:
    """Scrub credential-shaped query values out of free text that merely *contains* a URL.

    `requests` puts the failing URL, query string included, into its exception text. That text
    is stored on `ApiUsage.error` and echoed in an API error body, so a key that rode along in
    a query string would otherwise be readable by whoever sees the message.
    """
    if not text:
        return text
    return _URL_IN_TEXT_RE.sub(lambda m: mask_url(m.group(0)), text)


def mask_params(params: dict | None) -> dict:
    out: dict[str, Any] = {}
    for key, value in (params or {}).items():
        if _SECRET_KEY_RE.search(str(key)):
            out[str(key)] = "***" if value else ""
        elif str(key).lower() in {"mailto"}:
            out[str(key)] = _mask_email(str(value))
        else:
            text = str(value)
            out[str(key)] = text if len(text) <= 240 else text[:237] + "…"
    return out


def _mask_email(email: str) -> str:
    if "@" not in email:
        return "***" if email else ""
    local, _, domain = email.partition("@")
    head = local[:2] + "***" if len(local) > 2 else "***"
    return f"{head}@{domain}"


class CallCounter:
    """Thread-safe HTTP call count shared by worker gateways.

    The per-run request ceiling belongs to the run, not to a gateway instance. Discovery runs one
    gateway per provider group on worker threads, so without a shared counter each worker would
    receive the full ceiling and multiply it.
    """

    def __init__(self) -> None:
        self._value = 0
        self._lock = threading.Lock()

    def add(self, n: int = 1) -> int:
        with self._lock:
            self._value += int(n)
            return self._value

    @property
    def value(self) -> int:
        with self._lock:
            return self._value


class HttpGateway:
    def __init__(self, session: Session | None = None, project_id: int | None = None,
                 settings=None, *, call_counter: CallCounter | None = None,
                 run_id: int | None = None):
        self.session = session
        self.project_id = project_id
        self.settings = settings or get_settings()
        try:
            self.run_id = int(run_id) if run_id is not None else None
        except (TypeError, ValueError):
            self.run_id = None
        self.cost = CostController(session, project_id) if session and project_id else None
        self.cache_dir = Path(self.settings.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.calls_this_run = 0
        self.call_counter = call_counter
        #: Usage rows a session-less gateway could not write. Worker-thread search collects these
        #: and the main session persists them, so concurrency does not cost the audit trail its
        #: request rows (or let a worker touch the single-writer database).
        self.usage_log: list[models.ApiUsage] = []
        #: The usage row this gateway wrote last, so the caller that parses the payload can say
        #: how many records it held. Without that stamp `api_usage.records_returned` is a column
        #: of zeros, which reads as "every call returned nothing" to anyone auditing the run.
        self._last_usage = None

    def _calls_used(self) -> int:
        return self.call_counter.value if self.call_counter is not None else self.calls_this_run

    def _count_call(self) -> None:
        self.calls_this_run += 1
        if self.call_counter is not None:
            self.call_counter.add(1)
        # A declared task counts the dispatch, not the outcome: a request that left the machine used
        # the allowance the manifest gave it whether or not the provider answered.
        task_budget.count_external_request(self.session)

    # ------------------------------------------------------------------ core

    def get(self, url: str, *, provider: str, params: dict | None = None,
            headers: dict | None = None, cost_class: CostClass = CostClass.FREE,
            purpose: str = "", expected_cost_inr: float | None = None,
            use_cache: bool = True, timeout: int | None = None,
            allow_paid_approval_id: int | None = None,
            binary: bool = False, max_bytes: int | None = None) -> FetchResult | bytes:
        check_cancelled()
        full_url = self._with_params(url, params)
        approval_id = allow_paid_approval_id
        paid_cls = cost_class in {CostClass.PAID, CostClass.OPTIONAL_PAID}
        purpose_text = purpose or mask_url(full_url)[:160]

        if self.cost is not None:
            # First pass is a dry run: it refuses early (offline, kill switch, budget,
            # unknown price) without consuming a single-use approval that a cache hit or a
            # refused URL would never have used.
            decision = self.cost.precheck(
                provider, cost_class=cost_class,
                estimated_inr=expected_cost_inr if paid_cls else 0.0,
                purpose=purpose_text, run_id=self.run_id, dry_run=True,
            )
            if not decision.allowed:
                raise BlockedByBudget(decision.reason, decision.approval_id)
            approval_id = decision.approval_id or approval_id

        cached = self._cache_get(full_url) if use_cache else None
        if cached is not None and cached.status_code < 400:
            self._record(cached, provider, full_url, params, cache_hit=True, status="CACHE_HIT",
                         approval_id=approval_id, cost_class=cost_class)
            return cached if not binary else cached.body.encode("utf-8", "ignore")

        if self.settings.offline_mode:
            # Adapters already report themselves disabled offline, but this is the choke point:
            # one caller that forgets to ask must not turn "offline mode" into a suggestion.
            self._refuse_offline(provider, full_url, params, cost_class)

        if self._calls_used() >= self.settings.max_requests_per_run:
            raise ProviderUnavailable(
                provider,
                f"per-run request ceiling ({self.settings.max_requests_per_run}) reached — "
                "resuming is safe, nothing was fetched",
                deferred=True,
            )

        task_refusal = task_budget.external_request_refusal(self.session)
        if task_refusal:
            # The run may have requests left; this task does not. Deferred for the same reason as the
            # ceiling above -- nothing was sent, so the step can be resumed with a larger budget.
            raise ProviderUnavailable(provider, task_refusal, deferred=True)

        try:
            validate_outbound_url(full_url)
        except UnsafeURLError as exc:
            self._record_unsafe_refusal(provider, full_url, params, cost_class, str(exc))
            raise
        if self.settings.respect_robots_txt:
            self._assert_robots(full_url, provider)

        if self.cost is not None and paid_cls:
            # The real gate runs immediately before dispatch: it claims the single-use
            # approval and books the estimate that the later actual-spend row settles.
            decision = self.cost.precheck(
                provider, cost_class=cost_class, estimated_inr=expected_cost_inr,
                purpose=purpose_text, run_id=self.run_id,
            )
            if not decision.allowed:
                raise BlockedByBudget(decision.reason, decision.approval_id)
            approval_id = decision.approval_id or approval_id
            self.cost.record_estimate(
                provider, decision.estimated_inr, purpose=purpose_text,
                cost_class=cost_class, approval_id=approval_id,
                run_queue_id=self.run_id,
            )

        self._throttle(provider, full_url)
        started = time.perf_counter()
        last_error: str = ""
        attempts = 0
        for attempt in range(self.settings.http_max_retries):
            attempts = attempt + 1
            try:
                self._count_call()
                resp = self._send(full_url, headers=self._headers(headers),
                                  timeout=timeout or self.settings.http_timeout_seconds)
            except UnsafeURLError as exc:
                # A hop, not the original target, is what the guard stopped: the reason names it.
                self._record_unsafe_refusal(provider, full_url, params, cost_class, str(exc),
                                           attempts=attempts)
                raise
            except requests.RequestException as exc:
                last_error = mask_text(f"{type(exc).__name__}: {exc}")
                time.sleep(min(2 ** attempt * self.settings.http_backoff_base_seconds, 20))
                continue
            elapsed = int((time.perf_counter() - started) * 1000)
            if resp.status_code in _RETRYABLE and attempt < self.settings.http_max_retries - 1:
                wait = self._retry_after(resp) or min(2 ** attempt * self.settings.http_backoff_base_seconds, 30)
                log.info("%s returned %s, retrying in %.1fs", provider, resp.status_code, wait)
                _close(resp)
                time.sleep(wait)
                continue
            if binary and resp.status_code >= 400:
                _close(resp)
                raise ProviderUnavailable(provider, f"HTTP {resp.status_code} for {mask_url(full_url)}")
            cap = max_bytes or (MAX_BINARY_BYTES if binary else MAX_TEXT_BYTES)
            try:
                raw = read_capped(resp, cap, url=full_url)
            except ResponseTooLarge as exc:
                # An oversized document is a provider outcome, not a crash: the researcher hears which
                # link was skipped and why, and the run goes on with the rest of the corpus.
                raise ProviderUnavailable(provider, str(exc)) from exc
            text = "" if binary else _decode(resp, raw)
            result = FetchResult(
                url=str(resp.url), status_code=resp.status_code,
                body=text, from_cache=False, elapsed_ms=elapsed,
                bytes_in=len(raw), provider=provider, robots_checked=self.settings.respect_robots_txt,
                content_type=str((getattr(resp, "headers", None) or {}).get("Content-Type") or ""),
            )
            if not binary and resp.status_code < 400:
                self._cache_put(full_url, result)
            self._record(result, provider, full_url, params, cache_hit=False,
                         status="OK" if resp.status_code < 400 else f"HTTP_{resp.status_code}",
                         attempts=attempts, approval_id=approval_id, cost_class=cost_class)
            if resp.status_code >= 400 and not binary:
                raise ProviderUnavailable(provider, f"HTTP {resp.status_code} for {mask_url(full_url)}")
            return raw if binary else result

        self._record_error(provider, full_url, params, last_error, attempts, cost_class)
        raise ProviderUnavailable(provider, f"unreachable after {attempts} attempts ({last_error})")

    def get_json(self, url: str, **kw) -> Any:
        result = self.get(url, **kw)
        if isinstance(result, bytes):  # pragma: no cover - defensive
            raise ProviderUnavailable(kw.get("provider", "unknown"), "binary response for JSON request")
        if _looks_like_html(result.body):
            # The endpoint answered 200 with a web page. This is the signature of a portal whose
            # data is rendered by JavaScript or released as a download, not a broken parse we can
            # work around by guessing at the text. Say what arrived and what the researcher can do.
            raise ProviderUnavailable(
                result.provider,
                "the endpoint returned an HTML page where this adapter expects JSON, so no record "
                "was read. The portal likely renders results in the browser or publishes them as a "
                "downloadable file: open it manually and upload the document, which keeps the "
                "citation anchored to a real page instead of an inference.")
        try:
            return result.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise ProviderUnavailable(result.provider, f"invalid JSON: {exc}") from exc

    def get_bytes(self, url: str, **kw) -> bytes:
        kw["binary"] = True
        out = self.get(url, **kw)
        return out if isinstance(out, bytes) else out.body.encode("utf-8", "ignore")

    # ---------------------------------------------------------------- plumbing

    def _with_params(self, url: str, params: dict | None) -> str:
        if not params:
            return url
        cleaned = {k: v for k, v in params.items() if v is not None and v != ""}
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}{urlencode(cleaned, doseq=True)}"

    def _headers(self, extra: dict | None) -> dict:
        headers = {"User-Agent": self.settings.user_agent, "Accept": "application/json, text/plain, */*"}
        if self.settings.researcher_email:
            headers["From"] = self.settings.researcher_email
        headers.update(extra or {})
        return headers

    def _send(self, url: str, *, headers: dict, timeout) -> requests.Response:
        """One GET, following at most five redirects and revalidating every hop.

        The redirect is followed by this loop, not by the transport, so a hop is *checked* rather
        than silently taken. Each hop also pins the addresses it validated, so a name that answers
        differently between the check and the socket cannot steer the connection elsewhere.
        """
        current = url
        for hop in range(_MAX_REDIRECTS + 1):
            check_cancelled()
            validate_outbound_url(current)
            host, port = _host_port(current)
            with pinned_dns(host, port, _remembered(host, port)):
                resp = requests.get(current, headers=headers,  # nosec B113 - timeout passed below
                                    timeout=step_deadline.remaining(timeout),
                                    allow_redirects=False, stream=True)
            # Minimal fake responses (tests, replay) may carry no header map at all.
            location = (getattr(resp, "headers", None) or {}).get("Location")
            if resp.status_code not in (301, 302, 303, 307, 308) or not location:
                return resp
            _close(resp)
            if hop >= _MAX_REDIRECTS:
                raise UnsafeURLError(f"more than {_MAX_REDIRECTS} redirects refused")
            current = urljoin(current, str(location))
        raise UnsafeURLError("redirect loop refused")  # pragma: no cover - loop returns above

    def _throttle(self, provider: str, url: str) -> None:
        host = urlparse(url).netloc or provider
        interval_ms = self.settings.request_min_interval_ms.get(provider)
        # An explicit 0 means "no politeness delay configured for this provider"; only a missing
        # entry falls back to the 500 ms default.
        min_interval = (500 if interval_ms is None else interval_ms) / 1000.0
        # Reserve this host's next slot under the lock, then sleep outside it: several providers
        # searching at once must not queue behind another host's politeness delay, while calls to
        # the same host still go out one interval apart.
        with _HOST_LOCK:
            now = time.time()
            slot = max(now, _LAST_HIT.get(host, 0.0) + min_interval)
            _LAST_HIT[host] = slot
        wait = slot - now
        if wait > 0:
            time.sleep(wait)

    def _retry_after(self, resp: requests.Response) -> float | None:
        raw = resp.headers.get("Retry-After")
        if not raw:
            return None
        try:
            return min(float(raw), 60.0)
        except ValueError:
            return None

    def _assert_robots(self, url: str, provider: str) -> None:
        parsed = urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        entry = _ROBOTS.get(base, "missing")
        if entry == "missing":
            rp = robotparser.RobotFileParser()
            rp.set_url(f"{base}/robots.txt")
            try:
                validate_outbound_url(f"{base}/robots.txt")
                rhost, rport = _host_port(f"{base}/robots.txt")
                with pinned_dns(rhost, rport, _remembered(rhost, rport)):
                    resp = requests.get(f"{base}/robots.txt",  # nosec B113 - timeout passed below
                                        timeout=step_deadline.remaining(10),
                                        headers={"User-Agent": self.settings.user_agent},
                                        allow_redirects=False)
                if resp.status_code == 200:
                    rp.parse(_decode(resp, read_capped(resp, 65_536, url=f"{base}/robots.txt"))
                             .splitlines())
                else:
                    rp.parse([])
                _ROBOTS[base] = rp
            except requests.RequestException as exc:
                log.warning("robots.txt unreadable for %s (%s); proceeding cautiously", base, exc)
                _ROBOTS[base] = None
            entry = _ROBOTS[base]
        if entry is None:
            return
        if not entry.can_fetch(self.settings.user_agent, url):
            raise BlockedByBudget(
                f"robots.txt for {base} disallows this path; skipped without circumventing it"
            )

    # ------------------------------------------------------------ cache files

    def _cache_key(self, url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]

    def _cache_get(self, url: str) -> FetchResult | None:
        path = self.cache_dir / f"{self._cache_key(url)}.json"
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return None
        age = time.time() - float(payload.get("stored_at", 0))
        if age > self.settings.http_cache_ttl_seconds:
            return None
        return FetchResult(
            url=payload.get("url", url), status_code=int(payload.get("status_code", 200)),
            body=payload.get("body", ""), from_cache=True, elapsed_ms=0,
            bytes_in=len(payload.get("body", "")), provider=payload.get("provider", ""),
            robots_checked=True,
        )

    def _cache_put(self, url: str, result: FetchResult) -> None:
        if len(result.body) > 4_000_000:
            return
        try:
            payload = {
                "stored_at": time.time(), "url": result.url, "provider": result.provider,
                "status_code": result.status_code, "body": result.body,
            }
            (self.cache_dir / f"{self._cache_key(url)}.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:  # pragma: no cover - disk pressure
            log.debug("cache write skipped: %s", exc)

    def cache_stats(self) -> dict:
        files = list(self.cache_dir.glob("*.json"))
        return {
            "entries": len(files),
            "bytes": sum(f.stat().st_size for f in files) if files else 0,
            "ttl_seconds": self.settings.http_cache_ttl_seconds,
            "path": str(self.cache_dir),
        }

    # ------------------------------------------------------------ usage rows

    def _usage_row(self, *, provider: str, url: str, params: dict | None, status: str,
                   cache_hit: bool = False, attempts: int = 1, approval_id: int | None = None,
                   cost_class: CostClass = CostClass.FREE, result: FetchResult | None = None,
                   error: str = "", blocked: bool = False, block_reason: str = "",
                   ) -> models.ApiUsage:
        """One ApiUsage row, written now when there is a session and captured when there is not."""
        usage = models.ApiUsage(
            project_id=self.project_id,
            provider=provider,
            endpoint=mask_url(result.url if result is not None else url)[:2000],
            http_method="GET",
            request_summary={"params": mask_params(params)},
            status=status,
            status_code=result.status_code if result is not None else None,
            latency_ms=result.elapsed_ms if result is not None else 0,
            cache_hit=cache_hit,
            bytes_in=result.bytes_in if result is not None else 0,
            retried=max(0, attempts - 1),
            cost_class=cost_class,
            cost_inr=0.0,
            approval_state=ApprovalState.APPROVED if approval_id else ApprovalState.NOT_REQUIRED,
            approval_id=approval_id,
            run_queue_id=self.run_id,
            blocked=blocked,
            block_reason=block_reason[:2000] if block_reason else "",
            error=error[:2000],
            occurred_at=utc_now(),
        )
        if self.session is None:
            self.usage_log.append(usage)
        else:
            self.session.add(usage)
            self.session.flush()
        # Only a call that actually delivered a payload can be stamped: leaving a 4xx/5xx row
        # reachable would let a later count be written onto a call that returned nothing.
        self._last_usage = usage if status in ("OK", "CACHE_HIT") else None
        return usage

    def _record(self, result: FetchResult, provider: str, url: str, params: dict | None,
                *, cache_hit: bool, status: str, attempts: int = 1,
                approval_id: int | None = None, cost_class: CostClass = CostClass.FREE) -> None:
        self._usage_row(provider=provider, url=result.url or url, params=params, status=status,
                        cache_hit=cache_hit, attempts=attempts, approval_id=approval_id,
                        cost_class=cost_class, result=result)

    def note_records(self, count: int) -> None:
        """Record how many usable records the call just made yielded, on its audit row.

        Only the adapter knows that number: the gateway sees bytes. Callers invoke this with the
        parsed response's length, which is why it stamps the most recent row rather than being a
        parameter of `get_json`. A gateway that issued no request has nothing to stamp.
        """
        if self._last_usage is None:
            return
        try:
            self._last_usage.records_returned = max(0, int(count or 0))
            if self.session is not None:
                self.session.flush()
        except Exception as exc:  # noqa: BLE001 - an audit nicety must never break a collection run
            log.debug("records_returned not stamped: %s", exc)
        finally:
            self._last_usage = None

    def _refuse_offline(self, provider: str, url: str, params: dict | None,
                        cost_class: CostClass) -> None:
        """Record the request that was not made, then raise. A silent refusal is untraceable."""
        detail = "offline mode is enabled: no request was sent and nothing was fetched"
        self._usage_row(provider=provider, url=url, params=params, status="BLOCKED",
                        blocked=True, block_reason=detail, cost_class=cost_class)
        self._last_usage = None
        raise ProviderUnavailable(provider, detail)

    def _record_unsafe_refusal(self, provider: str, url: str, params: dict | None,
                               cost_class: CostClass, reason: str, attempts: int = 1) -> None:
        """Write the row for the call the outbound policy stopped, then let the refusal travel.

        The offline path records for the same reason: a blocked target that leaves no trace cannot be
        told apart from a provider that was never asked, and whoever reads the audit trail afterwards
        has to see which link the guard stopped. The reason is the guard's own sentence, which names
        the host and the address class behind the refusal.
        """
        self._usage_row(provider=provider, url=url, params=params, status="BLOCKED",
                        blocked=True, block_reason=f"unsafe target refused: {reason}",
                        cost_class=cost_class, attempts=attempts)

    def _record_error(self, provider: str, url: str, params: dict | None, error: str,
                      attempts: int, cost_class: CostClass) -> None:
        self._usage_row(provider=provider, url=url, params=params, status="ERROR",
                        attempts=attempts, cost_class=cost_class, error=error)
        # A failed call yielded nothing; drop the pointer so a later stamp cannot land on an
        # earlier row that already has its own count.
        self._last_usage = None
