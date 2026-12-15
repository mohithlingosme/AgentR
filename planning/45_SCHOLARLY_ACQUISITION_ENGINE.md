# 45 — Scholarly Acquisition Engine: Audit, Architecture and Migration Plan

**Status:** audit and plan only. No connector, migration, dependency or production file was
changed for this document. Every claim below was checked against the code on 2026-12-13 unless
marked otherwise.
**Directive covered:** "Autonomous Scholarly Article Crawler, Scraper and Full-Text Acquisition
Engine", sections 1–20.
**Why implementation did not start:** the directive's own §18 requires an audit before
connectors, and the P0 prerequisites in [40_PRIORISED_BACKLOG.md](40_PRIORISED_BACKLOG.md)
(atomic queue, outbound URL validation, truthful provider screen) do not exist yet. Building a
crawler on the current synchronous runner would multiply duplicate work, and building it
without `SEC-01` would turn every stored `fulltext_url` into an SSRF vector.
**Evidence levels** (same as file 30): **Probed**, **Docs**, **Code**, **Fixture-tested**,
**Unknown**. Nothing here upgrades a provider's status by inference.

---

## 1. What the directive asks for, and what this document delivers

| Directive section | Deliverable in this file | Backlog |
| --- | --- | --- |
| §1 discovery across free, OA, repository, publisher and licensed sources | capability model, access classes, scope limits | SA-01…SA-03 |
| §2 central provider registry and manifests | registry v2 on the existing adapter base | SA-01 |
| §3 multi-mode crawler (API, OAI-PMH, RSS, JATS, exports, imports) | connector families and bounds | SA-08…SA-12 |
| §4 eight acquisition states | state vocabulary mapped to existing enums | SA-05 |
| §5 full-text resolver and versions | resolver pipeline and version model | SA-06, SA-16 |
| §6 subscription and paid access | entitlement-first design, no bypass | SA-13 |
| §7 licence and entitlement manager | `provider_licences`, `provider_entitlements`, retention | SA-13, SA-14 |
| §8 autonomous search strategy and citation snowballing | bounded planner and edge origins | SA-11, SA-12 |
| §9 legal scholarship separation | reuse of `SourceKind`/`SourceType` plus assertions | SA-17 |
| §10 document processing | supported formats, parser hardening, PyMuPDF decision | SA-16 |
| §11 normalisation and deduplication | canonical work + instances, never title-only merge | SA-03, SA-04 |
| §12 data architecture | migration v8 | DATA-09 |
| §13 Scholarly Library UI | library view and filters | SA-15 |
| §14 autonomous maintenance | queue-backed crawl runs, opt-in | SA-12 |
| §15 performance and reliability | metadata-first, streaming, caps | §11 |
| §16 security | SSRF, XML, archive, secret and rendering rules | §8 |
| §17 integration with the research lifecycle | discovery → evidence without a new agent | SA-18 |
| §18 required audit | this document plus the capability CSV | — |
| §19 acceptance tests | suite 4.13 in file 43 | SA-20 |
| §20 definition of success | honest scope statement in §12 | — |

The full provider-by-provider matrix is the companion file
[45A_SCHOLARLY_PROVIDER_MATRIX.csv](45A_SCHOLARLY_PROVIDER_MATRIX.csv).

Provenance of those rows: each `integration_state`, `default_enabled` and `live_verified` value
describes the **code and registry state checked on 2026-12-13**, not an external live call and
not a licence opinion. External provider verification (including any access date for an official
source) exists only as an SA-01/SA-02 probe artifact; until one exists for a row, that row is
"registered but not live-verified". No row implies TDM, bulk-download or redistribution rights.

---

## 2. Current state (verified)

### 2.1 Provider layer

| Fact | Evidence |
| --- | --- |
| Registration is a static tuple in `_ADAPTER_TYPES`, not a plugin loader | `providers/registry.py:34-51` |
| 21 adapters registered: 7 scholarly, 13 legal, Zotero | `providers/registry.py:35-50`, `providers/legal/__init__.py:29-43` |
| Import-time guard rejects any adapter outside `_FREE_CLASSES` (FREE, FREE_KEY_REQUIRED, LOCAL, HUMAN) | `registry.py:53,64-66` |
| Adapters already declare `capabilities: set[str]`, `docs_url`, `terms_url`, `requires_key`, `cost_class` | `providers/base.py:137-145` |
| Capability selection already exists (`enabled_adapters(capability=…)`, `supports()`) | `registry.py:79-83`, `base.py:173-174` |
| `provider_status()` exposes static attributes, not live probes | `base.py:243-256`, `registry.py:87-98` |
| Adapters return metadata and links; they do not download bodies | per-adapter audit, e.g. `arxiv.py:211-214`, `openalex.py:267-268` |
| The only body downloader is `_capture()`: fetches at most 2 URLs, then calls `documents.ingest_file` | `services/discovery.py:763-795`, `:714-716` |
| `ProviderId` lists `hathitrust` but no adapter exists; Settings advertises Consensus with no adapter | `domain/enums.py:126`, `config.py:127-128` |
| No OAI-PMH, RSS/Atom provider reader, JATS reader, EndNote XML or NBIB parser | audit; RSS exists only for CFPs (`cfp/feeds.py`) |
| No provider crawl scheduler; APScheduler runs pipeline/library/cost/backup jobs only | `scheduler/runner.py:291-379` |

