# 01 — Repository Audit: LexResearch AI v1.3.0

**Audit date:** 2026-12-13
**Audit type:** read-only codebase audit, documentation review, test execution review
**Product version:** 1.3.0 (`pyproject.toml:6`)
**Repository root:** `C:\Users\mohit\Desktop\agent_r`
**Constraint observed:** no production source, database, dependency, credential or build artefact was modified. This document and the other files under `planning/` are the only outputs.

---

## 1. Method and evidence standard

Three independent read-only audit passes were run over the repository:

1. Runtime, orchestration, scheduler and desktop lifecycle.
2. Providers, HTTP gateway, LLM gateway, budget, security.
3. Evidence, citation, originality, manuscript, journal and publication.
4. Frontend, API surface, feature claims and test coverage.
5. Official-source research for providers, citation tooling and the Qoder extension system.

Every finding below is labelled with one of the required classifications:

| Label | Meaning in this audit |
|---|---|
| **verified** | The behaviour is present in code and exercised by at least one automated test, or was directly observed. |
| **partial** | The behaviour exists but is incomplete, conditional, or only works for a subset of inputs. |
| **disconnected** | Code exists but is not reachable from the product surface (UI route, workflow dependency, or documented entry point). |
| **mocked** | A test or demo path substitutes a fake for the real dependency; the production path is unproven. |
| **broken** | Code or documentation contradicts observed behaviour. |
| **missing** | No implementation exists. |
| **not tested** | Implementation exists but has no automated or observed evidence. |

Observed repository facts are separated from recommendations. Recommendations live in `40_PRIORISED_BACKLOG.md`, `20_TARGET_ARCHITECTURE.md` and the later planning files, not here.

---

## 2. Runtime environment observed

| Item | Value | Evidence |
|---|---|---|
| OS | Windows 10.0.26300, x64 | session environment |
| Python | 3.12 virtual environment | `.venv`, test run |
| Node.js | v24.22.1 | session environment |
| App runtime | FastAPI + uvicorn, loopback only | `src/legalresearch/cli.py:653-660`, `desktop/desktop_app.py:151-175` |
| Database | single SQLite file, WAL, FTS5 | `config.py:60`, `db/base.py` |
| Data root (source run) | `data/legalresearch.sqlite3`, ~10 MB + WAL | observed |
| Data root (desktop) | `%LOCALAPPDATA%\LexResearch AI` | `desktop/desktop_app.py:70-94` |
| Local model | Ollama running on `127.0.0.1:11434`, `qwen2.5:7b-instruct` Q4_K_M present | live probe by audit agent |
| Paid APIs | disabled by default | `config.py:69-75` |
| Hosted model key | not configured | `config.py:158-168` |
| Network cache | 341 cached HTTP responses | `data/http_cache` |

**Note on environment:** the presence of Ollama means local inference is possible. It does not mean local inference is fast; `KNOWN_LIMITATIONS.md:66-73` reports ~4.8 eval tokens/second on CPU and a 600 s timeout. No claim of production readiness is made from the presence of a running model.

---

## 3. Repository inventory (observed)

| Area | Count | Evidence |
|---|---|---|
| Python source files | 183 | `src/**/*.py` |
| Backend packages | 20 top-level packages under `src/legalresearch` | directory listing |
| API operations | **183** over **166 unique paths** (100 GET, 71 POST, 6 PATCH, 5 DELETE, 1 PUT) | route decorators; `api/routes/*.py` |
| API router modules | **19** (plus `__init__.py`) | `api/routes/` |
| Declared SQLAlchemy tables | **42** | `__tablename__` in `db/models*.py`; runtime report says 57 incl. FTS/shadow tables (`docs/END_TO_END_TEST_REPORT.md:98`) |
| Frontend tabs | **17** lazy-loaded | `frontend/src/tabs/index.ts:23-41` |
| React source files | 42 `.ts`/`.tsx` | `frontend/src` |
| Workflow steps | **47** | `orchestration/workflow.py:50-306` |
| Step handlers | **47** registered | `orchestration/handlers.py` |
| Workflow stages | **16** `StageId` values | `domain/enums.py:269-287` |
| Directed-flow phases | **7** | `orchestration/directed.py:52-68` |
| Human gates (enum) | **14** | `domain/enums.py:290-306` |
| Gates declared on steps | **7** | `workflow.py`, `gates_in_workflow` |
| Agents | **12** | `llm/agents/` registry |
| Provider adapters | **21** registered (7 scholarly, 13 legal, 1 repository) | `providers/registry.py:34-51` |
| Test modules | **26** | `tests/test_*.py` |
| Collected tests | **679** | `pytest --collect-only` |
| Current test run | exit code **0**; 679 outcomes, **2 xfailed** | `.run/pytest-planning.log`, 2026-12-13 |
| Frontend tests | **0** | `frontend/package.json` has no test runner |

