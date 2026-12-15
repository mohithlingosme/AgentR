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


#: Explicit loopback exceptions: the local Ollama server and the Zotero desktop connector,
#: both of which listen only on this machine. Everything else plain http is refused.
_LOCAL_HTTP = {("127.0.0.1", 11434), ("localhost", 11434), ("::1", 11434),
               ("127.0.0.1", 23119), ("localhost", 23119), ("::1", 23119)}
_BLOCKED_HOSTS = {"metadata.google.internal", "metadata", "instance-data", "instance-data.ec2.internal"}
_MAX_REDIRECTS = 5


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified)


def validate_outbound_url(url: str) -> str:
    """Refuse local, private and non-https destinations before a socket is opened.

    A hostname that does not resolve is allowed through: it cannot be connected to, and the
    transport will fail on it. What is blocked is every address that *could* reach this machine,
    its LAN or a cloud metadata service, plus every scheme other than https.
    """
    parsed = urlparse(url or "")
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().strip(".")
    if not scheme or not parsed.netloc:
        raise UnsafeURLError(f"relative or hostless URL refused: {url[:120]}")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURLError(f"invalid port in URL: {url[:120]}") from exc
    local = (host, port) in _LOCAL_HTTP
    if scheme == "http" and not local:
        raise UnsafeURLError(f"only https is allowed (http refused): {host}")
    if scheme != "https" and scheme != "http":
        raise UnsafeURLError(f"scheme {scheme!r} is not allowed")
    if host in _BLOCKED_HOSTS or host.endswith(".local"):
        raise UnsafeURLError(f"metadata/local hostname refused: {host}")
    if local:
        return url
    try:
        addrs = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return url
    for info in addrs:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:  # pragma: no cover - non-IP answer cannot reach a private range
            continue
        if _blocked_ip(ip):
            raise UnsafeURLError(f"{host} resolves to a private/loopback address ({ip})")
    return url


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
                 settings=None, *, call_counter: CallCounter | None = None):
        self.session = session
        self.project_id = project_id
        self.settings = settings or get_settings()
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

    # ------------------------------------------------------------------ core

    def get(self, url: str, *, provider: str, params: dict | None = None,
            headers: dict | None = None, cost_class: CostClass = CostClass.FREE,
            purpose: str = "", expected_cost_inr: float = 0.0,
            use_cache: bool = True, timeout: int | None = None,
            allow_paid_approval_id: int | None = None,
            binary: bool = False) -> FetchResult | bytes:
        check_cancelled()
        full_url = self._with_params(url, params)
        approval_id = allow_paid_approval_id

        if self.cost is not None:
            decision = self.cost.precheck(
                provider, cost_class=cost_class,
                estimated_inr=expected_cost_inr if cost_class in {CostClass.PAID, CostClass.OPTIONAL_PAID} else 0.0,
                purpose=purpose or mask_url(full_url)[:160],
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

        validate_outbound_url(full_url)
        if self.settings.respect_robots_txt:
            self._assert_robots(full_url, provider)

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
            except UnsafeURLError:
                raise
            except requests.RequestException as exc:
                last_error = mask_text(f"{type(exc).__name__}: {exc}")
                time.sleep(min(2 ** attempt * self.settings.http_backoff_base_seconds, 20))
                continue
            elapsed = int((time.perf_counter() - started) * 1000)
            if resp.status_code in _RETRYABLE and attempt < self.settings.http_max_retries - 1:
                wait = self._retry_after(resp) or min(2 ** attempt * self.settings.http_backoff_base_seconds, 30)
                log.info("%s returned %s, retrying in %.1fs", provider, resp.status_code, wait)
                if binary:
                    resp.close()
                time.sleep(wait)
                continue
            if binary and resp.status_code >= 400:
                raise ProviderUnavailable(provider, f"HTTP {resp.status_code} for {mask_url(full_url)}")
            body = resp.content if binary else resp.text
            result = FetchResult(
                url=str(resp.url), status_code=resp.status_code,
                body=body if not binary else "", from_cache=False, elapsed_ms=elapsed,
                bytes_in=len(resp.content), provider=provider, robots_checked=self.settings.respect_robots_txt,
            )
            if not binary and resp.status_code < 400:
                self._cache_put(full_url, result)
            self._record(result, provider, full_url, params, cache_hit=False,
                         status="OK" if resp.status_code < 400 else f"HTTP_{resp.status_code}",
                         attempts=attempts, approval_id=approval_id, cost_class=cost_class)
            if resp.status_code >= 400 and not binary:
                raise ProviderUnavailable(provider, f"HTTP {resp.status_code} for {mask_url(full_url)}")
            return body if binary else result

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
        """One GET, following at most five redirects and revalidating every hop."""
        current = url
        for hop in range(_MAX_REDIRECTS + 1):
            check_cancelled()
            validate_outbound_url(current)
            resp = requests.get(current, headers=headers,
                                timeout=step_deadline.remaining(timeout),
                                allow_redirects=False)
            # Minimal fake responses (tests, replay) may carry no header map at all.
            location = (getattr(resp, "headers", None) or {}).get("Location")
            if resp.status_code not in (301, 302, 303, 307, 308) or not location:
                return resp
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
                resp = requests.get(f"{base}/robots.txt",
                                    timeout=step_deadline.remaining(10),
                                    headers={"User-Agent": self.settings.user_agent},
                                    allow_redirects=False)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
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

    def _record_error(self, provider: str, url: str, params: dict | None, error: str,
                      attempts: int, cost_class: CostClass) -> None:
        self._usage_row(provider=provider, url=url, params=params, status="ERROR",
                        attempts=attempts, cost_class=cost_class, error=error)
        # A failed call yielded nothing; drop the pointer so a later stamp cannot land on an
        # earlier row that already has its own count.
        self._last_usage = None