### 2.2 HTTP gateway

`HttpGateway` already provides offline refusal (`http.py:220-223`), per-host pacing
(`:322-337`, default 500 ms), robots parsing (`:348-372`), bounded retries with `Retry-After`
(`:339-346`, retryable `{429,500,502,503,504}`), a 400-request per-run ceiling (`:225-231`),
a 40 s timeout (`config.py:78`), a descriptive User-Agent plus `From:` (`:315-320`), and a
file cache with a 14-day TTL that skips bodies over 4 MB (`:376-409`).

It does **not** provide: scheme or private-IP validation, redirect revalidation
(`allow_redirects=True`, `:248`), ETag/Last-Modified conditional requests, a maximum response
size, or a credential store. `http_cache_max_mb` is declared but unused.

### 2.3 Storage model

The code already has the three layers the directive asks for, but **scoped per project**:

| Layer | Table | Key columns |
| --- | --- | --- |
| Bibliographic record | `research_sources` | `project_id`, `dedupe_key`, `provider`, `provider_record_id`, `doi`, `normalised_title`, `access`, `full_text_status`, `license_note`, `raw_metadata` |
| Paper metadata | `academic_papers` | 1:1 with source; provider ids (`openalex_id`, `crossref_id`, `pubmed_id`, …) |
| File | `documents` | `stored_path`, `sha256`, `mime_type`, `page_count`, `extraction_status`, `ocr_recommended`, `origin` |
| Text | `document_chunks` | `document_id`, `ordinal`, `page`, `section`, `locator`, `heading`, `text`, `char_start/end` |
| Citation edge | `citations` | source/target edges from provider reference lists |

Evidence: `db/models_sources.py:42-128`, `:131-203`, `:206-251`, `:254-326`.

Strengths already present:

- dedup key precedence DOI > arXiv > title hash > ISBN > canonical URL (`domain/normalise.py:156-174`);
- near-duplicate titles are **flagged, never merged** (`services/ingest.py:94-115`);
- every provider's raw payload is retained (`services/ingest.py:131,177`);
- provider references feed the citation graph (`services/discovery.py:552-644`);
- upload validation checks size, extension, magic bytes, extension/magic agreement, OLE
  rejection, DOCX zip-bomb limits, PDF `/Encrypt`, and neutralises filenames
  (`extraction/safe_files.py:341-546`);
- PDF extraction preserves 1-based pages, headings, paragraph ordinals and character offsets
  (`extraction/text.py:274-503`), and chunks are verbatim (`:95`).

### 2.4 Gaps that matter most

1. **No global canonical work.** `research_sources` is unique per `(project_id, code)` and per
   `(project_id, dedupe_key)`, so the same DOI in three projects is three rows. A unified
   library cannot be built by querying one project without a canonical layer.
2. **No versions, retractions or corrections.** OpenAlex's `is_retracted` is stashed in
   `external_ids` (`providers/openalex.py:250`) rather than modelled.
3. **No real DOI resolution.** Only `https://doi.org/<doi>` string construction
   (`normalise.py:104`) and Crossref metadata lookup.
4. **`full_text_status` is an untyped string** with at least six values in circulation
   (`FULL_TEXT_AVAILABLE`, `NOT_FOUND`, `LINK_FOUND`, `NOT_RETRIEVED`, `EXTRACTED`,
   `EXTRACTED_PARTIAL`); the upload path never sets `EXTRACTED`, so the API filter
   (`api/routes/library.py:312-317`) under-reports.
5. **No licence or entitlement model.** `license_note` is free text; there is no TDM flag,
   retention period, expiry or redistribution rule.
6. **No retention/deletion route** for documents; `delete_document` keeps bytes by default
   (`services/documents.py:743-772`) and no API exposes it.
7. **Source FTS is never populated.** `index_source` / `rebuild_all` have no callers; the
   sources API uses `LIKE` (`api/routes/library.py:294-297`).
8. **No reference parsing from full text**, no OCR, no JATS/TEI/HTML article extraction.
9. **PyMuPDF 2.2 is AGPL-3.0** inside a `Proprietary` project (`pyproject.toml:11,22`).
10. **No credential store.** Keys come from env/`.env`; no DPAPI or keyring.

---

## 3. Provider capability and access classification

### 3.1 Access classes (directive §18 A–G)

| Class | Meaning | This product's rule |
| --- | --- | --- |
| A | API available and integrated | May run in discovery, subject to pacing and offline mode |
| B | API exists, credentials or approval required | Disabled until the operator configures a key; no app spend |
| C | Licensed TDM access required | Not implemented; requires a written entitlement record |
| D | Official export/import supported | Manual export → LexResearch import; never automated login |
| E | Metadata-only | Record and link; never present an abstract as full text |
| F | Manual document import only | User uploads an entitled PDF; record the basis |
| G | Not accessible or unsupported | Show as unavailable with the reason; no workaround |

A provider can have a primary class and an export fallback (for example Scopus: B for
metadata, D for export). The CSV records both.

### 3.2 Integration state is separate from access class

"API documented" is not "integrated". The CSV carries:

