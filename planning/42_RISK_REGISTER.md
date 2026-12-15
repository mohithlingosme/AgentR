# 42 — Risk Register

**Date:** 2026-12-13
**Scoring:** likelihood (L) and impact (I) on 1–5; score = L × I. 15–25 critical, 8–14 high,
4–7 medium, 1–3 low.
**Rule:** a risk is only "mitigated" when a test or written decision exists. Documentation
alone does not close it.
**Owners:** Eng = engineering; Op = operator; Counsel = legal review; All = shared.

---

## 1. Top risks (heat map)

| ID | Risk | L | I | Score | Owner | Backlog |
| --- | --- | --- | --- | --- | --- | --- |
| R-01 | Same step executed twice across processes/restarts | 5 | 5 | 25 | Eng | RUN-01, TEST-01 |
| R-05 | SSRF / local-file read via stored or provider-supplied URL | 3 | 5 | 15 | Eng | SEC-01 |
| R-07 | Paid call executed without a consumable approval | 3 | 5 | 15 | Eng | SEC-03 |
| R-12 | AGPL PyMuPDF shipped in a proprietary installer | 4 | 4 | 16 | Counsel/Op | LIC-01 |
| R-03 | Gate approved but successor never enqueued (crash window) | 3 | 5 | 15 | Eng | RUN-04 |
| R-10 | Fabricated or unverifiable citation/pinpoint reaches an export | 3 | 5 | 15 | Eng | DATA-02, MSC-02 |
| R-17 | Upgrade/uninstall destroys research data | 2 | 5 | 10 | Eng | DESK-03, DATA-06 |
| R-06 | API reachable beyond loopback | 3 | 4 | 12 | Eng | SEC-02 |
| R-11 | UI implies journal indexing / UGC-CARE approval not verified | 3 | 4 | 12 | Op/Eng | TRUST-01, SRC-02 |
| R-19 | Footnote-injected DOCX corrupts or triggers Word repair | 3 | 4 | 12 | Eng | MSC-02 |
| R-02 | SQLite write contention causes lock errors under concurrency | 4 | 3 | 12 | Eng | RUN-01 |
| R-22 | Prompt injection through fetched abstracts or uploaded documents | 3 | 4 | 12 | Eng | (see §4) |
| R-15 | Team adds scraping to "fix" a blocked legal source | 3 | 4 | 12 | All | policy in 30/40 |
| R-48 | A fabricated grant, amount or award enters the opportunity register | 3 | 5 | 15 | Eng/Op | VM-01, VM-A5 |
| R-49 | Financial weight promotes a predatory or pay-to-publish venue | 3 | 4 | 12 | Op | VM-02, TRUST-01 |
| R-50 | Derivative outputs become duplicate publication | 3 | 4 | 12 | Op/Eng | VM-04, VM-05 |
| R-57 | Paywall/login/CAPTCHA bypass attempted to "maximise coverage" | 4 | 5 | 20 | All | SA-06, SEC-01 |
| R-65 | A provider is shown as integrated without live evidence | 4 | 4 | 16 | Eng/Op | SA-01, SA-02 |
| R-60 | Resolver stores the wrong article or version | 3 | 5 | 15 | Eng | SA-04, SA-06 |

---

## 2. Data integrity and concurrency

| ID | Risk | Evidence / why it is real | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-01 | Double execution | `flow_runner.py:63,125-134` process-local guard; no claim; `engine.py:493` sets RUNNING after a check that only considers COMPLETED | `run_queue` conditional claim, lease, idempotency key; subprocess exactly-once test (RUN-01, TEST-01) | Low after tests |
| R-02 | Write-lock failures | SQLite WAL still allows one writer; long claim transactions and concurrent workers collide | Short `BEGIN IMMEDIATE` claim only; never hold a transaction across a handler; busy timeout; test two workers | Low/Medium |
| R-03 | Gate/successor split | approval resolution and wake-up are separate (`flow_runner.py:246-272`) | one transaction for approval + event + enqueue (RUN-04) | Low |
| R-04 | Reclaiming a still-running step | lease expiry vs slow handler; `HEARTBEAT_STALE_SECONDS` unused | heartbeat renewal; lease > max step timeout; process-isolated long steps (RUN-03) | Medium |
| R-27 | Schema drift / lost FTS | ledger can say applied while objects are gone; `migrations.py` repairs additively | diagnostics + repair; pre-migration backup (DATA-06); drift test | Low |
| R-17 | Data deletion on upgrade | installer paths under `%LOCALAPPDATA%`; uninstaller behaviour untested (`F-089`) | clean-profile install/upgrade/uninstall test; never delete data dir; document recovery | Medium until tested |

