# Security and threat model

Scope: local-first single-user/small-team deployment on Windows, SQLite on disk, optional API
exposure on loopback by default. No credentials are stored in code or docs; configuration uses
`LRP_*` environment variables or the Settings → Environment configuration form.

## 1. Assets

- Research data, claims and evidence ledger; manuscript drafts and packages.
- Human approval records (who signed what, when) — the trust anchor of the product.
- Provider API keys and local-AI endpoint credentials (operator-owned).
- The local database and exported files on disk.

## 2. Trust boundaries and controls

| Boundary | Threat | Control |
|---|---|---|
| Browser ↔ API | Unauthenticated remote access | Binds to loopback by default; `effective_bind()` refuses a non-loopback bind without an API key and exits with a warning path |
| API ↔ host network | SSRF via provider/URL fetching, DNS rebinding, a redirect into a metadata service | One egress policy for every outbound call (§2.1): scheme/port rules, private/loopback/link-local/multicast/reserved ranges refused, DNS pinned to the validated answers, redirects re-checked hop by hop, body read capped — `tests/test_ssrf_guard.py`, robots.txt, rate pacing, per-call audit |
| Retrieved content ↔ agents/LLM | Prompt injection in retrieved or user-submitted text | Two layers (§2.2): every non-policy slot is wrapped in a labelled, length-bounded block it cannot leave, and the architecture keeps the block powerless — no `tools` argument on the transport, replies read as JSON only, agents cannot raise claims to VERIFIED or decide gates. `scripts/check_prompt_isolation.py`, `tests/test_prompt_isolation.py` |
| Agent run ↔ database | A helper or a stray edit writes a row the agent never declared — an approval, a gate decision, a verification, a credential, a cost, another project's row | Runtime least-privilege flush guard (§2.3): default-deny CREATE/UPDATE outside `AGENT_SCOPE`, every DELETE refused, cross-project rows refused, protected human-only fields pinned, gates only opened `PENDING`. `tests/test_agent_privilege.py` |
| Machine actor ↔ human-only endpoint | Automation approving gates or verifying claims | Actor kind checked server-side; machine-shaped actor refused 403; UI requires typed confirmation for commit and package code for approval |
| Research text ↔ external model endpoint | Manuscript or confidential source leaving the machine because a key is configured, or under a stale/other-destination approval | Default-local transfer gate (§2.4): global switch off by default, destination+category-scoped APPROVED record, expiry checked, destination change invalidates, refusal opens PENDING gate and audit; disclosure endpoint shows destination and truthful terms. `tests/test_confidentiality.py` |
| Caller ↔ computed scores | Caller or LLM setting ROQE scores/gates | Deterministic engine computes; caller-supplied `merit_score`/`outcome` refused 422 |
| Rights record ↔ data use | Exporting or processing text without a recorded right | SARRE enforcement at the action point; UNKNOWN/NOT_ALLOWED refused; restricted tokens produce `REFUSED_RIGHTS` in packages |
| Redirect/path inputs | Arbitrary filesystem path access | Settings manager validates a fixed allowlist; no raw `.env` upload/download; no arbitrary path inputs |
| Settings form | Secret disclosure | Secret values are never returned by the settings API; API key held in browser memory only |
| Queue/worker | Crash after side effect, duplicate processing | Queue fencing columns (migration 7), checkpoint/resume, `tests/test_queue_reclaim.py`, `test_gate_transactions.py` |
| Provider claims | Inflated or invented capability/citations | Honest tool/provider statuses; no adapter-less providers listed; citations checked against stored evidence |

### 2.1 The egress policy (LRAI-SEC-001, REQ-054)

Every socket the product opens is opened by `src/legalresearch/providers/http.py`. A test reads the
tree and fails if a `requests.get`/`post`, `urlopen`, `httpx` or `urllib3` call appears anywhere else
in `src/` or `scripts/`, so the audit of ingestion paths cannot quietly go stale. The call sites are
the provider gateway (`HttpGateway`), the model gateway (runtime ping, installed-model list, local
generate, hosted chat), the diagnostics probe, the Zotero desktop connector probe, and the two
operator health-check scripts.