- `integration_state`: `implemented-fixture-tested`, `implemented-live-verified`,
  `specified-not-built`, `absent`;
- `live_verified`: `yes`, `no`, `blocked`, `not-applicable`.

No row may say `live_verified=yes` without a recorded probe artifact. Local model and
extraction tests do not count.

### 3.3 Summary

| Group | Count | Classes | Disposition |
| --- | --- | --- | --- |
| Scholarly adapters already registered | 7 | A (fixture-tested), F for SSRN, F for Zotero | Keep; fix arXiv to HTTPS; remove Zotero from sweeps (already excluded) |
| Free scholarly sources named in the directive but absent | 6 | A/B | SA-10: CORE, OpenAIRE, Unpaywall, PubMed, Europe PMC/PMC, RePEc |
| Repository harvesting (OAI-PMH) | 1 protocol | A | SA-09: generic connector with per-repository manifests |
| Publisher platforms | 12 | B/C | SA-19: specifications only until entitlements exist |
| Commercial indexes and law databases | 10 | B/C/D/F | Manual export/import is the only built path; no login automation |
| Legal primary sources | 13 registered | separate subsystem | Must never be classified as scholarly literature (SA-17) |

The matrix is deliberately smaller in *claims* than the directive's list and larger in
*honesty*: 21 adapters exist, six free connectors are genuinely buildable next, and the rest
are export/import or blocked.

---

## 4. Target design

### 4.1 Principles

1. **Extend the existing layers.** `research_sources`, `documents`, `document_chunks` and
   `citations` stay. A new `scholarly_works` table becomes the global canonical identity; the
   project row remains the workflow/evidence anchor and links to it. No table is renamed or
   dropped.
2. **Metadata first, files second.** Discovery never downloads by default. Capture requires an
   explicit run, a relevance threshold, a licence/basis check and a disk budget.
3. **Entitlement before request.** A class B/C connector cannot call out until an active
   `provider_entitlement` exists. A subscription is not a bulk-download right.
4. **Access state is explicit.** Every record carries one of the eight states; "full text"
   is never inferred from a snippet, preview or abstract.
5. **Provenance is immutable.** Provider instance, query, timestamp, raw hash and the
   resolver decision survive every merge.
6. **The machine never asserts scholarship.** Coverage, quality and saturation are reported
   as measured inputs, never as "research complete".

### 4.2 Provider registry v2

Add to `ProviderAdapter` (all optional, defaulted, so existing adapters are unaffected):

```python
access_class: str = "A"                 # A..G, primary
export_fallback: bool = False
fulltext_modes: set[str] = set()        # {"oa_pdf","repository","publisher_xml","html"}
supports_oai: bool = False
supports_rss: bool = False
supports_forward_citations: bool = False
requires_entitlement: bool = False
live_verified: str = "unknown"
```

`status()` and `provider_status()` expose these. The UI renders the access class and the
verification state; no adapter may display "integrated" without both `implemented-*` and a
test citation.

Registration stays **code-based**. Configuration may enable a connector, set a key, or point
it at a repository manifest. Configuration may **not** define an arbitrary new crawl target;
that would be a generic URL fetcher with SSRF and terms-of-service risk. A new source requires
an adapter class and a fixture test.

### 4.3 Acquisition states

Extend `RetrievalAccess` additively (stored as strings, so old rows stay valid):

| Directive state | Stored value |
| --- | --- |
| DISCOVERED_METADATA_ONLY | `METADATA_ONLY` |
| ABSTRACT_AVAILABLE | `METADATA_ONLY` + `abstract` present + `abstract_state='AVAILABLE'` |
| OPEN_ACCESS_FULLTEXT | `FULL_TEXT_OPEN` |
| LICENSED_FULLTEXT | `LICENSED_FULLTEXT` (new) |
| USER_IMPORTED_FULLTEXT | `USER_IMPORTED_FULLTEXT` (new) |
| RESTRICTED_ACCESS | `RESTRICTED` (new; distinct from `PAYWALLED`) |
| RETRIEVAL_FAILED | `RETRIEVAL_FAILED` (new) |
| METADATA_UNVERIFIED | `VerificationStatus.NOT_VERIFIED` + `identity_state='UNVERIFIED'` |

`full_text_status` is retired as a free-form field in favour of
`documents.access_basis` (`OPEN`, `LICENSED`, `USER_IMPORTED`) plus `documents.resolver_state`
(`UNRESOLVED`, `RESOLVED`, `RESTRICTED`, `FAILED`). A one-release compatibility view maps the
old strings, and the API filter is updated in the same change so counts cannot disagree.

### 4.4 Canonical identity and versions

- `scholarly_works` = one row per work, keyed by `canonical_key` (DOI > PMID > arXiv > ISBN >
  normalised title+year hash).
- `work_identifiers` = all identifiers, one row each, so a DOI and a PMID resolve to one work.
- `source_instances` = every provider record, with raw hash and query id. This is the
  provenance the directive requires and the reason dedup never loses a source.
- `publication_versions` = PUBLISHED, ACCEPTED, SUBMITTED, PREPRINT, REPOSITORY, CORRECTED;
  `version_of_id` links a preprint to the version of record.
- `work_notices` = RETRACTION, CORRECTION, EXPRESSION_OF_CONCERN, WITHDRAWAL with source,
  date and evidence hash.