---

## 3. Security and privacy

| ID | Risk | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-05 | SSRF / file read | `providers/http.py` follows redirects (`:248`); no scheme/private-IP validation; stored `fulltext_url` used for fetches | allowlist + per-hop redirect validation + DNS/IP checks (SEC-01); tests for metadata IP and `file:` | Low |
| R-06 | Exposed API | bind guard only in `cli.py:653-660`; direct uvicorn bypasses | startup enforcement in every entrypoint (SEC-02) | Low |
| R-07 | Budget bypass | `cost/ledger.py:363-369` flagged broken; ₹0 paid default can be routed around | scoped consumable approval; fail-closed (SEC-03) | Low |
| R-08 | Approval replay | approvals have no scope/consumption (`models_core.py:249-275`) | `scope_json` + `consumed_at` (DATA-03) | Low |
| R-22 | Prompt injection | provider abstracts/PDFs and uploaded documents are untrusted input to LLM agents | treat content as data; never let it alter tool policy; no tool execution from text; output validation; human gates unchanged | Medium (inherent) |
| R-28 | Manuscript leaves machine | OpenAI-compatible backend is available | default `none`/local; explicit approval and setting; block manuscript text unless authorised (existing gate); test | Low |
| R-23 | Plugin supply chain | runtime plugins are planned | checksum-pinned, no auto-download, safe mode, host allowlist (PLG-*) | Medium |
| R-24 | Qoder hook over-blocking or bypass | hooks can deny commands; developers may disable them | hooks are advisory guards; product enforcement stays in code; hook tests; no auto-test hook | Low |

---

## 4. Research integrity and truthfulness

