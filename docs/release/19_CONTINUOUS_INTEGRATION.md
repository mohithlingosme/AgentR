# Continuous integration and regression protection

Charter goal: **LRAI-TST-014** (P0, WP-09) · source requirements **REQ-060, REQ-061, REQ-062** ·
tasks **TASK-LRAI-TST-014-01 … -06** · guardrail: *do not optimise CI speed by silently skipping
essential integration or migration tests*.

Every number below was measured on this checkout. The run-set table in §2 and the type ratchet in §3
were re-measured on 2026-12-19 after the LRAI-SEC-001 egress, LRAI-SEC-002 prompt-isolation and
LRAI-SEC-005 agent-privilege work; the rest is from 2026-12-18. Where
a claim could not be measured from inside the repository, it says so instead of guessing. §6.1 is
from 2026-12-27 and is the only section that quotes a runner rather than this workstation.

## 1. Baseline audit (TASK-01)

Read from the tree, from `git`, and from the GitHub REST API with read-only `gh api` calls on
2026-12-18.

| Dimension | State before this work package | Evidence |
|---|---|---|
| CI workflows | **None.** `github.com/mohithlingosme/AgentR` reports `total_count: 0` workflows and `total_count: 0` runs; the tree had no `.github/`, `.gitlab-ci.yml`, `Jenkinsfile`, `azure-pipelines.yml` or `.circleci`. | `gh api repos/…/actions/workflows`, `ls` of the repository root |
| Branch protection | **Not protected.** `GET /branches/main/protection` → `404 Branch not protected`, so no check was ever mandatory. | read-only API call |
| Test commands | Documented and working, but only implicitly: `pyproject.toml` sets `testpaths=["tests"]`, `pythonpath=["src"]`, `addopts="-q"`, and the `network` marker is opt-in (`--run-network` / `LRP_RUN_NETWORK=1`, implemented in `tests/conftest.py`). No test carried the marker at audit time. | `pyproject.toml`, `tests/conftest.py` |
| Dependency locks | Backend: range pins in `requirements.txt` (`fastapi>=0.111` etc.), **no Python lockfile** and no dev-tooling pins at all. Web client: `frontend/package-lock.json` exists and is complete. | `requirements.txt`, `ls` of lockfile candidates |
| Artefact retention | Nothing was retained: no junit output, no build artefact, no evidence bundle. | — |

The gap was therefore not "the pipeline is slow" but "there is no pipeline, and nothing prevents a
regression in the approval, queue or evidence invariants from landing silently."

## 2. Suites and ownership (TASK-02)

`config/ci_suites.yaml` names each of the 56 `tests/test_*.py` modules **exactly once**, and a
module's *run-set* is itself plus every faster suite. `scripts/check_ci_suites.py` reads that file
and fails the build when a module has no owner, two owners, or an entry that no longer exists on
disk — the three ways a coverage list quietly stops meaning anything.

Measured on the development workstation, single sequential runs, one shell per run-set so the timings
share one machine state, Python 3.11, Windows, and exactly the command the workflow uses --
`pytest -m "not network" $(python scripts/check_ci_suites.py --list <suite>)`, nothing else deselected.
Re-run on 2026-12-20 after the LRAI-TST-002 deterministic domain tables landed, and earlier the
LRAI-SEC-006 approval-authority, LRAI-SEC-001 egress, LRAI-SEC-002 prompt-isolation, LRAI-SEC-005
agent-privilege, LRAI-SEC-003 confidentiality, LRAI-CFG-003 secret handling, LRAI-CFG-005
paid-spend governance, LRAI-ENG-004 durable-queue, LRAI-ENG-005 transactional-approval and
LRAI-OPS-002 redacted-diagnostics work
landed, which is why the `full` row differs from the first publication of this table:

| Run-set | Modules | Tests | Wall | Result |
|---|---|---|---|---|
| `smoke` | 5 | 103 | 23 s | 103 passed |
| `critical` | 29 | 697 | 278 s | 697 passed |
| `full` | 56 | 1431 | 550 s | 1429 passed, 1 skipped, 1 xfailed |