- `project_work_links` = per-project relevance and the linked `research_source_id`.

**Merge rule:** automatic merge only on an exact normalised identifier (DOI, PMID, arXiv,
ISBN). Title similarity produces a *possible duplicate* flag, never a merge. A published
version is never replaced by a preprint; it is linked.

### 4.5 Crawl planner and queue

A crawl is a `run_queue` item (kind `CRAWL`), not a new scheduler:

1. build strategies from topic, method, jurisdiction and saved synonyms;
2. select adapters by capability and access class, never "everything enabled";
3. deduplicate queries (`search_query_logs`) and enqueue one bounded run;
4. claim with the existing lease, write `run_events` and `crawl_runs`;
5. expand citations only to a configured depth (default 2) and per-provider record cap
   (default 200);
6. stop on budget, offline mode, quota, or repeated provider failure.

The scheduler stays opt-in (`LRP_ENABLE_SCHEDULER=false`) and each crawl schedule is a
per-project row. There is **no global always-on crawler**.

### 4.6 Full-text resolver

For each candidate, in order:

1. normalise identifier; reject ambiguous identity;
2. resolve DOI via `doi.org` content negotiation (metadata only) and Crossref;
3. query Unpaywall/OpenAlex/PMC/CORE for OA locations;
4. check the licence and version at that location;
5. fetch only if the basis is `OPEN`, `LICENSED` (entitlement active) or `USER_IMPORTED`;
6. verify downloaded identity (DOI match, or title+year+first author tolerance) and hash;
7. hand the file to `documents.ingest_file` (existing magic-byte and zip-bomb checks);
8. record `content_access_events` and `documents.access_basis`;
9. on 401/403/CAPTCHA/robots refusal, mark `RESTRICTED` and stop — never retry with cookies,
   headers, proxies or a browser.

The resolver does not "try harder" when a publisher says no.

### 4.7 Licence and entitlement manager

- `provider_licences`: provider, product, licence basis, permitted purpose, metadata/abstract/
  full-text/TDM/storage/redistribution flags, snippet rules, attribution, retention days,
  terms URL, verified date.
- `provider_entitlements`: licence link, entitlement reference (institution/account label, not
  a secret), access method, validity window, verified date.
- **Secrets:** Windows DPAPI-encrypted file (ctypes `CryptProtectData`) under the app data
  directory, or environment variables. Never a database column, never a log line, never a
  prompt string. Non-Windows development falls back to env only.
- Retention: `retention_schedules` with `retain_until` / `delete_after`; a scheduled
  enforcement job deletes the file and keeps the metadata row plus an audit event.

### 4.8 Extraction pipeline

Reuse `extraction/text.py`; add parsers in this order of preference:

| Format | Parser | Notes |
| --- | --- | --- |
| JATS XML | `lxml`, `resolve_entities=False`, `no_network=True` | Best structure: sections, refs, notes |
| TEI XML | `lxml` | Same hardening |
| HTML article | `lxml` + readability-style rules | Only where the licence permits retrieval |
| PDF | existing PyMuPDF extractor behind an interface | Blocked by `LIC-01` for distribution |
| DOCX | existing python-docx extractor | Tables preserved as text |
| RIS/BibTeX/CSV | existing parsers | No change |
| EndNote XML / NBIB | new `lxml`/line parsers | Metadata only |
| EPUB | deferred | Not needed for the first release |

Reference-section parsing is added to the pipeline but is always **candidate** output until a
DOI or title+year match succeeds. OCR stays absent; scanned PDFs are flagged, not guessed.

`PyMuPDF` is not replaced in code now. `LIC-01` must choose commercial licence, a replacement
(PyMuPDF-free path), or removal from the shipped build. Until then the acquisition engine must
not add a second AGPL parser.

### 4.9 Library UI

Extend the existing Sources area; do not add a 18th tab by default. Required views/filters:

- all / full text / open access / licensed / metadata-only / restricted / failed;
- recent, by project, by journal, by legal domain, retracted/corrected, duplicate review;
- per row: provider, access class, retrieval method, licence, version, verification state;
- every row links to the original landing page and, when captured, the local document;
- "restricted" and "failed" are distinct states with the reason, never a generic error.

### 4.10 Legal scholarship separation

`SourceKind` already separates `ACADEMIC_ARTICLE`, `PREPRINT`, `BOOK`, `REPORT` from `JUDGMENT`,
`STATUTE`, `GAZETTE_NOTIFICATION`, and `SourceType` carries the same distinction
(`domain/enums.py:89-115`). The acquisition engine:

- may create only scholarly kinds;
- must refuse to store a judgment as an academic article;
- must not treat a headnote as a judgment or commentary as primary authority;
- routes primary-law retrieval through the existing legal adapters and verification rules.

---

## 5. Migration v8 (DATA-09)

Additive only, appended after v7. Timestamps are `REAL` (project convention). No FK is added
to populated tables; ownership is validated in the service layer, matching `run_queue`.