| ID | Risk | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-10 | Invented citation | renderers add placeholders, but a human can still submit a draft | `citation_verifications`; blocking unresolved markers; export posture; tests | Medium (human in loop) |
| R-10b | Pinpoint correctness | `checks.py:333` flags missing pinpoint but cannot verify a page exists | require a page/paragraph from the stored source; mark UNVERIFIED; no full-text scraping | Medium |
| R-11 | Indexing overclaim | `journals/legitimacy.py` explicitly cannot verify Scopus/WoS/SSCI/UGC-CARE | `NOT_CHECKED` semantics; UI snapshot tests; human checklist. **Never** automate login-gated lists | Medium until UI tested |
| R-11b | UGC-CARE status drift | list PDF captioned Feb 10 2025 and described as discontinued | show list date; state "confirm with UGC"; no green tick | Accepted with wording |
| R-20 | Silent glyph loss in PDF | `pdf_export.py` Latin-1-only fonts | Unicode renderer or loud failure (MSC-05) | Low |
| R-21 | AI analysis presented as fact | deterministic fallback vs model output; provenance marks exist | keep provenance labels; no "human verified"; benchmark before quality claims | Medium |
| R-26 | Docs drift from code | README/provider/config claims already wrong (F-038, F-090, F-091) | generated counts; doc tests; TRUST-01 | Low |
| R-40 | Current text presented as historical law | `StatutoryProvision` stores one current row; no effective-date range | `provision_versions`; date-aware lookup returns `UNKNOWN` when no version applies; test (VIS-04) | Medium until dates are verified |
| R-41 | Fabricated citator edge | treatment columns exist but no located later case is required | `case_treatments` needs a paragraph locator and `verified_state`; hierarchy guard test (VIS-06) | Medium |
| R-42 | Monitoring becomes scraping | a court/legislature portal may be login-gated or rate-limited | documented free feeds only; opt-in; scheduler off by default; robots/terms respected (VIS-02) | Medium |
| R-43 | Readiness inflated by a score | `publication_readiness` is a float and could be read as a state | explicit readiness state machine; mandatory failure overrides; human-only `SUBMISSION_READY` (VIS-09) | Low |
| R-44 | One-button start bypasses a human gate | the action runs without a topic or settings | first stop is `FINAL_THESIS`; no gate is auto-approved; test (VIS-01) | Low |
| R-45 | Duplicate or overlapping research across projects | topic rows are per project; no cross-project check | duplicate/overlap query with recorded reasons; revisit on material law (VIS-03) | Medium |
| R-46 | Commentary treated as binding authority | `SECONDARY_COMMENTARY` exists but no enforced weight guard | weight guard; commentary cannot fill a binding slot (VIS-05) | Low |
| R-47 | Evidence review passes without contrary authority | `S27` argument map can omit counter-authority | mandatory report with coverage statement; review precondition (VIS-07) | Medium |
| R-68 | Nine-review matrix claims coverage by presence | nine review rows exist, but a row with no verdict or `NOT_RUN` can be read as reviewed | every row carries reviewer kind, `RUN`/`NOT_RUN`, verdict, report hash and date; `NOT_RUN`/uncleared `CONDITIONAL` never count as `PASS`; report names version and checks (46 §3.14) | Medium until readiness tests exist |
| R-69 | Ethics review is boilerplate | a generic "ethics considered" paragraph can hide a missing authorship, COI, funding or no-paid-placement statement | per-check ethics report; a missing required statement is `FAIL`; no `SUBMISSION_READY` on `FAIL`/`UNKNOWN`; human sign-off (46 §3.13) | Medium until report exists |
| R-70 | Originality conclusion rests on counts, not searches | `records_compared` can be reported without replayable queries or coverage limits | report names `SearchQueryLog` rows (string, provider, date, result count, empties); A02 refuses an absent or zero-query record; no certificate (46 §3.12) | Low after A02 test |
| R-71 | A failed legal-accuracy check is averaged into a score | a single percentage can outvote a jurisdiction or binding-authority failure | fifteen checks per research question; any core check `FAIL`/`UNKNOWN` blocks the conclusion; `NA` needs a reason (46 §3.11) | Medium until tests exist |
| R-72 | Package declared ready with a missing artefact | package assembly does not assert the 16-item checklist | completeness assertion blocks `READY` (VIS-08) | Low |
| R-73 | Dashboard shows an estimate as an actual | separate tabs, no row-level provenance in one view | read model with actual/pending/estimate and row trace (VIS-10) | Low |
| R-74 | Mocked run counted as end-to-end success | fixture tests are easy to present as proof | only a recorded real-source run with a frozen evidence bundle closes `VIS-11` (46 §3.15); mocks, fixtures and metadata-only evidence labelled and excluded | High until recorded |

---

## 5. Legal, licensing, and distribution

| ID | Risk | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-12 | PyMuPDF AGPL | `pyproject.toml` proprietary + `pymupdf` | commercial licence, replacement renderer, or remove from distribution (LIC-01); notices | High until decision |
| R-13 | Pandoc GPL if added | file 31 option D | do not bundle without counsel; prefer template/OPC approach | Avoided |
| R-32 | CSL style licences | style files vary | check per style before redistribution; keep styles out of the binary until verified | Low |
| R-33 | Word automation licensing | no Word installed guarantee | rejected; never automate Word COM | Avoided |
| R-34 | Journal submission liability | auto-submission is forbidden | keep `PublicationSubmission` manual; no email/payment code | Avoided |
| R-35 | Privacy of research data | local SQLite may contain sensitive drafts | loopback + token; no telemetry; document backup location; no upload without consent | Low/Medium |

---

## 5A — Value, finance and recognition

Source: [13_VALUE_MAXIMISATION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/13_VALUE_MAXIMISATION_ENGINE.md).

