# API conventions — `/api/v1`

**Charter reference:** `TASK-LRAI-ENG-002-03` (define consistent request/response, pagination, filtering, status
and error-code conventions without breaking existing clients unnecessarily), inside `LRAI-ENG-002` (canonical API
contracts and server-side domain enforcement).

**What this document is.** The rules a *new* route must follow, and an honest record of where the existing 304
operations already follow them. Numbers below were measured over `src/legalresearch/api` on 2026-12-17
and recounted on 2026-12-18 after the closest-work route, not
estimated. Sections marked **normative** are enforceable review rules; sections marked **descriptive** record
current behaviour so a client can rely on it, and **debt** marks places where the code and the rule disagree.

The single organising principle: **the response shape is part of the product's honesty.** This platform refuses
things — submissions, payments, machine signatures, unverified citations — and a refusal that arrives as a stack
trace, or as a 200 with the bad news buried in a string, is a refusal a client cannot act on.

---

## 1. The success envelope — descriptive, with two normative additions

Every JSON body is an object. No endpoint returns a bare list at the top level.

```json
{ "status": "ok", "project": "LEX-014", "count": 7, "claims": [ /* rows */ ] }
```

| Key | Rule |
|---|---|
| `status` | Present on every success body. It states what the call *did*: `ok`, `created`, `recorded`, `decided`, `scored`, `refused`… A new route picks the verb that matches its effect and reuses it in tests and docs. |
| the resource | The created or updated row appears under its own singular key (`project`, `approval`, `claim`), serialised by the route module's `*_row()` helper so field names are stable. |
| `count` | Present on list bodies: **the number of rows in this response**, not the number in the table. Used by 65 routes. |
| `note` / `guarantee` | Carries the product limit in the payload rather than only in prose docs — e.g. an approval says approving "does not submit, upload or email the manuscript anywhere". |
| `policy` | Routes that guard a product guarantee return the guard alongside the answer, so a UI can display the rule it is subject to without hard-coding it. |

**Normative:** a field that means "this did not happen" must not be expressed by absence. Write it: `"changed":
false`, `"moved": false`, `"truncated": true`.

**Normative:** machine-derived text stays labelled as machine-derived in the row that carries it
(`machine_derived`, `created_by`, `provenance`, `verification_status`). The frontend may render that label, never
invent it.

## 2. The error envelope — normative, and already universal

One shape for every failure, produced by `api/deps.py:error_state` / `deps.refuse` and by the global handlers in
`api/app.py`:

```json
{ "error": {
    "code": "stale_version",
    "message": "approval 41 is APPROVED, not PENDING",
    "kind": "conflict",
    "request_id": "7d9d643740454b5d",
    "expected_state": "PENDING",
    "current_state": "APPROVED"
} }
```

* **`code`** — stable, machine-readable, the field a client branches on. 88 distinct codes exist today; the codes
  that carry product meaning are listed in §4.
* **`message`** — for the researcher, in plain language, naming the value it rejected. Never a stack trace.
* **`kind`** — the category: `request_error` (default), `policy_refusal`, `validation`, `validation_error`,
  `conflict`, `http_error`. A client that only wants to know "is this my fault, a policy, or the platform's" reads
  `kind`.
* **`request_id`** — always populated. The request middleware sets it and `deps.error_state` falls back to a
  `ContextVar`, so a refusal that never threaded `request` through (133 of the 166 refusal sites predate that
  argument) is still traceable to its `AuditLog` row and log line.
* extras — `fields[]` for anything a caller can correct in a form, `allowed[]` for a closed vocabulary,
  `control` for a named product guard, `expected_state`/`current_state` for a lost version race.

`deps.refuse(...)` **returns** a `JSONResponse`; handlers `return` it rather than raising, so a partial change in
the same session is never committed by a route that just refused.

### `deps.RejectedValue` — the one vocabulary rejection

`deps.coerce_or_400(value, Enum, field)` accepts a value case- and separator-insensitively against both an enum's
value and its name, and otherwise raises `RejectedValue(ValueError)`. The global handler turns that into

```
400 · code "invalid_value" · kind "validation"
fields: [{ location: ["body","gate"], field: "gate", value: "MAKE_COFFEE", allowed: [ …the whole vocabulary… ] }]
```

**Normative:** anything that rejects a member of a closed set (a stage, a gate, a status, a verification state)
goes through `coerce_or_400`, and a service-level rejection uses `RejectedValue` — not a hand-written message, and
not `HTTPException(400)`. Before this existed, such a caller got `code: "request_error"`, which told a client
nothing it could render. `request_error` remains only as the fallback for an `HTTPException` whose status has no
mapped code.

## 3. Status codes — normative

