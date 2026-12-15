"""Measure discovery wall time sequential vs concurrent, on simulated provider latency.

Nothing here touches a real provider: the fake ``requests.get`` sleeps a fixed 250 ms and
returns a one-record payload, which is the shape of a slow-but-healthy API. Every run uses its
own SQLite file and cache directory so a warm cache cannot flatter the second run; the cache
figure is measured separately on purpose.

Run:  .venv/Scripts/python scripts/benchmark_discovery.py
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legalresearch import config as config_module  # noqa: E402
from legalresearch.config import Settings  # noqa: E402
from legalresearch.db import base as db_base  # noqa: E402
from legalresearch.db import models  # noqa: E402
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url  # noqa: E402
from legalresearch.domain.enums import CostClass, SourceKind, SourceType  # noqa: E402
from legalresearch.providers import http as http_module  # noqa: E402
from legalresearch.providers.base import NormalizedRecord, SearchResponse  # noqa: E402
from legalresearch.services import discovery  # noqa: E402

LATENCY = 0.25
PROVIDERS = ("alpha", "beta", "gamma", "delta")
QUERIES = 3


class _Page:
    def __init__(self, url: str):
        self.status_code = 200
        self.text = json.dumps({"url": url})
        self.content = self.text.encode("utf-8")
        self.headers = {}
        self.url = url

    def close(self) -> None:
        pass


def _slow_network(url: str, **kwargs) -> _Page:
    time.sleep(LATENCY)
    return _Page(url)


class _Adapter:
    capabilities = {"keyword_search"}
    cost_class = CostClass.FREE
    requires_key = False

    def __init__(self, adapter_id: str):
        self.id = adapter_id
        self.label = adapter_id

    def is_enabled(self) -> bool:
        return True

    def search(self, http, request) -> SearchResponse:
        http.get_json(f"https://{self.id}.example.test/search", provider=self.id,
                      params={"q": request.query})
        return SearchResponse(
            provider=self.id, query_text=request.query,
            records=[NormalizedRecord(
                provider=self.id, provider_record_id=f"{self.id}-{request.label}",
                title=f"{self.id} record for {request.query}",
                kind=SourceKind.SCHOLARLY_PUBLICATION,
                source_type=SourceType.ACADEMIC_ARTICLE, year=2024,
                venue="Benchmark Journal",
            )],
        )


def _case(tmp: Path, workers: int, cache: Path) -> dict:
    db_path = tmp / f"bench-{workers}-{time.time_ns()}.db"
    engine = set_engine_for_url(f"sqlite:///{db_path.as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp / "data", database_path=db_path,
        upload_dir=tmp / "data/uploads", cache_dir=cache,
        output_dir=tmp / "data/out", export_dir=tmp / "data/exports",
        log_dir=tmp / "data/logs", offline_mode=False, respect_robots_txt=False,
        discovery_workers=workers, max_requests_per_run=400,
        request_min_interval_ms={p: 0 for p in PROVIDERS},
    )
    settings.ensure_dirs()
    config_module.get_settings = lambda: settings
    with session_scope() as db:
        project = models.ResearchProject(
            code=f"PRJ-B{workers}", title="Benchmark", status="ACTIVE",
            budget_max_inr=200.0, currency="INR",
        )
        db.add(project)
        db.flush()
        pid = project.id
        specs = [discovery.QuerySpec(label=f"Q{i}", query=f"benchmark query {i}")
                 for i in range(QUERIES)]
        adapters = [_Adapter(p) for p in PROVIDERS]
        started = time.perf_counter()
        report = discovery.run_discovery(db, pid, specs=specs, adapters=adapters)
        elapsed = time.perf_counter() - started
        usage = db.query(models.ApiUsage).all()
        cache_hits = sum(1 for u in usage if u.cache_hit)
        rows = len(usage)
    return {"workers": workers, "seconds": round(elapsed, 3),
            "searches": report["attempted_this_call"], "new": report["new"],
            "errors": report["errors"], "api_rows": rows, "cache_hits": cache_hits,
            "searches_per_minute": round(report["attempted_this_call"] / elapsed * 60, 1)}


def main() -> int:
    http_module.requests.get = _slow_network
    tmp = Path(tempfile.mkdtemp(prefix="lrp-bench-"))
    try:
        seq = _case(tmp, 1, tmp / "cache-seq")
        par = _case(tmp, 4, tmp / "cache-par")
        warm = _case(tmp, 4, tmp / "cache-par")
        print("simulated latency per request: %.2fs; providers=%d; queries=%d; jobs=%d"
              % (LATENCY, len(PROVIDERS), QUERIES, len(PROVIDERS) * QUERIES))
        for row in (seq, par, warm):
            print(json.dumps(row))
        if par["seconds"] > 0:
            print("speedup (sequential / concurrent): %.2fx" % (seq["seconds"] / par["seconds"]))
        return 0
    finally:
        db_base.dispose_engine()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