| ID | Risk | Evidence / why it is real | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-48 | Fabricated opportunity or amount | An LLM can summarise an advert and invent a figure, eligibility rule or deadline | source URL + evidence + `unknown_fields`; unknown amount stays null; machine cannot confirm (VM-01, VM-A5) | Low after tests |
| R-49 | Predatory venue promoted | A 35% financial weight can reward fast/guaranteed acceptance and APCs | legitimacy checks before scoring; no fast-acceptance signal; human venue gate; no purchased recognition | Medium |
| R-50 | Duplicate publication | The same paper can be repackaged as article, chapter and conference paper | output distinctness fields; local similarity; overlap register; human confirmation (VM-04/05) | Medium |
| R-51 | Estimate read as income | Probability-weighted value looks like a forecast, especially when summed with confirmed money | four-state vocabulary; separate fields; no blended total (VM-03, VM-A8) | Low after UI test |
| R-52 | CV inflation | Drafts or submissions can be printed as publications or awards | `profile_entries` states; human-only `CONFIRMED`; export prints state (VM-06, VM-A9) | Low |
| R-53 | Opportunity scraping / ToS breach | Grants and awards often live on login-gated portals | reviewed free sources or manual entry; no login/CAPTCHA/paywall bypass; refuse (VM-08) | Low if enforced |
| R-54 | Commercial bias displaces scholarship | Financial weight can crowd out foundation or high-recognition work | mandatory integrity thresholds; portfolio balance; human class decision (VM-02/03) | Medium |
| R-55 | Copyright or licence breach in a derivative | Reusing a published article can violate prior-publication or licence terms | overlap register with policy hash; READY blocked on conflict; no legal conclusion | Medium |
| R-56 | Currency/date error in expected value | Mixing currencies or stale rates distorts ranking | store source currency and rate/date; null when unconvertible; no invented conversion | Low |

## 5B — Scholarly acquisition

Source: [45_SCHOLARLY_ACQUISITION_ENGINE.md](45_SCHOLARLY_ACQUISITION_ENGINE.md).

| ID | Risk | Evidence / why it is real | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-57 | Access-control bypass under coverage pressure | The directive asks for "every legitimate route"; a subscription invites bulk download, cookie reuse or proxy workarounds | written refusal policy; 401/403 is terminal RESTRICTED; no cookie/proxy/browser code path; review checklist; SEC-01 and SA-06 tests | Medium (human pressure) |
| R-58 | Licence or retention breach | TDM, storage and redistribution rights differ per product; `license_note` is currently free text | `provider_licences` + `provider_entitlements` gate every call; retention job; no call without an active entitlement (SA-13/14) | Low after tests |
| R-59 | Duplicate work or lost provenance | Per-project `research_sources` rows and title-similar merges | canonical key on exact identifier only; `source_instances` keeps every provider row; similarity flags, never auto-merges (SA-03/04) | Low |
| R-60 | Wrong article or version stored | Resolver follows a redirect or a similarly titled preprint | verify DOI, or title+year+first author; hash the file; link versions instead of replacing (SA-04/06) | Low |
| R-61 | Malicious document or XML | Fetched PDFs, DOCX and JATS are untrusted | existing magic-byte/zip-bomb checks; `lxml` with no entity resolution and no network; size caps; no macros (SA-07/16) | Low |
| R-62 | Credential leakage | Keys currently live in env and may reach logs or errors | DPAPI store or env; redaction; never in DB, prompts or exception text (SA-13) | Low |
| R-63 | Metadata poisoning / prompt injection | Provider titles and abstracts reach LLM agents | content is data, never policy; no tool execution from text; provenance labels; human gates unchanged | Medium (inherent) |
| R-64 | Disk exhaustion | PDFs are 1–5 MB each; a 1,000-item sweep can fill a laptop | metadata first; per-project disk cap; download cap per run; stream to disk; no auto-download (SA-06/12) | Low |
| R-65 | Integration overclaim | 21 adapters exist but only fixture-tested; the directive lists dozens more | CSV access class + integration state; `live_verified` requires a probe artifact; UI renders it (SA-01/02, TRUST-01) | Low after UI test |
| R-66 | Always-on crawl surprise | "Continuous discovery" can open sockets, consume quotas and CPU without user action | opt-in per project; queue-backed; budgets; pause; offline refusal (SA-12) | Low |
| R-67 | Abstract or preview presented as full text | Access states are currently untyped strings | normalised states; `access_basis` on the asset; UI never infers full text (SA-05/15) | Low |

## 6. Providers and external dependencies