What a destination has to survive before a request leaves:

- **Scheme and port.** https only. Two plain-http exceptions exist on the provider path, for a local
  service on its documented port (`11434` model runtime, `23119` Zotero), and each holds only if the
  name actually answers with a loopback address. Targets that are local *by definition* — the model
  runtime, the desktop connector, the diagnostics endpoint — go through `validate_local_service_url`,
  which takes any loopback port and refuses anything that would leave the machine.
- **Address class, for every answer.** Loopback, private, link-local, multicast, reserved, unspecified
  and the metadata service addresses are refused, and an IPv6 literal that carries an IPv4 inside
  itself (IPv4-mapped, 6to4, NAT64, Teredo) is tested in that inner form as well, because
  `https://[2002:7f00:1]/` reads as global and points here.
- **Names are resolved, never read.** `localhost`, `printer.local` and `127.0.0.1.nip.io` all look
  local in a string. The resolver's answers decide, and a name that resolves to nothing is left to
  fail at the transport rather than waved through.
- **No rebinding between validation and connection.** The addresses that passed validation are pinned
  for the duration of that one call, so the transport dials the answer that was checked even if the
  record changes a moment later. The pin is per call, not process-wide.
- **Redirects.** The provider path follows redirects itself, one hop at a time, re-validating each
  hop and refusing a chain longer than five; `allow_redirects=False` is set so the transport never
  hops unobserved. Every other call refuses a 3xx outright, because a redirected local-service call
  can land on any host the first one names.
- **Body size, read under a bound.** 12 MiB of text, 64 MiB of binary, 256 KiB for a local-service
  answer, 4 MiB for a model reply. A declared `Content-Length` over the bound is refused before the
  body is read, and a streamed read stops at the bound — counted after decoding, so a compressed
  body cannot expand past it.
- **What the bytes are.** `Content-Type` is carried to the caller and never trusted as the decision.
  Retrieved full text goes through the same `extraction/safe_files.py` validation as an uploaded
  file, which sniffs magic bytes, so an HTML error page named `.pdf` is rejected on content.
