"""Record verified goal status with evidence, and emit the status register.

Charter statuses (Part I, "Implementation status definitions"):
  unknown | verified-working | working-with-limitations | partially-implemented
  broken | configuration-dependent | not-implemented | proposed

Usage:
  python status.py set LRAI-AUD-001 verified-working "evidence text" [--req REQ-052]
  python status.py report
"""
import argparse
import csv
import json
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REG = HERE / "goal-register.json"
STATE = HERE / "goal-status.json"
OUT = HERE / "goal-status.csv"

VALID = {
    "unknown", "verified-working", "working-with-limitations", "partially-implemented",
    "broken", "configuration-dependent", "not-implemented", "proposed",
}


def load_register():
    return {c["id"]: c for c in json.loads(REG.read_text(encoding="utf-8"))}


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {}


def save_state(state):
    STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    write_csv(state)


def write_csv(state):
    reg = load_register()
    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["goal_id", "title", "priority", "wp", "domain", "tasks",
                    "charter_status", "verified_status", "requirements", "evidence", "verified_on"])
        for gid in sorted(reg):
            c = reg[gid]
            s = state.get(gid, {})
            w.writerow([gid, c["title"], c["priority"], c["wp"], c["domain"], len(c["tasks"]),
                        "UNKNOWN", s.get("status", "unknown"), c.get("reqs", ""),
                        s.get("evidence", ""), s.get("on", "")])


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("goal_id")
    s.add_argument("status")
    s.add_argument("evidence")
    s.add_argument("--req", default="")
    r = sub.add_parser("report")
    r.add_argument("--wp", default="")
    r.add_argument("--priority", default="")
    a = p.parse_args()

    reg = load_register()
    if a.cmd == "set":
        if a.goal_id not in reg:
            raise SystemExit(f"unknown goal id: {a.goal_id}")
        if a.status not in VALID:
            raise SystemExit(f"invalid status: {a.status}")
        state = load_state()
        entry = state.get(a.goal_id, {})
        entry.update({"status": a.status, "evidence": a.evidence, "on": date.today().isoformat()})
        if a.req:
            entry["req"] = a.req
        state[a.goal_id] = entry
        save_state(state)
        print(f"{a.goal_id} -> {a.status}")
        return

    state = load_state()
    counts = {}
    rows = []
    for gid in sorted(reg):
        c = reg[gid]
        if a.wp and c["wp"] != a.wp:
            continue
        if a.priority and c["priority"] != a.priority:
            continue
        st = state.get(gid, {}).get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1
        rows.append((gid, c["wp"], c["priority"], st, c["title"]))
    for row in rows:
        print(" ".join(str(x) for x in row))
    print("---")
    print("total", len(rows), counts)


if __name__ == "__main__":
    main()
    write_csv(load_state())