---

## 4. Architecture as built

```
React 19 SPA (17 tabs, lazy chunks)
        │  fetch /api/v1, X-Actor header
        ▼
FastAPI (19 routers, 183 operations, audit middleware, optional API key)
        │
        ├── Orchestration
        │     workflow.py (47 declarative steps)
        │     engine.py (plan / execute / retry / checkpoint / gate parking)
        │     handlers.py (47 handlers)
        │     directed.py (7 phases, human-owned decisions)
        │     flow_runner.py (in-process daemon threads)
        │
        ├── Domain services
        │     literature, legal, evidence, citation, originality,
        │     manuscript, journals, cfp, planning, cost, ops, scheduler
        │
        ├── Gateways
        │     providers/http.py (cache, throttle, robots, budget, audit)
        │     llm/gateway.py (none | ollama | openai_compatible)
        │
        └── SQLite (SQLAlchemy 2, WAL, additive migrations)
```

Desktop delivery: PyInstaller onefile wrapper starts uvicorn in a daemon thread, then opens pywebview/WebView2, with an Edge `--app` fallback (`desktop/desktop_app.py:191-256`). It is not an installer; the executable is unsigned (`KNOWN_LIMITATIONS.md:159-181`).

---

## 5. What is genuinely verified

### 5.1 Declarative workflow and handler coverage

- `build_workflow()` returns exactly 47 steps (`workflow.py:50-306`).
- Every step code has exactly one handler in `HANDLERS` (`engine.HANDLERS`); zero missing.
- Kind distribution: DETERMINISTIC 19, LLM_ANALYTICAL 11, EXTERNAL_FETCH 10, HUMAN_APPROVAL 7.
- All 47 steps are declared `FREE`; no workflow step can charge by itself.
- Dependency graph is declared per step and evaluated by `Orchestrator.plan` / `execute`.

**Evidence:** direct import and enumeration; `tests/test_api_areas.py:429-455` asserts 47 steps and 7 gates.

### 5.2 Human-gate refusal

- The API requires a signed human actor for approval decisions (`api/deps.py:278-286`; 31 guard sites across 13 modules; refusal `human_actor_required`, HTTP 403).
- The ledger refuses machine verification of claims (`evidence/ledger.py:367`; `HUMAN_ONLY_STATUSES = {VERIFIED, PARTIALLY_VERIFIED}`).
- The directed flow refuses non-USER actors for target selection and evidence review (`directed.py:294-412`).
- Approving a gate never performs the gated action (`api/routes/approvals.py:141`, `performs_gated_action: False`).
- Submission endpoints always return HTTP 409 (`api/routes/journals.py:1089`, `:1179`); only `record_submission` records a human action (`:1224`).
- A machine actor cannot pay: A08 records a human payment after the fact (`handlers.py:1914-1948`).

**Evidence:** `tests/test_directed_flow.py:282-358`, `tests/test_api_areas.py` refusal cases, `tests/test_evidence.py`.

### 5.3 Budget and offline controls

- Defaults: project ceiling ₹200, paid budget ₹0, `allow_paid_apis=False`, approval for any paid call, per-call ceiling ₹0.0 (`config.py:69-75`).
- Cost precheck runs before every HTTP request (`providers/http.py:204-212`) and every external model call (`llm/gateway.py:377-389`).
- Offline mode writes a `BLOCKED` usage row and refuses the request (`providers/http.py:220-223`, `:484-491`).
- Registry import-time assertion refuses registration of any adapter class marked paid (`providers/registry.py:60-67`).

**Evidence:** `tests/test_costs.py`, `tests/test_offline_guard.py`; the assertion is exercised indirectly by importing the registry in every provider test.

### 5.4 Additive-only migrations