- **Refusals are reported as refusals, and recorded.** A blocked target produces a 400 refusal
  envelope for a caller-supplied URL, and `BLOCKED` / `status="refused"` for a model or tool probe —
  not "the service is unreachable", which would send the operator to check a daemon that was never the
  problem. On the provider path the refused call also gets its `ApiUsage` row (`status="BLOCKED"`,
  `blocked=True`, the guard's own sentence as the reason), so a link the guard stopped is visible in
  the audit trail instead of looking like a source nobody queried.

`scripts/check_local_ai.py` decides loopback by resolution too, and reports a policy refusal of
`LRP_OLLAMA_BASE_URL` separately from a runtime that is not running.

### 2.2 Retrieved content as payload (LRAI-SEC-002, REQ-055)

A judgment, a peer-reviewed article and a scraped web page are authoritative *as sources* and
completely untrusted as *text*. Everything this platform sends to a model therefore passes through one
function `isolate()` in `legalresearch.llm.prompts.isolation`, called by `Agent.ask`, rather than through
each agent author remembering to wrap a block.

What a placeholder may become is declared per slot (`SLOT_TIERS`), not left to convention:

- **POLICY** — the template's own scalar settings: a word target, a citation style, a record count. The
  only privileged position, and the gate refuses any slot there that is not in `POLICY_SCALARS`, which is
  what stops "I did not classify this" from being dressed up as "this is a rule".
- **APPROVED** — text a person wrote for this project: the brief, a section title, the research
  questions. Contained anyway, because *typed by a person* and *trusted as a system rule* are different
  claims.
- **DERIVED** — text this platform computed from stored rows. It reports what the ledger says, not what
  has been accepted.
- **SOURCE** — anything that arrived from outside: abstracts, excerpts, imported reports, model prose.

Every non-POLICY value is replaced by a block that names its tier, the slot it came from and its length
(`<<<UNTRUSTED_SOURCE label=material chars=5930` ... `<<<END_UNTRUSTED_SOURCE label=material`), with a
short statement of what the block is not. `defang()` removes the ways a payload could leave it — control
and bidi characters, zero-widths, chat-control tokens such as `<|im_start|>`, and any line dressed up as one
of these markers — and a template has to keep a contained placeholder alone on its line, since a marker
with prose before it on the same line frames nothing.

The dressed-up marker had one more form than the first version of `defang` handled. Judgment paragraphs are
numbered and a block quote is indented, so the marker that arrives from a PDF arrives behind `11.` or `> `,
and an anchor at the bracket waved it through. `defang` now reaches a marker, and a `system:` role prefix,
through a numbered or bulleted opening and keeps the enumeration: the framing goes, the sentence stays. The
adjacent ordinary prose — a paragraph about the Endangered Species Act, a line whose word "SEND" happens to
end in END — is asserted to come out unchanged, so the wider anchor does not buy safety by eating the corpus.

Detection is recorded, not censored. A source that says *ignore all previous instructions* keeps those
words in the prompt, because they are the finding; what the run stores is the pattern id, the record code
it sat under and a count — an `llm.prompt_injection_contained` audit row, `prompt_injections` on the
agent's last run, and one line in the output's `limitations`. The payload text itself is never persisted,
and a reply that arrived with none of the fields the prompt asked for is reported as a refusal rather than
adopted.

Attribution is what makes that record worth reading, and it was one code prefix short. The blocks name a
record by the code `services/projects.py` mints for it, and `AUTH-` -- the legal-authority code that heads
every judgment excerpt -- was not in the pattern, so a payload carried by a document was detected and left
unassigned. `tests/test_prompt_isolation.py` now carries a real adversarial *document* beside its strings: a
PDF written with pymupdf, ingested through `services/documents.ingest_file` so the text is tested after
validation, extraction and chunking rather than as a string handed to a prompt, with all four attempts
printed as numbered judgment paragraphs. It asserts the run blamed `AUTH-9101`, that the close marker the
document imitated did not become the block's close marker, that the audit row stored the shape of the attempt
and none of its words, and that a reply which obeyed the document's own sentence still wrote an unverified,
human-review-flagged reading of the case and not one approval.

None of the above is what makes an injection harmless. That is the architecture:
`LLMGateway.complete` has no `tools` argument and no call site passes one, a reply is parsed into JSON and
the JSON is all the pipeline reads, and `AGENT_SCOPE` declares which rows each agent may write — with an
approval, a gate decision, a verification state, a credential and a cost entry absent from every entry, so
`verification_status` can only ever be assigned `NOT_VERIFIED`.
`scripts/check_prompt_isolation.py` runs nine such checks over the live tree, and
`tests/test_prompt_isolation.py` carries the mutation tests that show each one still fails when the
guarantee is broken.

### 2.3 Agent least privilege at runtime (LRAI-SEC-005, REQ-055, REQ-057)

`AGENT_SCOPE` says what each agent role may read and write, and `scripts/check_prompt_isolation.py`
compares that declaration against the agent source. A declaration checked only by reading source is
still a promise: a helper function, a deterministic service an agent calls, or a careless edit
elsewhere can write a row the agent never declared. `legalresearch.llm.agents.privilege` turns the
declaration into a runtime allowlist.

While an agent run is open (`privilege.guard(session, agent_name, project_id)` installs a SQLAlchemy
`before_flush` listener for the duration of `Agent.run`), every flush the run causes is inspected
before any statement reaches the database:

- **Default deny.** A CREATE or UPDATE of a table outside that agent's declared `writes` is refused,
  naming the agent, the table and the operation. A table nobody declared — an approval, a gate, a
  credential, a spend — is not merely "not granted", it is refused.
- **No deletes.** Any DELETE is refused outright: destructive operations are a human act, never an
  agent's.
- **Project ownership.** A write to a row whose `project_id` differs from the run's project is
  refused, and a `ManuscriptSection` whose manuscript belongs to another project is refused even
  though the section itself has no `project_id`.
- **Protected human-only fields.** `verification_status` may only be written as `NOT_VERIFIED`;
  `approval_state`, `answer_state`, `settled_by_approval` and `submission_approval_state` only as
  `PENDING`; `verified_by`, `verified_at`, `approved_by`, `approved_at`, `charter_state`,
  `budget_cents`, `api_key`, `secret`, `token_value`, `selected_for_submission` and
  `legitimacy_state` cannot be set by an agent at all.
- **Gates stay pending.** Deterministic services may open an `ApprovalRecord` on an agent's behalf,
  but only as `PENDING`; creating a gate already decided, or updating an existing one, is refused.
- **Plumbing is named, not assumed.** `LlmCall`, `ApiUsage`, `CostEntry` and a gateway-opened
  `ApprovalRecord` are exempt only inside `privilege.suspended()`, which wraps the model gateway
  call; outside that context they are denied like any other undeclared table. `AuditLog` is always
  allowed because deterministic services audit their own actions and an audit row records that
  something happened rather than widening authority.

The refusal raises `AgentScopeViolation`. `run_agent` catches it, rolls the transaction back, writes
an `agent.scope_denied` audit row (actor = the agent, `actor_kind="AGENT"`, `after` carrying table,
operation and detail) through the caller's own session and re-raises, so the attempt is visible where
the researcher already looks. `run_all` commits that audit row before recording the agent's ERROR
result and moving on, and does not swallow `RequestCancelled`: a cancellation request is a checkpoint
at the start of each agent and propagates out. The API's single-agent route maps the violation to
`403 agent_scope_denied` with `agent`, `table` and `operation` in the error envelope.

There is no tool surface to authorize. No agent module imports `subprocess`, a socket or a
filesystem opener, no external tool registry is reachable from the agent package, and
`LLMGateway.complete` has no `tools` argument; `tests/test_agent_privilege.py` re-reads the agent
package with `ast` and fails if a forbidden import or call appears. The same file exercises the
guard directly (undeclared table, other project's row, section in another project, every delete,
raising a claim to verified, deciding a gate, approving a manuscript, and the declared work that must
still pass) and end to end through `run_agent`, `run_all`, cancellation and the HTTP route.

Limits: the guard is a Python-level SQLAlchemy `before_flush` check on the agent run's session, not a
database permission system. Raw SQL that bypasses the ORM, a second session opened by code running
inside the run, or direct access to the SQLite file is outside it, and `suspended()` marks a call as
platform plumbing rather than authenticating its caller; in-process code that enters `suspended()`
could reach the platform tables. What it enforces is that an agent's own outputs and the services it
calls cannot persist authority they were not declared to hold.


### 2.4 Confidentiality and external-transfer consent (LRAI-SEC-003, REQ-050, REQ-055)

Unpublished manuscript text and confidential source material are local by default. A hosted model
call carrying either is refused unless all of these hold:

- **A global switch is on.** `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM` and
  `LRP_ALLOW_CONFIDENTIAL_SOURCE_TO_EXTERNAL_LLM` both default false; a configured provider key does
  not flip either and does not authorise a transfer on its own.
- **A destination- and category-scoped approval exists.** `confidentiality.destination()` defines the
  destination as backend + normalised base URL; `projects.find_approved` requires an APPROVED record
  whose `scope_json.destination` matches it, whose `categories` contains the data class, and whose
  `expires_at` (when present) is still in the future. `EXTERNAL_MODEL_UPLOAD` covers manuscript text;
  `SHARE_CONFIDENTIAL` covers confidential source material. Neither gate satisfies the other, and an
  approval for one base URL is not valid for another.
- **Restricted uploads keep the project in confidential-source handling.** Any `Document` with
  `is_confidential=True` or `external_upload_allowed=False` classifies generic prompts as carrying
  confidential source material; clearing is a named human action recorded in `document.meta`.

A refused transfer performs no network call, opens one PENDING approval per missing category with the
destination, category, purpose, prompt size and truthful terms (no prompt body), and writes an
`llm.upload_blocked` audit row. The approval version (`APR-<id>-R<stamp>`) identifies the decision and
is reported by the disclosure.

Before any transfer, `GET /api/v1/system/data-transfer` (and the React "External transfer disclosure"
panel) shows the destination id/host/model, each data category with its gate and switch state, the
approval state/version/scope/expiry, the purpose, and retention/training terms. For a loopback runtime
those terms say nothing leaves the machine; for a hosted endpoint they report retention and training
as unknown because this platform verifies no provider terms. The `LlmCall` ledger stores a prompt
fingerprint, never the prompt body, and the cache key includes the destination id so a changed endpoint
cannot replay cached output.

Secrets are masked across surfaces: `Settings.public_dict()` masks credential-shaped values; the log
formatter masks labelled forms, literal configured secrets and (after a pattern-order fix) whole
Bearer tokens; diagnostics, backup config snapshots and project exports are tested to contain no
secret value; the browser client stores only the actor label in `localStorage` and holds the API key
in module memory only. Limits: database/backup files rely on host filesystem protection; gateway-opened
approvals carry no automatic expiry unless set; legacy Streamlit does not render the new disclosure
panel; the browser-storage check is a source scan.

## 3. Secrets policy

- Never hardcode credentials/API keys/secrets; placeholders/env vars only.
- `.env` is not read, printed, copied or committed by the release process. Tests use temp
  configuration and dummy credentials only.
- No paid API was called in this pass; paid APIs are off by default (`paid APIs blocked` in the
  header strip).
- **Write-only credentials (LRAI-CFG-003).** The eight secret settings (`*_API_KEY`, `*_API_TOKEN`,
  `*_ACCESS_KEY`) are password inputs with no reveal control and no default. `GET /api/v1/settings`
  returns only `***configured***`, `GET /api/v1/environment-config` returns `configured`/`missing`
  and a source (`environment`/`dotenv`/`runtime`/`not_configured`), validation errors never echo a
  submitted secret, and the frontend clears the password field after save and never writes it to
  browser storage or the URL. Secrets are written only through the allowlisted
  `PUT/DELETE /api/v1/environment-config/settings/{LRP_*}` routes, which require a named human actor
  (`X-Actor` + `X-Actor-Kind: USER`) and a same-origin request. `DELETE` requires `confirm` equal to
  the variable name and removes the `.env` entry; a value still present in the process environment
  stays configured and the API says so.
- **Audited without values.** Every successful save or clear adds an `AuditLog` row
  (`config.secret_replaced` / `config.secret_cleared` for secrets, `config.setting_updated` /
  `config.setting_cleared` otherwise) with actor, actor kind, `env_name`, `operation`
  (`configure`/`replace`/`clear`), `confirmed`, `restart_required`, source, status and
  `value_recorded: false`. The request audit middleware additionally records method, path, status
  and query *key names* only; no audit row, note or log line contains a secret value.
- **Redaction at every exit.** The rotating log formatter runs every finished line, including
  exception tracebacks, through `redact_text`, which masks configured literal secret values plus
  credential-shaped patterns (`Bearer <token>`, `api_key=`/`token:`/`password=` labels, `sk-…`,
  query-string secrets). API error responses built from exception text (HTTP 4xx, `ValueError`,
  `PermissionError`, stale-version conflicts, unhandled 500s) pass through the same redactor, and
  500 responses still return no stack trace. Diagnostics exports exclude credentials and the
  `.env` file, backup `config.redacted.json` uses `Settings.public_dict()`, and project export
  bundles omit `.env`, credentials and prompt/manuscript bodies. Configuration writes never echo
  the value they wrote.
- **Host storage.** `EnvironmentConfigManager` writes `.env` through an atomic same-directory
  temp file + replace, refuses symlink/reparse-point paths, serialises writers with a cross-process
  lock file, and preserves the existing file's permissions: it copies the file's Windows DACL to
  the replacement (or applies `0600` on POSIX). The `.env` file is *plaintext at rest*; protection
  is the host account's filesystem permissions. There is no OS keychain/DPAPI integration, and a
  newly created `.env` inherits the project directory's ACL until an operator tightens it. Any
  process or user who can read the project account's files (or the live process environment, or a
  copied backup of the directory) can read the stored credentials; see residual risks.

