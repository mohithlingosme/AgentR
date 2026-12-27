"""Discovery runs one provider per worker: parallel across sources, sequential within one.

The constraints this module pins down are the ones concurrency can quietly break:

* independent providers are in flight at the same moment (both workers must reach a barrier),
  while the report still reads spec-major/adapter-minor as the old nested loop produced it;
* each worker's captured ``ApiUsage`` rows are persisted on the main session with their record
  counts stamped, so the request ledger does not lose rows (or gain a second SQLite writer);
* one provider that throws leaves the other's results intact, masks credentials in the echoed
  error, and is *not* checkpointed as done so a later round retries it;
* the per-run ceiling stops the round without checkpointing the deferred pair;
* ``discovery_workers=1`` keeps the original single-threaded path.
"""
from __future__ import annotations

import json
import threading
import time

import pytest

from legalresearch import config as config_module
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import CostClass, SourceKind, SourceType
from legalresearch.providers import http as http_module
from legalresearch.providers.base import NormalizedRecord, SearchResponse
from legalresearch.services import discovery


# --------------------------------------------------------------------- harness


class _Page:
    """The slice of ``requests.Response`` the gateway actually reads."""

    def __init__(self, payload: dict, url: str):
        self.status_code = 200
        self.text = json.dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers: dict = {}
        self.url = url

    def close(self) -> None:
        pass


class _Network:
    def __init__(self, fail_hosts: tuple[str, ...] = ()):
        self.calls: list[str] = []
        self.fail_hosts = set(fail_hosts)
        self.lock = threading.Lock()

    def __call__(self, url: str, **kwargs) -> _Page:
        with self.lock:
            self.calls.append(url)
        host = url.split("/")[2] if "//" in url else url
        if host.split(".")[0] in self.fail_hosts:
            raise http_module.requests.ConnectionError(f"could not reach {url}")
        return _Page({"url": url}, url)


class _Adapter:
    """A provider that records the thread it ran on and can fail or wait on a barrier."""

    capabilities = {"keyword_search"}
    cost_class = CostClass.FREE
    requires_key = False

    def __init__(self, adapter_id: str, *, barrier: threading.Barrier | None = None,
                 fail: bool = False, delay: float = 0.0):
        self.id = adapter_id
        self.label = adapter_id
        self.barrier = barrier
        self.fail = fail
        self.delay = delay
        self.threads: list[str] = []
        self._first = True
        self._lock = threading.Lock()

    def is_enabled(self) -> bool:
        return True

    def search(self, http, request) -> SearchResponse:
        with self._lock:
            self.threads.append(threading.current_thread().name)
            first, self._first = self._first, False
        if self.barrier is not None and first:
            # Only passes if the other provider's worker is searching at the same time.
            self.barrier.wait(timeout=3)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("provider exploded at https://api.example.test/x?key=SECRET")
        http.get_json(f"https://{self.id}.example.test/search", provider=self.id,
                      params={"q": request.query})
        record = NormalizedRecord(
            provider=self.id,
            provider_record_id=f"{self.id}-{request.label}",
            title=f"{self.id}: {request.query}",
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=SourceType.ACADEMIC_ARTICLE,
            year=2024,
            venue="Journal of Testable Claims",
            abstract="An abstract that exists only inside this test.",
        )
        return SearchResponse(provider=self.id, query_text=request.query, records=[record])


def _settings(tmp_path, **over) -> Settings:
    base = dict(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "disc.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=False,
        respect_robots_txt=False,
        allow_paid_apis=False,
        discovery_workers=2,
        request_min_interval_ms={"alpha": 0, "beta": 0},
    )
    base.update(over)
    settings = Settings(**base)
    settings.ensure_dirs()
    return settings


@pytest.fixture
def env(tmp_path, monkeypatch):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'disc.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = _settings(tmp_path)
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    with session_scope() as db:
        project = models.ResearchProject(
            code="PRJ-CONC", title="Concurrent discovery", jurisdiction="India",
            status="ACTIVE", budget_max_inr=200.0, currency="INR",
        )
        db.add(project)
        db.flush()
        project_id = project.id
    try:
        yield settings, project_id
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


