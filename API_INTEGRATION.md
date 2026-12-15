# API integration

Everything this platform reaches out to, why it is allowed to, and what happens when it cannot.

Two separate things are called "the API" in this project and they must not be confused:

* **outbound** — the scholarly and legal providers the collectors query (this document, part 1);
* **inbound** — the FastAPI backend the desktop UI and any other client talk to (part 3).

---

## 1. The outbound rule book

A request may leave the machine only through `legalresearch.providers.http.HttpGateway`
([src/legalresearch/providers/http.py](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers/http.py)).
Every provider adapter inherits that path, so these properties are structural rather than
a matter of each adapter behaving nicely:

| Property | Mechanism |
|---|---|
| Nothing billable happens by accident | `CostController.precheck()` runs **before** the socket opens; a refusal raises `BlockedByBudget` and the request is never attempted |
| Providers are not hammered | per-host minimum interval (`LRP_REQUEST_MIN_INTERVAL_MS`, default 500 ms), `Retry-After` honoured, `LRP_MAX_REQUESTS_PER_RUN` ceiling (400) |
| Re-runs are free | on-disk response cache in `LRP_CACHE_DIR`, TTL 14 days; a cache hit still writes an `ApiUsage` row marked `CACHE_HIT` |
| `robots.txt` is respected | fetched once per host; a disallow produces `BlockedByBudget("robots.txt … disallows this path")` — the path is skipped, not worked around |
| Credentials do not leak | `mask_url`/`mask_params`/`mask_text` scrub any `key|token|secret|password|authorization` query value from the URL, the stored request summary, and the free text of `requests` exceptions before anything is logged, stored or returned |
| A failure is a state, not a silence | every attempt writes an `ApiUsage` row (`OK`, `HTTP_4xx`, `ERROR`, `CACHE_HIT`) with latency, retries, cost class, and — once the adapter has parsed the payload — the number of records it yielded (`records_returned`) |

`GET` only. There is no `post()` on the gateway: a research collector that could mutate a
provider's state is out of scope, and a write-capable HTTP client is one more way to spend money.

## 2. The provider registry

Twenty-one adapters, counted from `registry.all_adapters()` at runtime. **None of them is a paid endpoint.**
`FREE_KEY_REQUIRED` means a key raises your rate limit; it does not create a bill.

### Scholarly (7 index + your own library)

| id | cost class | default | notes |
|---|---|---|---|
| `openalex` | FREE | on | 250M+ works; `mailto` in the query puts us in the polite pool |
| `crossref` | FREE | on | DOI registry. `select` is validated strictly by the route — one field it does not serve (e.g. `reference-count`) turns the whole request into HTTP 400, so the field list is deliberately short |
| `doaj` | FREE | on | Lucene-dialect query string. Free text is filtered by `safe_clause()`: operators stripped, question words dropped, ≤8 terms, exact phrases preserved |
| `semantic_scholar` | FREE_KEY_REQUIRED | on | works + citations; unauthenticated tier is heavily rate-limited |
| `arxiv` | FREE | on | preprints, incl. CS/AI governance material |
| `internet_archive` | FREE | on | full text for older law reviews and grey literature |
| `ssrn` | FREE | on | metadata and links only: the route never issues the full-text request, and SSRN's listing page is scrape-hostile, so a zero is reported as a provider status |
| `zotero` | LOCAL | **off** | the researcher's own library, over their own credentials; neither a scholarly index nor a legal portal |

### Indian legal (9)

