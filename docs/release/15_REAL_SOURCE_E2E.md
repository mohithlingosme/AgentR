# Real-source end-to-end status

Policy for this pass: **opt-in only, no spend, no credentials, no external state change.** The
brief permits real-source E2E only when opted in; the owner did not opt in, so no live network
call was made and nothing here claims one.

## What was run instead

1. **Offline server, real process, real browser.** A disposable server was started with
   `legalresearch serve web --port 8123` against a fresh temp directory and SQLite database
   (`%TEMP%/lrpx-ui-GgTysb`), `LRP_OFFLINE_MODE=true`, paid APIs off, sample project seeded.
   Headless Edge loaded all 16 primary destinations plus Environment configuration and the sample
   project workspace. Results: 18 screenshots in `docs/release/screenshots/`, every page showed
   its heading and no error state; the header honestly reported `providers 0/21 on` and
   `offline on`.
2. **Automated suite.** 1,829 tests across 68 modules in the full run-set (1,827 passed + 1 skipped
   + 1 xfailed; 0 failures; measured 2026-12-27 after the task-manifest Phase 4 API and workbench work
   landed, up from 1,817 across 68 modules after Phase 3 the same day, 1,694 across 63 modules after Phase 2
   the same day, 1,500 across 58 modules on 2026-12-24 and 1,431 across 56 modules on
   2026-12-20) + 54
   frontend tests over 14 files (re-measured 2026-12-27 after the manifest workbench tests; 44 over 13 files on
   2026-12-20 after LRAI-TST-007). Provider and tool integrations are tested with fakes and contract checks; the
   real adapters are not exercised against live endpoints.
3. **Truth pins.** README counts (47 steps / 16 stages, 21 adapters, 7 approval steps, 322
   operations / 286 paths, 18 tabs, 87 declared tables) are asserted against live code (re-checked
   2026-12-27 after the twelve task-manifest routes landed; the step, adapter, approval-step, tab and
   table counts did not move — the manifest compiles its steps on demand, adds no table and no tab, and
   `GET /api/v1/tasks` for the agent monitor keeps serving the same rows it always did).
4. **Reproducible local real-text document scenario (LRAI-REL-002).**
   `tests/test_growth_spine.py::test_e2e_01_profile_led_topic_to_reviewed_package` creates real
   PDF bytes from public-domain text of Articles 14 and 21 of the Constitution of India, uploads
   them through `/api/v1/library/uploads` (synchronous PDF extraction, SHA-256 digest, page and
   word counts, confidential defaults with external upload disallowed), then searches the captured
   document through `/api/v1/projects/{code}/document-search` and asserts a page-1 hit with a
   locator and pinpoint. This exercises the real extraction and search pipeline on real
   constitutional text; it is still a local document fixture, not a live external-provider fetch,
   so the live-network limitation below remains in force.

## What a real-source run would require (opt-in checklist)

1. Owner opts in and sets the relevant provider switches / keys via Settings → Environment
   configuration (no keys are placed in docs or code).
2. Budget ceiling and paid-API toggle explicitly enabled by the owner; cost ledger remains on.
3. Run a narrow discovery/retrieval against one open provider (e.g. OpenAlex/DOAJ/India Code),
   with the queue worker on, and capture the run report, provider audit rows and cost statement.
4. Review results manually; do not promote any claim to VERIFIED without human verification.

Until that run happens, the external-source part of the end-to-end claim remains documented as
an external limitation, which is why the release verdict is
`READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`, not `READY`.

## Prior evidence

Earlier project reports contain measured workstation results for automation and performance
(`docs/END_TO_END_TEST_REPORT.md`, `docs/AUTOMATION_AUDIT.md`, `docs/PERFORMANCE_RESULTS.md`).
Those remain the historical record; they were not re-run for this package except where this file
cites specific commands executed on 2026-12-16/17.
