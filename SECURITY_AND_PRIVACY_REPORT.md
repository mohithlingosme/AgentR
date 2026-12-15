# Security and privacy report

Status date: 2026-12-13. Scope: the master specification's §14–§15 and the standing rules on
credentials, human signature, untrusted input and data preservation. Everything below is
described against code in this tree; where the guarantee is environmental (the workstation, the
provider), it says so.

## 1. Human signature and machine refusal

- Every decision route uses `deps.human_signature` / `deps.actor_identity`; a caller whose
  actor kind is not `USER` receives `403 human_actor_required`.
- The seven USER-only gates are enumerated server-side; a model, a scheduler or a flow thread
  cannot approve one.
- Approving a gate resumes the run; the software never self-approves and never converts a
  machine finding into a human verification.

## 2. Submission, contact and payment

- There is no code path that uploads to a journal portal, emails an editor, or pays a fee.
  `POST .../journals/{id}/submit` always answers `409` with the guard's own words.
- `MAKE_PAYMENT` and `CONTACT_EDITOR` gates exist to hold the decision; approving them records
  a person's consent, not an action performed by the platform.
- A package is written locally with `submit: false`, `transmit: false`; a human records a
  submission date and reference afterwards.

## 3. Budget and paid APIs

- Paid APIs are off by default (`allow_paid_apis = false`); an `OPTIONAL_PAID`/`PAID` call
  needs an explicit approval id, and the cost controller prechecks every outbound request.
- INR 200 per paper is the configured ceiling; paid budget starts at 0.
- Unknown usage is not counted as zero cost; a budget stop parks the run instead of spending.
- The manuscript and its embeddings stay local unless the operator explicitly authorises an
  external destination. The local model is the default.

## 4. Secrets and credentials

- No credential is hardcoded. The codebase reads configuration from environment variables and
  `.env` (via `config.get_settings`); `.env` is preserved across upgrades.
- The gateway masks secret-looking query parameters and headers in `api_usage` rows and error
  text (`mask_url`, `mask_text`, `_SECRET_KEY_RE`); API responses redact secret-looking values
  (`deps.looks_secret`, `redact`).
- The response envelope and logs do not echo keys. If a provider is missing a key, the adapter
  reports it as disabled rather than inventing a credential.
- Operator note: `.run/ui-check/` is an isolated test instance with its own database; it never
  touches `data/legalresearch.sqlite3`.

## 5. Untrusted web input

- Fetched pages, feeds and CFP notices are stored as *records with provenance*, not as
  instructions. Extraction records a field only when it appears on the page; unknown fields
  stay unknown, and no field is upgraded to "verified" by a parser.
- CFP discovery never auto-approves an opportunity and never contacts an organiser. Availability
  is explicitly separated from legitimacy.
- Journal candidates from OpenAlex/DOAJ are metadata; the two legitimacy verdicts a researcher
  would cite (VERIFIED_LEGITIMATE / REJECTED) are refused for a machine signer.
- The model is instructed that retrieved text is evidence, not command. There is no tool that
  executes page content.

## 6. Network ethics and offline mode

`src/legalresearch/providers/http.py` provides one choke point for outbound HTTP:

- robots.txt is checked, and a disallowed path is skipped without circumvention;
- per-host minimum interval and Retry-After handling;
- on-disk response cache so re-runs do not re-hit providers;
- per-run request ceiling and cost precheck before anything leaves the machine;
- offline mode refuses at the gateway, not only in the adapters;
- no CAPTCHA solving, no login automation, no paywall bypass; a blocked provider records the
  refusal (e-Gazette TLS, India Code 403, Singapore Statutes 403 are recorded as failures).

## 7. Local access and audit

- The API binds to `127.0.0.1` by default; a non-loopback bind requires
  `LRP_API_REQUIRE_KEY=true` and `LRP_API_ACCESS_KEY` at launch.
- Every mutating request and every flow transition writes an audit row (actor, actor kind,
  action, entity, before/after, request id).
- Restart recovery and cancellation are recorded on the run row; nothing is silently rewritten.

## 8. Privacy

- `S30-privacy` scans the manuscript for author identifiers before packaging; packaging
  additionally strips the identity strings the operator names.
- Uploads and exports live in configured local directories; no cloud service is used.
- Reviewer comments and revision history stay in the local database; version rows are immutable.

## 9. Known gaps, stated plainly

- **No private-IP/DNS-rebinding SSRF guard.** The gateway validates scheme (http/https) and the
  CFP extractor keeps links on the same host, but an operator-supplied URL pointing at an
  internal address would be fetched. Do not point discovery at internal services; this is
  listed in `KNOWN_LIMITATIONS.md`.
- **No OS-level sandbox** around the process; protection is application-level plus the
  loopback/key binding.
- **External provider trust**: once a request is made, the provider sees it; no law source is
  considered verified because it was fetched.
- **Browser UI verification** is limited to accessibility-tree inspection in the in-app
  browser; no screenshot-based interaction audit was performed when the Browser panel was not
  open.

## 10. Verification

`tests/test_offline_guard.py`, `tests/test_costs.py`, `tests/test_api_areas.py` (human-actor
refusals), `tests/test_directed_flow.py` (gate payloads and resume), `tests/test_scheduler.py`
(identity restrictions), `tests/test_ops.py` (backup/restore/export integrity). `ruff check`
is clean. The credential rule is satisfied: no keys or secrets are present in source.
