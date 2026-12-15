# 30 — Provider Research: Official APIs, Access Rules, and Dispositions

**Status:** research only. No adapter was changed, no live workflow run performed.
**Date:** 2026-12-13
**Scope:** 21 registered discovery adapters + one unwired external source + model backends.
**Companions:** `04_PROVIDER_INVENTORY.csv` (row-level status), `23_RUNTIME_PLUGIN_SPEC.md`
(third-party provider packaging), `31_MANUSCRIPT_CITATION_PUBLICATION_RESEARCH.md`
(citation verification).

---

## 1. Method and evidence levels

Each source is recorded with one of these evidence levels, and the level is never upgraded by
inference:

| Level | Meaning |
| --- | --- |
| **Probed** | An HTTP request was issued from this machine during research and the status/content type/body signature was recorded |
| **Docs** | Read from the source's official API documentation; not necessarily exercised |
| **Code** | Established by reading the adapter in `src/legalresearch/providers/` |
| **Fixture-tested** | Covered by a test using recorded/stub responses, no live call |
| **Unknown** | Not verified; must not be relied on in a plan |

"Code" and "fixture-tested" prove the adapter does something deterministic with a response;
they do not prove the live endpoint still answers. "Probed" proves one request at one moment.

Anything below labeled **Recommendation** is an engineering opinion, not an observed fact.

---

## 2. Schoraly/metadata providers

| Provider | Official docs | Auth / polite practice | Access reality | Evidence | Disposition |
| --- | --- | --- | --- | --- | --- |
| OpenAlex | `https://docs.openalex.org/` | Optional API key; `mailto` for the polite pool | Broad works index; citation graph; filters; cursor paging | Code + fixture-tested (`tests/test_providers_scholarly.py`) | **Keep**. Respect one-page-per-query, backoff on 429, `mailto` from settings |
| Crossref | `https://www.crossref.org/documentation/retrieve-metadata/rest-api/` | `mailto` polite pool; no key required | DOI metadata, publisher-deposited references | Code + fixture-tested | **Keep**. Best DOI authority for citation checks |
| DOAJ | `https://doaj.org/api/v3/docs` | None; documented low request rate | Open-access journal/article metadata; journal-level evidence | Code + fixture-tested | **Keep**. Do not treat "in DOAJ" as peer-review proof for a specific article |
| Semantic Scholar | `https://www.semanticscholar.org/product/api` | Optional `x-api-key`; anonymous rate is low | Second citation graph; abstracts sometimes | Code + fixture-tested; 1200 ms pacing in code | **Keep**, optional key, never rely on it as sole citation source |
| arXiv | `https://info.arxiv.org/help/api/index.html` | None; identify client; avoid rapid repeats | Preprints, metadata, PDF links | Code + fixture-tested | **Keep**, but switch the endpoint from `http://` to `https://` (recommendation) |
| Internet Archive | `https://archive.org/advancedsearch.php`, `https://archive.org/metadata/` | None | Open-access texts, grey literature | Code + fixture-tested | **Keep**; fulltext links only where rights allow |
| SSRN | No public API; site terms restrict automated access | — | Manual saved-page parsing only | Code; adapter off by default | **Keep disabled**. No scraping; human import via RIS/CSV/JSON |
| Zotero | `https://www.zotero.org/support/dev/web_api/v3/start` | API key + library ID, or local connector on `127.0.0.1:23119` | The researcher's own library | Fixture-tested local stub (`tests/test_providers_zotero.py`); live library unverified | **Keep off by default**; local library is not a discovery source and is excluded from sweeps |
| Consensus | Advertised in settings; no adapter class exists | — | Paid product | Code | **Remove the settings claim** or implement nothing; do not imply availability |

### 2.1 Notes that affect citation integrity

- Citation counts are **provider-reported** and must be labelled with the provider and fetch
  time. They are not a quality signal and must never be presented as verified impact.
- OpenAlex/Crossref/Semantic Scholar disagree on references and titles. A reference is only
  "verified" when the cited work's identifier resolves; see file 31.
- DOAJ is a journal-listing signal. It does not establish UGC-CARE status, Scopus indexing, or
  peer review of a particular paper.
- arXiv is not peer reviewed. The UI must not collapse "preprint" and "peer reviewed" into one
  badge.

### 2.2 Acquisition and full-text routes