Wall times depend on workstation load: the LRAI-SEC-006 run on a quieter machine measured 12 s /
142 s / 299 s for the same three run-sets (with 1399 full tests); the counts above are the
current tree after LRAI-TST-007. Its logs are `.run/tst007_full_final.txt` (1429 passed +
1 skipped + 1 xfailed, 550.15 s), `.run/tst007_critical_final.txt` (697 passed, 278.32 s) and
`.run/tst007_smoke_final.txt` (103 passed, 23.32 s). LRAI-TST-007 added
`tests/test_rights_lifecycle.py` (critical + full, 3 tests) and three prompt-channel cases in
`tests/test_prompt_isolation.py` (critical + full), so both grow by six while `smoke` stays at
103 and `critical` gains its 29th module. The prior LRAI-TST-006 logs are
`.run/tst006_full.txt` (1423 passed + 1 skipped + 1 xfailed, 492.29 s),
`.run/tst006_critical.txt` (691 passed, 188.02 s) and `.run/tst006_smoke.txt` (103 passed,
24.57 s). The LRAI-REL-002 log is `.run/rel002_full.txt` (1420 passed + 1
skipped + 1 xfailed, 346.83 s); its six journey tests live in `tests/test_growth_spine.py`,
which belongs to `full` only, which is why `smoke` and `critical` were unchanged by that card.
The LRAI-REL-001 measurements are `.run/rel001_smoke.txt`
(103 passed, 25.69 s) and `.run/rel001_full.txt` (1414 passed + 1 skipped + 1 xfailed, 338.90 s);
Earlier logs:
`.run/prd008_full.txt` (LRAI-PRD-008), `.run/tst002_smoke.txt`,
`.run/tst002_critical.txt` and `.run/tst002_full.txt` (LRAI-TST-002).

Four of those five warnings are not the deprecated test client: `ops/export_project.py` asks
SQLAlchemy for `sorted_tables` while `approval_records` and `research_tasks` have mutually dependent
foreign keys, so the bundle's table order is not a topological order. It is filed as DISC-026 rather
than waved away, because the import only works today because of a deferred-foreign-key pragma.

`full` is the only run-set that contains `tests/test_ui.py` (28 cases), which is why the backend-only
figure quoted in `14_TEST_REPORT.md` is the full run-set minus those 28: 1403 collected for the same
tree.

The text logs for the LRAI-OPS-002 measurement are `.run/smoke_ops002.txt`,
`.run/critical_ops002.txt` and `.run/full_ops002.txt`; `.run/smoke_eng005.txt`,
`.run/critical_eng005.txt` and `.run/full_eng005.txt` record the previous measurement, the earlier
junit evidence `.run/sec005-smoke.xml`, `.run/sec005-critical.xml` and `.run/sec005-full.xml`
records the one before that, and the backend-only suite is `.run/pytest-final.xml`.

Reproduce with:

```bash
python scripts/check_ci_suites.py                                  # the contract itself
pytest $(python scripts/check_ci_suites.py --list critical)        # any run-set
```

Triggers are documented in the workflow header: every push and every pull request run all of
`contract-smoke`, `critical-guard`, `backend-full`, `affected-cross-module`, `migrations`,
`frontend`; `evidence` aggregates them; `dependency-advisories` reports without gating (§6).

## 3. Every check runs in CI (TASK-03)

| Check | Job | Command | Status today |
|---|---|---|---|
| Backend tests | `contract-smoke`, `critical-guard`, `backend-full` | `pytest -m "not network"` over the derived run-sets | green |
| Lint | `contract-smoke` | `ruff check src tests scripts` | green (clean tree, so growth is what fails) |
| Types | not gated yet | `python scripts/check_types.py` | green as a **ratchet**: 746 mypy 1.18.2 errors, ceiling 746, re-measured 2026-12-19 (the SSRF work
added code and needed the debt held flat, not the ceiling raised). The ceiling moved for the first time in this pass, with the reason written into `scripts/check_types.py` rather than into a commit message nobody reads. A fictional "mypy clean" step would have been switched off on day one. |
| Frontend | `frontend` | `npm ci`, `npm run typecheck`, `npm run test`, `npm run build` | green locally, re-measured 2026-12-20: `tsc -b` clean, vitest 42 tests over 13 files passed (warm re-run 5.44 s), `vite build` clean (3.63 s) |
| Migrations | `migrations` | dry-run → apply → re-apply → dry-run on a scratch `LRP_DATABASE_PATH`, asserting `pending steps:`, `blocked: none`, `nothing (already recorded)`, then `tests/test_migrations.py` | green on a scratch database; **never rehearsed against the live file** |
| Security scans | `frontend` (`npm audit --omit=dev --audit-level=high`), `dependency-advisories` (pip-audit, advisory) | see §6 | npm: 0 production vulnerabilities at high+, and the job is green on the hosted runner. pip-audit: **the runner found one advisory the local run did not** — `pillow 13.0.0`, `CVE-2026-137940`, no fix version listed (run `52156516486`, 2026-12-27). The local run of 2026-12-20 reported none because that advisory did not exist then. Job stays advisory, see §6 |