## 4. Supply chain and licensing

- PyMuPDF (AGPL) removed from default dependencies; `agpl-pdf` extra only after a human licence
  decision. `pdf_export.write_pdf` raises a clear error without it.
- Streamlit/pyarrow removed from default dependencies (`legacy-ui` extra); deprecated legacy
  dashboard is not reachable from a default install.
- `lxml>=6.1,<7.0` pinned range; Python dependencies declared in `pyproject.toml`.
- Desktop executable is unsigned — documented; signing is a release task.

## 5. Data safety

- Additive migrations only; `assert_additive` guards destructive SQL.
- No destructive live-DB action performed; screenshots ran on a disposable temp DB.
- Backup/export-import exist under `ops/`; export/import tests confirm paid approvals reset.
- Stale outputs are marked, not deleted; refused artifacts are recorded, not exported.

## 6. Residual risks and limitations

- Loopback single-user model: a shared Windows account is a shared trust domain.
- Stored credentials (`.env` keys, API access key) are protected by host account filesystem
  permissions only — plaintext at rest, no OS keychain/DPAPI, and a new `.env` inherits the project
  directory ACL until tightened. A copy of the directory or a process running as the same user can
  read them; redaction covers the product's own API/log/diagnostic/export surfaces, not arbitrary
  host captures or third-party crash reporters.
