"""Parse Appendix A (REQ-001..REQ-062) traceability matrix into CSV."""
import csv
import re
from pathlib import Path

src = Path(__file__).with_name("charter-raw.txt")
lines = src.read_text(encoding="utf-8", errors="replace").splitlines()

start = next(i for i, l in enumerate(lines) if l.startswith("Appendix A --"))
end = next(i for i, l in enumerate(lines) if i > start and l.startswith("Appendix B --"))
body = lines[start:end]

REQ = re.compile(r"^(REQ-\d{3})\s*(.*)$")
WAVE = re.compile(r"^P[012](?:\s*/\s*P[012])?$")
GOAL = re.compile(r"LRAI-[A-Z0-9]+-\d{3}")

rows = []
cur = None
for raw in body:
    line = raw.strip()
    if not line or line.startswith(("LEXRESEARCH AI |", "DEVELOPER PLANNING CHARTER")):
        continue
    m = REQ.match(line)
    if m:
        if cur:
            rows.append(cur)
        cur = {"req": m.group(1), "text": m.group(2).strip(), "wave": "", "goals": []}
        if WAVE.match(cur["text"]):
            cur["wave"], cur["text"] = cur["text"], ""
        continue
    if cur is None:
        continue
    ids = GOAL.findall(line)
    if ids:
        cur["goals"].extend(ids)
        rest = GOAL.sub("", line).strip(" ,")
        if rest and not cur["text"]:
            cur["text"] = rest
    elif WAVE.match(line) and not cur["wave"]:
        cur["wave"] = line
    elif line.startswith(("The source requirement", "planning reference", "renumbered", "Source wave")):
        continue
    else:
        cur["text"] = (cur["text"] + " " + line).strip()
if cur:
    rows.append(cur)

seen = {}
for r in rows:
    if r["req"] in seen:
        seen[r["req"]]["goals"].extend(r["goals"])
    else:
        seen[r["req"]] = r
ordered = [seen[k] for k in sorted(seen)]

out = Path(__file__).with_name("requirements-traceability.csv")
with out.open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["req_id", "requirement", "source_wave", "mapped_goal_count", "mapped_goal_ids"])
    for r in ordered:
        goals = sorted(set(g.strip(", ") for g in r["goals"]))
        w.writerow([r["req"], re.sub(r"\s+", " ", r["text"]).strip(), r["wave"], len(goals), " ".join(goals)])

print(f"requirements parsed: {len(ordered)}")
missing = [f"REQ-{i:03d}" for i in range(1, 63) if f"REQ-{i:03d}" not in seen]
print("missing:", missing)
nocov = [r["req"] for r in ordered if not r["goals"]]
print("requirements with no mapped goal:", nocov)
reg = Path(__file__).with_name("goal-register.json")
import json
cards = {c["id"] for c in json.loads(reg.read_text(encoding="utf-8"))}
dangling = sorted({g for r in ordered for g in r["goals"] if g.strip(", ") not in cards})
print("mapped IDs with no goal card:", len(dangling), dangling[:12])