- Migration statements are prefix-allowlisted and word-denylisted (`db/migrations.py:30-73`).
- Only `CREATE TABLE`, `CREATE INDEX`, `CREATE UNIQUE INDEX` and `ALTER TABLE … ADD COLUMN` are accepted.
- Destructive shapes are refused before execution, including `CREATE TABLE … AS SELECT`.
- Applied steps are recorded with a checksum in `schema_migrations`.

**Evidence:** `tests/test_migrations.py` (21 tests).

### 5.5 Evidence and citation honesty

- Claims start `NOT_VERIFIED` (`evidence/ledger.py:65`).
- Automated quote attachment downgrades provenance to `AI_EXTRACTION`; a quote not found in the source becomes `AI_INFERENCE` (`ledger.py:199-215`).
- Quote checking returns `inconclusive` when the source has no extractable text rather than guessing (`ledger.py:121`).
- Citation checks are structural and local; the integrity report explicitly says no network lookup was performed (`citation/checks.py:86-89`).
- Originality is local lexical overlap against the project corpus; no certificate is issued (`manuscript/export.py:72`; `originality/engine.py:35,181`).
- Peer-review recommendation has a floor that never returns `accept` (`llm/agents/review.py:531`).

**Evidence:** `tests/test_evidence.py` (43), `tests/test_citations.py` (37), `tests/test_review_agent.py` (72), `tests/test_manuscript_completeness.py` (5).

### 5.6 Provider registry

- 21 adapters registered: OpenAlex, Crossref, DOAJ, Semantic Scholar, arXiv, Internet Archive, SSRN (manual), Zotero; India Code, e-Gazette, RBI, SEBI, IBBI, MCA, MeitY, Supreme Court, High Court, EUR-Lex, Singapore SSO, MAS, CourtListener.
- Each adapter documents its verified endpoint, authentication, paging limits and known blocks.
- Honest degradation is encoded: `METADATA_ONLY`, `BLOCKED`, `PARTIAL`, rather than fabricated success.

**Evidence:** `providers/registry.py`, adapter docstrings, `tests/test_providers_*.py`.

---

## 6. Findings by classification

### 6.1 Partial — orchestration durability

| Finding | Evidence | Consequence |
|---|---|---|
| No persistent worker process; runs execute in daemon threads owned by the API process | `flow_runner.py:125-134`, `:63-66` | A desktop close or crash kills in-flight work |
| No database-level atomic task claim | `engine.py:320-335`, `:493-503` | Two processes can execute the same `research_tasks` row |
| `research_tasks` is unique per `(project_id, code)`, not per run | `db/models_core.py:221-225` | A threaded flow and `/pipeline/run` share task rows |
| Heartbeat constant is never read | `flow_runner.py:63`; recovery uses thread liveness | Multi-process liveness cannot be assessed |
| Restart marks runs `PAUSED` and requires manual resume | `api/app.py:328-333`; `flow_runner.py:275-304` | No unattended recovery |
| Scheduler jobs execute inline in the HTTP request | `api/routes/jobs.py:267,367` | Up to 200 steps in one request; no timeout |

**Classification:** partial. The mechanism is real and tested offline, but the durability guarantees implied by "durable ResearchTask rows" are not met under multi-process or crash conditions.

### 6.2 Partial / broken — workflow status semantics

| Finding | Evidence | Consequence |
|---|---|---|
| `S20-foreign-instruments` and `S34-journal-verify` return `{"status":"SKIPPED"}` but the engine records `COMPLETED` | `handlers.py:1057-1059`, `:1603-1606`; `engine.py:552-554` | Run reports can claim a step completed when it was skipped |
| `A03-disputes` is declared DETERMINISTIC with no gate, but conditionally raises `DISPUTED_INTERPRETATION_SETTLED` | `workflow.py:149-153`; `handlers.py:842-843` | Not counted in the 7-gate inventory; documentation calls it a gate |
| `S22-methodology` can raise `HUMAN_SUBJECTS`; `S30-privacy` can raise `EXTERNAL_MODEL_UPLOAD` | `handlers.py:1113-1118`, `:1403-1408` | Three conditional gates are invisible to `gates_in_workflow` |
| A01, A02, A05 and A08 block no downstream step in the DAG | `workflow.py:339-361` | Gate visibility is weaker than a reader expects; A05's effect is a route side effect |
| `S10-dedup-review` iterates `pairs[:0]` and merges nothing | `handlers.py:602-621` | By design, but the step name implies work |