class _PaidAdapter(_Adapter):
    """Declares a paid class so the budget precheck must stay on the session-owning thread."""

    cost_class = CostClass.OPTIONAL_PAID


def _specs(count: int) -> list[discovery.QuerySpec]:
    return [discovery.QuerySpec(label=f"Q{i}", query=f"query number {i}") for i in range(count)]


# ----------------------------------------------------------------------- tests


def test_providers_search_in_parallel_and_report_in_plan_order(env, monkeypatch):
    _, project_id = env
    network = _Network()
    monkeypatch.setattr(http_module.requests, "get", network)
    barrier = threading.Barrier(2)
    alpha = _Adapter("alpha", barrier=barrier)
    beta = _Adapter("beta", barrier=barrier)

    with session_scope() as db:
        report = discovery.run_discovery(
            db, project_id, specs=_specs(2), adapters=[alpha, beta],
        )

    assert report["errors"] == 0, report["outcomes"]
    # The barrier passing proves both providers were searching at the same moment.
    assert [(o["provider"], o["query"]) for o in report["outcomes"]] == [
        ("alpha", "Q0"), ("beta", "Q0"), ("alpha", "Q1"), ("beta", "Q1"),
    ]
    assert report["new"] == 4 and report["attempted_this_call"] == 4
    # Same provider, same thread; different providers, different threads.
    assert len(set(alpha.threads)) == 1 and len(set(beta.threads)) == 1
    assert set(alpha.threads) != set(beta.threads)
    assert all(name.startswith("discovery") for name in alpha.threads + beta.threads)


def test_worker_usage_rows_and_checkpoints_land_on_the_main_session(env, monkeypatch):
    _, project_id = env
    network = _Network()
    monkeypatch.setattr(http_module.requests, "get", network)
    alpha = _Adapter("alpha")
    beta = _Adapter("beta")
    state: dict = {"done": {}}

    with session_scope() as db:
        first = discovery.run_discovery(db, project_id, specs=_specs(1),
                                        adapters=[alpha, beta], state=state)
        assert first["attempted_this_call"] == 2
        report = discovery.run_discovery(db, project_id, specs=_specs(1),
                                         adapters=[alpha, beta], state=state)
        assert report["attempted_this_call"] == 0, "completed pairs must not be searched again"
        assert len(state["done"]) == 2
        usage = db.query(models.ApiUsage).all()
        logs = db.query(models.SearchQueryLog).all()
        sources = db.query(models.ResearchSource).all()
        assert len(usage) == 2 and all(u.records_returned == 1 for u in usage)
        assert all(u.status == "OK" and u.provider in {"alpha", "beta"} for u in usage)
        assert len(logs) == 2 and len(sources) == 2
        assert {"discovery.round"} <= {a.action for a in db.query(models.AuditLog).all()}


def test_one_failing_provider_leaves_the_other_intact_and_is_retried(env, monkeypatch):
    _, project_id = env
    network = _Network(fail_hosts=("beta",))
    monkeypatch.setattr(http_module.requests, "get", network)
    alpha = _Adapter("alpha")
    beta = _Adapter("beta", fail=True)
    state: dict = {"done": {}}

    with session_scope() as db:
        report = discovery.run_discovery(db, project_id, specs=_specs(1),
                                         adapters=[alpha, beta], state=state)
        assert report["errors"] == 1 and report["new"] == 1
        failed = [o for o in report["outcomes"] if o["status"] == "ERROR"]
        assert "SECRET" not in failed[0]["detail"] and "key=***" in failed[0]["detail"]
        # The failure is reported but not checkpointed, so the next round retries it.
        assert list(state["done"]) == ["alpha::Q0"]
    assert network.calls, "the failing adapter did reach the fake network"