```sql
CREATE TABLE scholarly_works (
  id                INTEGER PRIMARY KEY,
  canonical_key     TEXT    NOT NULL,
  work_type         TEXT    NOT NULL DEFAULT 'academic_article',
  title             TEXT    NOT NULL DEFAULT '',
  normalised_title  TEXT    NOT NULL DEFAULT '',
  authors_json      TEXT    NOT NULL DEFAULT '[]',
  year              INTEGER,
  venue             TEXT    NOT NULL DEFAULT '',
  doi_norm          TEXT    NOT NULL DEFAULT '',
  abstract          TEXT    NOT NULL DEFAULT '',
  language          TEXT    NOT NULL DEFAULT '',
  jurisdiction      TEXT    NOT NULL DEFAULT '',
  peer_review_state TEXT    NOT NULL DEFAULT 'UNKNOWN',
  retraction_state  TEXT    NOT NULL DEFAULT 'NONE',
  created_at        REAL    NOT NULL,
  updated_at        REAL    NOT NULL
);
CREATE UNIQUE INDEX ux_work_canonical ON scholarly_works(canonical_key);
CREATE INDEX ix_work_doi ON scholarly_works(doi_norm);
CREATE INDEX ix_work_title ON scholarly_works(normalised_title, year);

CREATE TABLE work_identifiers (
  id         INTEGER PRIMARY KEY,
  work_id    INTEGER NOT NULL,
  scheme     TEXT    NOT NULL,
  value_norm TEXT    NOT NULL,
  provider   TEXT    NOT NULL DEFAULT '',
  created_at REAL    NOT NULL
);
CREATE UNIQUE INDEX ux_identifier ON work_identifiers(scheme, value_norm);
CREATE INDEX ix_identifier_work ON work_identifiers(work_id);

CREATE TABLE publication_versions (
  id            INTEGER PRIMARY KEY,
  work_id       INTEGER NOT NULL,
  version_kind  TEXT    NOT NULL,
  version_of_id INTEGER,
  doi           TEXT    NOT NULL DEFAULT '',
  url           TEXT    NOT NULL DEFAULT '',
  licence       TEXT    NOT NULL DEFAULT '',
  retrieved_at  REAL,
  evidence_url  TEXT    NOT NULL DEFAULT '',
  created_at    REAL    NOT NULL
);
CREATE INDEX ix_version_work ON publication_versions(work_id, version_kind);

CREATE TABLE source_instances (
  id                 INTEGER PRIMARY KEY,
  work_id            INTEGER NOT NULL,
  provider           TEXT    NOT NULL,
  provider_record_id TEXT    NOT NULL DEFAULT '',
  query_log_id       INTEGER,
  access_state       TEXT    NOT NULL DEFAULT 'METADATA_ONLY',
  raw_hash           TEXT    NOT NULL DEFAULT '',
  fetched_at         REAL    NOT NULL,
  provenance_json    TEXT    NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX ux_instance ON source_instances(provider, provider_record_id);
CREATE INDEX ix_instance_work ON source_instances(work_id);

CREATE TABLE project_work_links (
  id                 INTEGER PRIMARY KEY,
  project_id         INTEGER NOT NULL,
  work_id            INTEGER NOT NULL,
  research_source_id INTEGER,
  added_by           TEXT    NOT NULL DEFAULT 'machine',
  added_at           REAL    NOT NULL
);
CREATE UNIQUE INDEX ux_project_work ON project_work_links(project_id, work_id);

CREATE TABLE work_notices (
  id            INTEGER PRIMARY KEY,
  work_id       INTEGER NOT NULL,
  notice_type   TEXT    NOT NULL,
  source        TEXT    NOT NULL DEFAULT '',
  source_url    TEXT    NOT NULL DEFAULT '',
  announced_on  TEXT    NOT NULL DEFAULT '',
  evidence_hash TEXT    NOT NULL DEFAULT '',
  verified_state TEXT   NOT NULL DEFAULT 'REPORTED',
  created_at    REAL    NOT NULL
);
CREATE INDEX ix_notice_work ON work_notices(work_id, notice_type);

CREATE TABLE provider_licences (
  id                    INTEGER PRIMARY KEY,
  provider              TEXT    NOT NULL,
  product               TEXT    NOT NULL DEFAULT '',
  licence_basis         TEXT    NOT NULL DEFAULT '',
  permitted_purpose     TEXT    NOT NULL DEFAULT 'research',
  metadata_allowed      INTEGER NOT NULL DEFAULT 1,
  abstract_allowed      INTEGER NOT NULL DEFAULT 1,
  fulltext_allowed      INTEGER NOT NULL DEFAULT 0,
  tdm_allowed           INTEGER NOT NULL DEFAULT 0,
  storage_allowed       INTEGER NOT NULL DEFAULT 0,
  redistribution_allowed INTEGER NOT NULL DEFAULT 0,
  snippet_rules         TEXT    NOT NULL DEFAULT '',
  attribution           TEXT    NOT NULL DEFAULT '',
  retention_days        INTEGER,
  terms_url             TEXT    NOT NULL DEFAULT '',
  verified_on           TEXT    NOT NULL DEFAULT '',
  notes                 TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE provider_entitlements (
  id               INTEGER PRIMARY KEY,
  licence_id       INTEGER,
  provider         TEXT    NOT NULL,
  product          TEXT    NOT NULL DEFAULT '',
  entitlement_ref  TEXT    NOT NULL DEFAULT '',
  access_method    TEXT    NOT NULL DEFAULT '',
  valid_from       TEXT    NOT NULL DEFAULT '',
  valid_to         TEXT    NOT NULL DEFAULT '',
  verified_on      TEXT    NOT NULL DEFAULT '',
  notes            TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX ix_entitlement_provider ON provider_entitlements(provider);

CREATE TABLE retention_schedules (
  id             INTEGER PRIMARY KEY,
  entitlement_id INTEGER,
  asset_id       INTEGER,
  retain_until   TEXT    NOT NULL DEFAULT '',
  delete_after   INTEGER NOT NULL DEFAULT 0,
  state          TEXT    NOT NULL DEFAULT 'ACTIVE',
  created_at     REAL    NOT NULL,
  enforced_at    REAL
);
CREATE INDEX ix_retention_asset ON retention_schedules(asset_id);

CREATE TABLE crawl_runs (
  id             INTEGER PRIMARY KEY,
  project_id     INTEGER NOT NULL,
  run_queue_id   INTEGER,
  strategy_json  TEXT    NOT NULL DEFAULT '{}',
  provider_count INTEGER NOT NULL DEFAULT 0,
  discovered     INTEGER NOT NULL DEFAULT 0,
  captured       INTEGER NOT NULL DEFAULT 0,
  failed         INTEGER NOT NULL DEFAULT 0,
  state          TEXT    NOT NULL DEFAULT 'QUEUED',
  started_at     REAL,
  finished_at    REAL,
  notes          TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE acquisition_failures (
  id            INTEGER PRIMARY KEY,
  work_id       INTEGER,
  asset_id      INTEGER,
  provider      TEXT    NOT NULL DEFAULT '',
  url           TEXT    NOT NULL DEFAULT '',
  state         TEXT    NOT NULL DEFAULT 'FAILED',
  http_status   INTEGER,
  reason        TEXT    NOT NULL DEFAULT '',
  attempts      INTEGER NOT NULL DEFAULT 1,
  next_retry_at REAL,
  created_at    REAL    NOT NULL
);
CREATE INDEX ix_failure_state ON acquisition_failures(state, next_retry_at);

CREATE TABLE content_access_events (
  id            INTEGER PRIMARY KEY,
  work_id       INTEGER,
  asset_id      INTEGER,
  provider      TEXT    NOT NULL DEFAULT '',
  action        TEXT    NOT NULL,
  access_basis  TEXT    NOT NULL DEFAULT '',
  state         TEXT    NOT NULL DEFAULT '',
  actor         TEXT    NOT NULL DEFAULT 'machine',
  detail        TEXT    NOT NULL DEFAULT '',
  created_at    REAL    NOT NULL
);
CREATE INDEX ix_access_asset ON content_access_events(asset_id, created_at);

CREATE TABLE document_extraction_runs (
  id                INTEGER PRIMARY KEY,
  document_id       INTEGER NOT NULL,
  extractor         TEXT    NOT NULL,
  extractor_version TEXT    NOT NULL DEFAULT '',
  state             TEXT    NOT NULL DEFAULT 'DONE',
  page_count        INTEGER,
  chunk_count       INTEGER NOT NULL DEFAULT 0,
  quality           TEXT    NOT NULL DEFAULT '',
  error             TEXT    NOT NULL DEFAULT '',
  created_at        REAL    NOT NULL
);

ALTER TABLE documents ADD COLUMN work_id INTEGER;
ALTER TABLE documents ADD COLUMN version_id INTEGER;
ALTER TABLE documents ADD COLUMN access_basis TEXT NOT NULL DEFAULT '';
ALTER TABLE documents ADD COLUMN licence_id INTEGER;
ALTER TABLE documents ADD COLUMN retention_id INTEGER;
ALTER TABLE documents ADD COLUMN resolver_state TEXT NOT NULL DEFAULT 'UNRESOLVED';
ALTER TABLE documents ADD COLUMN source_url TEXT NOT NULL DEFAULT '';
ALTER TABLE documents ADD COLUMN retrieved_at REAL;

ALTER TABLE citations ADD COLUMN discovery_method TEXT NOT NULL DEFAULT '';
ALTER TABLE citations ADD COLUMN verified_state TEXT NOT NULL DEFAULT 'UNVERIFIED';
ALTER TABLE citations ADD COLUMN provider TEXT NOT NULL DEFAULT '';

ALTER TABLE academic_papers ADD COLUMN pmcid TEXT NOT NULL DEFAULT '';
ALTER TABLE academic_papers ADD COLUMN abstract_state TEXT NOT NULL DEFAULT '';
```

