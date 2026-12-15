# Provider configuration

All settings live in `.env` (template: `.env.example`). Nothing here requires a key; every
provider either works anonymously (subject to its public rate limit), is disabled by
default, or reports `OFFLINE`/`ERROR` rather than inventing results.

## 1. Scholarly providers

| Provider | Enable flag (default) | Key (optional) | Notes |
|---|---|---|---|
| OpenAlex | `LRP_ENABLE_OPENALEX` (true) | `OPENALEX_API_KEY` | polite pool recommended; `LRP_RESEARCHER_EMAIL` |
| Crossref | `LRP_ENABLE_CROSSREF` (true) | none | DOI/metadata source |
| DOAJ | `LRP_ENABLE_DOAJ` (true) | `DOAJ_API_KEY` | open-access journals |
| Semantic Scholar | `LRP_ENABLE_SEMANTIC_SCHOLAR` (true) | `SEMANTIC_SCHOLAR_API_KEY` | 429s are reported, not hidden |
| arXiv | `LRP_ENABLE_ARXIV` (true) | none | preprints; long politeness interval |
| SSRN | `LRP_ENABLE_SSRN` (true) | none | HTML-heavy pages are reported, not scraped |
| Internet Archive | `LRP_ENABLE_INTERNET_ARCHIVE` (true) | none | |
| CourtListener | `LRP_ENABLE_COURTLISTENER` (false) | none | US case law; off by default |
| Consensus | `LRP_ENABLE_CONSENSUS` (false) | `CONSENSUS_API_KEY` | paid-capable; disabled without a key |
| Zotero | `LRP_ENABLE_ZOTERO` (false) | `ZOTERO_API_KEY` | never swept as a discovery source; import only |

## 2. Legal / official sources

`LRP_ENABLE_INDIA_CODE`, `LRP_ENABLE_E_GAZETTE`, `LRP_ENABLE_RBI`, `LRP_ENABLE_SEBI`,
`LRP_ENABLE_IBBI`, `LRP_ENABLE_MCA`, `LRP_ENABLE_MEITY`, `LRP_ENABLE_SUPREME_COURT`,
`LRP_ENABLE_HIGH_COURT` (India) and `LRP_ENABLE_EUR_LEX`, `LRP_ENABLE_SSO_LEGISLATION`,
`LRP_ENABLE_MAS` (comparators) are all free and enabled by default.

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
| `LRP_RESEARCHER_EMAIL` | empty | sent as `From`; recommended for polite pools |

## 4. Models

| Variable | Default | Meaning |
|---|---|---|
| `LRP_LLM_BACKEND` | `ollama` | `none` \| `ollama` \| `openai_compatible` |
| `LRP_OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | local Ollama |
| `LRP_OLLAMA_MODEL` | `qwen2.5:7b-instruct` | local model |
| `LRP_OLLAMA_TIMEOUT_SECONDS` | 600 | CPU generation is slow; timeouts are honest failures |
| `LRP_OPENAI_COMPATIBLE_BASE_URL` | empty | hosted endpoint (e.g. a free-tier API) |
| `LRP_OPENAI_COMPATIBLE_API_KEY` | empty | supplied by the operator; never committed |
| `LRP_OPENAI_COMPATIBLE_MODEL` | empty | model name |
| `LRP_OPENAI_COMPATIBLE_FREE_TIER` | false | declare the endpoint no-cost; required for paid APIs to stay off |
| `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM` | false | gate for sending manuscript text off-machine |

Health checks:

```powershell
.venv\Scripts\python scripts\check_local_ai.py   # local Ollama, two inert prompts
.venv\Scripts\python scripts\check_web_ai.py     # hosted; refuses unless declared free
```

## 5. Budget

| Variable | Default |
|---|---|
| `LRP_DEFAULT_PROJECT_BUDGET_INR` | 200 |
| `LRP_DEFAULT_PAID_API_BUDGET_INR` | 0 |
| `LRP_ALLOW_PAID_APIS` | false |

A paid class request is refused before it leaves the machine; the platform never switches to
paid silently and never buys credits.
