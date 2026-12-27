"""LRAI-AUD-006: canonical requirements traceability register.

Joins the three parsed artefacts that already exist in this folder --
  goal-register.json            164 goals, 899 TASK-* ids, TC-* ids per goal
  requirements-traceability.csv 62 REQ-* ids with their mapped goals
  goal-status.json              the verified status + evidence recorded by status.py
-- into one row per implementation task, plus a summary that exposes the gaps the charter
cares about (a task with no test id, a goal with no requirement, a requirement with no goal).

Nothing is invented: a cell is empty when the charter text did not supply it.

Usage: python build_traceability.py
"""
from __future__ import annotations

import csv
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOALS = HERE / "goal-register.json"
REQS = HERE / "requirements-traceability.csv"
STATUS = HERE / "goal-status.json"
OUT_CSV = HERE / "traceability.csv"
OUT_MD = HERE / "TRACEABILITY.md"

TC_ANY = re.compile(r"TC-LRAI-[A-Z0-9]+-\d{2}(?:-\d+)?")


def load_status() -> dict:
    if not STATUS.exists():
        return {}
    raw = json.loads(STATUS.read_text(encoding="utf-8"))
    entries = raw.get("entries", raw) if isinstance(raw, dict) else raw
    out = {}
    if isinstance(entries, dict):
        for gid, e in entries.items():
            out[gid] = e if isinstance(e, dict) else {"status": str(e)}
    elif isinstance(entries, list):
        for e in entries:
            if isinstance(e, dict) and e.get("goal"):
                out[e["goal"]] = e
    return out