Notes:

- **No backfill upgrades a claim.** Existing rows are untouched. A separate, opt-in
  `scripts/backfill_works.py` groups existing sources by `dedupe_key`, creates one work per
  distinct key, and links rows; cross-project merges happen only on exact DOI/PMID/arXiv
  equality, everything else is flagged.
- No `scholarly_providers` table and no `provider_capabilities` table: the adapter class and
  its `capabilities` set are the single source of truth, exposed through `provider_status()`.
  A database copy would drift.
- No `crawl_jobs` table: `run_queue` executes, `crawl_runs` summarises.
- No second asset table: `documents` is the asset store; only columns are added.
- No second citations table: `citations` is extended.

---

## 6. Security requirements

| Control | Requirement | Evidence today |
| --- | --- | --- |
| SSRF | Only HTTPS; explicit local exception for Ollama/Zotero; reject loopback, link-local, private ranges, `file:`/`ftp:`/`gopher:`/`data:`; revalidate every redirect; cap hops | absent (`SEC-01`) |
| Response size | Hard byte cap before and during read; stream to disk | only a 4 MB cache skip |
| Content type | Refuse HTML/JSON where a document is expected and vice versa; `get_json` already refuses HTML | `http.py` get_json behaviour |
| XML | `resolve_entities=False`, `no_network=True`, depth and size limits; no DTD | to add |
| Archives | Entry count, uncompressed-size and ratio limits; no macro execution; DOCX already limited | `safe_files.py:437-458` |
| Files | Existing magic-byte, extension and encrypted-PDF checks | `safe_files.py:341-493` |
| Secrets | DPAPI file or env; redacted in logs and errors; never in DB or prompts | absent; masking exists (`http.py:91-131`) |
| Rendering | Metadata is untrusted text; escape on render, no HTML injection from provider titles | to verify in UI |
| Retention | Licence retention enforced by a scheduled job with an audit row | absent |