Measured across `deps.refuse` call sites: `400` × 50, `403` × 42, `409` × 30, `404` × 27, `422` × 11, `500` × 4,
`502` × 2, `413` × 1, `415` × 1. `422` is emitted by one handler (request validation), not by a route.

| Status | Meaning here | Representative codes |
|---|---|---|
| `400` | The request did not identify a valid action: a value outside a vocabulary, a missing confirmation, a malformed body. | `invalid_value`, `decision_must_be_final`, `confirm_code_mismatch`, `note_required` |
| `403` | The action is known and the request is well-formed, but **this signer** may not take it. | `human_actor_required`, `refused_by_policy`, `verification_denied` |
| `404` | Not in this project. Scope is part of identity here: a row owned by another project does not exist for this address. | `not_found`, `journal_not_in_project` |
| `409` | The request was valid when it was read and is no longer valid now, **or** the product refuses the act at any time. | `stale_version`, `submission_refused`, `payment_refused`, `source_project_mismatch` |
| `413` / `415` | Upload too large / unsupported type. | |
| `422` | Pydantic rejected the body before the handler ran. Carries `fields[]` with the same location/field/msg shape as `invalid_value`. | `invalid_request` |
| `502` | A provider failed. Carries what was attempted; never a key. | |
| `500` | Unexpected. `code: "internal_error"` plus a `request_id`; the traceback goes to the log, not the client. | |

### Two drifts this document records rather than hides

1. **A missing child addressed by id answers `404`; a missing child addressed by code answers `400`.**
   Routes that resolve a numeric child id themselves (`api/routes/questions.py:245`, `journals.py:687`,
   `cfp.py:198`, `legal.py:318`) call `deps.row_or_404` and answer 404. Routes that pass the code into a service
   which resolves it through a scoped getter (`planning/protocol.py:467`, `planning/topics.py:612`) surface the
   service's `ValueError` and answer `400 invalid_value`. `tests/test_planning_api.py:568` pins the 400 for the
   protocol editor as a deliberate contract, so it is **not** silently changed here. New code follows the 404
   rule: *not found in this project* is a scope answer, not a bad value. Closing the gap needs a service-level
   not-found exception and a charter-approved test update, tracked as debt in §8. The task-manifest routes
   follow the 404 rule: `api/routes/tasks.py:48 _NOT_FOUND` names the four service
   refusals that mean *not here* (`gate_missing`, `no_manifest_run`, `task_not_in_manifest`,
   `task_not_planned`) and maps them to 404, while every other refusal stays a 409 or 400 about state.