**Classification:** partial and, for the docs-vs-code mismatch, broken. This requires a definition decision, not a silent code change.

### 6.3 Disconnected — PDF export and CFP UI

| Finding | Evidence | Consequence |
|---|---|---|
| PDF is not in the manuscript export format list | `manuscript/export.py:37`; `api/routes/manuscript.py:71` | Users cannot export PDF from the Manuscript tab |
| `manuscript/pdf_export.py` is reachable only from the submission-package path | `journals/shortlist.py:579` | PDF exists but is hidden |
| CFP backend has routes and tests, but the frontend API client has no `cfp` group | `api/routes/cfp.py`; `frontend/src/api/client.ts` | Alerts, watches and discovery are API-only |

**Classification:** disconnected.

### 6.4 Missing — real-world verification and multi-project operations

| Missing capability | Evidence | Consequence |
|---|---|---|
| OCR for scanned PDFs | `extraction/text.py:274`, `:908`; `ledger.py:121` | Scanned sources yield no text and quotes stay inconclusive |
| Citation existence lookup | `citation/checks.py:86-89` | A cited DOI or case may not exist; only shape is checked |
| Pinpoint correctness check | `citation/checks.py:333` | Presence of a pinpoint is checked, not its accuracy |
| True Word footnotes | `manuscript/docx_export.py:15` | DOCX uses endnotes only |
| Journal house-style formatting | `citation/styles.py:31` | Note text and grouping only; no margins/fonts/anonymised layout |
| Publication timeline / editorial status | `journals.py:1224`; `KNOWN_LIMITATIONS.md:8-11` | Tracking ends at a human-reported submission |
| Cross-project work queue with position/priority/ETA | `flow_runner.py:48-66` | Queued runs are invisible beyond a `QUEUED` pill |
| Deadline home, reminders, calendar | no route/UI | Only CFP rows inside one panel |
| Audit-log browser | `projects.py:478` counts only | Users cannot answer "what changed and when" |
| Frontend automated tests | `frontend/package.json` | No regression safety net for 17 tabs |
| Frontend accessibility tests | none | A11y is asserted in prose only |

### 6.5 Broken — security claims vs code

| Finding | Evidence | Consequence |
|---|---|---|
| Documentation claims the HTTP gateway validates http/https and hosts; no scheme or private-IP validation exists | `SECURITY_AND_PRIVACY_REPORT.md:88`; `KNOWN_LIMITATIONS.md:121`; `providers/http.py` | SSRF surface |
| `services/discovery.py:741` fetches a stored `fulltext_url` with redirects followed | settable via `POST /library/ingest` | A crafted URL can reach loopback/IMDS |
| Loopback-only refusal exists only in the CLI, not in `create_app()` | `cli.py:653-660`; `api/app.py` | The documented uvicorn invocation can bind 0.0.0.0 |
| `doaj_api_key` is read but never sent | `config.py:116`; `doaj.py:106` | Misleading configuration surface |
| `enable_consensus` advertises a provider with no adapter | `config.py:127-128` | Dead configuration |
| Budget approval with `estimated_cost_inr=0` covers any zero-estimate paid call; blank `subject_id` covers every provider | `cost/ledger.py:363-369` | Loophole in a system whose purpose is spend control |
| `docs/USER_GUIDE.md:68` lists A03 DISPUTES as a human gate | vs `workflow.py:149-153` | Documentation drift |
| README claims "147 operations over 135 paths" and "53 tables (38 declared)" | `README.md:106,116` | Stale counts (today 183/166 and 42 declared) |

### 6.6 Not tested — adapters and live paths

- No unit tests for India Code, RBI, SEBI, IBBI, MCA, MeITy, MAS, High Court, EUR-Lex, SSO, though all are registered.
- All provider tests replay recorded payloads through fakes; no live-provider test exists (`conftest.py` network marker opt-in, none used).
- No test for `pdf_export.py`.
- No test of a real reference-manager or Zotero live library.
- No test of a real model output in the workflow; tests force `llm_backend="none"` and take deterministic fallbacks.
- No browser E2E test; no desktop installer test; no test that kills a process mid-run.

### 6.7 Mocked

- Provider HTTP: `FakeGateway` / recorded payloads.
- CFP fetching: `_fetch` monkeypatched.
- Zotero: local stub.
- Ollama: loopback stub in `test_local_ai.py`.
- Restart recovery: a fabricated `RUNNING` row plus `recover_stale()`, not a killed process.

