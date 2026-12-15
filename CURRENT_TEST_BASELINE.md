# Current test baseline

Baseline captured 2026-12-13 from `.run/pytest-final.xml` (JUnit), after the master
implementation edits, the hosted-model cost declaration and the concurrency/backoff pass.

## Result

| Metric | Value |
| --- | --- |
| Collected | 679 |
| Passed | 677 |
| Failed | 0 |
| Errors | 0 |
| xfailed | 2 (`skipped="2"` in JUnit) |
| Duration | 135.65 s |
| Exit code | 0 |
| Lint | `ruff check src tests` clean |
| Frontend | `npm run typecheck` and `npm run build` pass |

The JUnit `skipped="2"` entries are the expected failures
(`test_agent_roster::test_the_roster_is_the_director_plus_eleven_specialised_agents`,
`test_costs::test_the_audit_row_records_how_many_records_a_call_yielded`), not unfinished work.

## What the suite covers

26 test files, including the new `test_discovery_concurrency.py`. Schema and additive migrations; approvals and human-signature refusal; human
actor enforcement on the flow; the durable runner (start, duplicate start, resume, cancel,
restart recovery); cost controller and budget halts; provider adapters and the HTTP gateway
(cache, rate limits, robots, offline refusal); evidence and ledger invariants; citation
fencing and styles; the writing agent (outline scaling, abstract, caps); orchestration retries,
checkpoints and the SQLite write-lock regression; directed-flow phases and gate payloads; the
eight-factor recommendation; the CFP subsystem; manuscript readiness levels; backups, restore,
export, scheduler identity; and the API surface by area.

## What this baseline does not prove

- **No live network provider calls.** Network tests are opt-in; none ran.
- **No live model quality.** The CPU-only model times out at 600 s; the fallback is tested, the
  answer quality is not.
- **No complete one-session live journey.** The run was driven live through three gates and into
  research; the remaining phases are covered by tests and the labelled sample project.
- **No screenshot/pointer UI audit.** Frontend verification is typecheck, production build and
  accessibility-tree/DOM inspection in the in-app browser.
- **No OS-level sandbox or private-IP SSRF test.**

## Live evidence recorded alongside the baseline

- `FLOW-19b7dfb161`: three restart-recovery cycles; approval auto-resume; duplicate-start
  protection; recommendation GET 200 during a RUNNING step.
- Browser: Publication recommendation panel and Manuscript Studio readiness panel rendered with
  zero console errors on the isolated instance.

## Commands

```bash
.venv/Scripts/python -m pytest -q --junitxml=.run/pytest-final-2.xml
ruff check src tests
cd frontend && npm run typecheck && npm run build
```