def main() -> int:
    goals = json.loads(GOALS.read_text(encoding="utf-8"))
    status = load_status()

    req_by_goal: dict[str, list[str]] = defaultdict(list)
    req_meta: dict[str, dict] = {}
    with REQS.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            rid = row["req_id"]
            req_meta[rid] = {"requirement": row["requirement"], "wave": row["source_wave"]}
            for gid in (row.get("mapped_goal_ids") or "").split():
                req_by_goal[gid].append(rid)

    rows = []
    for g in goals:
        gid = g["id"]
        greqs = sorted(set(g.get("reqs") or []) | set(req_by_goal.get(gid, [])))
        gtests = sorted(set(TC_ANY.findall(" ".join([g.get("qatests") or "", g.get("tc") or ""]))))
        st = status.get(gid, {})
        tasks = g.get("tasks") or []
        for idx, t in enumerate(tasks, 1):
            text = t["text"] if isinstance(t, dict) else str(t)
            tid = t["id"] if isinstance(t, dict) else f"TASK-{gid}-{idx:02d}"
            inline_tc = sorted(set(TC_ANY.findall(text)))
            rows.append({
                "task_id": tid,
                "goal_id": gid,
                "goal_title": g.get("title", ""),
                "domain": g.get("domain", ""),
                "work_package": g.get("wp", ""),
                "priority": g.get("priority", ""),
                "task_text": re.sub(r"\s+", " ", text).strip(),
                "req_ids": " ".join(greqs + inline_tc[:0]),
                "req_count": len(greqs),
                "tc_ids": " ".join(sorted(set(gtests) | set(inline_tc))),
                "tc_count": len(set(gtests) | set(inline_tc)),
                "charter_status": g.get("status", ""),
                "verified_status": st.get("status", "unknown"),
                "evidence": re.sub(r"\s+", " ", st.get("evidence", "")).strip(),
                "evidence_refs": " ".join([st.get("req")] if st.get("req") else []),
            })

    with OUT_CSV.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    by_wp = Counter(r["work_package"] for r in rows)
    by_prio = Counter(r["priority"] for r in rows)
    by_status = Counter(r["verified_status"] for r in rows)
    no_test = [r for r in rows if not r["tc_count"]]
    goals_no_test = sorted({r["goal_id"] for r in no_test})
    goals_no_req = sorted({r["goal_id"] for r in rows if not r["req_count"]})
    p0_no_test = [r for r in no_test if r["priority"] == "P0"]
    covered_reqs = {q for r in rows for q in r["req_ids"].split()}
    unmapped_reqs = sorted(set(req_meta) - covered_reqs)

    lines = [
        "# Canonical traceability register",
        "",
        f"Generated {time.strftime('%Y-%m-%d %H:%M')} by `docs/charter/build_traceability.py`. "
        "Row grain: one charter implementation task. Machine-readable copy: `traceability.csv`.",
        "",
        "## Totals",
        "",
        f"- goals: {len(goals)} · tasks: {len(rows)} · requirements: {len(req_meta)}",
        f"- priorities: " + ", ".join(f"{k} {v}" for k, v in sorted(by_prio.items())),
        f"- work packages: " + ", ".join(f"{k} {v}" for k, v in sorted(by_wp.items())),
        f"- verified status recorded so far: " + ", ".join(f"{k} {v}" for k, v in by_status.most_common()),
        "",
        "## Coverage gaps",
        "",
        f"- tasks with no `TC-*` test id anywhere on their goal card: **{len(no_test)}** "
        f"({len(goals_no_test)} goals); P0 among them: **{len(p0_no_test)}**",
        f"- goals mapped to no requirement: **{len(goals_no_req)}**"
        + (f" -- {', '.join(goals_no_req[:12])}" if goals_no_req else ""),
        f"- requirements reached by no task: **{len(unmapped_reqs)}**"
        + (f" -- {', '.join(unmapped_reqs[:12])}" if unmapped_reqs else ""),
        "",
        "## Per work package",
        "",
        "| WP | tasks | P0 | P1 | P2 | tasks without a TC id | goals with recorded status |",
        "|---|---|---|---|---|---|---|",
    ]
    for wp in sorted(by_wp):
        sub = [r for r in rows if r["work_package"] == wp]
        lines.append(
            f"| {wp} | {len(sub)} | {sum(1 for r in sub if r['priority'] == 'P0')} | "
            f"{sum(1 for r in sub if r['priority'] == 'P1')} | "
            f"{sum(1 for r in sub if r['priority'] == 'P2')} | "
            f"{sum(1 for r in sub if not r['tc_count'])} | "
            f"{len({r['goal_id'] for r in sub if r['verified_status'] != 'unknown'})} / {len({r['goal_id'] for r in sub})} |")

    lines += [
        "",
        "## Recorded goal statuses",
        "",
        "| goal | status | requirements | evidence anchor |",
        "|---|---|---|---|",
    ]
    for gid, st in sorted(status.items()):
        ev = re.sub(r"\s+", " ", st.get("evidence", ""))[:150]
        refs = (st.get("req") or "")
        lines.append(f"| {gid} | {st.get('status', 'unknown')} | {refs} | {ev} |")

    lines += [
        "",
        "## Reading notes",
        "",
        "- A task inherits the `TC-*` ids its goal card lists. The charter attaches tests at goal "
        "granularity, so a goal with three tasks and two test ids does not mean one task is untested -- "
        "it means the mapping is not yet task-level. Closing that gap is LRAI-TST-001 work, and the "
        "`tc_count = 0` column is the shortest list of where to start.",
        "- `verified_status` comes only from `status.py`, i.e. from evidence recorded against the live "
        "checkout. The charter's own `charter_status` column keeps its `UNKNOWN -- audit required` "
        "default visible so nobody mistakes the document's assumption for a finding.",
        "- Requirements are reached through their mapped goals, which is how the charter's Appendix A "
        "defines the link; there is no task-level requirement text in the source document.",
        "",
    ]
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"tasks={len(rows)} goals={len(goals)} reqs={len(req_meta)}")
    print(f"no-test tasks={len(no_test)} (P0 {len(p0_no_test)}) | goals w/o req={len(goals_no_req)} | reqs unreached={len(unmapped_reqs)}")
    print("wrote", OUT_CSV.name, "and", OUT_MD.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
