"""Five final product release acceptance gates (LRAI-REL-001).

`config/release_gates.json` owns the gate record: exact build/SHA, one entry per mandatory gate
(GATE-PRODUCT, GATE-ENGINEERING, GATE-QA, GATE-SECURITY, GATE-RELEASE), the named reviewer and
decision once signed, and the evidence bundle attached to each gate. This script validates that
record and reports a per-gate result:

    python scripts/check_release_gates.py                 # human-readable gate lines + verdict
    python scripts/check_release_gates.py --json          # the same as JSON
    python scripts/check_release_gates.py --as-of 2026-12-20

Exit codes: 0 accepted (with or without explicit waivers), 1 a mandatory gate is FAIL or PENDING
so release is blocked, 2 the record itself is invalid or usage is wrong.

Three rules are enforced rather than described:

**No averaging.** There is no numeric readiness score and no way for four passing gates to offset
one failing gate; any FAIL or PENDING mandatory gate blocks release outright.

**No unnamed sign-off.** PASS, FAIL and WAIVED require a non-empty reviewer name and a decision
date. A PENDING gate must not name a reviewer. Evidence paths must exist inside the repository.

**No waiver for critical defects.** A waiver must name its gate, scope, rationale, approver,
approval date and expiry date; it must be unexpired as of the evaluation date, severity LOW, MEDIUM
or HIGH, and state `affects_critical_safety_or_data_integrity: false`. CRITICAL severity or a
critical safety/data-integrity effect is rejected; such defects always block release.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RECORD = REPO / "config" / "release_gates.json"

REQUIRED_GATES = (
    "GATE-PRODUCT",
    "GATE-ENGINEERING",
    "GATE-QA",
    "GATE-SECURITY",
    "GATE-RELEASE",
)
DECISIONS = ("PASS", "FAIL", "PENDING", "WAIVED")
EVIDENCE_KINDS = {"document", "test", "config", "script", "screenshot", "log", "benchmark"}
WAIVER_SEVERITIES = ("LOW", "MEDIUM", "HIGH")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def validate_record(record: object, root: Path = REPO, as_of: date | None = None) -> list[str]:
    """Return every structural, evidence, sign-off and waiver problem in the gate record."""
    as_of = as_of or date.today()
    problems: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]

    if record.get("schema_version") != 1:
        problems.append("schema_version must be 1")

    release = record.get("release")
    if not isinstance(release, dict):
        problems.append("release must be an object with version, commit_sha, schema_head, environment, recorded_on")
    else:
        for key in ("version", "commit_sha", "schema_head", "environment", "recorded_on"):
            value = release.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"release.{key} must be a non-empty string")
        sha = release.get("commit_sha")
        if isinstance(sha, str) and sha.strip() and not SHA_RE.fullmatch(sha):
            problems.append("release.commit_sha must be a full 40-character lowercase git SHA")
        if _parse_date(release.get("recorded_on")) is None:
            problems.append("release.recorded_on must be a YYYY-MM-DD date")

    root_resolved = Path(root).resolve()
    gates = record.get("gates")
    gate_by_id: dict[str, dict] = {}
    gate_ids: list[str] = []
    if not isinstance(gates, list):
        problems.append("gates must be a list")
    else:
        for index, gate in enumerate(gates):
            if not isinstance(gate, dict):
                problems.append(f"gates[{index}] must be an object")
                continue
            gate_id = gate.get("id")
            if not isinstance(gate_id, str) or not gate_id.strip():
                problems.append(f"gates[{index}].id must be a non-empty string")
                continue
            gate_ids.append(gate_id)
            gate_by_id[gate_id] = gate
            if gate.get("mandatory") is not True:
                problems.append(f"{gate_id}: mandatory must be true")
            for key in ("title", "owner_role", "criteria"):
                if not isinstance(gate.get(key), str) or not gate[key].strip():
                    problems.append(f"{gate_id}: {key} must be a non-empty string")
            decision = gate.get("decision")
            if decision not in DECISIONS:
                problems.append(f"{gate_id}: decision must be one of {', '.join(DECISIONS)}")
            reviewer = gate.get("reviewer")
            decided_at = gate.get("decided_at")
            if decision == "PENDING":
                if reviewer is not None:
                    problems.append(f"{gate_id}: a PENDING gate must not name a reviewer")
                if decided_at is not None:
                    problems.append(f"{gate_id}: a PENDING gate must not carry a decided_at date")
            elif decision in ("PASS", "FAIL", "WAIVED"):
                if not isinstance(reviewer, str) or not reviewer.strip():
                    problems.append(f"{gate_id}: a {decision} decision requires a named reviewer")
                if _parse_date(decided_at) is None:
                    problems.append(f"{gate_id}: a {decision} decision requires decided_at as YYYY-MM-DD")
            evidence = gate.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                problems.append(f"{gate_id}: at least one evidence item is required")
                continue
            for item_index, item in enumerate(evidence):
                where = f"{gate_id}.evidence[{item_index}]"
                if not isinstance(item, dict):
                    problems.append(f"{where}: must be an object with path and kind")
                    continue
                kind = item.get("kind")
                if kind not in EVIDENCE_KINDS:
                    problems.append(f"{where}: kind must be one of {', '.join(sorted(EVIDENCE_KINDS))}")
                rel = item.get("path")
                if not isinstance(rel, str) or not rel.strip():
                    problems.append(f"{where}: path must be a non-empty string")
                    continue
                rel_path = Path(rel)
                if rel_path.is_absolute() or ".." in rel_path.parts:
                    problems.append(f"{where}: path must stay inside the repository: {rel}")
                    continue
                target = (root_resolved / rel_path).resolve()
                try:
                    target.relative_to(root_resolved)
                except ValueError:
                    problems.append(f"{where}: path must stay inside the repository: {rel}")
                    continue
                if not target.exists():
                    problems.append(f"{where}: evidence path does not exist: {rel}")

        if gate_ids != list(REQUIRED_GATES):
            problems.append(
                "gates must be exactly "
                + ", ".join(REQUIRED_GATES)
                + " in that order; found "
                + (", ".join(gate_ids) if gate_ids else "none")
            )

    waivers = record.get("waivers")
    waived_gate_ids: set[str] = set()
    if not isinstance(waivers, list):
        problems.append("waivers must be a list (empty when no waiver is claimed)")
    else:
        seen_ids: set[str] = set()
        for index, waiver in enumerate(waivers):
            where = f"waivers[{index}]"
            if not isinstance(waiver, dict):
                problems.append(f"{where}: must be an object")
                continue
            waiver_id = waiver.get("id")
            if not isinstance(waiver_id, str) or not waiver_id.strip():
                problems.append(f"{where}: id must be a non-empty string")
            elif waiver_id in seen_ids:
                problems.append(f"{where}: duplicate waiver id {waiver_id}")
            else:
                seen_ids.add(waiver_id)
                where = f"waiver {waiver_id}"
            gate_id = waiver.get("gate_id")
            if gate_id not in gate_by_id:
                problems.append(f"{where}: gate_id must name one of the five gates")
            else:
                waived_gate_ids.add(gate_id)
                gate = gate_by_id.get(gate_id, {})
                if gate.get("decision") != "WAIVED":
                    problems.append(
                        f"{where}: refers to {gate_id} whose decision is {gate.get('decision')}, not WAIVED"
                    )
            for key in ("scope", "rationale", "approved_by"):
                value = waiver.get(key)
                if not isinstance(value, str) or not value.strip():
                    problems.append(f"{where}: {key} must be a non-empty string")
            approved_at = _parse_date(waiver.get("approved_at"))
            expires_on = _parse_date(waiver.get("expires_on"))
            if approved_at is None:
                problems.append(f"{where}: approved_at must be a YYYY-MM-DD date")
            if expires_on is None:
                problems.append(f"{where}: expires_on must be a YYYY-MM-DD date")
            if approved_at is not None and expires_on is not None and expires_on <= approved_at:
                problems.append(f"{where}: expires_on must be after approved_at")
            if expires_on is not None and expires_on < as_of:
                problems.append(f"{where}: expired on {expires_on.isoformat()} (as of {as_of.isoformat()})")
            severity = waiver.get("severity")
            if severity not in WAIVER_SEVERITIES:
                problems.append(f"{where}: severity must be one of {', '.join(WAIVER_SEVERITIES)}; CRITICAL cannot be waived")
            affects_critical = waiver.get("affects_critical_safety_or_data_integrity")
            if affects_critical is not False:
                problems.append(
                    f"{where}: must state affects_critical_safety_or_data_integrity: false; "
                    "critical safety or data-integrity defects cannot be waived"
                )

    for gate_id, gate in gate_by_id.items():
        if gate.get("decision") == "WAIVED" and gate_id not in waived_gate_ids:
            problems.append(f"{gate_id}: decision WAIVED requires a matching waiver entry")

    return problems


def evaluate_record(record: object, root: Path = REPO, as_of: date | None = None) -> dict:
    """Evaluate the gate record without averaging; report every gate and the single verdict."""
    as_of = as_of or date.today()
    problems = validate_record(record, root=root, as_of=as_of)
    gates_in = record.get("gates") if isinstance(record, dict) else None
    waivers_in = record.get("waivers") if isinstance(record, dict) else None
    gates_in = gates_in if isinstance(gates_in, list) else []
    waivers_in = waivers_in if isinstance(waivers_in, list) else []

    results: list[dict] = []
    blocking: list[str] = []
    for gate in gates_in:
        if not isinstance(gate, dict):
            continue
        gate_id = str(gate.get("id", ""))
        decision = gate.get("decision")
        waiver_ids = [
            str(waiver.get("id"))
            for waiver in waivers_in
            if isinstance(waiver, dict) and waiver.get("gate_id") == gate_id
        ]
        if decision == "PASS":
            effective = "PASS"
        elif decision == "WAIVED":
            effective = "WAIVED"
        elif decision in ("FAIL", "PENDING"):
            effective = "BLOCKING"
            blocking.append(gate_id)
        else:
            effective = "INVALID"
        results.append(
            {
                "id": gate_id,
                "title": gate.get("title"),
                "decision": decision,
                "effective": effective,
                "reviewer": gate.get("reviewer"),
                "decided_at": gate.get("decided_at"),
                "evidence_count": len(gate.get("evidence") or []),
                "waiver_ids": waiver_ids,
            }
        )

    if problems:
        verdict = "INVALID"
    elif blocking:
        verdict = "BLOCKED"
    elif any(row["effective"] == "WAIVED" for row in results):
        verdict = "ACCEPTED_WITH_WAIVERS"
    else:
        verdict = "ACCEPTED"

    release = record.get("release") if isinstance(record, dict) else None
    return {
        "verdict": verdict,
        "build": release if isinstance(release, dict) else None,
        "gates": results,
        "blocking_gates": blocking,
        "waivers": [
            {
                "id": waiver.get("id"),
                "gate_id": waiver.get("gate_id"),
                "scope": waiver.get("scope"),
                "approved_by": waiver.get("approved_by"),
                "expires_on": waiver.get("expires_on"),
                "severity": waiver.get("severity"),
            }
            for waiver in waivers_in
            if isinstance(waiver, dict)
        ],
        "problems": problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the five release acceptance gates.")
    parser.add_argument("--record", type=Path, default=RECORD, help="gate record JSON path")
    parser.add_argument("--root", type=Path, default=REPO, help="repository root for evidence paths")
    parser.add_argument("--as-of", dest="as_of", default=None, help="evaluation date YYYY-MM-DD")
    parser.add_argument("--json", action="store_true", help="print the evaluation report as JSON")
    args = parser.parse_args(argv)

    try:
        record = json.loads(args.record.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"check_release_gates: cannot read gate record: {exc}", file=sys.stderr)
        return 2

    if args.as_of:
        try:
            as_of = date.fromisoformat(args.as_of)
        except ValueError:
            print("check_release_gates: --as-of must be a YYYY-MM-DD date", file=sys.stderr)
            return 2
    else:
        as_of = date.today()

    report = evaluate_record(record, root=args.root, as_of=as_of)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        for row in report["gates"]:
            line = f"{row['id']}: {row['decision']} -> {row['effective']}"
            if row["reviewer"]:
                line += f" (reviewer: {row['reviewer']}, {row['decided_at']})"
            if row["waiver_ids"]:
                line += f" [waivers: {', '.join(row['waiver_ids'])}]"
            print(line)
        print(f"verdict: {report['verdict']}")
        if report["blocking_gates"]:
            print("blocking gates: " + ", ".join(report["blocking_gates"]))
        for problem in report["problems"]:
            print(f"problem: {problem}", file=sys.stderr)

    if report["verdict"] == "INVALID":
        return 2
    if report["verdict"] == "BLOCKED":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
