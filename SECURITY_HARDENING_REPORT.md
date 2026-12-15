# Security Hardening Report

LexResearch AI 1.3.0 — local-first Windows deployment.
Assessment date: 2026-12-12. This is a code-and-runtime assessment of the shipped application, not
an external penetration test or a certification.

## 1. Deployment posture

- The launcher binds the single server process to `127.0.0.1:8030`. Live check: the listening
  socket was `127.0.0.1:8030`, not `0.0.0.0`.
- There is no cloud component, no telemetry and no outbound request unless a provider is enabled
  and the request is allowed by the network gates.
- Paid APIs are off (`LRP_ALLOW_PAID_APIS=false`), the paid budget is INR 0, and any chargeable
  call requires a project-level human approval. The running UI reported **paid APIs blocked**.
- The application does not submit manuscripts, contact editors or pay fees. The submission route
  returns `409 submission_not_automated`.

## 2. Authentication and authorization

- The API has no user login. It is a single-workstation tool, and every decision that matters
  requires a **named human actor** (`actor_kind = USER`) plus, for destructive actions, a literal
  confirmation string.
- An optional API key is available: `LRP_API_REQUIRE_KEY=true` and `LRP_API_ACCESS_KEY=<long
  random value>`. The key is compared in constant time and is never echoed in a response, audit
  row or log. It was **not required** in this local UAT because the socket is loopback-only.
- Actor identity is self-declared in the request body. This is an audit attribution mechanism,
  not authentication. If several Windows accounts share one machine and the API port, enable the
  API key and use separate Windows accounts.
- Machine-shaped actors are refused human-only actions: approvals, verification, payment,
  restore, reconcile, cache cleanup, project import and deletion.

**Residual risk:** anyone who can reach the loopback port can act as any named human. Do not
expose port 8030 to a LAN, VPN or the internet without putting an authenticated reverse proxy in
front of it. The launcher deliberately has no switch to bind a public interface.

## 3. Network and browser controls

- **CORS:** disabled by default. `LRP_API_CORS_ORIGINS` is an explicit allowlist. A request with
  `Origin: https://evil.example` returned no `Access-Control-Allow-Origin`.
- Credentials are never allowed cross-origin.
- The React client is served from the same origin as `/api/v1`; it reads an API key into memory
  only and never writes it to disk.
- **CSRF:** the API uses no cookie session, and cross-origin browser writes are blocked by CORS.
  State changes carry a JSON body with an actor and, where required, a confirmation string.
- **SSRF:** providers use fixed, documented base URLs and an HTTP gateway with timeout, retry,
  cache, robots.txt and request caps. User-supplied URLs are not fetched by an unrestricted
  server-side proxy. Provider links are treated as untrusted data.
- **Uploads:** extension allowlist plus magic-byte checks, ZIP/DOCX bomb limits, size cap and
  filename confinement. A `.pdf` payload that is not `%PDF` is rejected. Uploaded files are never
  executed.
- **Path traversal:** backup verification was tightened so an API caller cannot verify or restore
  an absolute path outside `LRP_BACKUP_DIR`. Live probes with `..\..\outside` and
  `C:\Windows\win.ini` both returned `409`; regression tests assert this. Export bundles, backup
  names and restore targets are confined to their configured directories.
- **Local binding and ports:** one process serves API and client; there is no second public
  listener.

## 4. Database and injection

- All application SQL goes through SQLAlchemy ORM or bound parameters. No route concatenates user
  input into SQL.
- SQLite runs in WAL mode with `PRAGMA foreign_keys=ON`; the application never uses destructive
  migrations, `DROP`, `TRUNCATE` or re-typing statements. Migration statements are checked against
  an allowlist before execution.
- The request audit middleware originally opened a second SQLite writer next to the route
  session, which could wait on a write lock. It now writes inside the request session using a
  savepoint; the fallback path uses a short `busy_timeout`. A regression test proves the audit
  row is committed with the request.
- Foreign-key and integrity checks are available read-only from Operations and the API. UAT
  reported `quick_check ok`, `integrity_check ok`, `foreign_key_violations 0`.

## 5. XSS, content and files

- React renders API data as text; there is no user-controlled `dangerouslySetInnerHTML` in the
  workbench.
- Manuscript and source text is never treated as HTML in exports; DOCX generation writes runs,
  Markdown is returned as text, and the CSV writer quotes fields.
- Citation, quote and authority output preserves provenance and verification state; machine
  inference is labelled and cannot silently become `VERIFIED`.
- Logs and diagnostic reports redact credential-shaped keys, authorization headers, cookies and
  manuscript text. The diagnostic export is built from a fixed schema and contains no log bodies.

## 6. Secrets

- No credentials, API keys or tokens are hardcoded. Configuration is read from `LRP_*` variables
  and `.env`; `.env.example` contains only placeholders.
- `.env` is excluded from project exports and backups; backup manifests contain a redacted
  configuration snapshot.
- Provider keys, when present, are not returned by `/providers` or diagnostics — only configured
  presence is shown.

## 7. Prompt injection and untrusted model output

- Retrieved text is passed to models as untrusted data, never as instructions.
- Model output is parsed against schema; unresolved citations, missing provisions and malformed
  JSON are reported as failures, not repaired by invention.
- A model cannot approve a gate, verify a claim, mark its own output human-verified, or spend
  money.
- For local Ollama, inference stays on the workstation. Remote OpenAI-compatible endpoints are
  off by default and require explicit `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true`; the
  default is false.

## 8. Dependency vulnerabilities

- **Python:** `pip-audit -r requirements.txt` → **No known vulnerabilities found**.
  A previous `lxml 5.4.0` finding (PYSEC-2026-87 / CVE-2026-41066) was fixed by raising the floor
  to `lxml>=6.1,<7.0`; installed version 6.2.1.
- **Frontend:** `npm audit --omit=dev` → **0 vulnerabilities**.
- Regular review is still required: a clean audit is a point-in-time result.

## 9. Security tests performed

| Test | Result |
|---|---|
| Loopback bind | `127.0.0.1:8030` |
| CORS preflight/hostile Origin | no `Access-Control-Allow-Origin` |
| Backup verify absolute path | `409` |
| Backup verify encoded traversal | `409` |
| Machine actor on human-only action | refused by service and API tests |
| Missing `RESTORE`/`IMPORT`/`CLEAN CACHE`/`RECONCILE` | `409 confirmation_required` |
| Upload magic-byte mismatch | rejected by tests |
| API key optional local default | reported **not needed** in UI |
| Audit commit regression | `tests/test_ops.py` |
| Full test suite | see `RELEASE_NOTES.md` |

## 10. Residual risks and operator actions

1. **No login.** Use a dedicated Windows account; enable `LRP_API_REQUIRE_KEY` if another local
   process or user can reach the port.
2. **Self-declared actor names.** Attribution is only as good as the workstation's access control.
3. **Local model trust.** The model runs on this machine but its output remains unverified until a
   named human reviews it.
4. **External providers.** Enabling a provider sends search terms (and any supplied identifiers)
   to that provider. Do not send unpublished manuscript text to a remote model without explicit
   authorization.
5. **No public deployment support.** Do not port-forward 8030. A public deployment would need
   authentication, TLS, request throttling and a separate security review.

## 11. Boundary confirmation

The application still does not automatically submit a paper, contact a journal, pay a fee, mark a
machine claim as human-verified, or issue an absolute originality certificate. These are code
paths and tests, not slogans.