| ID | Risk | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-14 | Endpoint changes | 21 adapters, many undocumented/HTML-derived; MCA 403, SSO 403, MAS JS | keep/conditional/manual dispositions (file 30); fixture tests; probe script; no silent fallback that invents results | Medium |
| R-15 | Scraping pressure | blocked sources invite workarounds | explicit policy + review checklist; refuse WAF/CAPTCHA work | Low if enforced |
| R-16 | Rate-limit bans | low anonymous limits (Semantic Scholar, DOAJ) | pacing, caching, mailto/polite pool, bounded retries | Low/Medium |
| R-36 | India Code instability | undocumented DSpace endpoint | version parser; fixture test; manual fallback | Medium |
| R-37 | data.gov.in misuse | unwired | label as data, never law; flag off by default | Low |

---

## 7. Delivery, testing, and operations

| ID | Risk | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| R-25 | "Works on my machine" | no live e2e; network tests opt-in; install untested | DESK-03, TEST-01, recorded journeys; no production-readiness claim until then | High until done |
| R-38 | Test suite hides concurrency bugs | restart test mocked (`test_flow_runner.py:188-209`); no multi-process test | mandatory subprocess test | Medium |
| R-39 | Long suite discourages checks | baseline ~136 s | run targeted tests during work; full suite at release; do not auto-run via hooks | Low |
| R-75 | Single-user assumption breaks | multi-project is a stated goal | queue + per-project fairness + UI queue view | Medium |
| R-76 | Frontend unverified | no frontend tests; typecheck only | UI-01/02 | Medium |
| R-77 | Windows path/encoding issues | `%LOCALAPPDATA%`, long paths, non-ASCII titles | path tests; Unicode smoke test; document limits | Medium |
| R-78 | Backup exists but not restored | backup tests exist, restore drill not routine | pre-migration backup + restore drill in acceptance | Low/Medium |
| R-19 | Footnote-injected DOCX corrupts or triggers Word repair | footnotes are injected into the DOCX package; Word is strict about relationship and content-type parts | produce through the `python-docx` relationship API; validate the package XML; open a golden export in Word in acceptance (MSC-02) | Medium |

---

## 8. Risks specific to AI assistance and this planning set

| ID | Risk | Mitigation |
| --- | --- | --- |
| R-79 | A skill or agent marks work verified without evidence | skills require file:line + test; humans review diffs; no auto-approve |
| R-80 | Qoder extension leaks secrets | secret-scan hook, no `.env` reads, placeholders only |
| R-81 | Planning docs become stale | link backlog IDs to code/tests; update matrix when an item lands; no "done" without test |
| R-82 | Over-broad hook blocks legitimate work | narrow deny list; hook unit tests; hooks never run the full suite |

---

## 9. Accepted risks (with conditions)

| Risk | Acceptance condition |
| --- | --- |
| Some legal sources stay manual | UI labels them manual; no scraping; human can upload URL/PDF |
| AI output quality is unbenchmarked | never described as verified or publication-ready; provenance visible |
| Single-machine SQLite | no multi-user/server claim; loopback + token; documented backup |
| UGC-CARE status uncertain | wording states list date and "confirm with UGC"; no approval claim |
| No Redis/Celery | queue is SQLite-native; if throughput ever exceeds it, revisit with measurements, not fashion |
| Value estimates are uncalibrated | show probability basis and method; never call an estimate income; no guarantee |
| Licensed and commercial sources stay manual | export/import only; no login automation; UI states the entitlement requirement |
| No provider is "universally integrated" | access class and live-verification state are shown per provider; fixture tests are labelled as such |

---

## 10. Monitoring and triggers

- `run_events` is the operational audit trail: every claim, lease, retry, timeout, cancel,
  gate decision.
- Diagnostics should surface: queue depth, oldest queued item, expired leases, retry counts,
  budget consumed per project, provider error rates.
- Value surfaces should surface: unassessed opportunities, expired deadlines, outputs blocked
  by overlap state, and any metric whose source or method is empty.
- Acquisition surfaces should surface: provider access class and live-verification state,
  restricted/failed retrievals, entitlements nearing expiry, retention deletions due, disk
  usage per project, and any asset whose `access_basis` is empty.
- Alerts (in-app, not external): repeated reclaim of the same step, budget refused, provider
  403/429 spike, migration drift, failed backup, a `CONFIRMED` metric without a human.
- Review this register at each release; a risk may only move to "closed" with a linked test or
  written decision.