The migration sequence found one honesty defect that is fixed in the tree: `python -m
legalresearch.cli migrate --dry-run` used to print `applied now` for steps it had not applied. It now
prints `would apply`, in `src/legalresearch/cli.py` (`cmd_migrate`).

## 4. Defect → regression test register (TASK-04)

`config/ci_regressions.yaml` pairs the critical (S1) and high (S2) findings of
`docs/charter/WP-00_BASELINE.md` with the test that keeps each one fixed. The checker rejects:

* a `resolved` entry whose test function no longer exists (a renamed test is a lost regression);
* a `resolved` entry that names a module rather than a function;
* an **S1** entry whose test lives only in `full`, i.e. a suite nobody waits on;
* an `open` entry without `closes_when`, and an `open` entry that claims a test.

Current state: **9 resolved with a permanent test** (DISC-008 restore-collision, DISC-019 actor-kind
hole, DISC-007 per-gate blocking, DISC-020 dead deep link rendering facts about a nonexistent
project, DISC-021 a machine closing a research gap, DISC-022 an unanswered provider leaving no search
row, DISC-023 an unsearched library reported as strongly differentiated, DISC-024 IPv6 forms of
loopback on the egress guard, DISC-025 a type ratchet that reported success without running mypy)
and **11 open**, each with what would close it — including DISC-006, the live schema sitting at
migration 4 against a code head of 16, which stays an operator action.

**The boundary:** CI verifies the register's internal consistency, not its completeness. A severe
defect that nobody files cannot be detected from the tree. Filing the entry is part of fixing a
critical defect; the checker makes an unfiled or unfilled entry visible rather than merely correct.

## 5. Dependency-aware selection (TASK-05)

`--affected` is derived, never declared. `scripts/check_ci_suites.py` parses every test with `ast`,
resolves relative imports the way Python does, follows helper modules inside `tests/`, and takes the
result through one reverse hop of the `src/legalresearch` import graph, so a model change also selects
the services that sit on it.

Measured examples:

| Changed path | Selected modules |
|---|---|
| `src/legalresearch/db/models_evidence.py` | 52 of 54 |
| `src/legalresearch/services/queue.py` | 49 |
| `src/legalresearch/deadline.py` | 27 |
| `src/legalresearch/cfp/monitor.py` | 26 |
| `docs/ARCHITECTURE.md` | 0 |

Three deliberate widening rules protect the guardrail: a change to `tests/conftest.py`, a manifest,
the suite config or the selector itself selects **everything**; an unresolvable diff range (first
push on a branch, force-push) selects **everything**; and the derived selection is always **unioned
with the critical run-set** (`--affected-from build/changed.txt --union critical`), so a narrow
answer can add tests but can never replace the release-blocking rules. The hop is shallow on purpose
— a change three layers deep can escape it, which is why `backend-full` still runs on every push
rather than only nightly.

## 6. Evidence and mandatory checks (TASK-06)

The `evidence` job downloads every junit artefact, writes `run.txt` (commit SHA, branch, event, run
URL, dirty/untracked file counts, Python version, test-module count) and a parsed summary of each
run-set, and retains the bundle for 90 days. It then fails if a mandatory job did not pass.

What this file **cannot** do is make itself required: branch protection lives in the hosting
settings, and `main` is unprotected (see §1). Until an owner enables it, a red build is advisory.
The exact check names to require are printed by the run:

```
contract-smoke · critical-guard · backend-full · affected-cross-module · migrations · frontend · evidence
```