This file records **discovery dispositions**. Full-text retrieval, licensing, entitlements and
retention are planned separately in
[45_SCHOLARLY_ACQUISITION_ENGINE.md](45_SCHOLARLY_ACQUISITION_ENGINE.md), with the per-provider
access class and integration state in
[45A_SCHOLARLY_PROVIDER_MATRIX.csv](45A_SCHOLARLY_PROVIDER_MATRIX.csv). Where the two disagree,
the stricter disposition wins: a source marked manual or blocked here is not made automatic
there, and no commercial index is claimed integrated without a probe artifact.

---

## 3. Official legal sources (India first)

### 3.1 Verified working or partially working

| Source | Endpoint used | Evidence | What it actually returns | Disposition |
| --- | --- | --- | --- | --- |
| India Code | `https://indiacode.gov.in/server/api/discover/search/objects` (DSpace REST) | **Probed** 2026-12-13: HTTP 200, `application/hal+json` for a query; no adapter unit test | Statute search results and bitstream links; PDF text where available | **Keep as primary Indian statute source.** Add fixture test and a documented "undocumented endpoint" caveat |
| e-Gazette | `https://egazette.gov.in` direct PDF paths (`WriteReadData/...`) | Code + partial probe: direct PDFs work; search pages redirect/error without a session | Gazette PDFs; listing search requires a session | **Keep PDF-link capability; drop automated search.** Human supplies the Gazette URL/PDF via upload |
| RBI | `rbi.org.in` stable `.aspx?id=` pages | Code; live patterns verified earlier; robots returns a WAF page; no unit test | Notifications/circulars HTML and PDFs | **Demote to manual URL/PDF capture** until a documented feed is confirmed. Do not bypass WAF |
| SEBI | `sebi.gov.in` `HomeAction.do` listings | Code; links verified earlier; legacy `doLegal/doActs` redirect; no unit test | Circulars/legal pages | **Demote to manual capture**; keep only if a stable listing is reconfirmed |
| IBBI | `ibbi.gov.in` sitemap + `/legal-framework/*` | Code; robots allows `/uploads`; 8.6 s TTFB; intermittent 500s | Regulations PDFs under `/uploads` | **Keep as best-effort PDF source**, strict timeout, no retry storms |
| Supreme Court | `sci.gov.in` judgement facets, `admin-ajax`, S3WaaS PDFs | Code; REST `/wp-json` and search returned 503; `digiscr` DNS NXDOMAIN | Judgement PDF links, partly unverified mapping | **Keep only PDF-link extraction; no reliance on search.** Manual capture is the fallback |
| Delhi High Court | Delhi HC fetch-data listing path | Code; only this path verified; eCourts search is CAPTCHA-gated | Cause lists/listing links | **Keep Delhi-only**; never automate CAPTCHA. Other HCs: manual |
| EUR-Lex | CELLAR RDF / SPARQL (`https://publications.europa.eu/webapi/rdf/sparql`) | Code; SPARQL returned empty bindings in some cases | CELEX-addressed EU documents | **Keep CELEX lookup**; verify the query, add fixture tests |
| CourtListener | `https://www.courtlistener.com/api/rest/v4/` | Code + fixture tests; 403 without token from this client; field names not live-verified | US case law metadata/links | **Keep off by default**, requires token, correct User-Agent, and a live validation run before advertising |

### 3.2 Blocked or broken — do not evade

| Source | Observed | Why it stays blocked |
| --- | --- | --- |
| MCA (mca.gov.in) | 403 Akamai on all paths; adapter deliberately issues no request | Access control. No IP rotation, no header spoofing, no headless-browser workaround |
| MeitY | 3 KB Next.js shells; no PDF links in served HTML | Client-rendered; server contract unknown. Do not reverse-engineer |
| SSO Singapore (sso.agc.gov.sg) | 403 CloudFront | Access control |
| MAS (mas.gov.sg) | JavaScript shell; `Crawl-delay: 2` observed | Client-rendered; respect delay; no automation |
| eCourts judgement search | CAPTCHA-gated | CAPTCHA is an explicit anti-automation control |
| SSRN | No public API; restricted pages | Terms. Manual saved-page import only |

**Rule for all blocked sources:** the product may store a URL or a user-supplied PDF, cite it
with provenance, and let a human open it. It may not fetch, scrape, forge headers, rotate
identities, or solve CAPTCHAs.

