# Security posture

What this platform protects, how, and where the remaining risk actually sits. Written against
the operator's brief (§16) rather than a generic checklist.

## The threat model in one paragraph

One researcher, one Windows workstation, unpublished legal scholarship, a hard INR 200 budget,
and a set of third parties (journals, editors, regulators' portals, model endpoints) that must
never be acted upon without a named human. So the risks worth engineering against are: money
leaving the machine by accident; an unpublished manuscript or a private upload leaving it by
accident; a fabricated citation entering the record and becoming indistinguishable from a
verified one; credentials leaking into logs, exports or error bodies; and destructive database
actions taken casually.

## 1. Credentials

* **No secret is hardcoded in source.** A pattern scan of `src/**/*.py` for assignments of an
  8+ character literal to `api_key|token|secret|password` returns one hit,
  `DEFAULT_PROJECT_TOKEN = "unassigned"` in
  [src/legalresearch/services/documents.py:35](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/services/documents.py#L35),
  which is a directory-name token for uploads, not a credential.
* Keys come only from the environment or `.env` (`LRP_*`, see
  [.env.example](file:///C:/Users/mohit/Desktop/agent_r/.env.example)). `.env` is not shipped and
  is listed in `.gitignore`; the application runs with no `.env` at all.
* **Keys are never echoed.** `GET /api/v1/settings` passes every value through `deps.redact()`,
  which masks any key matching the `_SECRET_KEY_PARTS` list (`apikey`, `secret`, `token`,
  `password`, `authorization`, `private_key`, `cookie`, `bearer`, `dsn`, `connection_string`, …).
  There is no endpoint that prints a configured key.
* **Keys are never logged.** `mask_url` scrubs credential-shaped query values before a URL is
  stored on an `ApiUsage` row; `mask_text` does the same for free text, which matters because
  `requests` puts the failing URL — query string included — into its exception message. That
  message is stored on `ApiUsage.error` and can surface in an API error body, so it is scrubbed
  at the source rather than at each reader
  ([src/legalresearch/providers/http.py:91](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers/http.py#L91)).
  `_masked_query_keys` records parameter **names** only in the request audit trail.
* The optional API key is compared with `secrets.compare_digest` (constant time) and never
  returned
  ([src/legalresearch/api/app.py:333](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/app.py#L333)).
* **There is no login, so there is no password to steal.** The `users` table exists to give a
  decision a name; `password_hash` is a reserved column that no code writes or verifies, and a
  fresh install has no user rows. Identity here is asserted through `X-Actor`, not authenticated —
  see the limitations at the end.

## 2. Money

Three independent switches, all default-off, and a chargeable call needs all three:

```
LRP_ALLOW_PAID_APIS=false               # global kill switch
LRP_DEFAULT_PAID_API_BUDGET_INR=0       # per-project paid ceiling
LRP_REQUIRE_APPROVAL_FOR_ANY_PAID_CALL=true   # a human must approve even one rupee
```

`CostController.precheck()` runs **before** any socket opens, so a refused call costs nothing and
is written to the ledger as a refusal rather than vanishing. `LRP_MAX_SINGLE_PAID_CALL_INR=0`
means "no paid call, ever". There is no payment adapter, no card handling, and no code path that
can approve a `MAKE_PAYMENT` gate without a human — the platform records the decision and stops.
A spend entry can only be created by a named human declaring money they already spent elsewhere.

## 3. Research data leaving the machine

* **Uploads stay local.** Files land in `LRP_UPLOAD_DIR` (`data/uploads`), exports in
  `LRP_EXPORT_DIR`. Export paths are validated against the export directory; an attempt to write
  outside it returns `400 path_outside_export_dir`.
* **Model endpoints are gated in layers.** `LRP_LLM_BACKEND=none` by default, so no analysis step
  sends text anywhere; a `none` backend records "skipped, no model configured" instead of inventing
  output. `ollama` is localhost-only. `openai_compatible` is treated as external: manuscript or
  confidential text is refused unless `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true` **and** an
  `EXTERNAL_MODEL_UPLOAD` approval exists for the project
  ([src/legalresearch/llm/gateway.py:205](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/llm/gateway.py#L205)).
  A ChatGPT/Claude *subscription* grants the platform nothing; subscriptions and API billing are
  separate services and the config says so.
* `LRP_OFFLINE_MODE=true` makes every collection step report `OFFLINE` rather than returning an
  empty corpus, so "no network" is never mistaken for "no literature".

## 4. Upload validation

[src/legalresearch/extraction/safe_files.py](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/extraction/safe_files.py)
is the only way a byte of an upload reaches the filesystem:

1. extension allowlist (`LRP_ALLOW_UPLOAD_EXTENSIONS=.pdf,.docx,.txt,.csv,.ris,.bib`) and
   `LRP_UPLOAD_MAX_MB=60`, checked against the declared and the actual size;
2. **magic-byte sniffing** — the content must agree with the extension (`%PDF-`, `PK\x03\x04` …),
   otherwise `MAGIC_MISMATCH`; a `.docx` must actually contain `word/document.xml`, so a plain zip
   renamed `.docx` is rejected;
3. **zip-bomb defence** — the uncompressed-to-compressed ratio is compared against
   `ZIP_RATIO_LIMIT` and an over-ratio archive is rejected as `ZIP_BOMB` before extraction;
4. encrypted PDFs are detected and reported rather than silently yielding no text;
5. filename sanitisation (`sanitise_filename`, capped at 140 chars, separators and control
   characters stripped) and a per-project token directory, so a crafted name cannot escape the
   upload root;
6. SHA-256 of the stored bytes, recorded on the `SourceDocument` row for dedup and integrity.

## 5. Audit trail

Every mutating HTTP call writes one append-only `AuditLog` row — method, path (never the raw query
string), project, actor, actor_kind, status code, duration, `request_id` — plus the domain events
(`approval.requested`, `approval.approved`, `verification.granted`, `cost.*`, `project.deleted`, …)
with `before`/`after` payloads run through `redact()`. The audit write is retried under SQLite
write contention
([src/legalresearch/api/app.py:127](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/app.py#L127))
because a trail that silently drops rows under load is not a trail. `LRP_AUDIT_LOG_RETENTION_DAYS`
defaults to 3650: the platform does not prune its own accountability record.

## 6. Trust states cannot be upgraded by a machine

* `actor_kind` is inferred from `X-Actor` and defaults to the **restrictive** answer: a call is
  machine-driven unless a person is named. Machine-shaped names (`agent`, `bot`, `pipeline`,
  `s07-…`, `cron`, …) are classified `AGENT` deliberately. The pattern matches
  **separator-delimited suffixes as well as whole words**, which is what caught `agent-7`,
  `api-client` and `s07-discovery` — before that, an automated caller signed a human decision just
  by putting a hyphen in its name.
* `X-Actor-Kind` lets a client say it is automation; it can **downgrade** the server's guess but
  never promote one. `X-Actor-Kind: USER` from a script changes nothing.
* Several decision routes take the signature from the `X-Actor` header as well as the body, so a
  caller cannot avoid the actor check by leaving the field out of JSON.
* Verification, approval and deletion require `actor_kind == "USER"`; `PermissionError` becomes
  `403 human_actor_required`.
* A gate may be opened by automation but only resolved by a human, and resolving one **never**
  performs the gated act.
* `ApprovalRecord.decided_by_user_id` is a real FK, so a numeric researcher identifier used to
  abort the decision; it is now linked only when a `users` row exists, and the human's name is
  written to the approval payload (`decided_by_name`) and the audit actor
  ([src/legalresearch/services/projects.py:215](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/services/projects.py#L215)).
* If two subsystems open the same gate (the pipeline against the step, a domain service against
  its own record), one human decision resolves both, each row with its own audit entry naming the
  approval that carried it — a person is never asked the same question twice, and the report and
  the workflow cannot drift apart.

## 7. Database

* `init_schema()` **creates** tables, indexes and FTS mirrors and never drops or rewrites anything;
  the API lifespan calls it on boot
  ([src/legalresearch/api/app.py:73](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/app.py#L73)).
  There is no `drop_all`, no autogenerate-on-boot, no destructive migration.
* SQLite runs in WAL mode with `PRAGMA foreign_keys=ON` and `busy_timeout=8000`; connections are
  `check_same_thread=False` because the audit writer runs in a threadpool.
* The only destructive service function is `delete_project`, which requires the project's own code
  as a confirmation string and refuses a mismatch with `403 confirm_code_mismatch`.
* Deleting a `users` row never deletes research. `owner_id` is `ON DELETE SET NULL` and
  `User.projects` carries no delete cascade (`passive_deletes=True`), so removing an account — the
  name a decision was attributed to, not the container of the work — leaves every project,
  source and ledger row intact and unowned. Pinned by
  `test_deleting_the_owner_leaves_the_research_behind`.
* No required (NOT NULL) link between two rows can be silently orphaned: a child either goes with
  its parent or the schema cascades it. `test_no_declared_relationship_nulls_a_required_foreign_key`
  walks all 53 tables so a future relationship cannot reintroduce the crash that
  `ResearchSource.evidences` had.
* Back up by copying `data/legalresearch.sqlite3` (plus `data/uploads`). Nothing is stored anywhere else.

## 8. HTTP server

* **CORS is off by default.** A cross-origin caller is an explicit opt-in via
  `create_app(cors_origins=[...])`, and even then `allow_credentials=False`.
* No error handler returns a stack trace. `Exception` → `500 internal_error` with the type and a
  truncated message; `RequestValidationError` → field locations with secret-shaped names redacted.
* Optional API key (`LRP_API_REQUIRE_KEY`) covers everything except `/`, `/docs`, `/openapi.json`,
  `/redoc` and `/api/v1/health`. If a key is demanded but none is configured, requests are
  **refused** rather than allowed through.
* This is a single-workstation tool: bind to `127.0.0.1` unless you have a reason not to, and if
  anything else on the machine can reach the port, set `LRP_API_REQUIRE_KEY=true` and put a key in
  the environment (never in a file you will commit).

## 9. Known limitations, stated plainly

* The API key is a shared static secret, compared in constant time but not rotated by the
  platform. There is no per-user authentication or session management for the HTTP layer; the
  `X-Actor` header identifies a person, it does **not** authenticate one. Treat the port as
  local-trust.
* No TLS is terminated by this app — run it behind a reverse proxy if it ever leaves localhost.
* Robots.txt and rate limits protect providers from us; nothing here protects us from a provider
  that changes shape. A schema change appears as an empty or failed provider outcome, which the
  collection report shows rather than hides.
* `LRP_OFFLINE_MODE` and the kill switches are configuration, not OS-enforced sandboxing. A
  determined operator can set them the other way; the platform simply refuses to do it quietly.
* Prompt-injection from fetched documents is not neutralised: provider text is treated as data
  everywhere in the deterministic code, and any model output is labelled machine-derived and
  routed through the evidence ledger rather than becoming a verified claim.
* Dependency pinning is a range, not a lockfile with hashes. `pip install -r requirements.txt`
  trusts PyPI and the local network.

## 10. Phase 13 hardening verification (2026-12-12)

The deployment-focused assessment is in
[SECURITY_HARDENING_REPORT.md](SECURITY_HARDENING_REPORT.md). Measured on the actual Windows
workstation:

* the server listened on `127.0.0.1:8030`, not a public interface;
* a hostile `Origin` received no `Access-Control-Allow-Origin` header;
* backup verification by absolute path and encoded traversal both returned `409`;
* `pip-audit -r requirements.txt` reported no known vulnerabilities after `lxml` was raised to
  6.2.1 (PYSEC-2026-87 / CVE-2026-41066);
* `npm audit --omit=dev` reported 0 vulnerabilities;
* human-only actions still require a named human and the literal `RESTORE`, `IMPORT`,
  `CLEAN CACHE` or `RECONCILE` confirmation.

The residual risks in section 9 are unchanged. In particular, actor identity is attribution, not
authentication, and port 8030 must not be exposed beyond this workstation without a separate
authentication and TLS layer.