---

## 7. Backlog (SA-01…SA-20)

New IDs live in this file and are consolidated into
[40_PRIORISED_BACKLOG.md](40_PRIORISED_BACKLOG.md) §4A.

| ID | Priority | Item | Depends | Effort |
| --- | --- | --- | --- | --- |
| SA-01 | P1 | Extend `ProviderAdapter` with access class, full-text modes, OAI/RSS flags, entitlement and live-verification fields; expose through `status()`; UI renders them | none | 2 d |
| SA-02 | P1 | Provider verification programme: recorded probe artifacts, CSV state updated, no row marked live without evidence | SRC-04 | 3 d |
| DATA-09 | P1 | v8 schema (§5) through the additive migration ledger | DATA-01 | 3 d |
| SA-03 | P1 | Canonical work service: create/resolve work, identifiers, instances, project links; lazy backfill script | DATA-09 | 5 d |
| SA-04 | P1 | Version, retraction and correction ingestion; merge rules and tests | SA-03 | 3 d |
| SA-05 | P1 | Normalise access states and `full_text_status`; update filters, exports and stats in one change | SA-03 | 2 d |
| SA-06 | P1 | Full-text resolver: DOI/OA locations, identity verification, licence gate, failure states | SEC-01, SA-03/05 | 5 d |
| SA-07 | P1 | Safe asset download: streaming, size cap, content-type check, reuse `ingest_file`, access audit | SEC-01, DATA-09 | 3 d |
| SA-08 | P1 | Import expansion: EndNote XML, NBIB/MEDLINE, JATS metadata, CSV field mapping | SA-03 | 3 d |
| SA-09 | P1 | OAI-PMH connector with per-repository manifests, incremental `datestamp`, resumption tokens | SEC-01, SA-03 | 5 d |
| SA-10 | P1 | Free metadata connectors: CORE, OpenAIRE, Unpaywall, PubMed, Europe PMC/PMC, RePEc | SA-01/02 | 3 d each |
| SA-11 | P1 | Bounded citation snowballing: backward, forward, related; record `discovery_method`; depth/cap | SA-03 | 4 d |
| SA-12 | P1 | Crawl planner and queue integration; per-run budgets, quotas, pause/cancel | RUN-01, SA-01/03 | 4 d |
| SA-13 | P2 | Licence/entitlement manager and DPAPI secret store; no adapter calls without an active entitlement | DATA-09 | 5 d |
| SA-14 | P2 | Retention enforcement and deletion route; metadata plus audit retained | SA-13 | 3 d |
| SA-15 | P1 | Library UI: access filters, provenance, version, licence, duplicate review | SA-03/05, UI-01 | 5 d |
| SA-16 | P2 | Extraction expansion: JATS/TEI/HTML, footnote and page map, reference candidates; parser hardening | SA-07, LIC-01 | 6 d |
| SA-17 | P1 | Legal/scholarly separation assertions and classification tests | SA-03 | 2 d |
| SA-18 | P2 | Coverage assessment: provider mix, recency, saturation, contradictions — reported as inputs, never "complete" | SA-03/11 | 3 d |
| SA-19 | P2 | Publisher/TDM connector specifications (Elsevier, Springer, Wiley, T&F, CUP, OUP, SAGE, Emerald, De Gruyter, Brill, Project MUSE) — no implementation | SA-13 | 4 d |
| SA-20 | P2 | Acquisition dashboard, coverage counters, failure queue; acceptance and performance harness | SA-12 | 3 d |

Paid commercial indexes (Scopus, Web of Science, ProQuest, EBSCO, HeinOnline, JSTOR, SCC
Online, Manupatra, LexisNexis, Westlaw) have **no implementation item**. Their only supported
path is class D/F: the user exports from an entitled session and imports the file. Any future
API connector requires SA-13 plus written terms and is not in this plan.

---

## 8. Acceptance (maps directive §19)