---

## 4. Unwired but useful: data.gov.in

- Official portal: `https://data.gov.in/`; API documentation entry point
  `https://api.data.gov.in/lists` and `/resource/{id}`; API key required.
- Status: **Probed externally 2026-12-13**, not wired into the application; no tests.
- Value: gazette-derived datasets and government statistics, useful as *context*, not as
  primary legal authority.
- Recommendation: keep out of the default sweep. If added, register as an `EXTERNAL_FETCH`
  adapter with `CostClass.FREE_KEY_REQUIRED`, store dataset id and retrieval date, and never
  present a dataset row as a statute.

---

## 5. Model backends (not discovery providers)

| Backend | Contract | Observed | Constraint |
| --- | --- | --- | --- |
| `none` (deterministic) | Local synthetic/deterministic handlers | Default; tests force it | Must never be labelled AI-generated analysis; it is template output |
| Ollama | `http://127.0.0.1:11434` | `qwen2.5:7b-instruct` present; ~4.8 eval tok/s CPU; 300 s timeout | Slow; quality unbenchmarked; local only |
| OpenAI-compatible | Operator-supplied base URL + Bearer key | No tests; gated externally | Paid/free assertion required; manuscript text blocked unless explicitly allowed; ₹0 paid budget default |

Recommendation: do not add a fourth backend until the three existing paths have contract tests
for timeout, refusal, empty output, and cost attribution.

---

## 6. Cross-cutting access and etiquette requirements

These belong in `HttpGateway`, not in each adapter (see `21_WORKER_AND_ORCHESTRATION.md` and
`42_RISK_REGISTER.md` for the security items):

1. **Scheme and host validation.** Only `https` (and `http` for explicitly allow-listed local
   services such as Ollama). Reject `file:`, `ftp:`, `gopher:`, `data:`, and private/loopback
   IPs for provider traffic (SSRF defence for stored `fulltext_url` values).
2. **Redirect revalidation.** `allow_redirects=True` currently follows anywhere; each hop must
   be re-checked against the allowlist.
3. **User-Agent + contact.** One descriptive User-Agent with the operator's contact in
   settings; never a browser-spoofing string.
4. **Per-provider interval.** Existing `request_min_interval_ms` map is the right mechanism;
   defaults shown in `provider_status()`.
5. **Bounded retries.** Max 3, exponential backoff, honour `Retry-After`. No retry on 401/403.
6. **Caching.** Cache GET responses with ETag/Last-Modified where offered; never cache an
   authenticated response across users/keys.
7. **Offline mode.** `offline_mode` must refuse before any socket is opened; existing guard
   verified in `providers/http.py`.
8. **No bulk harvesting.** One query at a time per provider, page size capped, no cursor loops
   beyond the declared per-run budget.
9. **Provenance.** Store provider id, query code, retrieval timestamp, canonical URL, and the
   response hash for every ingested record.
10. **Robots and terms.** Fetch and honour robots where the source serves it; record the terms
    URL in the adapter's `terms_url` field. When robots and the product goal conflict, stop.

---

## 7. Disposition summary

| Disposition | Providers | Count |
| --- | --- | --- |
| Keep, primary | OpenAlex, Crossref, DOAJ, Semantic Scholar, arXiv, Internet Archive, India Code | 7 |
| Keep, conditional/off by default | SSRN (manual only), Zotero, CourtListener, EUR-Lex, Delhi HC, Supreme Court PDFs, IBBI, e-Gazette PDFs | 8 |
| Demote to manual URL/PDF capture | RBI, SEBI, MCA, MeitY, other High Courts, SSO Singapore, MAS | 7 |
| Remove claim / keep out of sweep | Consensus (no adapter), data.gov.in (unwired) | 2 |
| Model backends | none, Ollama, OpenAI-compatible | 3 |

Net effect: the default sweep becomes smaller and more honest. Fewer adapters that actually
answer beats 21 rows in a provider screen where seven cannot.

The manual fallback already exists: `POST /library/ingest` (metadata) and the file-upload path
at `src/legalresearch/api/routes/library.py:630` (validated by
`extraction.safe_files.validate_upload`). Manual capture is a first-class path, not a failure.

---

## 8. Provider research backlog