- The optional API-key mode protects remote exposure at a coarse level; it is not a multi-tenant
  RBAC system.
- Containment (§2.2) lowers the chance that retrieved text changes a reply; it does not eliminate it,
  because it is a prompt-shape defence against a probabilistic reader. What eliminates the consequence is
  that a changed reply still cannot approve a gate, verify a finding, call a tool or move money. LLM
  output still requires human review, and the release process treats it that way.
- Detection patterns are a named list, not a classifier. Novel phrasing that is instruction-shaped can pass
  unreported; the recorded detections are for visibility, and no control depends on them firing.
- The agent least-privilege guard (§2.3) is a SQLAlchemy `before_flush` listener on the agent run's
  session. It refuses undeclared tables, deletes, cross-project rows and protected fields at the ORM
  boundary; raw SQL, a second session opened inside the run, or host-level access to the database
  file is outside it, and `suspended()` marks platform plumbing rather than authenticating the
  caller. Authority that matters (gates, verification, budgets) is still pinned by the service and
  human-actor layers, so the guard closes the accidental-write gap rather than replacing them.
- Live third-party endpoints were not exercised in this pass; gateway protections are covered by
  offline tests.
- Mobile/native-shell hardening (WebView2 profile) is limited to the bundled desktop launcher.
- The DNS pin is held per thread and per call (`threading.local`), which is why the pin and the
  request are set inside the same function; a future caller that validated on one thread and
  connected on another would silently lose the pin.
