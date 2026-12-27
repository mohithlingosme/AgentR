# Provider configuration

All settings live in `.env` (template: `.env.example`) or the process environment. Prefer
**Settings → Environment configuration** (`/platform/environment`) in the workbench: it is a
typed form over the backend's 93-variable allowlist, validates before saving, preserves comments
and unrelated entries, and never returns secret values. Changes require a restart to apply.
Every provider either works anonymously (subject to its public rate limit), is disabled by
default, or reports `OFFLINE`/`ERROR` rather than inventing results. All names below use the
`LRP_` prefix the application reads; some older unprefixed names are still bridged at startup for
compatibility, but they are not editable from the settings page.

## 1. Scholarly and library providers

| Provider | Enable flag (default) | Credential setting | Notes |
|---|---|---|---|
| OpenAlex | `LRP_ENABLE_OPENALEX` (true) | `LRP_OPENALEX_API_KEY` | optional key raises rate limit; polite pool uses `LRP_RESEARCHER_EMAIL` |
| Crossref | `LRP_ENABLE_CROSSREF` (true) | none | DOI/metadata source; `LRP_CROSSREF_POLITE=true` |
| DOAJ | `LRP_ENABLE_DOAJ` (true) | `LRP_DOAJ_API_KEY` | open-access journals |
| Semantic Scholar | `LRP_ENABLE_SEMANTIC_SCHOLAR` (true) | `LRP_SEMANTIC_SCHOLAR_API_KEY` | 429s are reported, not hidden |
| arXiv | `LRP_ENABLE_ARXIV` (true) | none | preprints; long politeness interval |
| SSRN | `LRP_ENABLE_SSRN` (true) | none | HTML-heavy pages are reported, not scraped |
| Internet Archive | `LRP_ENABLE_INTERNET_ARCHIVE` (true) | none | |
| CourtListener | `LRP_ENABLE_COURTLISTENER` (false) | `LRP_COURTLISTENER_API_TOKEN` | US case law; off until enabled with a token |
| Zotero | `LRP_ENABLE_ZOTERO` (false) | `LRP_ZOTERO_API_KEY` | also `LRP_ZOTERO_LIBRARY_ID` and optional `LRP_ZOTERO_BASE_URL`; import only |

Consensus has no adapter in this release: its enable flag and credential remain in the
settings schema for compatibility but the provider is not contacted and never appears in the
provider registry or status list.

Zotero notes: leave `LRP_ZOTERO_BASE_URL` empty for the Web API (`api.zotero.org`), or set
`http://127.0.0.1:23119` to read a running local desktop library without a key.
`LRP_ZOTERO_LIBRARY_ID` accepts `@me` or a library/group identifier.

## 2. Legal / official sources

`LRP_ENABLE_INDIA_CODE`, `LRP_ENABLE_E_GAZETTE`, `LRP_ENABLE_RBI`, `LRP_ENABLE_SEBI`,
`LRP_ENABLE_IBBI`, `LRP_ENABLE_MCA`, `LRP_ENABLE_MEITY`, `LRP_ENABLE_SUPREME_COURT`,
`LRP_ENABLE_HIGH_COURT` (India) and `LRP_ENABLE_EUR_LEX`, `LRP_ENABLE_SSO_LEGISLATION`,
`LRP_ENABLE_MAS` (comparators) are free; they are enabled by default except where the shipped
configuration says otherwise. `LRP_HIGH_COURT_DEFAULT` chooses from the courts defined in
`config/official_high_courts.yaml` (default `delhi`).

Recorded legal status is what the source said when it was read. The platform never asserts
"in force" without a status field from the source, and unconfirmed status is reported as
unconfirmed.

## 3. Network and pacing

| Variable | Default | Meaning |
|---|---|---|
| `LRP_HTTP_TIMEOUT_SECONDS` | 40 | per request |
| `LRP_HTTP_MAX_RETRIES` | 4 | transient-status retries |
| `LRP_HTTP_BACKOFF_BASE_SECONDS` | 1.5 | exponential base |
| `LRP_RESPECT_ROBOTS_TXT` | true | disallowed paths are skipped, not bypassed |
| `LRP_MAX_REQUESTS_PER_RUN` | 400 | one shared ceiling across all discovery workers |
| `LRP_DISCOVERY_WORKERS` | 4 | providers searched concurrently (queries within a provider stay sequential) |
| `LRP_REQUEST_MIN_INTERVAL_MS` | built-in table | JSON object, e.g. `{"openalex":120,"crossref":500,"arxiv":3000}`; explicit `0` means no delay |
| `LRP_OFFLINE_MODE` | false | true = no outbound request at all |
| `LRP_RESEARCHER_EMAIL` | empty | sent as contact/polite-pool address; recommended |
| `LRP_HTTP_CACHE_TTL_SECONDS` | 1209600 | cached provider response lifetime |
| `LRP_HTTP_CACHE_MAX_MB` | 512 | cache size ceiling |

## 4. Models

| Variable | Default | Meaning |
|---|---|---|
| `LRP_LLM_BACKEND` | `none` | `none` / `ollama` / `openai_compatible` |
| `LRP_OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | local Ollama; loopback hosts only |
| `LRP_OLLAMA_MODEL` | `qwen2.5:7b-instruct` | local model |
| `LRP_OLLAMA_TIMEOUT_SECONDS` | 300 | CPU generation is slow; timeouts are honest failures |
| `LRP_LLM_MAX_OUTPUT_TOKENS` | 1400 | per-call output token limit |
| `LRP_LLM_TEMPERATURE` | 0.2 | sampling temperature |
| `LRP_AUTO_RUN_LLM_TASKS` | true | whether unattended pipeline steps may call the model |
| `LRP_OPENAI_COMPATIBLE_BASE_URL` | empty | hosted endpoint base URL (HTTPS; a `/v1` path is allowed) |
| `LRP_OPENAI_COMPATIBLE_API_KEY` | empty | write-only operator credential; never committed |
| `LRP_OPENAI_COMPATIBLE_MODEL` | empty | model name |
| `LRP_OPENAI_COMPATIBLE_FREE_TIER` | false | declare the endpoint no-cost; required for paid APIs to stay off |
| `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM` | false | gate for sending manuscript text off-machine |

The `.env.example` template sets `LRP_LLM_BACKEND=none`. A model is only contacted when
selected and reachable; otherwise steps report that they fell back.

Health checks:

```powershell
.venv\Scripts\python scripts\check_local_ai.py   # local Ollama, two inert prompts
.venv\Scripts\python scripts\check_web_ai.py     # hosted; refuses unless declared free
```

## 5. Budget

| Variable | Compiled default | Shipped `.env.example` |
|---|---|---|
| `LRP_DEFAULT_PROJECT_BUDGET_INR` | 200 | 500 |
| `LRP_DEFAULT_PAID_API_BUDGET_INR` | 0 | 0 |
| `LRP_ALLOW_PAID_APIS` | false | false |
| `LRP_REQUIRE_APPROVAL_FOR_ANY_PAID_CALL` | true | true |
| `LRP_MAX_SINGLE_PAID_CALL_INR` | 0 | 0 |
| `LRP_SPEND_WARNING_THRESHOLD` | 0.8 | 0.8 |
| `LRP_CURRENCY` | INR | INR |

A paid class request is refused before it leaves the machine; the platform never switches to
paid silently and never buys credits. The Environment configuration page shows the compiled
default and active value for each setting. Saving, replacing or clearing credentials, restart
requirements and validation troubleshooting are covered in `docs/USER_GUIDE.md` §11.
