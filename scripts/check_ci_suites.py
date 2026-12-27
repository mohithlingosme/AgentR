"""Who owns which test, and what to run when a file changes (`LRAI-TST-014`).

`config/ci_suites.yaml` says, for every `tests/test_*.py`, how fast a regression there must be
reported, and `config/ci_regressions.yaml` pairs each critical/high defect this repository has
found with the test that keeps it fixed. This script is the half that makes those files *checked*
rather than aspirational:

    python scripts/check_ci_suites.py                        # validate ownership, exit 1 on a gap
    python scripts/check_ci_suites.py --list critical        # pytest arguments for that run-set
    python scripts/check_ci_suites.py --affected <paths...>  # tests these changes reach
    python scripts/check_ci_suites.py --affected-from f.txt --union critical   # same, from a file

Stdout carries only pytest arguments, on one line, so a workflow can run `pytest $(...)`. Every
diagnostic goes to stderr, and the diagnostics stay ASCII: a redirected log on a console using a
non-UTF-8 code page is where a developer sees this output first, and a mangled dash reads as a bug
in the checker. Exit codes: 0 fine, 1 the ownership file disagrees with the tree, 2 bad usage.

Three rules are worth stating because they are why these files are worth maintaining at all:

**A test with no owner is a failure, not a default.** The tempting alternative — "unlisted means it
just runs in `full`" — makes the list decay, because adding an adversarial test would then need
nobody's attention. So ownership is checked both ways and a module named twice is an error too.

**A resolved critical defect without a test is a defect that is not resolved.** The register names a
test function, not a file, because a renamed test is how a regression comes back: the entry still
reads as covered while the case nobody runs. An entry may sit in the register as `open`, but then it
has to say what would close it, so an unfinished guardrail stays visible instead of silent.

**`affected` is derived, never declared.** Selection comes from what each test imports, followed
through one hop of the source graph (a service counts as touched when the model under it changes).
That hop is deliberately shallow: a change three layers deep can escape the narrow selection, which
is why the full suite still runs on every push rather than only nightly.
"""
from __future__ import annotations

import argparse
import ast
import functools
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CONFIG = REPO / "config" / "ci_suites.yaml"
REGRESSIONS = REPO / "config" / "ci_regressions.yaml"
TESTS = REPO / "tests"
SRC = REPO / "src" / "legalresearch"
PKG = "legalresearch"

#: Fastest first. A suite's *run-set* is itself plus every faster suite, so `critical` re-runs the
#: smoke modules even though the config declares each module exactly once.
ORDER = ("smoke", "critical", "full")

#: Changes here can invalidate any import-derived selection, so `--affected` stops narrowing.
HARNESS = {
    "tests/conftest.py",
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "config/ci_suites.yaml",
    "scripts/check_ci_suites.py",
}


class SuiteError(Exception):
    """The ownership file cannot be trusted; the build should fail on the message."""


# ---------------------------------------------------------------- the ownership file

def load_suites(path: Path = CONFIG) -> dict[str, list[str]]:
    import yaml  # declared in requirements.txt; late so `--help` works with nothing installed

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise SuiteError(f"{path.name}: expected a mapping of suite -> [test module names]")
    unknown = [k for k in raw if k not in ORDER]
    if unknown:
        raise SuiteError(
            f"{path.name}: unknown suite(s) {unknown}. The suites are {list(ORDER)}. "
            f"`affected` is derived from imports - it is not a place to file a test.")
    suites: dict[str, list[str]] = {}
    for name in ORDER:
        members = raw.get(name) or []
        if not isinstance(members, list):
            raise SuiteError(f"{path.name}: `{name}:` must be a list of test module names")
        suites[name] = [str(member).strip() for member in members]
    return suites


def modules_on_disk(tests_dir: Path = TESTS) -> list[str]:
    return sorted(path.name for path in tests_dir.glob("test_*.py"))


def ownership_problems(suites: dict[str, list[str]], disk: list[str]) -> list[str]:
    """Every module owned exactly once, and every owned module present."""
    problems: list[str] = []
    owner: dict[str, str] = {}
    for suite in ORDER:
        for member in suites[suite]:
            if not member.startswith("test_") or not member.endswith(".py") or "/" in member:
                problems.append(
                    f"{suite}: `{member}` is not a bare filename - write `test_thing.py`, "
                    f"not a path, a marker or a class")
                continue
            if member in owner:
                problems.append(
                    f"{member}: declared under both `{owner[member]}` and `{suite}`. A module belongs "
                    f"to one suite: the faster suite is the promise about latency, and a second entry "
                    f"is how that promise stops being read.")
                continue
            owner[member] = suite
    for member in sorted(set(disk) - set(owner)):
        problems.append(
            f"{member}: exists in tests/ and no suite owns it. Decide how fast a regression here must "
            f"be reported: smoke (the repository's own consistency), critical (a release-blocking "
            f"rule) or full (feature- and provider-shaped).")
    for member in sorted(set(owner) - set(disk)):
        problems.append(
            f"{member}: owned by `{owner[member]}` but absent from tests/. Rename the entry or delete "
            f"it - a list that keeps a dead name is how coverage disappears quietly.")
    return problems


