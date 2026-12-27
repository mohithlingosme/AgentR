"""Parse the Master Charter text into a structured goal/task register."""
import json
import re
import sys
from pathlib import Path

SRC = Path(__file__).with_name("charter-raw.txt")
text = SRC.read_text(encoding="utf-8", errors="replace")
lines = text.splitlines()

CARD = re.compile(r"^(LRAI-[A-Z0-9]+-\d{3})\s+--\s+(.+)$")
TASK = re.compile(r"^(TASK-LRAI-[A-Z0-9]+-\d{3}-\d{2})\s+(.*)$")
STOP = re.compile(
    r"^(Final acceptance objective:|Dependencies and sequencing:|Source requirement traceability:|"
    r"Related QA/test references:|Proposed goal-level test IDs:|Implementation guardrail|"
    r"Ownership and planning:|Why this goal exists:|Implementation tasks)"
)

cards = []
current = None
mode = None
buf = {}

def flush_task():
    if current and buf.get("task_id"):
        current["tasks"].append({"id": buf["task_id"], "text": " ".join(buf["task"]).strip()})
    buf.pop("task_id", None)
    buf["task"] = []

def flush_card():
    if not current:
        return
    flush_task()
    for key in ("why", "objective", "deps", "reqs", "tc", "guardrail"):
        if buf.get(key):
            current[key] = " ".join(buf[key]).strip()
    cards.append(current)

for raw in lines:
    line = raw.strip()
    if not line:
        continue
    if line.startswith(("LEXRESEARCH AI |", "DEVELOPER PLANNING CHARTER")):
        continue
    m = CARD.match(line)
    if m:
        flush_card()
        current = {
            "id": m.group(1),
            "title": m.group(2).strip(),
            "priority": None,
            "wp": None,
            "domain": m.group(1).split("-")[1],
            "status": "UNKNOWN",
            "tasks": [],
        }
        buf = {"task": []}
        mode = "head"
        continue
    if current is None:
        continue
    if mode == "head":
        pm = re.search(r"Priority\s+(P[012])", line)
        wm = re.search(r"Work package\s+(WP-\d\d)", line)
        if pm:
            current["priority"] = pm.group(1)
        if wm:
            current["wp"] = wm.group(1)
        sm = re.search(r"Current status\s+(.+)$", line)
        if sm:
            current["status"] = sm.group(1).strip()
        dm = re.search(r"Domain\s+(.+?)(?:\s+Current status|$)", line)
        if dm and current["domain"] in {"AUD"}:
            pass
        if "Why this goal exists" in line:
            mode = "why"
            buf["why"] = [line.split("Why this goal exists:", 1)[-1].strip()]
        elif "Implementation tasks" in line:
            mode = "tasks"
        continue
    if line.startswith("Why this goal exists:"):
        mode = "why"
        buf["why"] = [line.split(":", 1)[-1].strip()]
        continue
    if line.startswith("Implementation tasks"):
        mode = "tasks"
        continue
    if line.startswith("Final acceptance objective:"):
        mode = "objective"
        buf["objective"] = [line.split(":", 1)[-1].strip()]
        continue
    if line.startswith("Dependencies and sequencing:"):
        mode = "deps"
        buf["deps"] = [line.split(":", 1)[-1].strip()]
        continue
    if line.startswith("Source requirement traceability:"):
        mode = "reqs"
        buf["reqs"] = [line.split(":", 1)[-1].strip()]
        continue
    if line.startswith("Related QA/test references:"):
        mode = "qatests"
        buf["qatests"] = [line.split(":", 1)[-1].strip()]
        continue
    if line.startswith("Proposed goal-level test IDs:"):
        mode = "tc"
        buf["tc"] = [line.split(":", 1)[-1].strip()]
        continue
    if line.startswith("Implementation guardrail"):
        mode = "guardrail"
        buf["guardrail"] = [line.split("way:", 1)[-1].strip()]
        continue
    if line.startswith("Ownership and planning:"):
        mode = None
        continue
    if STOP.match(line):
        continue
    tm = TASK.match(line)
    if tm:
        flush_task()
        buf["task_id"] = tm.group(1)
        buf["task"] = [tm.group(2)]
        mode = "tasks"
        continue
    if mode == "tasks" and buf.get("task_id"):
        buf["task"].append(line)
    elif mode in ("why", "objective", "deps", "reqs", "qatests", "tc", "guardrail"):
        buf[mode].append(line)
flush_card()

out = Path(__file__).with_name("goal-register.json")
out.write_text(json.dumps(cards, indent=1, ensure_ascii=False), encoding="utf-8")

total_tasks = sum(len(c["tasks"]) for c in cards)
uniq = {c["id"]: c for c in cards}
print(f"cards parsed: {len(cards)}  unique goal ids: {len(uniq)}  tasks: {total_tasks}")
prio = {}
wp = {}
for c in uniq.values():
    prio[c["priority"]] = prio.get(c["priority"], 0) + 1
    wp[c["wp"]] = wp.get(c["wp"], 0) + 1
print("priority:", prio)
print("work packages:", dict(sorted(wp.items())))
missing = [c["id"] for c in uniq.values() if not c["tasks"]]
print("goals with no tasks:", len(missing), missing[:10])
if len(sys.argv) > 1 and sys.argv[1] == "--csv":
    import csv
    with Path(__file__).with_name("goal-register.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["goal_id", "title", "priority", "wp", "domain", "tasks", "status", "requirements"])
        for c in uniq.values():
            w.writerow([c["id"], c["title"], c["priority"], c["wp"], c["domain"], len(c["tasks"]),
                        c["status"], c.get("reqs", "")])
    print("csv written")