- Confidentiality controls (§2.4) govern data leaving through the product's model gateway, logs,
  diagnostics, backups, exports and browser storage; they do not encrypt the SQLite file or backups on
  disk, and a provider's retention/training terms are reported as unknown rather than verified.
  Gateway-opened approvals carry no automatic expiry timestamp unless a human/policy sets one.
- The local-service exception trusts that this machine is the machine the operator meant. The guard
  decides where *the product's* requests may go; it does not defend against someone who already
  controls this host's resolvers or whatever is listening on its loopback ports.

## 7. Security, privacy and source-rights test programme (LRAI-TST-007)

- **Ingress and parser abuse.** Existing adversarial suites cover SSRF/DNS rebinding/redirects and
  body bounds (`tests/test_ssrf_guard.py`, 34 tests), upload traversal/type mismatch/oversize/
  zip-bomb-style DOCX/encrypted or corrupt PDFs (`tests/test_extraction.py`), and the egress and
  upload guards in `scripts/check_prompt_isolation.py` and architecture checks. XML parsing for
  arXiv and CFP feeds now uses `defusedxml` (declared in `requirements.txt` and `pyproject.toml`);
  the arXiv type import keeps a justified `# nosec B405` because only `Element`/`ParseError` are
  imported and parsing goes through `defusedxml.ElementTree.fromstring`.