| ID | Priority | Item | Evidence needed | Acceptance |
| --- | --- | --- | --- | --- |
| SRC-01 | P0 | Add fixture tests for India Code adapter | recorded 200 hal+json body, redacted | test passes offline; parser handles missing fields |
| SRC-02 | P0 | Correct provider claims: remove Consensus from settings or implement it; mark RBI/SEBI/MCA/MeitY/SSO/MAS as manual | settings/UI source + CSV | UI text matches `04_PROVIDER_INVENTORY.csv` |
| SRC-03 | P0 | Scheme/host validation and redirect revalidation in `HttpGateway` | code + SSRF tests | requests to `file:`, `127.0.0.1`, `169.254.169.254`, and off-allowlist redirects are refused |
| SRC-04 | P1 | arXiv endpoint to HTTPS | one probe each | adapter works; no plain HTTP |
| SRC-05 | P1 | Documented live-probe script, metadata only, opt-in | script + output artifact | one request per source, status + content type recorded, no credentials |
| SRC-06 | P1 | CourtListener token path validation | token supplied by operator | 200 with token, clear 401 message without |
| SRC-07 | P2 | EUR-Lex SPARQL query correctness | CELEX fixture | returns the expected document for 2 known CELEX ids |
| SRC-08 | P2 | IBBI timeout/backoff tuning | timing probe | no request exceeds configured timeout; 500s do not retry more than 3 |
| SRC-09 | P2 | Per-provider response cache with ETag | tests | second identical call served from cache, labelled `cache_hit` |
| SRC-10 | P2 | data.gov.in adapter behind a flag | API key in env; probe | dataset records labelled as data, not law |
| SRC-11 | P2 | Opportunity/recognition feed research for the value engine (file 13) | official endpoint, terms and robots for each candidate; no login-gated list | every adapter is free, documented and recorded; blocked portal reported blocked |
| SRC-12 | P2 | Cross-reference the acquisition matrix before adding any scholarly connector | row in `45A_SCHOLARLY_PROVIDER_MATRIX.csv` + probe artifact | access class, integration state and `live_verified` agree across CSV, UI and code |
| SRC-13 | P2 | Research court/legislature monitoring feeds for VIS-02 | documented endpoint, robots/terms, update cadence for each feed | only free, documented feeds; blocked portals reported blocked; no scraping |

---

## 9. Unknowns (do not invent answers)

- Whether India Code's DSpace endpoint is contractually stable. It is undocumented; treat it
  as best-effort and version the parser.
- Whether RBI/SEBI will serve stable listings to a clearly identified client from this network.
  A WAF page is not a contract.
- Full CourtListener v4 field semantics under a real token.
- Current terms text for e-Gazette and Supreme Court automated retrieval. Review before
  enabling any listing-level automation.
- Whether any journal-index claim in the product UI is backed by a current official list. This
  is a separate verification task (file 31) and must not be asserted in the meantime.
- Whether UGC/ICSSR/SERB/DST/ORCID or any opportunity portal exposes a stable, free,
  non-login-gated feed. No portal was probed for this plan; manual entry remains the fallback.

---

## 10. Sources

Official documentation, accessed 2026-12-13:

- OpenAlex — https://docs.openalex.org/
- Crossref REST API — https://www.crossref.org/documentation/retrieve-metadata/rest-api/
- DOAJ API — https://doaj.org/api/v3/docs
- Semantic Scholar API — https://www.semanticscholar.org/product/api
- arXiv API — https://info.arxiv.org/help/api/index.html
- Internet Archive Search API — https://archive.org/advancedsearch.php
- Zotero Web API — https://www.zotero.org/support/dev/web_api/v3/start
- India Code — https://indiacode.gov.in/ (DSpace endpoint probed, undocumented)
- e-Gazette — https://egazette.gov.in/
- RBI — https://www.rbi.org.in/
- SEBI — https://www.sebi.gov.in/
- IBBI — https://ibbi.gov.in/
- Supreme Court of India — https://www.sci.gov.in/
- EUR-Lex / CELLAR SPARQL — https://publications.europa.eu/webapi/rdf/sparql
- CourtListener API — https://www.courtlistener.com/help/api/rest/
- data.gov.in — https://data.gov.in/ and https://api.data.gov.in/lists
- SSRN — https://www.ssrn.com/ (no public API; terms apply)