These are legitimate test techniques. They are recorded here so that no plan treats a green test as proof of live behaviour.

---

## 7. Documentation drift register

| Document | Claim | Observed | Action owner |
|---|---|---|---|
| `README.md:116` | 147 operations / 135 paths | 183 / 166 | docs |
| `README.md:106` | 53 tables (38 declared) | 42 declared; 57 runtime incl. FTS | docs |
| `FEATURE_COMPLETION_MATRIX.md:5,20` | 18 route modules | 19 | docs |
| `FEATURE_COMPLETION_MATRIX.md:29` | CFP not implemented | Implemented backend, no UI | docs |
| `CURRENT_TEST_BASELINE.md` xfail identities | wrong tests named | real xfails: `test_dedup.py:122`, `test_costs.py:445` | docs |
| `docs/USER_GUIDE.md:68` | A03 is a human gate | A03 is deterministic and conditionally raises | product/docs |
| `FINAL_TEST_REPORT.md:59-75` | restart recovery "demonstrated four times" | fabricated-row test, not process kill | QA |
| `SECURITY_AND_PRIVACY_REPORT.md:88` | URL scheme/host validation | absent | security |

---

## 8. Test evidence

**Collected:** 679 tests across 26 modules.
**Latest full run:** 2026-12-13, exit code 0, progress completed at 100%, 2 xfailed. This is consistent with 677 passed + 2 xfailed.
**Static checks (prior baseline):** `ruff` clean; frontend `tsc` and `vite build` pass (`CURRENT_TEST_BASELINE.md`).

**What green means:** every workflow, provider, ledger and API test runs offline with paid APIs disabled and, in flow tests, `llm_backend="none"`. Green proves deterministic and refusal behaviour. It does not prove live provider access, model quality, desktop packaging, browser behaviour, accessibility, or multi-process safety.

---

## 9. Explicit blockers and unknowns

1. **No multi-process claim/lease.** Any plan that assumes a second process can safely pick up work is unsupported by the current code.
2. **No live end-to-end journey.** The offline walk through all seven phases passes; the live gate-to-package journey is explicitly not demonstrated (`docs/END_TO_END_TEST_REPORT.md:68-74,111-112`).
3. **Provider reachability is environment-dependent.** e-Gazette (TLS), Singapore SSO (403), MCA (403), Supreme Court JSON (empty body), CourtListener (403 without token) are documented blocks. Some may be transient.
4. **No authority for indexing claims.** UGC-CARE, Scopus, Web of Science and SSCI are permanently `NOT_CHECKED` stubs. No plan may assert approval.
5. **Qoder extension behaviour is version-dependent.** The plugin/skill format was verified from official docs on 2026-12-13; undocumented fields and `rules/` placement remain unverified.
6. **Licence risk.** PyMuPDF is AGPL-3.0 or commercial (`pymupdf.readthedocs.io`); shipping it in a proprietary desktop product requires legal review or replacement.
7. **No frontend test harness.** Any UI plan must add one before it can claim regression safety.

---

## 10. Credential and secret handling statement

- Configuration reads secrets only from environment/`.env` (`config.py:1-5,45-52`).
- `.env` is gitignored and excluded from source export (`scripts/export_source.py:26-33`).
- API responses use `public_dict` masking, URL/parameter masking and deep redaction (`config.py:252-262`, `api/deps.py:67-97`).
- No secret value was read, printed or copied during this audit.
- **Conclusion:** the current code satisfies the rule that credentials must not be hardcoded in source. The remaining credential risk is operational (who owns the `.env` and the provider keys), not a hardcoded-secret defect.

---

## 11. Audit verdict

The product is a genuinely well-guarded single-workstation research assistant with an unusually honest evidence model. Its strongest assets are the declarative 47-step workflow, human-only verification, additive migrations, budget refusal and the provider registry's no-paid-adapter assertion.

Its weakest assets are operational: no durable worker or atomic claim, no cross-project queue, invisible conditional gates, endnotes-only DOCX, no PDF export from the main surface, disconnected CFP UI, no frontend tests, and several documentation claims that no longer match the code.

Nothing in this audit supports a claim of production readiness. Nothing in it supports a claim that the platform can submit, contact an editor, or pay. Those refusals are working as designed.
