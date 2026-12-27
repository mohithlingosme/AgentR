"""The CI suite contract, checked in the repository itself rather than only in a pipeline.

`config/ci_suites.yaml` splits the backend tests into a latency contract (21s for the repository's
own consistency, 258s for the release-blocking rules, 462s for everything, each measured on the
development workstation on 2026-12-27), and `config/ci_regressions.yaml` pairs each critical/high
defect with the test that keeps it fixed. `scripts/check_ci_suites.py` is what keeps both honest.
Both files belong to the `smoke` suite: the failure mode here is "a rule stopped being covered
quietly", which is exactly what a large diff produces, and none of these tests need a database, a
network or a model.

What is pinned, in order: the ownership file agrees with the tree; each entry says why it is in its
suite; a suite's run-set is nested and stays small at the fast end; the defect register resolves to
tests that exist; and the derived `affected` selection actually follows imports — including the case
the charter names, a change to a shared model reaching every module that touches it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import check_ci_suites as ci  # noqa: E402


@pytest.fixture(scope="module")
def suites() -> dict[str, list[str]]:
    return ci.load_suites()


# ============================================================ ownership of tests/

def test_every_test_module_is_owned_by_exactly_one_suite(suites):
    assert ci.ownership_problems(suites, ci.modules_on_disk()) == []


def test_the_suites_are_named_and_ordered(suites):
    assert list(suites) == ["smoke", "critical", "full"]
    assert list(ci.ORDER) == ["smoke", "critical", "full"]


def test_each_critical_entry_states_the_rule_it_protects():
    """A list nobody can read is a list nobody maintains.

    The `# ...` after each `critical:` entry is the reason that module has to fail fast; without it,
    the next person trimming the suite has nothing to argue with.
    """
    lines = ci.CONFIG.read_text(encoding="utf-8").splitlines()
    inside = False
    bare: list[str] = []
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            inside = line.startswith("critical:")
            continue
        if inside and line.strip().startswith("- ") and "#" not in line:
            bare.append(line.strip())
    assert bare == [], f"critical entries without an inline reason: {bare}"


def test_the_fast_suites_stay_fast(suites):
    """The split is a latency contract, so it is pinned as one.

    These ceilings are not style points: `smoke` has to be worth running before anything else, and
    `critical` has to be worth running on every push. Measured on 2026-12-19 the two run-sets took
    13s and 121s against 271s for everything, which is the only reason the split is worth keeping.
    A module whose regression must be reported inside that window belongs in one of them; if either
    list grows past its ceiling, the answer is to move a module down, not to raise the number —
    unless the charter gained a release-blocking rule, in which case the ceiling moves with a reason
    attached.

    The reason recorded on 2026-12-22 for 30 -> 31: LRAI-OPP-006 made the Opportunity Register's
    folding rules release-blocking. `tests/test_opportunity_dedup.py` pins that an automated actor
    cannot collapse two register rows, that a fold is reversible with nothing lost, and that a title
    alone never merges anything — the same class of rule already in `critical` (who may decide, whose
    rows you may touch), and a wrong fold silently destroys a researcher's register rather than one
    screen of it. Nothing was moved out to make room: every module already in `critical` guards a
    rule whose breach blocks a release.

    The reason recorded on 2026-12-27 for 31 -> 34: the task manifest introduced a class of rule the
    tier did not yet cover — *what a declared workflow is permitted to ask for*.
    `tests/test_manifest_graph.py` pins that `config/tasks.json` compiles into the existing step
    vocabulary, that a dependency cycle is refused with the cycle named instead of silently truncated
    into an order that runs, and that a capability with no backing surfaces as a stated gap rather than
    an omission from the tool list. `tests/test_task_states.py` pins the 12-state vocabulary and which
    states only a human may leave. Both belong here for the same reason the gate modules do: a plan that
    compiles to something other than what it declares, or that lets an automated actor settle a
    human-only state, blocks a release rather than degrading one screen of it. `test_manifest_schema.py`
    went to `smoke` rather than here because it needs no database and its failure mode is a document
    that will not load at all. Nothing was moved out to make room.

    The reason recorded on 2026-12-27 for 34 -> 35: `tests/test_task_execution.py` is the first module
    that pins the *execution* rules of a declared workflow, and those are the same rules the tier
    already exists for — a lost race must not write (two workers claiming the same lease, a pool at its
    ceiling, a redelivered lease settling a failed task as done), a decision must not be invented (a
    `human_approved` dependency stays blocked until a named human settles the gate, and an approval the
    build cannot record does not quietly become one), and work must survive a death (stale-lease
    takeover settles once; a worker killed mid-handler is recovered by the next process). A regression
    in any of those lets a run report success it did not earn, which blocks a release rather than
    degrading a screen of it. 18 tests, all against a temporary SQLite file and stub handlers, no
    network and no provider call. Nothing was moved out to make room.

    The reason recorded on 2026-12-27 for 35 -> 36: `tests/test_task_gates.py` is the tier's rule about
    the one thing a manifest must never be able to do — decide its own approvals. It drives the shipped
    `config/tasks.json` through the real worker loop and pins that the run stops at each of its five
    declared gates in order, that a parked row stays unclaimable, that a direct `execute_step` call from
    a machine parks again instead of running the handler, that a refusal blocks rather than releases, and
    that no `decide_approval` call originates from the worker path at all. Two of those gates did not
    exist until Phase 3, so a manifest run of the shipped document used to walk straight past a legal
    authority reading and a contribution claim. 7 tests, 5.5s, temporary SQLite, stub handlers. Nothing
    was moved out to make room.

    The reason recorded on 2026-12-27 for 36 -> 37: `tests/test_task_events.py` is the tier's rule about
    *whose record you may read*. The manifest's event stream is the audit trail a reviewer and, later, a
    court would rely on, so the module pins that the 16 declared names are the document's list verbatim,
    that each of the 11 required audit fields resolves to a real `run_events` column through
    `PRAGMA table_info` rather than to a key buried in JSON, that replay resumes from a cursor instead of
    rescanning, and that a project's address cannot read another project's events. It also pins the honest
    half: two of the 16 names have no emission point in this build, so the emitter refuses them and the
    compiler publishes `event_not_written` — a name nobody writes must not quietly read as coverage. The
    tier already carries project scoping for rows and for the ledger; the event stream is the same rule
    over a different table. 18 tests, under 10s, temporary SQLite, stub handlers, no network. Nothing was
    moved out to make room.

    The reason recorded on 2026-12-27 for 37 -> 38: `tests/test_task_budgets.py` is the tier's rule about
    what a declared task is allowed to *spend*. The manifest's `resource_budget` is a request the document
    makes of the platform, and until now nothing in the build read it: the ceilings were compiled onto the
    task row and no door looked at them, so a task that declared two model calls could make two thousand.
    The module pins the enforcement at the two places a call is actually made — the model gateway and the
    outbound gateway — and the properties that make the enforcement real rather than decorative: a refused
    call sends nothing and costs nothing while a dispatched one counts even when the provider fails; a
    declared `0` is a prohibition and not an absent rule; a `cost_limit` of `null` with paid APIs off is
    refused by the paid switch rather than read as an open cheque; two sessions incrementing the same row
    both land; and a step that runs out of budget ends `blocked` with the ceiling named, surviving a
    second scheduling pass and a reclaimed lease. 20 tests, 9s, temporary SQLite, only the transports
    stubbed. Nothing was moved out to make room.

    Re-measured on 2026-12-27 after the manifest authority module landed, one run-set per sequential
    `pytest` invocation on an otherwise idle development workstation: smoke 21s (216 passed), critical
    258s (1003 passed), full 462s (1817 collected = 1815 passed + 1 skipped + 1 xfailed), all exit 0. The
    contract that matters — the critical rules report in roughly half the time the whole suite takes,
    with nothing skipped to get there — measures 56%, against the 58% recorded after the per-task budget
    module, the 57% after the event-stream module, the 58% after the Phase 3 gate module and the 59% after
    Phase 1. The ratio moved only because the new module was placed in `full`: the critical run-set here
    is byte-identical to the one measured at 282s earlier the same day, and the 24-second difference
    between those two readings of the same 1003 tests is the workstation, not the suite. That is also why
    these figures are recorded as a ratio: an absolute wall time on this machine is not a promise about a
    CI container. The margin a reviewer
    actually feels is the absolute one, 4m18s against 7m42s, so the split still earns its keep; if the
    ratio reaches parity the honest response is to move a module down, not to describe the split as a
    latency contract in one breath and run everything in the next.
    """
    assert len(ci.run_set(suites, "smoke")) <= 8
    assert len(ci.run_set(suites, "critical")) <= 38


# ============================================================ the run-set, as CI reads it

def test_a_suite_runs_itself_plus_every_faster_one(suites):
    smoke = ci.run_set(suites, "smoke")
    critical = ci.run_set(suites, "critical")
    full = ci.run_set(suites, "full")
    assert smoke and all(module in critical for module in smoke)
    assert all(module in full for module in critical)
    assert len(full) == len(ci.modules_on_disk())


def test_every_selected_module_exists_and_pytest_can_take_it(suites):
    for module in ci.run_set(suites, "full"):
        assert module.startswith("tests/test_") and module.endswith(".py")
        assert (REPO / module).is_file(), module


def test_stdout_carries_only_pytest_arguments(suites, capsys, tmp_path):
    """The workflow does `pytest $(...)`, so anything else on stdout would be parsed as a test id."""
    assert ci.main(["--list", "critical"]) == 0
    out, err = capsys.readouterr()
    args = out.split()
    assert args and all(arg.startswith("tests/") for arg in args)
    assert "\n" not in out.strip()
    assert "module(s)" in err


def test_an_unknown_suite_is_a_usage_error_not_an_empty_run(suites, capsys):
    assert ci.main(["--list", "affected"]) == 2
    assert "affected" in capsys.readouterr().err


# ============================================================ the failure modes the file exists for

def test_a_module_with_no_owner_fails_the_build(tmp_path):
    config = tmp_path / "ci_suites.yaml"
    config.write_text("smoke: [test_architecture.py]\ncritical: []\nfull: []\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_architecture.py").write_text("", encoding="utf-8")
    (tests / "test_new_adversarial.py").write_text("", encoding="utf-8")
    problems = ci.ownership_problems(ci.load_suites(config), ci.modules_on_disk(tests))
    assert any("test_new_adversarial.py" in line and "no suite owns it" in line for line in problems)


def test_a_module_filed_under_two_suites_fails_the_build(tmp_path):
    config = tmp_path / "ci_suites.yaml"
    config.write_text(
        "smoke: [test_x.py]\ncritical: [test_x.py]\nfull: []\n", encoding="utf-8")
    problems = ci.ownership_problems(ci.load_suites(config), ["test_x.py"])
    assert any("declared under both" in line for line in problems)


def test_a_renamed_module_leaves_a_dead_entry_behind(tmp_path):
    config = tmp_path / "ci_suites.yaml"
    config.write_text("smoke: [test_old_name.py]\ncritical: []\nfull: []\n", encoding="utf-8")
    problems = ci.ownership_problems(ci.load_suites(config), ["test_new_name.py"])
    assert any("test_old_name.py" in line and "absent from tests/" in line for line in problems)
    assert any("test_new_name.py" in line for line in problems)


def test_a_path_or_a_marker_is_not_a_module_name(tmp_path):
    config = tmp_path / "ci_suites.yaml"
    config.write_text("smoke: [tests/test_x.py, test_x]\ncritical: []\nfull: []\n", encoding="utf-8")
    problems = ci.ownership_problems(ci.load_suites(config), [])
    assert len([line for line in problems if "not a bare filename" in line]) == 2


def test_inventing_a_suite_fails_loudly(tmp_path):
    config = tmp_path / "ci_suites.yaml"
    config.write_text("smoke: []\naffected: [test_x.py]\n", encoding="utf-8")
    with pytest.raises(ci.SuiteError, match="affected"):
        ci.load_suites(config)


# ============================================================ derived selection

def test_a_shared_model_change_reaches_every_module_that_touches_it(suites):
    args, why = ci.tests_for_paths(["src/legalresearch/db/models_evidence.py"], suites)
    for expected in ["tests/test_evidence.py", "tests/test_migrations.py",
                     "tests/test_citation_verification.py"]:
        assert expected in args, f"{expected} imports the models; {why}"
    assert len(args) > len(ci.run_set(suites, "critical")) // 2


def test_a_leaf_change_selects_only_its_importers(suites):
    args, _ = ci.tests_for_paths(["src/legalresearch/deadline.py"], suites)
    assert "tests/test_step_deadline.py" in args
    assert "tests/test_journals.py" not in args


def test_a_changed_test_module_is_selected_whatever_it_imports(suites):
    args, _ = ci.tests_for_paths(["tests/test_dedup.py"], suites)
    assert args == ["tests/test_dedup.py"]


def test_windows_paths_and_leading_dots_are_accepted(suites):
    windows = ci.tests_for_paths(["src\\legalresearch\\db\\models.py"], suites)
    dotted = ci.tests_for_paths(["./src/legalresearch/db/models.py"], suites)
    assert windows[0] == dotted[0]
    assert "tests/test_migrations.py" in windows[0]


def test_a_change_the_imports_cannot_explain_selects_nothing(suites):
    args, why = ci.tests_for_paths(["docs/ARCHITECTURE.md"], suites)
    assert args == []
    assert "no changed file is a module" in why


def test_touching_the_harness_stops_narrowing(suites):
    """`conftest.py` and the manifests can invalidate any import-derived answer."""
    full = ci.run_set(suites, "full")
    for path in ["tests/conftest.py", "pyproject.toml", "requirements.txt",
                 "config/ci_suites.yaml"]:
        args, why = ci.tests_for_paths([path], suites)
        assert args == full, path
        assert "harness" in why


def test_the_selection_is_a_subset_of_the_modules_that_exist(suites):
    on_disk = {f"tests/{name}" for name in ci.modules_on_disk()}
    for path in ["src/legalresearch/services/queue.py", "src/legalresearch/llm/gateway.py",
                 "src/legalresearch/api/routes/manuscript.py", "src/legalresearch/citation/verify.py"]:
        args, _ = ci.tests_for_paths([path], suites)
        assert set(args) <= on_disk, path


def test_a_narrow_selection_can_add_the_rules_but_never_drop_them(suites, tmp_path, capsys):
    """`--union critical` is what makes a derived selection safe to put in front of a reviewer."""
    listing = tmp_path / "changed.txt"
    listing.write_text("src/legalresearch/cfp/monitor.py\n\n", encoding="utf-8")
    assert ci.main(["--affected-from", str(listing), "--union", "critical"]) == 0
    args = capsys.readouterr().out.split()
    assert "tests/test_run_queue.py" in args and "tests/test_gate_adversarial.py" in args
    assert "tests/test_cfp.py" in args
    assert len(args) == len(set(args))
    critical = ci.run_set(suites, "critical")
    assert all(module in args for module in critical)


def test_a_changed_path_is_read_from_a_file_not_the_shell(suites, tmp_path, capsys):
    """A diff is data. Passing it through a shell word list is how a filename becomes an argument."""
    listing = tmp_path / "changed.txt"
    listing.write_text(
        "src/legalresearch/db/models.py\nREADME.md\ntests/test_dedup.py\n", encoding="utf-8")
    assert ci.main(["--affected-from", str(listing)]) == 0
    args = capsys.readouterr().out.split()
    assert "tests/test_dedup.py" in args and "tests/test_migrations.py" in args
    assert ci.main(["--affected-from", str(tmp_path / "absent.txt")]) == 2


# ============================================================ the defect register (TASK-04)

def resolved(entries: list[dict]) -> list[dict]:
    return [e for e in entries if e.get("status") == "resolved"]


def entry(**over) -> dict:
    base = {"id": "DISC-099", "severity": "S1", "status": "resolved", "summary": "a real defect",
            "fixed_by": "a change in this repository",
            "test": "tests/test_gate_blocking.py::test_a_machine_cannot_unblock_a_parked_step"}
    base.update(over)
    return base


@pytest.fixture(scope="module")
def register() -> list[dict]:
    return ci.load_regressions()


def test_the_register_is_consistent_with_the_tree(suites, register):
    """The one assertion CI cares about: every filed pairing still resolves to something runnable."""
    assert ci.regression_problems(register, suites) == []


def test_the_register_is_not_empty_and_covers_the_gate_holes(register):
    """A green check over an empty list would be the emptiest kind of green."""
    assert len(resolved(register)) >= 3
    s1 = {str(e["id"]) for e in register if e.get("severity") == "S1"}
    assert {"DISC-008", "DISC-019", "DISC-021"} <= s1, (
        "the restore, actor-kind and gap-decision holes must stay named here")
    open_ids = {str(e["id"]) for e in register if e.get("status") == "open"}
    assert "DISC-006" in open_ids, "the live schema lag is a real open defect, not a closed one"


def test_an_open_entry_says_what_would_close_it(register):
    for e in register:
        if e.get("status") == "open":
            assert str(e.get("closes_when") or "").strip(), e["id"]
            assert e.get("test") == "pending", f"{e['id']}: an open defect cannot claim a test"


def test_a_resolved_entry_pointing_at_a_renamed_test_fails_the_build(suites):
    problems = ci.regression_problems([entry(test="tests/test_gate_blocking.py::test_we_forgot")],
                                      suites)
    assert any("has no top-level function" in line for line in problems), problems


def test_a_resolved_entry_naming_only_a_file_is_too_loose(suites):
    problems = ci.regression_problems([entry(test="tests/test_gate_blocking.py")], suites)
    assert any("names a module, not a test" in line for line in problems), problems


def test_a_resolved_entry_with_no_test_is_an_unfixed_defect(suites):
    problems = ci.regression_problems([entry(test="")], suites)
    assert any("no regression test" in line for line in problems), problems


def test_an_s1_regression_hidden_in_the_slow_suite_is_refused(suites):
    """"We have a test for it" has to mean a test someone waits for (the charter's guardrail)."""
    problems = ci.regression_problems(
        [entry(test="tests/test_dedup.py::test_valid_dois_are_accepted")], suites)
    assert any("S1 regression sits in `full`" in line for line in problems), problems


def test_a_test_that_no_longer_exists_fails_the_build(suites):
    problems = ci.regression_problems([entry(test="tests/test_brand_new.py::test_x")], suites)
    assert any("not in the tree" in line for line in problems), problems


def test_open_and_resolved_cannot_be_claimed_at_once(suites):
    clean = entry(status="open", test="pending", closes_when="when someone unifies the inbox contract")
    assert ci.regression_problems([clean], suites) == []  # `fixed_by` is a resolved-only field
    problems = ci.regression_problems([entry(status="open")], suites)
    assert any("`open` but a test is named" in line for line in problems), problems
    assert any("needs `closes_when`" in line for line in problems), problems


def test_the_register_vocabulary_is_the_baseline_audits(suites):
    """DISC-nnn and S1/S2 come from docs/charter/WP-00_BASELINE.md; a parallel scheme helps nobody."""
    assert any("not a DISC-nnn" in line for line in
               ci.regression_problems([entry(id="BUG-1")], suites))
    assert any("not S1 or S2" in line for line in
               ci.regression_problems([entry(severity="S3")], suites))
    assert any("listed twice" in line for line in
               ci.regression_problems([entry(), entry()], suites))


def test_a_frontend_entry_names_a_file_because_its_runner_is_not_pytest(suites, register):
    front = [e for e in register if str(e.get("test", "")).startswith("frontend/")]
    assert front, "DISC-020 is a web-client regression and must be filed like one"
    for e in front:
        assert (REPO / e["test"]).is_file(), e["id"]
        assert "::" not in e["test"], e["id"]
    problems = ci.regression_problems(
        [entry(test="frontend/src/pages/ProjectWorkspaceIA.test.tsx::itRenders")], suites)
    assert any("outside tests/" in line for line in problems), problems


def test_a_missing_register_is_a_failure_not_a_skip(tmp_path):
    with pytest.raises(ci.SuiteError, match="part of the CI contract"):
        ci.load_regressions(tmp_path / "absent.yaml")


def test_the_default_invocation_checks_both_files(capsys):
    """This is the step the workflow runs before any test, so its exit code is the contract."""
    assert ci.main([]) == 0
    err = capsys.readouterr().err
    assert "each owned once" in err and "defect register" in err


# ============================================================ the type ratchet cannot lie about a tool

def test_a_type_ratchet_that_never_ran_is_a_failure_not_a_zero(capsys, monkeypatch):
    """`python -m mypy` in an environment without the dev dependency exits 1 and lists nothing.

    Counted as errors, that is zero -- indistinguishable from a clean tree, and the ratchet even
    congratulates the reader on debt that vanished. A ceiling is only worth having if the check can
    say "I did not run", so every shape of a broken run has to exit non-zero.
    """
    import check_types as ratchet

    capsys.readouterr()
    for code, output in [(1, "No module named mypy"), (1, ""), (2, "unrecognized arguments"),
                         (3, "crashed")]:
        monkeypatch.setattr(ratchet, "run_mypy", lambda c=code, o=output: (c, o))
        assert ratchet.main([]) == 2, (code, output)
    assert "no reportable run" in capsys.readouterr().err

    monkeypatch.setattr(ratchet, "run_mypy",
                        lambda: (1, "src/legalresearch/x.py: error: bad\n" * 3))
    assert ratchet.main([]) == 0  # 3 under the ceiling: passes, and says the ceiling is stale
    monkeypatch.setattr(ratchet, "run_mypy",
                        lambda: (1, "src/legalresearch/x.py: error: bad\n" * (ratchet.CEILING + 9)))
    assert ratchet.main([]) == 1  # growth past the ceiling is what the ratchet exists to catch