def run_set(suites: dict[str, list[str]], suite: str) -> list[str]:
    """The modules to execute for `suite`, fastest first, deduplicated."""
    if suite not in ORDER:
        raise SuiteError(f"unknown suite `{suite}`; choose one of {list(ORDER)}")
    out: list[str] = []
    for name in ORDER[: ORDER.index(suite) + 1]:
        out.extend(f"tests/{member}" for member in suites[name] if f"tests/{member}" not in out)
    return out


# ---------------------------------------------------------------- the defect register

#: `config/ci_regressions.yaml` lists the critical (S1) and high (S2) defects this repository has
#: found, and the permanent test each one earned. TASK-LRAI-TST-014-04 asks for exactly that
#: pairing; this function is what stops the pairing from rotting into a document.
SEVERITIES = ("S1", "S2")
FAST_ENOUGH = ("smoke", "critical")


def load_regressions(path: Path = REGRESSIONS) -> list[dict]:
    import yaml

    if not path.exists():
        raise SuiteError(f"{path.as_posix()} is missing - the defect register is "
                         f"part of the CI contract (TASK-LRAI-TST-014-04), not an optional document")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(raw, list):
        raise SuiteError(f"{path.name}: expected a list of defect entries")
    entries: list[dict] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise SuiteError(f"{path.name} entry {index}: expected a mapping, got {type(entry).__name__}")
        entries.append(entry)
    return entries


