# Final security and data report

Audit date: 2026-12-12. Scope: the local Windows deployment described in
`WINDOWS_QUICK_START.md`. This report states only what was verified on this workstation;
the detailed evidence trail is in `SECURITY_HARDENING_REPORT.md`, `SECURITY.md` §10 and
`tests/test_ops.py`.

## 1. Secrets

| Check | Result | Evidence |
|---|---|---|
| No hardcoded credentials in source | Pass | grep for `sk-`, `AIza`, literal `api_key=` returns only the redaction regex in `ops/logsetup.py` and a docstring in `llm/gateway.py`. |
| Credentials come from environment | Pass | `config.Settings` uses `LRP_`-prefixed env/`.env`; every provider key defaults to `""`. |
| `.env` excluded from version control | Pass | `.gitignore` lines 1–5 ignore `.env`, `.env.local`, `*.env`; `.env.example` is the only tracked template. |
| Keys never printed | Pass | `ops/logsetup.py` redacts `sk-…`, bearer tokens and query keys; `deps.redact` covers API responses. |
| Provider absence handled honestly | Pass | A missing key yields a recorded provider-unavailable result, not a silent fallback or a guessed answer. |

`LRP_RESEARCHER_EMAIL` is blank on this machine. It is an identity field for provider
courtesy, not a secret, and the run records that providers were used without it.

## 2. Spend controls

- `LRP_ALLOW_PAID_APIS=false`, `LRP_MAX_SINGLE_PAID_CALL_INR=0`,
  `LRP_REQUIRE_APPROVAL_FOR_ANY_PAID_CALL=true` in the live `.env`.
- Project ceiling INR 200; pilot spend INR 0.00.
- `MAKE_PAYMENT` is a human gate; no code path pays a publisher.
- Tests assert refusal of chargeable calls (`tests/test_costs.py`).

## 3. Approval boundaries

- Gates are `ApprovalRecord` rows; only a named `USER` actor can decide them.
- The scheduler and all automated steps run as `SYSTEM` and cannot approve, verify, pay,
  submit, or sign.
- Destructive operations require a literal confirmation: `RESTORE`, `RECONCILE`,
  `CLEAN CACHE`, `IMPORT`.
- Manuscript finalisation, journal selection, submission and payment are separate gates.

## 4. Manuscript confidentiality

- Local AI is the default inference path; `.env` selects `ollama` at `127.0.0.1:11434`.
- No manuscript body is sent to an external model: `services/documents.clear_for_external_upload`
  and the S30 privacy step check the outbound path.
- Application logs exclude manuscript bodies (`GET /ops/logs` states this and
  `ops/logsetup.py` implements it).
- Uploaded documents are confidential by default (`external_upload_allowed=false`).

## 5. Network exposure

- The launcher binds `127.0.0.1` only; opening to a network would require an API key and is
  not a launcher switch.
- CORS is empty by default; when configured it sets `allow_credentials=false` and an explicit
  origin list.
- `HttpGateway` controls every outbound request: scheme allow-list, robots.txt, per-provider
  throttle, budget gate, response size cap and audit rows.
- Uploads pass `extraction.safe_files.validate_upload`; rejected bytes never reach disk.

## 6. Backups and recovery

- Backups use the SQLite online backup API, are verified by opening the copy and counting
  tables, and are never overwritten on failure.
- Restore writes a safety backup first and requires a named human plus `confirm="RESTORE"`.
- `GET /ops/recovery` lists interrupted runs; reconciliation is human-only.

## 7. Dependencies

- Python 3.11 runtime, pinned ranges in `requirements.txt`/`pyproject.toml`.
- `lxml` floor raised to `>=6.1` after PYSEC-2026-87/CVE-2026-41066; installed 6.2.1.
- No cloud SDK, OCR engine or paid-API client is a dependency.
- Frontend build is local (Vite); no CDN is used at runtime.

## 8. Residual risks (accepted for a local single-user tool)

1. There is no login layer; anyone with access to the Windows account can use the app. The
   threat model is a single trusted operator on a local machine.
2. SQLite is not encrypted at rest. Use Windows BitLocker/EFS if the disk is shared.
3. Imported third-party metadata is untrusted input; it is stored as `NOT_VERIFIED` and
   never promoted to verified by a machine.
4. Provider availability and content are outside this project's control (see
   `KNOWN_LIMITATIONS.md`).

## 9. Verdict

The no-hardcoded-credentials rule is satisfied: no API key, token or password is present in
source, scripts, tests, documentation or the frontend bundle; configuration is read from
`LRP_*` environment variables or `.env`. Security boundaries are enforced in code, not only
documented.
