"""Type checking as a ratchet, not as a badge (TASK-LRAI-TST-014-03).

`mypy src/legalresearch` reports hundreds of errors on this tree today — mostly SQLAlchemy
`Mapped[...]` inference and FastAPI route return annotations, not correctness bugs. Two honest
options existed: leave types out of CI, or gate on the debt instead of pretending it is gone. This
script does the second.

    python scripts/check_types.py                     # exit 1 if the count grew past the ceiling
    python scripts/check_types.py --report build/mypy.txt

The ceiling is a number measured from the tree, dated, with the tool version recorded next to it.
It only ever moves down: when the count falls below the ceiling the script says so and CI passes,
so the debt shrinks in the open instead of hiding behind a stale figure. Raising it needs a reason
in the same commit, which is the point — the alternative is a check that was switched off.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TARGETS = ["src/legalresearch"]

#: measured 2026-12-18 with mypy 1.18.2 (`python -m mypy --ignore-missing-imports src/legalresearch`)
#:
#: 745 -> 746 on 2026-12-18, the first raise, with the reason here as the docstring demands: the
#: closest-work route (`api/routes/questions.py:336`) returns `deps.refuse(...)`, a `JSONResponse`,
#: from a `-> dict` handler. FastAPI refuses a `dict | JSONResponse` annotation as a response model,
#: and every existing refusal in this codebase already pays the same error (6 more in that file
#: alone), so the honest count of the pattern went up by one when the pattern was used again. The
#: fix is a typed refusal return across the API, which is the `response_model=` debt recorded in
#: `docs/API_CONVENTIONS.md` §8 - not a suppression, and not this ceiling staying stale.
CEILING = 746

ERROR_LINE = re.compile(r": error: ")


def run_mypy(extra: list[str] | None = None) -> tuple[int, str]:
    cmd = [sys.executable, "-m", "mypy", "--ignore-missing-imports", "--no-color-output",
           "--no-error-summary", *(extra or []), *TARGETS]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO)
    except OSError as exc:
        raise SystemExit(
            f"mypy could not run ({exc}). CI installs it from requirements-dev.txt; locally: "
            f"python -m pip install -r requirements-dev.txt") from exc
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail when the mypy error count grows.")
    parser.add_argument("--report", type=Path, help="write the full mypy output here")
    parser.add_argument("--ceiling", type=int, default=CEILING)
    parser.add_argument("--update-ceiling", action="store_true",
                        help="print the measured count so the constant can be tightened")
    opts = parser.parse_args(argv)

    code, output = run_mypy()
    if "No such file" in output or "program not found" in output.lower():
        print(output.strip()[:400], file=sys.stderr)
        return 2

    errors = [line for line in output.splitlines() if ERROR_LINE.search(line)]
    count = len(errors)

    # A ratchet that could not run is not a passing ratchet. In a virtualenv without the dev
    # dependencies, `python -m mypy` prints "No module named mypy" and exits 1, which yields zero
    # error lines and a check that proudly reports the debt as gone. Anything that is not mypy's own
    # 0 (clean) or 1 (errors listed) is a broken tool, and exit 1 with nothing parseable is the same
    # failure wearing a different hat.
    if code not in (0, 1) or "No module named mypy" in output or (code == 1 and count == 0):
        print("mypy produced no reportable run. CI installs it from requirements-dev.txt; locally: "
              "python -m pip install -r requirements-dev.txt", file=sys.stderr)
        print((output.strip() or f"(no output, exit {code})")[:400], file=sys.stderr)
        return 2
    if opts.report:
        opts.report.parent.mkdir(parents=True, exist_ok=True)
        opts.report.write_text(output, encoding="utf-8")

    if opts.update_ceiling:
        print(f"measured {count} mypy error(s); ceiling is currently {opts.ceiling}")
        return 0

    print(f"types: {count} mypy error(s), ceiling {opts.ceiling} "
          f"({'debt unchanged' if count == opts.ceiling else 'below the ceiling' if count < opts.ceiling else 'OVER'})")
    if count < opts.ceiling:
        print(f"  the ceiling is stale at {opts.ceiling}: tighten it to {count} so the next "
              f"regression is visible. (Not a failure — the ratchet only forbids growth.)",
              file=sys.stderr)
    if count > opts.ceiling:
        worst = errors[:40]
        print(f"  {count - opts.ceiling} new error(s) past the ceiling. First {len(worst)}:",
              file=sys.stderr)
        for line in worst:
            print(f"    {line}", file=sys.stderr)
        print("  Fix them, or raise CEILING in scripts/check_types.py with the reason in the commit: "
              "an unexplained ceiling raise is how the check stops meaning anything.", file=sys.stderr)
        return 1
    # mypy exits 1 whenever it reports an error, which the ceiling already accounts for.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