def test_a_provider_that_never_answers_is_still_recorded_as_a_search(env, monkeypatch):
    """A missing search result must not become a research gap (LRAI-PRD-007, TASK-01).

    Before this, a failed search left no `SearchQueryLog` row at all, so the coverage ledger could
    not distinguish "we asked beta and it did not answer" from "beta was never asked" — and both
    read as "nothing published", which is precisely how an outage turns into an unsupported novelty
    claim. The failure is now recorded with status ERROR and `total_available` left NULL: zero there
    would be the provider asserting an empty corpus, which it never said. The pair still is not
    checkpointed, so a retry happens and is logged as a second attempt rather than replacing the
    first.
    """
    _, project_id = env
    network = _Network(fail_hosts=("beta",))
    monkeypatch.setattr(http_module.requests, "get", network)
    alpha = _Adapter("alpha")
    beta = _Adapter("beta", fail=True)
    state: dict = {"done": {}}

    with session_scope() as db:
        report = discovery.run_discovery(db, project_id, specs=_specs(1),
                                         adapters=[alpha, beta], state=state)
        assert report["errors"] == 1
        logs = {row.provider: row for row in db.query(models.SearchQueryLog).all()}
        assert set(logs) == {"alpha", "beta"}, "the failed search left no coverage record"
        failed = logs["beta"]
        assert failed.status == "ERROR" and failed.results_returned == 0
        assert failed.total_available is None, "NULL means unknown; 0 would claim an empty corpus"
        assert failed.query_text and failed.error
        assert list(state["done"]) == ["alpha::Q0"], "a failure must not stop the retry"

        discovery.run_discovery(db, project_id, specs=_specs(1),
                                adapters=[alpha, beta], state=state)
        attempts = [row for row in db.query(models.SearchQueryLog).all() if row.provider == "beta"]
        assert len(attempts) == 2, "the retry must show as a second attempt, not overwrite the first"


def test_the_per_run_ceiling_defers_without_losing_or_checkpointing(env, monkeypatch):
    settings, project_id = env
    settings = settings.model_copy(update={"discovery_workers": 1,
                                           "max_requests_per_run": 2})
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    network = _Network()
    monkeypatch.setattr(http_module.requests, "get", network)
    alpha = _Adapter("alpha")
    state = {"done": {}}

    with session_scope() as db:
        report = discovery.run_discovery(db, project_id, specs=_specs(3),
                                         adapters=[alpha], state=state)
        assert report["attempted_this_call"] == 2
        assert "ceiling" in report["note"] and report["resumable"] is True
        assert len(state["done"]) == 2 and len(network.calls) == 2
    # Resume with headroom: only the deferred pair is searched.
    settings = settings.model_copy(update={"max_requests_per_run": 10})
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    network.calls.clear()
    with session_scope() as db:
        report = discovery.run_discovery(db, project_id, specs=_specs(3),
                                         adapters=[alpha], state=state)
        assert report["attempted_this_call"] == 1 and len(network.calls) == 1
        assert state["done"].keys() >= {"alpha::Q0", "alpha::Q1", "alpha::Q2"}


def test_a_paid_capable_provider_forces_the_session_checked_path(env, monkeypatch):
    """A session-less worker gateway cannot precheck spend, so a paid class stays sequential."""
    _, project_id = env
    network = _Network()
    monkeypatch.setattr(http_module.requests, "get", network)
    free = _Adapter("alpha")
    paid = _PaidAdapter("pay")

    with session_scope() as db:
        report = discovery.run_discovery(db, project_id, specs=_specs(1),
                                         adapters=[free, paid])
    assert report["errors"] == 0
    main = threading.main_thread().name
    assert free.threads == [main] and paid.threads == [main]


def test_a_single_worker_keeps_the_original_sequential_path(env, monkeypatch):
    settings, project_id = env
    settings = settings.model_copy(update={"discovery_workers": 1})
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    network = _Network()
    monkeypatch.setattr(http_module.requests, "get", network)
    alpha = _Adapter("alpha")
    beta = _Adapter("beta")

    with session_scope() as db:
        report = discovery.run_discovery(db, project_id, specs=_specs(1),
                                         adapters=[alpha, beta])
        assert report["new"] == 2 and report["errors"] == 0
        threads = alpha.threads + beta.threads
        assert all(t == threading.main_thread().name for t in threads)