`dependency-advisories` is `continue-on-error: true` on purpose. `pip-audit` was run locally for
LRAI-TST-007 (2026-12-20) and reported no known vulnerabilities (`pip-audit 2.10.1`,
`.run/tst007_pip_audit_final.txt`), and `npm audit --omit=dev` reported 0 vulnerabilities. The job
has since run on a hosted runner, and the first thing it surfaced there was a new advisory: **1
known vulnerability in 1 package, `pillow 13.0.0`, `CVE-2026-137940`, with no fix version listed**
(run `52156516486`, 2026-12-27). That is the argument for the job being advisory rather than silent —
and it is filed here rather than triaged away, because an untriaged advisory in an imaging dependency
is exactly what a blocking gate would have buried on its first red. A blocking gate nobody has seen
pass is a gate that gets deleted on its first red. The findings are uploaded, and turning it
mandatory is a one-line change with a triaged `config/ci_audit_ignores.txt` behind it. Static
scanner results are not proof of source-rights enforcement or prompt-injection resistance; those are
evidenced by the fail-closed lifecycle and adversarial tests (see `10_RIGHTS_SARRE_REPORT.md` §9 and
`13_SECURITY_THREAT_MODEL.md` §7).

### 6.1 The hosted runner verdict (2026-12-27 → 2026-12-28)

Twenty-two runs on `ubuntu-latest`, python 3.11.18, all read from the runner's own job logs:

| Run | Ref | contract-smoke | critical-guard | backend-full | affected | migrations | frontend | advisories | evidence |
|---|---|---|---|---|---|---|---|---|---|
| `52090229938` | push `main` @ `600b2ff` | pass | **fail** | **fail** | **fail** | pass | pass | pass | **fail** |
| `52156468416` | push `feat/task-manifest-orchestration` @ `9096933` | pass | pass | **fail** | **fail** | pass | pass | pass | **fail** |
| `52156516486` | PR #1 (same head) | pass | pass | **fail** | **fail** | pass | pass | pass | **fail** |
| `52158573854` | PR #1 @ `beced7e` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52158569082` | push (same head) | pass | pass | pass | pass | pass | pass | pass | pass |
| `52159566534` | PR #1 @ `760d62c` | pass | pass | cancel | cancel | pass | pass | pass | **fail** |
| `52159561489` | push (same head) | pass | pass | cancel | cancel | pass | pass | pass | **fail** |
| `52159985623` | PR #1 @ `8c06363` | pass | cancel | cancel | cancel | pass | pass | pass | **fail** |
| `52159979098` | push (same head) | cancel | cancel | cancel | cancel | pass | pass | pass | **fail** |
| `52160214855` | PR #1 @ `e29f346` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52160210547` | push (same head) | pass | pass | pass | pass | pass | pass | pass | pass |
| `52161813088` | PR #1 @ `f6397d4` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52161806665` | push (same head) | pass | pass | pass | pass | pass | pass | pass | pass |
| `52162697406` | PR #1 @ `c255078` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52162692783` | push (same head) | pass | pass | pass | pass | pass | pass | pass | pass |
| `52230132945` | PR #1 @ `38f412b` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52230128272` | push (same head) | pass | pass | pass | pass | pass | **fail** | pass | **fail** |
| `52232357046` | PR #1 @ `8269214` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52232350902` | push (same head) | pass | pass | pass | pass | pass | pass | pass | pass |
| `52233564877` | PR #1 @ `b135cd1` | pass | pass | pass | pass | pass | pass | pass | pass |
| `52233557878` | push (same head) | pass | pass | pass | pass | pass | pass | pass | pass |
| `52241035658` | push `main` @ `73a24f5` (the merge) | pass | pass | pass | pass | pass | pass | pass | pass |

**The last row changes the repository's status: `main` is green.** The `main` row at the top of the table,
`52090229938`, is how the default branch stood for the whole of this work: red on four jobs because the suite
carried two platform assumptions. Pull request #1 was merged into `main` at 06:38Z on 2026-12-28 as
`73a24f5` (a merge commit, all 18 commits preserved, nothing squashed, nothing forced), and the run that
merge triggered came back green on all eight jobs with the runner's own counts — contract-smoke 216 in 14 s,
critical-guard 1,003 in 116 s, backend-full 1,841 passed + 1 xfailed in 232 s, frontend 59 passed. So the
claim "`main` is red" is closed; the default branch now carries the same code the branch did, verified on
Linux by the same workflow that failed there before.

