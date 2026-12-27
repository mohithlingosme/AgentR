# Integration register

Two layers are registered: **providers** (21 adapters reachable through the HTTP gateway) and
**research tools** (16 external services with an honest status model and import/export fallback).

## 1. Provider adapters (21)

Verified by `legalresearch.providers.registry.provider_status(Settings())`; the count is pinned
by `tests/test_truthful_claims.py`. Every advertised provider has an adapter; removed or
adapter-less services are not listed.

| Group | Providers |
|---|---|
| Scholarly (8) | OpenAlex, Crossref, DOAJ, Semantic Scholar, arXiv, Internet Archive, SSRN (disabled by default — no public API), Zotero (disabled by default — user's own library) |
| Indian legal (9) | India Code, e-Gazette, RBI, SEBI, IBBI, MCA, MeitY, Supreme Court, High Court portal |
| Comparative and other legal (4) | EUR-Lex, Singapore Statutes Online, MAS (Monetary Authority of Singapore), CourtListener (disabled until a token is configured) |

All requests pass through one gateway (`providers/http.py`) with response cache, rate pacing,
robots.txt handling, SSRF guard and per-call audit. Offline mode (`LRP_OFFLINE_MODE=true`)
disables network providers; the register reports the reason.

Default state on a fresh offline-safe install: paid APIs off; CourtListener disabled until a token
is set; SSRN and Zotero opt-in via `LRP_ENABLE_SSRN` / `LRP_ENABLE_ZOTERO`; EUR-Lex / SSO /
CourtListener report disabled when offline.

## 2. Research tool register (16 tools, honest statuses)

Source: `legalresearch.research_tools.registry.SPECS`. A tool is never marked available until a
method check succeeds; an adapter-less tool keeps its honest starting status.

| Tool id | Name | Category | Auth mode | Default status | Fallback |
|---|---|---|---|---|---|
| `sider_scholar` | Sider Scholar | AI_RESEARCH_ASSISTANT | OAUTH_OR_BROWSER | **UNAVAILABLE_NOT_VERIFIED** | import/export |
| `consensus` | Consensus | AI_RESEARCH_ASSISTANT | API_KEY | KEY_REQUIRED | import/export |
| `elicit` | Elicit | AI_RESEARCH_ASSISTANT | API_KEY | PLAN_REQUIRED | import/export |
| `scite` | Scite | CITATION_NETWORK | API_KEY | PLAN_REQUIRED | import/export |
| `zotero` | Zotero | REFERENCE_MANAGER | LOCAL_API_OR_WEB_API_KEY | NOT_TESTED | import/export |
| `researchrabbit` | ResearchRabbit | CITATION_NETWORK | NONE | MANUAL_ONLY | import/export |
| `litmaps` | Litmaps | CITATION_NETWORK | API_KEY | PLAN_REQUIRED | import/export |
| `inciteful` | Inciteful | CITATION_NETWORK | NONE | UNAVAILABLE_NOT_VERIFIED | import/export |
| `connected_papers` | Connected Papers | CITATION_NETWORK | NONE | MANUAL_ONLY | import/export |
| `mendeley` | Mendeley | REFERENCE_MANAGER | NONE | MANUAL_ONLY | import/export |
| `endnote` | EndNote | REFERENCE_MANAGER | NONE | MANUAL_ONLY | RIS/BibTeX |
| `manupatra` | Manupatra | LEGAL_DATABASE | INSTITUTIONAL | USER_ACTION_REQUIRED | import/export |
| `scc_online` | SCC Online | LEGAL_DATABASE | INSTITUTIONAL | USER_ACTION_REQUIRED | import/export |
| `westlaw` | Westlaw | LEGAL_DATABASE | INSTITUTIONAL | USER_ACTION_REQUIRED | import/export |
| `lexisnexis` | LexisNexis | LEGAL_DATABASE | INSTITUTIONAL | USER_ACTION_REQUIRED | import/export |
| `heinonline` | HeinOnline | LEGAL_DATABASE | INSTITUTIONAL | USER_ACTION_REQUIRED | import/export |

Status vocabulary: `AVAILABLE`, `KEY_REQUIRED`, `PLAN_REQUIRED`, `USER_ACTION_REQUIRED`,
`MANUAL_ONLY`, `DEGRADED`, `BLOCKED`, `DISABLED`, `NOT_TESTED`, `UNAVAILABLE_NOT_VERIFIED`.

### Why the statuses are what they are

- **Sider Scholar**: no standalone public API is verified; presence inside another product's
  connector gallery is not evidence of an API. Scraping is not implemented.
- **Zotero**: loopback local API only (plus optional user Web API key). The method check confirms
  the local endpoint; nothing leaves the machine.
- **Vendor legal databases**: access is user-mediated under an institutional licence; the
  platform never automates login or scrapes behind authentication. Import/export only.
- **Citation-network tools without API**: manual import/export only; not automated.

### Dedupe and corroboration rules

- Deduplication is **identifier-first** (DOI, PMID, arXiv id, ISBN/ISSN, URL normalisation).
  Title similarity alone never merges two records; ambiguous near-duplicates are reported for a
  human decision.
- Agreement between multiple external tools is **not** corroboration of a claim; corroboration
  requires evidence in the ledger with a locator, verified against the source.
- Capability snapshot (`GET /api/v1/research-tools/capability-snapshot`) records the status view
  at a point in time; external runs are logged in `external_tool_runs`.

## 3. Other integrations

| Integration | Mode | Notes |
|---|---|---|
| Local LLM | Ollama (opt-in `local-llm` extra / endpoint setting) | Deterministic fallback when absent |
| OpenAI-compatible endpoint | Key via environment config; held in memory | No key by default; paid APIs blocked |
| Zotero | Loopback | Disabled by default |
| Scheduler | APScheduler, opt-in `LRP_ENABLE_SCHEDULER` | Jobs remain rows until enabled |
| Desktop shell | WebView2 via PyInstaller bundle | Unsigned |

## 4. Live verification status

No live-network call to any third-party provider or tool was made for this release package
(offline mode on; no spend; no credentials used). Existing unit/integration tests simulate
providers with fakes; `07` here records what exists, not a claim of live connectivity. See
`15_REAL_SOURCE_E2E.md`.
