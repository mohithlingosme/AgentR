# Performance baseline

Measured on this Windows workstation (Python 3.11, CPU-only, SQLite WAL) on 2026-12-13.
The benchmark is deliberately synthetic so numbers are reproducible without provider keys:
4 fake providers × 3 queries = 12 searches, each request sleeping **250 ms** and returning
one record. Every case uses a fresh SQLite file and its own cache directory.

Reproduce:

```powershell
.venv\Scripts\python scripts\benchmark_discovery.py
```

## Discovery

| Case | Wall time | Searches/min | API usage rows | Cache hits | Errors |
|---|---|---|---|---|---|
| Sequential (`workers=1`), cold cache | **3.148 s** | 228.7 | 12 | 0 | 0 |
| Concurrent (`workers=4`), cold cache | **0.809 s** | 889.6 | 12 | 0 | 0 |
| Concurrent (`workers=4`), warm cache | **0.080 s** | 9,044.9 | 12 | 12 | 0 |

Interpretation: sequential time ≈ 12 × 250 ms. Concurrent time ≈ 3 × 250 ms (queries within
one provider stay sequential by design) plus ~60 ms of main-thread ingest, which is the
theoretical floor for 4 providers and 3 queries.

## Finding that shaped the implementation

An earlier concurrent build measured only 2.19× because the main thread committed once per
search (fsync ≈ 50 ms on Windows) and the default 500 ms per-provider interval applied even
when a test set it to `0`. Fixes:

- commits are batched (8 searches) when the caller requests commits;
- an explicit `0` in `LRP_REQUEST_MIN_INTERVAL_MS` now means zero;
- host pacing sleeps outside the shared lock.

The same code path is used by `POST /projects/{ident}/library/search` (commit=True) and by
`S07-discovery` (commit=False; the engine commits at step end).

## Other previously measured figures (unchanged this cycle)

| Metric | Value | Provenance |
|---|---|---|
| Local Ollama generation (`qwen2.5:7b-instruct`, CPU) | ≈ 4.8 tok/s | measured in the prior implementation cycle; not re-measured here |
| HTTP response cache hit (repeat search) | 12/12 requests served from cache | this benchmark (warm case) |
| Full test suite | see `docs/END_TO_END_TEST_REPORT.md` | this cycle |

## What is not measured here

- Live provider latency (Crossref/OpenAlex/Semantic Scholar): no network collection is run by
  the benchmark. Real rounds will be slower and dominated by the slowest provider.
- PDF extraction throughput: unchanged pipeline, not part of this benchmark.
- LLM tokens/second for the hosted path: no key is configured on this machine.