The four middle rows are **not** regressions and must not be read as one. `.github/workflows/ci.yml:31-33`
sets `concurrency.group: ci-${{ github.ref }}` with `cancel-in-progress: true`, so each new push aborts
the run still in flight on the same ref — visible here as jobs that were cancelled partway, one of them
after `contract-smoke` had already passed. `evidence` then reports failure for a reason that is correct
and easy to misread: §6 makes it fail when a mandatory job *did not pass*, and a cancelled job did not
pass. Two commits of markdown-only edits (`760d62c`, `8c06363`) were caught by their own follow-on push
this way, and the branch heads at `e29f346`, `f6397d4` and `c255078` were run clean on both events. The
practical rule for anyone reading this table from the Actions tab: **a red `evidence` with cancelled
siblings is an interrupted run, not a broken build** — the last green pair above is the verdict for the
code it ran.

The final row is a different animal and is recorded as such: **the same commit went green on the
`pull_request` event and red on the `push` event**, with no cancellation anywhere in the red run. Seven
of its eight jobs passed; `frontend` failed in its "Component tests" step on one case, and `evidence`
then failed for the correct reason — a mandatory job did not pass. The case is
`src/pages/EnvironmentConfiguration.test.tsx > EnvironmentConfiguration page > validates a candidate
value without writing it`, which selects `true` in the "Allow paid APIs" dropdown, presses *validate*, and
asserts the outgoing call carries `"true"`. The runner recorded exactly one call carrying `"false"`: the
server's value, meaning the click's handler read state before the edit had registered. Nothing in
`38f412b` touches that page, that test, or anything they import — the dropdown, the card and the case all
come from the repository's first commit (`ef4a647`) and are identical on `main`, where this job has been
passing. Attempts to reproduce it here: 12 runs of the file alone, 5 runs of the whole frontend suite,
and 6 more runs of the file while two full suites competed for the CPU — 23 green passes, 0 failures. The
`frontend` job has run twenty times on this branch, every one of them a job that finished: nineteen green,
this one red. The four runs cancelled partway had already completed `frontend` successfully, which is why
the cancellation signal lives in `backend-full`, `affected` and `evidence` and not in this column.

No assertion was changed, skipped, or retried into silence. The case cannot be made deterministic from the
test side without lying: the component keeps the edited value in local state (`draft`) and renders no
visible echo of it (`dirty` at [EnvironmentConfiguration.tsx:86](../../frontend/src/pages/EnvironmentConfiguration.tsx)
is read only by the reset effect at `:91`), so a test has nothing to wait on between the change and the
click other than the call itself — which is what the case is asserting. What this does mean is that the
`frontend` job is **not yet trustworthy as a merge gate on a 2-core runner**, and the row above must be read
with its sibling event run beside it. The rows that follow it are that reading: the commit that documented
this flake (`8269214`) ran the case green on **both** of its events, as did the next one (`b135cd1`), as did
the merge of this branch into `main` — five consecutive green `frontend` jobs on the runner after the one
red, which is what an intermittent looks like and not what a regression looks like. It is carried as a
limitation
(`17_KNOWN_LIMITATIONS.md` item 18) rather than as a threshold, a retry or a skip.

