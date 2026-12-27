# API / OpenAPI report

Generated from `create_app().openapi()` on 2026-12-17 with `PYTHONPATH=src`, counted exactly the
way `tests/test_truthful_claims.py` pins it, recomputed on 2026-12-18 after the closest-work
route was added, again on 2026-12-24 after the venue-assessment history route was
added for LRAI-JRN-003, and again on 2026-12-27 after the fourteen task-manifest routes landed. The
headline numbers and the segment table below are from that last run; the route-by-route tables
further down still describe the 2026-12-18 surface they were written for.

## Headline numbers

| Measure | Value |
|---|---|
| `/api/v1` paths with at least one verb | **286** |
| Operations (GET/POST/PUT/PATCH/DELETE) | **322** |
| Docs URL | `/api/v1/docs` |
| Base prefix | `/api/v1` (constant `API_PREFIX`) |
| README pin | "322 operations over 286 paths" (asserted by `test_readme_counts_are_pinned_to_the_code`; 310/274 before the six task-manifest reads and six commands (`tasks/board`, `tasks/{code}`, `tasks/blocked`, `tasks/workers`, `tasks/artifacts`, `tasks/events`, `tasks/manifest/validate`, `tasks/run`, `tasks/resume`, `tasks/{code}/retry`, `tasks/{code}/release`, `tasks/{code}/cancel`) were added by the manifest-orchestration workbench; 308/272 before `GET /api/v1/projects/{ident}/tasks/manifest` and `GET /api/v1/projects/{ident}/tasks/graph` were added by the manifest-orchestration work; 305/269 before `GET /api/v1/ops/diagnostics/preview` was added by LRAI-OPS-002; 304/268 before `GET /api/v1/system/data-transfer` was added by LRAI-SEC-003; 306/270 before `GET /api/v1/projects/{ident}/cfp/{code}/history` was added for LRAI-OPP-011; 307/271 before `GET /api/v1/projects/{ident}/journals/{journal_id}/assessments` was added for LRAI-JRN-003) |

Every operation on the workbench goes through this prefix; there is no second data source or
fixture file. One operation lives outside it — `GET /`, the service-identity document, which the
client wraps as an unused `api.system.root` helper — and the counts above exclude it deliberately so
that the published number means "the surface the workbench is built on".

## Operations by first path segment

| Segment | Ops | Segment | Ops |
|---|---|---|---|
| `projects` | 142 | `evidence` | 4 |
| `ops` | 18 | `governance` | 4 |
| `manuscript` | 14 | `profiles` | 4 |
| `research-control` | 14 | `scheduler` | 4 |
| `opportunities` | 13 | `evaluation` | 3 |
| `portfolio` | 10 | `journals` | 3 |
| `research-tools` | 10 | `questions` | 3 |
| `legal` | 9 | `system` | 3 |
| `profile` | 9 | `analytics` | 2 |
| `claims` | 7 | `costs` | 1 |
| `source-access` | 7 | `flow` | 1 |
| `approvals` | 6 | `health` | 1 |
| `environment-config` | 6 | `providers` | 1 |
| `library` | 6 | `publication` | 1 |
| `qualification` | 6 | `runs` | 1 |
| `jobs` | 5 | `schema` | 1 |
| | | `settings` | 1 |
| | | `sources` | 1 |
| | | `stats` | 1 |

`projects` includes the one-button guided flow under `/projects/...` and the 18-tab workspace
endpoints, and grew from 126 to 128 with the CFP capture history and venue-assessment history
routes, then to 130 with the two manifest reads (`tasks/manifest`, `tasks/graph`) that opened the task-orchestration work; both are `GET` and neither starts anything. `ops` includes the diagnostics preview and `system` the data-transfer route.
The research-gap routes are counted under `projects` rather than `questions`,
because the segment comes from the path: `GET /projects/{ident}/gaps`,
`POST /projects/{ident}/gaps/{gap_id}/review` and
`POST /projects/{ident}/gaps/{gap_id}/competing-work` are all declared in `routes/questions.py`.

## Growth-spine endpoints used by the new pages