def _test_functions(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError) as exc:
        raise SuiteError(f"{path.relative_to(REPO).as_posix()}: cannot be parsed ({exc})") from exc
    return {node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def regression_problems(entries: list[dict], suites: dict[str, list[str]]) -> list[str]:
    """A resolved S1/S2 defect must name a test that exists, runs, and runs fast enough.

    A module that exists but no suite owns is left to `ownership_problems()`, which already says it;
    reporting the same gap twice teaches the reader to skim the list.
    """
    problems: list[str] = []
    owner = {f"tests/{member}": suite for suite in ORDER for member in suites[suite]}
    seen: set[str] = set()
    for entry in entries:
        ident = str(entry.get("id") or "").strip()
        if not re.fullmatch(r"DISC-\d{3}", ident):
            problems.append(f"register: `{ident or '(no id)'}` is not a DISC-nnn finding id from "
                            f"docs/charter/WP-00_BASELINE.md")
            continue
        if ident in seen:
            problems.append(f"{ident}: listed twice in the register")
            continue
        seen.add(ident)

        severity = str(entry.get("severity") or "").strip()
        if severity not in SEVERITIES:
            problems.append(f"{ident}: severity `{severity or '?'}` is not S1 or S2 - the register "
                            f"carries the defects whose regression is mandatory; S3/S4 stay in the "
                            f"baseline audit")
        status = str(entry.get("status") or "").strip()
        if status not in ("resolved", "open"):
            problems.append(f"{ident}: status `{status or '?'}` must be `resolved` or `open`")
        if not str(entry.get("summary") or "").strip():
            problems.append(f"{ident}: no summary - a reader of a red build needs the defect, not the id")

        test = str(entry.get("test") or "").strip()
        if status == "open":
            if test and test != "pending":
                problems.append(f"{ident}: status is `open` but a test is named ({test}) - either the "
                                f"test exists, in which case the defect is resolved, or it does not")
            if not str(entry.get("closes_when") or "").strip():
                problems.append(f"{ident}: an open defect needs `closes_when`, otherwise the entry is "
                                f"an apology that nobody reads")
            continue

        if not test:
            problems.append(f"{ident}: marked resolved with no regression test - TASK-LRAI-TST-014-04 "
                            f"requires the fix to stay fixed, not merely to have been made")
            continue
        if not str(entry.get("fixed_by") or "").strip():
            problems.append(f"{ident}: resolved without `fixed_by` - the reader of a red build needs "
                            f"the change that closed it, not only the id")
        module, _, function = test.partition("::")
        target = REPO / module
        if not target.exists():
            problems.append(f"{ident}: names {module}, which is not in the tree")
            continue
        if not module.startswith("tests/"):
            # A frontend or script-level test: existence is all this checker can honestly verify.
            if function:
                problems.append(f"{ident}: {module} is outside tests/, so no node id can be checked "
                                f"here - name the file and let its own runner assert the case")
            continue
        if function:
            if function not in _test_functions(target):
                problems.append(f"{ident}: {module} has no top-level function `{function}` - a renamed "
                                f"test is a lost regression, which is the whole failure mode here")
        elif not function and module.endswith(".py"):
            problems.append(f"{ident}: {module} names a module, not a test - write "
                            f"`{module}::test_the_case` so the pairing survives a renamed file")
        suite = owner.get(module)
        if suite and severity == "S1" and suite not in FAST_ENOUGH:
            problems.append(f"{ident}: an S1 regression sits in `{suite}`, which a reviewer is not "
                            f"waiting on - move {module} up or say why the defect was over-rated")
    return problems


# ---------------------------------------------------------------- the import graph

def source_areas() -> set[str]:
    """The names directly under `legalresearch` — the granularity the selection works at."""
    areas = {p.stem for p in SRC.glob("*.py")}
    areas |= {p.name for p in SRC.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
    return {a for a in areas if not a.startswith("_")}


def _module_file(root: Path, parts: list[str]) -> Path | None:
    """The file a dotted name inside `root` refers to, if the tree actually has it."""
    target = root.joinpath(*parts)
    for candidate in (target.with_suffix(".py"), target / "__init__.py"):
        if candidate.exists():
            return candidate
    return None


def _areas_imported(path: Path, root: Path, known: set[str],
                    siblings: set[str], seen: set[Path]) -> set[str]:
    """Every `legalresearch.<area>` this file reaches, following same-directory helpers too.

    Relative imports are resolved the way Python resolves them (`.` is the current package),
    because `from ..domain.enums import X` inside `providers/legal/` is a real edge that an
    absolute-name scan would miss.
    """
    if path in seen:
        return set()
    seen.add(path)
    pkg = path.relative_to(root).parts[:-1]
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError) as exc:
        raise SuiteError(f"{path.relative_to(REPO).as_posix()}: cannot be parsed ({exc})") from exc

    def follow(dotted: list[str]) -> set[str]:
        target = _module_file(root, dotted)
        return set() if target is None else _areas_imported(target, root, known, siblings, seen)

    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            parts = node.module.split(".") if node.module else []
            if not node.level and parts and parts[0] == PKG:
                if len(parts) > 1:
                    out.add(parts[1])
                else:  # `from legalresearch import deadline` names the area in the alias
                    for alias in node.names:
                        if alias.name in known:
                            out.add(alias.name)
                        elif alias.name in siblings:
                            out |= follow([alias.name])
                continue
            if not node.level and parts and parts[0] in siblings:
                out |= follow(parts)
                continue
            if node.level:
                base = pkg[: max(0, len(pkg) - (node.level - 1))]
                parts = list(base) + parts
            if parts:
                head = parts[0]
                if head in siblings:
                    out |= follow(parts)
                elif head in known:
                    out.add(head)
            else:  # `from . import cost` where the file sits at the package root
                for alias in node.names:
                    if alias.name in known:
                        out.add(alias.name)
                    elif alias.name in siblings:
                        out |= follow([alias.name])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == PKG and len(parts) > 1:
                    out.add(parts[1])
                elif parts[0] in siblings:
                    out |= follow(parts)
    return {a for a in out if a in known}


@functools.lru_cache(maxsize=1)
def src_edges() -> dict[str, set[str]]:
    """`area -> the areas it imports`, from the real import statements of every source file.

    Cached, because the graph is a property of the checkout and `--affected` may ask per path.
    """
    known = source_areas()
    edges: dict[str, set[str]] = defaultdict(set)
    for path in SRC.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        area = path.relative_to(SRC).parts[0] if len(path.relative_to(SRC).parts) > 1 else None
        if area is None:  # a module at the package root owns itself as its area
            area = path.stem
        for other in _areas_imported(path, SRC, known, set(), set()):
            if other != area:
                edges[area].add(other)
    return dict(edges)


@functools.lru_cache(maxsize=1)
def test_imports(tests_dir: Path = TESTS) -> dict[str, set[str]]:
    """`tests/test_x.py -> the areas it reaches`, following helper modules in tests/."""
    known = source_areas()
    siblings = {p.stem for p in tests_dir.glob("*.py")} - {"conftest"}
    out: dict[str, set[str]] = {}
    for path in sorted(tests_dir.glob("test_*.py")):
        # conftest is harness, not a dependency of one test: changing it selects everything.
        helpers = siblings - {path.stem}
        out[f"tests/{path.name}"] = _areas_imported(path, tests_dir, known, helpers, set())
    return out


def reachable_areas(changed: set[str]) -> set[str]:
    """The changed areas plus whoever imports them — one hop, as documented above."""
    importers: dict[str, set[str]] = defaultdict(set)
    for area, deps in src_edges().items():
        for dep in deps:
            importers[dep].add(area)
    return changed | {caller for area in changed for caller in importers.get(area, set())}


def tests_for_paths(paths: list[str], suites: dict[str, list[str]]) -> tuple[list[str], str]:
    """(pytest args, a one-line reason). Empty args means nothing here is reachable by an import."""
    all_tests = run_set(suites, "full")
    args: list[str] = []
    changed: set[str] = set()

    for raw in paths:
        rel = Path(str(raw).replace("\\", "/")).as_posix().lstrip("./")
        if rel in HARNESS:
            return all_tests, f"{rel} is part of the test harness, so no selection can be trusted"
        if rel.startswith("tests/") and Path(rel).name.startswith("test_"):
            if rel in all_tests and rel not in args:
                args.append(rel)
            continue
        area = _changed_area(rel)
        if area:
            changed.add(area)

    if changed:
        reach = reachable_areas(changed)
        for module, areas in test_imports().items():
            if areas & reach and module in all_tests and module not in args:
                args.append(module)
        why = f"{', '.join(sorted(changed))} touches {len(reach)} area(s)"
    else:
        why = "no changed file is a module under src/legalresearch"

    order = {name: index for index, name in enumerate(all_tests)}
    args.sort(key=lambda name: order[name])
    return args, why


def _changed_area(rel: str) -> str | None:
    rel = rel.replace("\\", "/").lstrip("./")
    prefix = f"src/{PKG}/"
    if not rel.startswith(prefix):
        return None
    parts = rel[len(prefix):].split("/")
    return parts[0] if len(parts) > 1 else (Path(parts[0]).stem if parts and parts[0] else None)


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check and select CI test suites.")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--list", metavar="SUITE", help="print the pytest args for a suite's run-set")
    parser.add_argument("--affected", nargs="*", metavar="PATH",
                        help="print the test modules these changed paths reach")
    parser.add_argument("--affected-from", type=Path, metavar="FILE",
                        help="read the changed paths from a file, one per line (no shell quoting)")
    parser.add_argument("--union", metavar="SUITE",
                        help="with --affected: also emit this suite's run-set, so a narrow "
                             "selection can add tests but never replace the rules")
    opts = parser.parse_args(argv)

    try:
        suites = load_suites(opts.config)
        register = load_regressions()
        problems = ownership_problems(suites, modules_on_disk())
        problems += regression_problems(register, suites)
    except SuiteError as exc:
        print(f"ci suites: {exc}", file=sys.stderr)
        return 1
    if problems:
        print(f"config/ci_suites.yaml and config/ci_regressions.yaml do not hold "
              f"({len(problems)} problem(s)):", file=sys.stderr)
        for line in problems:
            print(f"  - {line}", file=sys.stderr)
        return 1

    if opts.list:
        try:
            args = run_set(suites, opts.list)
        except SuiteError as exc:
            print(f"ci suites: {exc}", file=sys.stderr)
            return 2
        print(" ".join(args))
        print(f"--list {opts.list}: {len(args)} module(s)", file=sys.stderr)
        return 0

    if opts.affected is not None or opts.affected_from is not None:
        paths = list(opts.affected or [])
        if opts.affected_from is not None:
            try:
                lines = opts.affected_from.read_text(encoding="utf-8").splitlines()
            except OSError as exc:
                print(f"ci suites: cannot read {opts.affected_from} ({exc})", file=sys.stderr)
                return 2
            paths += [line.strip() for line in lines if line.strip()]
        args, why = tests_for_paths(paths, suites)
        if opts.union:
            try:
                base = run_set(suites, opts.union)
            except SuiteError as exc:
                print(f"ci suites: {exc}", file=sys.stderr)
                return 2
            order = {name: index for index, name in enumerate(run_set(suites, "full"))}
            args = sorted(dict.fromkeys(base + args),
                          key=lambda name: order.get(name, len(order)))
            why += f", unioned with the {opts.union} run-set"
        print(" ".join(args))
        print(f"--affected: {len(args)} module(s) - {why}", file=sys.stderr)
        return 0

    counts = {name: len(run_set(suites, name)) for name in ORDER}
    resolved = [e for e in register if str(e.get("status")) == "resolved"]
    open_ids = [str(e.get("id")) for e in register if str(e.get("status")) != "resolved"]
    print(
        "ci suites: {} modules, each owned once - {}".format(
            len(modules_on_disk()), ", ".join(f"{n} run-set {c}" for n, c in counts.items())),
        file=sys.stderr,
    )
    print(
        "defect register: {} S1/S2 defect(s) with a regression test, {} open [{}]".format(
            len(resolved), len(open_ids), ", ".join(open_ids) or "none"),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