One structural note about this table, so nobody mistakes its last row for the repository's state: **a run
cannot be logged in the commit that produces it.** The rows end at the newest run whose logs already exist —
on `main` that is the merge run `52241035658` — and the commit carrying this sentence triggers a run of its
own that is absent here by construction; read it from
[the Actions tab for `main`](https://github.com/mohithlingosme/AgentR/actions/branch/main)
rather than assuming the absence of a row means a failure.

`main` @ `600b2ff` — the default branch before the merge — collected **1,500 backend tests: 1,493 passed,
1 xfailed, 6 failed**
(`.run/main_backend_full.log`). Those six are two defects, not six:
`tests/test_run_queue.py::test_a_force_killed_worker_lease_is_reclaimed_once` called `taskkill`,
which does not exist on Linux, and five cases in `tests/test_local_ai.py` asserted against
`PROJECT_ROOT/.env`, which a runner does not have (`.run/hosted_backend.log` records each
`where False = exists()` and the spawned checker's `settings source: no .env file — defaults`
followed by `assert 2 == 0`). The §2 table was measured on Windows, so it could not have found
either. Both are fixed on the feature branch, and that branch is now merged into `main`:
`proc.kill()` + `proc.wait()` for the kill (every
assertion below it unchanged), and `config/test_local_ai.env` + `LRP_TEST_ENV_FILE` for the
configuration, with the child process now handed the same file the in-process cases read through
`_script_env` in `tests/test_local_ai.py`. `critical-guard` green on Linux is the runner-side proof
of the first fix. The second fix landed in `beced7e`, and both runs of that commit — `52158573854` for
the pull request and `52158569082` for the push — are green on **all eight jobs**, including `evidence`,
which fails when a mandatory job did not pass. No assertion was weakened, skipped or deleted in either
fix — the property under test ("a populated local-AI configuration selects local inference and keeps
every money control shut") is now checked against a configuration the runner actually has.

The runner agrees with this workstation on what the suites contain, which is what the contract is for.
At `beced7e` (**`52158573854`**): **smoke 216 passed in 15.48 s, critical 1,003 passed in 154.86 s, full
1,840 passed + 1 xfailed in 223.72 s**, and frontend **59 tests over 15 files** with `tsc -b` clean,
`vite build` clean and `npm audit --omit=dev` at 0 vulnerabilities. Re-measured at the current head
**`38f412b`** (`52230132945`, the green event of that pair): **smoke 216 in 16.96 s, critical 1,003 in
164.99 s, full 1,841 passed + 1 xfailed in 215.52 s, frontend 59 over 15 files** — so the guard that added
the 1,842nd case reached Linux as a passing case, exactly as §6.1's platform note predicts. One count moves
between platforms: the
`tests/test_environment_config.py` symlink case that cannot run on this Windows workstation runs on
Linux, so the current head's **1,842 collected** reports there as **1,841 passed + 1 xfailed** rather
than 1,840 + 1 skipped + 1 xfailed (at `beced7e`, one test before the guard that added the 1,842nd case,
the same pair of platforms produced 1,841 → 1,840 + 1 xfailed). Wall times do not transfer at all —
224 s against 402 s for the full tier — so the 55% ratio in
§2 belongs to this machine, not to the suites, which is why `config/ci_suites.yaml` and
`tests/test_ci_suites.py` are written in module counts rather than seconds.

## 7. Honest limitations of this work package

1. **The workflow runs on a hosted runner, and it found what Windows could not.** §6.1 records twenty-two
   runs across 2026-12-27 and 2026-12-28 — fourteen green, three red for the two real platform defects below,
   four interrupted by their own follow-on push (which the aggregator prints as an `evidence` failure rather
   than as a cancellation), and one pair where the *same commit* was green on `pull_request` and red on
   `push` because a pre-existing frontend case missed an edit-registration race under the runner's timing;
   the five `frontend` jobs after it — both events of `8269214`, both of `b135cd1`, and the merge run on
   `main` — ran that case green.
   `main` @ `600b2ff` went red on `critical-guard`, `backend-full`,
   `affected-cross-module` and `evidence` for two platform assumptions in the suite (`taskkill`, and
   tests that read the operator's `.env`); both are closed, and `feat/task-manifest-orchestration` was
   green on all eight jobs at `beced7e` (code) and again at `e29f346`, `f6397d4`, `c255078`, `38f412b`
   (markdown and a one-line client fix, whose push event carries the flake above) and at the branch heads
   `8269214` and `b135cd1`. Pull request #1 was then merged, so **`main` is green on all eight jobs at
   `73a24f5`** — the standing claim that the default branch was red is closed with it. The §2 wall times and
   the §3 "status today" column remain **local**
   Windows measurements and are slower than the runner's, not faster; the runner's own numbers are in
   §6.1. A runner can still surface locale- or
   timing-dependent differences that no local run predicts — the `38f412b` push row of §6.1 is one, and it is
   the reason "CI is green" is not the same claim as "the app is ready".
2. **Branch protection was not changed and no gate was approved.** Pushing the branch, opening pull request
   #1 and merging it are done; making the seven checks in §6 required is still an owner action, `main` is
   unprotected, so a red build on the default branch remains advisory rather than blocking.
3. **Type debt is frozen, not paid:** 746 mypy errors, comparable only across identical mypy 1.18.2.
4. **No curated Python lockfile.** CI installs from range pins and uploads `pip freeze` as provenance
   instead; reproducing an old build exactly therefore needs that artefact, not the manifest.
5. Suite wall times are single-run numbers from one machine; they are stated as a ratio, and the
   ceilings in `tests/test_ci_suites.py` are module counts rather than seconds, so the contract
   cannot be broken by a slow disk.