| id | covers |
|---|---|
| `india_code` | Central Acts and rules, including PDF text of bare acts |
| `e_gazette` | Acts as enacted, ordinances, regulator notifications |
| `rbi` | Directions, circulars, master directions (the digital-lending and outsourcing material) |
| `sebi` | Regulations and circulars |
| `ibbi` | Insolvency regulations and guidance |
| `mca` | Companies Act rules, GSR notifications |
| `meity` | IT Act rules, DPDP notifications |
| `supreme_court` | SCI judgment pages and the monthly/dispatch listings |
| `high_court` | Official High Court portals; the list of courts whose listing was actually verified lives in [config/official_high_courts.yaml](file:///C:/Users/mohit/Desktop/agent_r/config/official_high_courts.yaml) — add a court there, never in source |

### Foreign primary law (3) and case-law aggregator (1)

`eur_lex` (EU directives/regulations), `sso_legislation` + `mas` (Singapore statutes and MAS
monetary guidelines), `courtlistener` (RECAP; **off** until you request your own token —
`LRP_ENABLE_COURTLISTENER=false`, `LRP_COURTLISTENER_API_TOKEN=`).

Government portals are free but brittle. When one is unreachable the run records
`ProviderUnavailable` against that provider and continues; the collection step reports the
per-provider outcome table rather than pretending the corpus is complete. That is why
`S07-discovery` returns a `providers_searched` list with a status per row.

## 2b. What this workstation actually reached

From the live acceptance runs (`acceptance-run-5` … `-8`, 814 audited gateway calls, INR 0.00
spent, `api_usage` is the source of these numbers, not this document). "Records kept" counts
`research_sources.provider` rows after dedup.

| provider | outcome observed here | records kept |
|---|---|---|
| `crossref` | works; 35/46 calls HTTP 200, the rest 400/404 on specific queries | 196 |
| `openalex` | works; 30/40 calls HTTP 200, remainder cache hits | 166 |
| `semantic_scholar` | works but throttles hard: 10 OK, 6× HTTP 429, 7× HTTP 404 | 19 |
| `doaj` | works after `safe_clause()`; 23/31 calls HTTP 200 | 0 (overlaps Crossref DOIs) |
| `internet_archive` | metadata reachable; 2 OK, 8 cache hits | 0 |
| `rbi` | portal listing reachable, cached; document links recorded | 11 |
| `sebi` | portal listing reachable, cached | 19 |
| `ibbi` | portal listing reachable, all cache hits | 20 |
| `supreme_court` | listing pages reachable; JSON routes answer 200 with an empty body | 1 |
| `india_code` | returns an **HTML page** where the adapter expects JSON → `ProviderUnavailable` naming the fact, not a parse error; 11 OK on the DSpace browse route | 0 |
| `e_gazette` | **TLS chain failure**: `SSLError … unable to get local issuer certificate` on 104/104 calls. The portal serves a leaf certificate with no intermediate; browsers chase it, Python does not. Verification is *not* disabled — download from the portal and upload the PDF | 0 |
| `eur_lex` | 27/27 HTTP 404 from this network on the tested routes | 0 |
| `sso_legislation` | 56/56 HTTP 403 (bot protection) | 0 |
| `journal_publisher` | 16/16 HTTP 403 on legitimacy probes | n/a |
| `arxiv`, `mca`, `meity`, `high_court`, `mas`, `courtlistener`, `ssrn` | enabled but not exercised by these runs, or off by default (`ssrn` metadata-only, `courtlistener` needs your own token) | 0 |

Read the empty columns as *this network on this day*, not as a property of the source. A
provider that answers 403 is still a provider a researcher can use through the documented
human path, and the platform records the attempt either way.

## 3. Inbound: the FastAPI surface



`uvicorn legalresearch.api.app:app --port 8030` → OpenAPI at `/docs`, JSON at `/openapi.json`.
**147 operations over 135 paths** under `/api/v1`, counted from the generated OpenAPI document, grouped by tag:

| tag | ops | what it owns |
|---|---|---|
| `library` | 17 | sources, ingest, screening, dedup, citations, network, documents, uploads |
| `evidence` | 14 | claims, evidence ledger, verification |
| `legal` | 13 | authorities, provisions, cases, comparators |
| `planning` | 12 | topic candidates, rubric scores, protocol versions |
| `journals` | 12 | venues, legitimacy checks, shortlist, submission package |
| `jobs` | 11 | scheduled jobs and the scheduler switch |
| `analysis` | 9 | synthesis, reviews, the 12-agent roster, the model call log |
| `questions` | 8 | research questions and gaps |
| `projects` | 9 | CRUD, stages, overview, the labelled sample project |
| `pipeline` | 7 | run, resume, tasks, checkpoints, runs |
| `costs` | 7 | budget, ledger, refused calls, precheck |
| `system` | 7 | `/`, `/health`, `/settings`, `/providers`, `/stats`, `/schema`, `/system/model` |
| `approvals` | 6 | read gates, open gates, decide gates |
| `manuscript` | 6 | assembly, integrity checks, notes, exports |
| `originality` | 5 | assessment, report, human verdict |
| `directed flow` | 4 | the one-button flow: status, advance, venue choice, evidence review |

The four `directed flow` routes are the guided workflow the Overview tab drives. `GET /flow`
returns the seven phases, the current phase, the next required action and the running gate list.
`POST /flow/advance` sequences the existing 47-step pipeline for the current phase only; it caps at
40 steps per call, commits each step's own result, opens gates and **never decides one** — the
response carries `actor_kind` and a `guarantee` string saying so. `POST /flow/target` and
`POST /flow/evidence-review` are human-only: the chosen venue is written into the
`JOURNAL_SELECTION` approval record and the ledger acknowledgement into the flow state, both under
the named `X-Actor`, and both return `403 human_actor_required` for a machine-shaped actor. No flow
route submits, emails, pays, or verifies a claim.

Actor headers on every request:

```
X-Actor: Prof. Meera Rao        # who; absent or machine-shaped → AGENT
X-Actor-Kind: USER              # optional override of the server's guess
X-Request-Id: 8f2c19…           # optional; echoed back and stored on the audit row
X-API-Key: …                    # only when LRP_API_REQUIRE_KEY=true
```

Errors are always one envelope, including routing's own 404/405:

```json
{"error": {"code": "not_found", "message": "Not Found", "kind": "http_error",
           "request_id": "8f2c19…"}}
```

Refusal codes a client should branch on, not the prose:
`human_actor_required`, `verification_denied`, `submission_not_automated`,
`confirm_code_mismatch`, `discovery_refused`, `upload_rejected`, `upload_too_large`,
`path_outside_export_dir`, `note_required`, `amount_not_finite`, `refused_by_policy`.

## 4. Endpoints that refuse rather than perform

| Attempt | Response |
|---|---|
| Submit a manuscript | `409 submission_not_automated` |
| Email an editor | `409` — the gate only records consent to contact |
| Pay a fee | `403 refused_by_policy`; the only cost write allowed is a human-declared amount |
| Verify a claim as a bot | `403 human_actor_required` |
| Issue an originality certificate | no such endpoint; the report carries `certificate: "not issued"` and its search limitations |
| Delete a project without the code | `403 confirm_code_mismatch` |

## 5. Adding a provider

1. Subclass `ProviderAdapter` in [src/legalresearch/providers/](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers)
   (or `providers/legal/`), declare `id`, `label`, `cost_class`, `home` and a `search()`/`fetch()`
   that calls `self.http.get(...)`.
2. Register it in `registry.py` and give it an `LRP_ENABLE_<ID>` switch plus a row in
   `.env.example` with a comment on whether it costs money.
3. Keep the adapter honest on failure: return an outcome with a status, never an empty list that
   reads as "no literature exists".
4. Add a mocked-response test in `tests/test_providers_scholarly.py` or
   `tests/test_providers_legal_2.py` — no test in the default suite touches the network
   (`-m "not network"`).

A paid provider is a different decision, not a different adapter: it must stay out of the
registry's enabled set, and the only route to spending is `LRP_ALLOW_PAID_APIS=true` **and**
a per-project `PAID_API_SPEND` approval **and** a non-zero `paid_api_budget_inr`. Three
switches, all default-off, because the brief's INR 200 envelope has INR 0 of paid-API money in it.