| # | Directive test | Status in this plan |
| --- | --- | --- |
| 1 | One search queries multiple providers | Testable offline with fake gateways; live opt-in |
| 2 | Normalise into canonical records | SA-03 tests |
| 3 | Duplicates detected, provenance kept | SA-03/04 tests |
| 4 | DOI resolution works | SA-06; live probe opt-in |
| 5 | OA full text retrieved where legitimate | SA-06/07; fixture + one opt-in live |
| 6 | Licensed full text via authorised entitlement | **Blocked** — no entitlement exists |
| 7 | Restricted stays metadata-only | SA-05/06 test |
| 8 | RIS and BibTeX imports work | existing + SA-08 |
| 9 | References extracted | SA-11/16 |
| 10 | Backward/forward citation discovery | SA-11; live opt-in per provider |
| 11 | Versions distinguished | SA-04 |
| 12 | Retractions/corrections flagged | SA-04 |
| 13 | Structure and page mapping preserved | existing PDF tests + SA-16 |
| 14 | Failures recorded and recoverable | `acquisition_failures` + SA-07 |
| 15 | Rate limits respected | existing gateway + SA-12 |
| 16 | Scheduler recovery after restart | RUN-05 + SA-12 |
| 17 | Secrets absent from logs and DB | SA-13 test |
| 18 | Licence and retention enforced | SA-13/14 |
| 19 | Research director consumes the library | SA-18 + existing discovery tests |
| 20 | Dashboard reports actual counts | SA-20 |

A mocked connector response is **not** evidence of integration, and no test may be labelled
"live" unless it is marked `network` and was actually run.

---

## 9. Performance and resource estimate

| Workload | Target | Basis |
| --- | --- | --- |
| Metadata discovery, 600 records / 3 providers (fake 10 ms I/O) | < 30 s | queue overhead, not network |
| Resolver, 200 candidates (50% OA, 30% restricted, 10% failed, 10% duplicate) | < 90 s fake, < 10 min live 20 | bounded concurrency 2 |
| RIS import, 1,000 records | < 5 s | stdlib parser |
| Dedup against 5,000 existing works | < 2 s | identifier indexes |
| DB growth | < 10 KB per work metadata, < 250 KB per article text | measured, not guessed |
| Disk | 1–5 MB per PDF; enforced per-project cap; no auto-download | 512 GB SSD |
| Peak RSS | < 400 MB during crawl | stream to disk |

Defaults: 200 records per provider per run, 2 citation depth, 400 requests per run (existing
ceiling), no concurrent identical retrievals, resumable via `run_queue`.

---

## 10. Explicit refusals and conflicts resolved

1. **"Continuously discover independently of a topic."** Implemented as an opt-in, per-project
   interest watch on a schedule, with budgets and pause. Not a global always-on crawler. An
   always-on crawler on a laptop violates the offline default, disk limits and provider
   quotas.
2. **"Every legitimately available access route."** Legitimate = entitled + permitted. No
   paywall bypass, cookie reuse, proxy rotation, CAPTCHA solving, WAF evasion or stealth
   scraping. A 401/403 is a terminal state, not a challenge.
3. **"Paid sources as first-class citizens."** Credentials and entitlements are first-class;
   *app-paid* calls are not. The ₹0 paid-API default and the ₹200 per-paper ceiling still
   apply. A user's subscription is not app spend.
4. **"Configurable provider registration."** Enabling and parameterising are configurable;
   defining an arbitrary new target is not. New connectors are code plus tests.
5. **"Download the article."** Only when the basis is open, licensed with an active
   entitlement, or user-imported; never automatically for every discovery.
6. **"Research complete."** Coverage metrics are inputs. A large download count never makes a
   manuscript research-complete.
7. **Commercial indexes.** No integration claim, no login automation, no "indexed in Scopus"
   assertion from a publisher page.

---

## 11. Blockers and operator inputs

| Blocker | What it stops | Owner | Evidence needed |
| --- | --- | --- | --- |
| No institutional/publisher entitlements | all class C/D connectors, acceptance #6 | Operator | written entitlement record; no secret in repo |
| No API keys for CORE/PubMed/Scopus/WoS | SA-10 / class B connectors | Operator | keys in env or DPAPI, never committed |
| PyMuPDF AGPL decision (`LIC-01`) | distribution and SA-16 | Operator + counsel | written decision |
| Live network approval | live probes, forward citations, resolver | Operator | opt-in run record |
| Repository manifests for Indian repositories | SA-09 | Operator/Eng | OAI endpoint + terms URL per repository |
| Terms review for publisher TDM | SA-19 | Counsel | terms URL and permission per provider |

Nothing in this plan was probed live for the new providers. Their rows are `Docs` or
`Unknown`, and the CSV says so.

---

## 12. Definition of success, scoped honestly

The user starts a research run. The machine generates bounded search strategies, queries the
configured free providers and any connectors with a recorded entitlement, normalises results
into one canonical work graph with full provenance, captures only legally available full text,
extracts and indexes it, and hands the library to the existing research workflow.

It does not promise universal coverage, does not defeat access controls, does not download
everything, and does not call a project research-complete because the library is large.

---

## 13. Sources

Code and tests cited inline. Provider documentation referenced for the new connectors was not
re-fetched in this phase; the matrix marks every such row as `Docs` or `Unknown`. See file 30
for the access-date-2026-12-13 list of official documentation already consulted.