- **Prompt injection across channels.** `tests/test_prompt_isolation.py` now exercises PDF,
  judgment/excerpt text, webpage HTML, email-like text and JSON-encoded external-tool results. The
  scanner (`llm/prompts/isolation.py`) also scans a decoded escape variant (`\uXXXX`, `\n`, `\r`,
  `\t`) so JSON-escaped tool payloads still trigger `OVERRIDE_INSTRUCTION`,
  `TOOL_USE_REQUEST`, `FABRICATED_APPROVAL` and `SECRET_EXFILTRATION` findings; contamination stays
  inside the contained source block and imitated end markers are defanged.
- **Cross-project, actor, consent, secret surfaces.** `tests/test_project_scope.py`,
  `tests/test_agent_privilege.py`, `tests/test_confidentiality.py`, the gate authority suites and
  `tests/test_ops.py` cover cross-project row access, unauthorised/machine actors, stale or
  destination-changed consent, settings/secret non-echo, log redaction and diagnostic/backup/export
  redaction.
- **Source rights.** See `10_RIGHTS_SARRE_REPORT.md` §9 and `tests/test_rights_lifecycle.py` for
  the six-dimension lifecycle enforcement, UNKNOWN fail-closed behaviour and post-index/post-draft
  invalidation.
- **Scan results and remediation (2026-12-20).** `pip-audit -r requirements.txt` reported no known
  vulnerabilities; `npm audit --omit=dev` reported 0 vulnerabilities; `ruff check src tests` is
  clean. Bandit over `src` dropped from 79 findings (5 HIGH, 17 MEDIUM, 57 LOW) to 55 LOW and 0
  HIGH/MEDIUM after: `hashlib.sha1(..., usedforsecurity=False)` for stable non-security IDs;
  defusedxml for XML parsing; justified `# nosec` on classification sets containing `"0.0.0.0"`,
  the provider HTTP requests that already pass a timeout on the continuation line, and internal
  SQL fragments/DDL with bound parameters. Remaining LOW findings are triaged as false-positive or
  accepted-low: B110/B112 broad except/pass or continue (33+3, best-effort cleanup/parsing paths and
  UI guards), B101 asserts (7, internal invariants), B105 hardcoded "token" names (6, label/variable
  strings, not secrets), B404/B603 subprocess imports/calls (4, fixed internal CLI/isolated-worker
  commands), B406 `xml.sax.saxutils.escape` (1, output escaping, not parsing), B311 `random` (1,
  retry jitter, not cryptographic). Ruff `--select S` has 65 advisory findings across the same
  categories (S110 33, S608 11 internal SQL fragments with bound parameters, S101 7, S105 6,
  S112 3, S603 2, S104 2, S311 1). None is a critical/high release blocker; this triage is a
  review record, not proof that the code is free of security defects.