2. **`response_model=` is declared on 0 of 322 operations.** Return annotations are `dict`, so the generated
   OpenAPI documents the paths and the error schema but not the row shape. The row shape is documented by
   `frontend/src/api/types.ts` (which the routes' tests pin) and by the contract tests in §7. New consequential
   writes declare a Pydantic response model; retrofitting the existing 322 is not scheduled.

## 4. Codes that carry product meaning

These are the refusal codes a client should special-case on, because each one is a charter guarantee:

| Code | The guarantee it enforces |
|---|---|
| `human_actor_required` | Verification, approval and deletion need a named person (`REQ-039`). |
| `submission_refused` / `payment_refused` / `editor_contact_refused` | No endpoint submits, uploads to a portal, emails or pays — even when the gate is approved. |
| `paid_api_disabled` / `budget_exceeded` | Paid APIs are off by default and a chargeable call names the control it hit. |
| `stale_version` | Someone else's write landed first; your decision was not applied and is not quietly kept. |
| `journal_not_in_project` / `source_project_mismatch` | A project's address is not a way into another project's rows. |
| `confirm_code_mismatch` | A deletion needs the row's own code, so the click says what it deletes. |
| `originality_certificate_unavailable` | There is no originality certificate; the answer is a bounded assessment with its coverage gaps. |

`GET /meta/guarantees` (`deps.product_guarantees`) returns the same contract in the API's own words so a client can
display it verbatim instead of paraphrasing it.

## 5. Soft failure is banned inside a 200 — normative

A 200 means the request was carried out as described, **with one documented exception**: an idempotent replay of a
write that a *different* caller already settled. That case answers 200 with `changed: false` and the decision that
is on the record, because a retrying client must not see an error for a request whose effect exists
(`api/routes/approvals.py:245`, proven by `tests/test_gate_concurrency.py:186`). Everything a caller would want to
know about goes in fields, never in the HTTP status:

```json
{ "status": "ok", "changed": false, "decision": "APPROVED", "decided_by": "Meera Krishnan" }
```

`decided_by` is the name **on the record**, not the name that asked. Anything that genuinely failed — a provider
that did not answer, a claim a rule refused — is a 4xx/5xx with a code. A route may not return 200 plus
`{"error": …}`.

## 6. Pagination and filtering — normative for new routes, descriptive today

Measured: `limit: int = Query(...)` on 41 routes, `offset` on 1, `total` on 2, `count` on 65, cursor support on 0.

* **Filtering is query parameters with product-meaningful names** (`unresolved_only`, `jurisdiction`, `q`), each
  with a `Query(...)` bound. A filter never silently narrows to nothing: an empty list plus `count: 0` is the
  answer, and offline/blocked collection says so with `network_state`'s reason instead of returning an empty list
  that looks like "nothing published".
* **`limit` is required on every list route** and bounded with `ge`/`le`. Existing bounds are per-route and
  reasonable (typically 1–500).
* **New large-list routes add `offset`** and return `count`, `limit`, `offset` and `truncated`.
* **`total` stays absent unless the route can give it cheaply.** A `COUNT(*)` that a researcher does not need is a
  second query on every page; `truncated: true` answers the question they actually ask ("is there more?").
* No `page_size`/`page` naming, no cursor yet. If a route needs one, the response should carry `next_cursor` and
  the route should be the only place that knows how it is formed.
* **Ordering is explicit.** A list route states its order in its docstring and its `ORDER BY`; workbench tables
  depend on it, since row order is how a researcher reads priority.

## 7. Actor identity, scope and version preconditions — normative, server-side

The frontend is never the source of truth for actor identity, score, rights, budget or approval
(`LRAI-ENG-002` guardrail). What the backend does with what a client claims:

* **Declared, never invented.** `X-Actor` supplies the name, `X-Actor-Kind` the claim. `deps.actor_identity`
  downgrades three claims regardless of the header: an unnamed caller, a machine-shaped name (`agent-7`,
  `s07-discovery`, `pipeline`), and a kind outside `USER|AGENT|SYSTEM`. The resulting kind is what lands in the
  audit row. Proven by `tests/test_gate_adversarial.py`.
* **Project scope.** `/projects/{ident}/…` resolves the project first (unknown code → 404 before any child
  lookup) and every child row is resolved *inside* it. Proven route-by-route by `tests/test_project_scope.py`,
  including the case that matters: a refused cross-project request writes nothing and changes no count.
* **Version preconditions.** A row that can be decided or moved exposes its version as two fields —
  `state_version`/`stage_version`/`verification_version` and a quoted `etag` — and accepts the precondition it
  names in either spelling: the body field (`expected_state`, `expected_stage`, `expected_status`,
  `expected_verdict`) or the `If-Match` header, both read through `deps.version_precondition` → `deps.if_match`.
  A blank body value and `If-Match: *` (quoted or bare) both mean "no precondition", which keeps every old client
  working while the screen that reads the row can name what it saw. A precondition that no longer holds answers
  `409 stale_version` with `expected_state` and `current_state`; a lost race between two writers answers the same
  way even when neither named a version, because the service claims the row with a conditional write
  (`services/versioning.py`).
* **Which writes are versioned, and in what order they refuse.** The approval gate, the project stage, claim
  verification, library-source verification and the journal legitimacy verdict — the writes where the value being
  overwritten is a person's judgement rather than a editable string. Their order is not arbitrary: payload
  syntax (400) → human-only signer (403) → version (409) → write. Answering 409 for a machine that guessed a
  version would publish ledger state to the caller that failed the policy check, so `deps.human_signature` is
  consulted *before* `versioning.check_state` on the human-only routes.
* **A precondition names the past, so its vocabulary is wider than the write's.** `journals.PRECONDITION_STATES`
  is the recordable verdicts plus the row's live `legitimacy_state` plus `UNCHECKED` (the column default), and the
  status fields go through their own enum. `expected_verdict: "DISCOVERED"` on a row that has since become
  `REJECTED` is a stale write (409), not a syntax error — rejecting the spelling of a honestly-remembered earlier
  state would turn concurrency protection into a 400 the client cannot act on.
* **Refusal order for actors.** `deps.human_signature` never raises, so a route that requires `USER` checks
  `actor_kind != "USER"` itself and returns `403 human_actor_required` naming the control
  (e.g. `evidence.ledger HUMAN_ONLY_STATUSES`). Carried today by `tests/test_decision_preconditions.py`.
* **Invalid transitions.** The target must be one of the documented values (400 with the vocabulary), and a move
  that passes over work says so: `POST /projects/{ident}/stage` returns `move` ∈ `stay|advance|skip_forward|
  revisit`, `moved`, and `skipped_stages`, and writes the same into its audit row. Direction is *described*, not
  forbidden — research legitimately goes backwards, and a single later step against an existing corpus legitimately
  jumps forwards. Proven by `tests/test_stage_transitions.py`.

### Contract tests, by obligation

| Obligation from `TASK-LRAI-ENG-002-06` | Where it is proven |
|---|---|
| success | `tests/test_api_areas.py`, `tests/test_planning_api.py` |
| invalid (vocabulary, body, validation) | `tests/test_stage_transitions.py:228`, `tests/test_gate_adversarial.py:146`, `tests/test_api_areas.py:196` |
| unauthorised (machine signer, missing human, policy) | `tests/test_gate_adversarial.py`, `tests/test_project_scope.py`, `tests/test_decision_preconditions.py` (an `AGENT` signer is refused *before* the version is checked, so a bot cannot enumerate ledger state through 409s) |
| stale (precondition mismatch, lost race) | `tests/test_gate_concurrency.py`, `tests/test_stage_transitions.py:161`, `tests/test_decision_preconditions.py`, `tests/test_project_scope.py` (no-write assertion) |
| retry / idempotent replay | `tests/test_gate_concurrency.py:186`, `tests/test_gate_adversarial.py` (gate re-request reuses the row), `tests/test_decision_preconditions.py` (a replayed sign-off answers 409, so a double-click cannot silently re-sign) |
| frontend names the version it read | `frontend/src/tabs/StagePrecondition.test.tsx`, `frontend/src/tabs/DecisionPrecondition.test.tsx`, `frontend/src/tabs/ConfirmCodeDelete.test.tsx` |

## 8. Known drift, with the reason each one is still open

Recorded rather than fixed in this pass, so the next reader inherits the measurement instead of redoing it:

| Drift | Where | Why it is open |
|---|---|---|
| `400 invalid_value` for a missing child-by-code | `planning/protocol.py:467`, `planning/topics.py:612` | A pinned test makes the 400 the contract for that route (§3.1). Needs a service-level not-found type plus a charter-approved test change. |
| 0 `response_model=` declarations | all routes | Typing 322 operations is a work package of its own; the row shapes are pinned by tests and mirrored in `frontend/src/api/types.ts`. |
| No `Idempotency-Key` request header | anywhere under `src/legalresearch/api/` | Repeat-suppression is carried by natural keys and state claims instead: `RunQueue.idempotency_key` (+ the partial unique index that keeps one active row per key), `ResearchTask.idempotency_key`, and `services/versioning.claim_state` for the decided writes. A request-level replay cache would need a table, and the live database is not migrated without approval. The consequence for a client: retrying a *successful* consequential POST is safe only where the route is naturally idempotent, so the versioned writes above answer 409 on replay rather than duplicating a decision. |
| `offset` on 1 route, `total` on 2 | list routes | The convention is stated in §6; migrating existing lists changes their response bodies, which the "without breaking existing clients" clause forbids doing casually. |
| The client invents an actor fallback (`actor.name \|\| "workspace"`) | `frontend/src/tabs/ProjectSettingsTab.tsx:206` | The server's classification is what governs, and a name shaped like a machine's stays `AGENT` — but the fallback should be absent, letting the backend record an unnamed caller. |
| Budget default 200 duplicated client-side | `frontend/src/tabs/ProjectSettingsTab.tsx` | The authoritative default is `Settings.default_project_budget_inr`, exposed at `/settings`; the field should start blank. |
| Protocol edit forks on any readable code | `planning/protocol.py:453` | Deliberate: a researcher correcting an older version must be able to, and `tests/test_planning_api.py:458` pins it. Documented here so the fork is not mistaken for a bug. |
| 35 backend routes with no client caller; 42 client helpers with no route test | inventory in `docs/charter/` | Tracked under `LRAI-ENG-002` TASK-01/02; removing either surface is a product decision, not a convention change. |

## 9. Adding a route — the checklist a reviewer can use

1. Path under `/projects/{ident}/…` if the row belongs to a project; resolve the project through
   `deps.get_project`, then the child **inside** it.
2. Body is a Pydantic model with `model_config = ConfigDict(extra="forbid")`, so a misspelled field is a 422
   rather than an ignored key.
3. Actor through `deps.actor_identity` / `deps.human_signature` **with the `Request`**, so the header claim is
   read; the service re-checks the kind.
4. Closed vocabularies through `deps.coerce_or_400`; no local `if value not in …: raise HTTPException(400, f"…")`.
5. If two people can act at once: expose `*_version` + `etag`, accept `expected_*` **and** `If-Match` through
   `deps.version_precondition`, claim the write through `services/versioning`, and answer `409 stale_version` on
   loss. Refuse in this order: syntax (400) → human-only signer (403) → version (409) → write.
6. Refusals return `deps.refuse(status, code, message, …)` — a code from §4 where one fits, a new snake_case code
   otherwise, never a raised generic exception for a policy decision.
7. `deps.stamp_project(request, project.id)` on any route that touches a project, so the audit row is scoped.
8. Write the contract into a test in the same change: one success, one invalid, one unauthorised, one stale where
   it applies, and the assertion that a refused write changed nothing.