| Area | Endpoints (method path) |
|---|---|
| Profile versions | `GET /profile/versions`, `GET /profile/versions/{id}`, `GET /profile/versions/{id}/diff`, `POST /profile/versions/{id}/verify` |
| Opportunities | `GET /opportunities`, `GET /opportunities/{id}`, `POST /opportunities/discover`, `POST /opportunities/external`, `POST /opportunities/intake`, `GET /opportunities/discovery-runs`, `GET /opportunities/candidates`, `GET /opportunities/candidates/{id}`, `POST /opportunities/candidates/{id}/attach`, `POST /opportunities/candidates/{id}/decide`, `POST /opportunities/candidates/{id}/commit` |
| Qualification | `GET /qualification/rubric`, `GET /qualification/candidates/{id}`, `POST /qualification/candidates/{id}/assess`, `POST /qualification/assessments/{id}/review`, `GET /qualification/rank`, `GET /qualification/waterfall` |
| Source access | `GET /source-access/policy`, `GET/POST /source-access/cases`, `GET /source-access/cases/{id}`, `POST /source-access/cases/{id}/rights`, `POST /source-access/cases/{id}/enforce`, `POST /source-access/cases/{id}/attempts` |
| Research tools | `GET /research-tools`, `POST /research-tools/{id}/method-check`, `GET /research-tools/runs`, `GET /research-tools/runs/{id}`, `GET /research-tools/capability-snapshot` |
| Research control | `GET /research-control/overview`, `GET/POST /research-control/charter`, `POST /research-control/charter/{id}/approve`, `GET/POST /research-control/iterations`, `POST /research-control/iterations/{id}/complete`, `GET /research-control/change-requests`, `POST /research-control/change-requests/{id}/decide`, `GET /research-control/stale-outputs`, `POST /research-control/stale-outputs/{id}/clear` |
| Legal | `GET/POST /legal/snapshots`, `GET /legal/snapshots/{id}`, `GET/POST /legal/contrary-reports` (project-scoped route under `/projects/{ident}/contrary-reports`) |
| Publication | `GET /publication/spec`, `GET/POST /manuscript/footnote-maps`, `GET /manuscript/footnote-maps/{id}/footnotes.xml`, `GET/POST /manuscript/adaptations`, `POST /publication/readiness`, `GET/POST /publication/packages`, `GET /publication/packages/{id}`, `POST /publication/packages/{id}/approve` |
| Portfolio | `GET /portfolio`, `GET/POST /portfolio/items`, `POST /portfolio/items/{id}/verify`, `GET/POST /portfolio/value-estimates`, `GET /portfolio/value-summary`, `GET /portfolio/monitoring` |

(Exact paths and request bodies are authoritative in the live OpenAPI document at
`/api/v1/docs`; the frontend client `frontend/src/api/client.ts` is generated by hand from the
same shapes.)

## Conventions and refusal behaviour

- **Human-only actors**: decision/approval/review/commit/verify endpoints reject a machine-shaped
  actor with `403`.
- **Server-computed values**: qualification assessment refuses caller-supplied `merit_score` or
  `outcome` with `422`; the deterministic engine computes them.
- **Rights enforcement**: an action not permitted by the recorded rights (or with UNKNOWN right)
  returns `rights_refused` at the action point — there is no bypass flag.
- **Honest errors**: errors are structured JSON; the UI renders `ErrorState` with the server
  message rather than a generic failure.
- **Lists**: growth list endpoints return an object with the list under its domain key plus
  `count` (e.g. `{opportunities, count, intake_engines}`), which `growthShared.tsx` helpers read
  without guessing field names.
- **Stale writes**: five decided/movable resources carry a version on their row payload
  (`*_version` plus a quoted `etag`) and accept it back as `expected_state` / `expected_stage` /
  `expected_status` / `expected_verdict` or as `If-Match`: the approval-gate decision, the project
  stage, a claim verification, a library-source verification and a journal legitimacy verdict. A
  precondition that no longer holds answers `409 stale_version` with `resource`, `identity`,
  `expected_state` and `current_state`; an empty value or `*` means "write it whatever is there".
  `docs/API_CONVENTIONS.md` §7 is the normative text;
  `tests/test_decision_preconditions.py` pins the shapes and the no-write-on-refusal guarantee.

## Verification

- `tests/test_truthful_claims.py::test_readme_counts_are_pinned_to_the_code` recomputes the
  counts from the live OpenAPI schema and compares with README.
- Frontend tests (`frontend/src/pages/GrowthPages.test.tsx`) mock `api.growth` and assert the
  exact bodies posted for discovery, assessment (no score/outcome), package assembly and value
  summary.
- The 304/268 numbers were recomputed on 2026-12-18 with the same prefix-filtered loop the test uses;
  they match README.
