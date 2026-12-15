# Performance Report

LexResearch AI 1.3.0 — measured on the Windows UAT workstation, 2026-12-12.

The brief required profiling **before** changing architecture. No Redis, PostgreSQL, Celery or
cloud service was introduced. SQLite, SQLite FTS5 and the existing in-process scheduler remain the
storage and execution model because the measurements below show no demonstrated need for a
replacement.

## Environment

| Item | Value |
|---|---|
| OS | Windows 11, build 26300 |
| Python | 3.11, one Uvicorn process |
| Database | SQLite, WAL, FTS5 available |
| Database size | 9.2 MB |
| Uploads / exports / backups | 3.8 MB / 1.7 MB / 13 MB at sampling time |
| Frontend | Vite production build, 5.8 MB `dist` |
| Model | Ollama `qwen2.5:7b-instruct`, loopback |
| Backend working set | ~148,054,016 bytes (~141 MB) |

## API latency (live server, 8 runs each)

| Endpoint | p50 | p95 |
|---|---:|---:|
| `GET /health` | 15.7 ms | 18.9 ms |
| `GET /projects` | 26.6 ms | 31.7 ms |
| `GET /projects/{id}/overview` | 26.0 ms | 32.4 ms |
| `GET /sources?limit=50` | 55.1 ms | 60.9 ms |
| `GET /search/documents` | 30.1 ms | 32.1 ms |
| `GET /ops/diagnostics` | 138.5 ms | 141.0 ms |
| `GET /ops/storage` | 48.1 ms | 59.5 ms |

Reading is comfortably interactive. The diagnostics endpoint is the slowest because it probes the
model runtime, scheduler, backup status and multiple file-system areas in one response; 140 ms
does not justify caching or a background metrics service for a single-user tool.

## Retrieval

- FTS5 document search measured p50 ≈ **0.01 ms** at the SQL layer for the current corpus
  (6,333 chunks), with the endpoint cost dominated by serialisation and request audit.
- The 432-source / 381-paper project remains responsive; list endpoints are bounded.
- No full-corpus in-memory index was added. A larger corpus should be re-profiled before changing
  strategy; at this size SQLite is not the bottleneck.

## Local inference

| Case | Result |
|---|---|
| Warm model, 35 output tokens | p50 **7.0 s**, measured 6.6 s and 7.0 s |
| Cold load | ~33.7 s total, of which ~23.1 s model load |
| Direct Ollama check | response `OK` |

Inference, not SQLite or the API, dominates user-visible latency. The model stays loaded between
calls; the first call after a model unload is expected to be slower. The backend does not silently
substitute a different model when the configured one is missing.

## Large document work

A UAT fixture with 40 sections and **156,920 words** was assembled and exported on this
workstation:

| Operation | Result |
|---|---|
| Assembly from section rows | **0.48 s**, peak traced memory **14.3 MB** |
| DOCX export | **1.03 s**, 44,436 bytes, 2,441 paragraphs, readable by python-docx |
| Markdown export | 942,066 bytes |
| Citation markers preserved | 800 |

Assembly is linear and does not hold a second copy of every section beyond the joined body. The
DOCX writer is the slower half and is still around one second for a 157k-word draft.

## Frontend

- Production build (`tsc -b && vite build`) completed in **3.76 s**; JS bundle after code
  splitting is 287 kB main + 445 kB charts (91.7 kB / 126.1 kB gzip).
- The Operations page was loaded through the built app after the fix; diagnostics, backups,
  storage, recovery and model status all render from `/api/v1`.

## Bottlenecks and decisions

| Observation | Decision |
|---|---|
| Model latency dominates | keep the model warm; do not add a queue service |
| Diagnostics/storage are file-system-heavy | acceptable at 50–140 ms; no cache layer |
| SQLite writes serialize but current write volume is low | keep WAL and short transactions; audit deadlock already fixed |
| 157k-word assembly is sub-second | no streaming/assembly rewrite |
| Frontend bundles are code-split | no further optimisation required now |

## What was not measured / limitations

- These are single-machine numbers with a warm OS cache and a local model; another laptop will
  differ.
- No long-duration soak test or concurrent multi-user load test was performed. The application is
  designed for one local workstation.
- A much larger corpus (hundreds of thousands of chunks) or many simultaneous runs would need a
  new profile before any architectural change.

## Reproduction

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status
curl.exe -s http://127.0.0.1:8030/api/v1/health
curl.exe -s http://127.0.0.1:8030/api/v1/ops/diagnostics
```

The large-manuscript fixture is a test procedure; it is sample text and asserts no legal
proposition.
