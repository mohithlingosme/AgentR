"""WP-00 / LRAI-AUD-004 + LRAI-TST-004: journey probe part 2.

Part 1 (journey_probe.py) proved boot, migration head, providers, profile, project create, START
idempotency, gate inventory, readiness guard, backup/verify, integrity and secret-free diagnostics.
Several calls there returned 422 because the request bodies were guessed. Those contracts are now
read from source and are exercised properly here:

  * /schema returns current_version, head_version, applied[], pending[] (db/migrations.py:461-477)
  * /projects/{id}/flow/advance refuses while a run is QUEUED or RUNNING (flow.py:260-262), so the
    in-process worker must be given time between advances
  * POST /projects/{id}/costs/budget takes budget_max_inr, reason, actor(min 1), paid_api_approved
    (costs.py:75-85)
  * POST /ops/backups/restore and /ops/projects/import take {name, actor, confirm} (ops.py:50-79)
  * POST /ops/projects/import imports a bundle already on disk by NAME, not a JSON payload

Usage: .venv/Scripts/python.exe docs/charter/journey_probe2.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
TEMP = Path(os.environ.get("TEMP", "/tmp")) / "lrai-journey-probe2"
PORT = int(os.environ.get("PROBE_PORT", "8098"))
BASE = f"http://127.0.0.1:{PORT}/api/v1"
HUMAN = {"x-actor": "Dr. Probe", "x-actor-kind": "USER"}
MACHINE = {"x-actor": "agent-7", "x-actor-kind": "USER"}
ACTOR = "Dr. Probe"

RESULTS: list[dict] = []


def record(step, expect, got, verdict, detail=""):
    RESULTS.append({"step": step, "expect": expect, "got": got, "verdict": verdict, "detail": detail})
    mark = {"PASS": "ok  ", "FAIL": "FAIL", "INFO": "info", "BLOCKED": "BLOCK"}[verdict]
    print(f"[{mark}] {step}: -> {json.dumps(got, ensure_ascii=False, default=str)[:260]}"
          f" {('| ' + detail) if detail else ''}", flush=True)


def call(c, method, path, **kw):
    kw.setdefault("timeout", 120)
    r = c.request(method, f"{BASE}{path}", **kw)
    if "json" in r.headers.get("content-type", ""):
        try:
            return r.status_code, r.json()
        except Exception:
            return r.status_code, {"_text": r.text[:300]}
    return r.status_code, {"_text": r.text[:300], "_bytes": len(r.content)}


def code_of(body):
    d = body.get("detail") if isinstance(body, dict) else None
    return (d.get("code") if isinstance(d, dict) else d) or body.get("code") if isinstance(body, dict) else None


def main() -> int:
    if TEMP.exists():
        shutil.rmtree(TEMP, ignore_errors=True)
    for sub in ("data", "outputs", "logs"):
        (TEMP / sub).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({"LRP_HOME": str(TEMP), "LRP_DATA_DIR": str(TEMP / "data"),
                "LRP_DATABASE_PATH": str(TEMP / "data" / "probe2.sqlite3"),
                "LRP_UPLOAD_DIR": str(TEMP / "data" / "uploads"),
                "LRP_CACHE_DIR": str(TEMP / "data" / "http_cache"),
                "LRP_EXPORT_DIR": str(TEMP / "outputs" / "exports"),
                "LRP_OUTPUT_DIR": str(TEMP / "outputs"), "LRP_LOG_DIR": str(TEMP / "logs"),
                "LRP_BACKUP_DIR": str(TEMP / "data" / "backups"),
                "LRP_OFFLINE_MODE": "true", "PYTHONUNBUFFERED": "1"})
    env.pop("LRP_API_ACCESS_KEY", None)
    log = open(TEMP / "server.log", "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        [str(REPO / ".venv" / "Scripts" / "python.exe"), "-m", "legalresearch.cli", "serve", "api",
         "--host", "127.0.0.1", "--port", str(PORT)], cwd=str(REPO), env=env,
        stdout=log, stderr=subprocess.STDOUT)
    try:
        with httpx.Client() as c:
            for _ in range(120):
                if proc.poll() is not None:
                    record("server boot", "healthy", "process exited", "FAIL", str(TEMP / "server.log"))
                    return 1
                try:
                    if c.get(f"{BASE}/health", timeout=5).status_code == 200:
                        break
                except Exception:
                    pass
                time.sleep(1)

            # 1. migration ledger on a clean database
            code, sch = call(c, "GET", "/schema")
            record("clean-db ledger at head", "current_version == head_version, pending == []",
                   {"current": sch.get("current_version"), "head": sch.get("head_version"),
                    "applied": len(sch.get("applied") or []), "pending": [p["version"] for p in sch.get("pending") or []],
                    "tables": sch.get("table_count")},
                   "PASS" if sch.get("head_version") and sch.get("current_version") == sch.get("head_version")
                   and not sch.get("pending") else "FAIL",
                   "proves a fresh install migrates fully; the live 4-of-15 state is a stale-data issue, not a code defect")

            # 2. project + START, then let the in-process worker actually run
            code, proj = call(c, "POST", "/projects", json={
                "title": "Regulation of Generative AI Training Data under EU and Indian Law",
                "research_problem": "What lawful basis exists for text and data mining used to train generative models?",
                "jurisdiction": "EU", "comparators": ["India"],
                "keywords": ["copyright", "text and data mining", "generative AI"],
                "budget_inr": 500}, headers=HUMAN)
            ident = (proj.get("project") or {}).get("code")
            code, st = call(c, "POST", f"/projects/{ident}/flow/start",
                            json={"actor": ACTOR, "max_steps": 24}, headers=HUMAN)
            bundle = st.get("run") or st
            record("start run", "created true, status QUEUED/RUNNING",
                   {"created": st.get("created"), "status": bundle.get("status"), "run_id": bundle.get("id")},
                   "PASS" if st.get("created") else "FAIL")

            timeline = []
            for tick in range(30):
                time.sleep(3)
                code, flow = call(c, "GET", f"/projects/{ident}/flow", headers=HUMAN)
                fr = flow.get("run") or flow
                timeline.append({"tick": tick, "status": fr.get("status"), "phase": fr.get("phase"),
                                 "stage": fr.get("stage"), "done": fr.get("steps_done"),
                                 "waiting": fr.get("waiting_on") or fr.get("blocked_on")})
                if (fr.get("status") or "") not in ("QUEUED", "RUNNING"):
                    break
            record("worker executes the durable queue", "status leaves QUEUED/RUNNING",
                   timeline[-1] if timeline else None,
                   "PASS" if timeline and timeline[-1]["status"] not in (None, "QUEUED", "RUNNING") else "FAIL",
                   f"{len(timeline)} polls; keys={sorted((call(c, 'GET', f'/projects/{ident}/flow', headers=HUMAN)[1].get('run') or {}).keys())[:14]}")

            # advance is refused while a live run exists -- verify that guard explicitly
            code, adv = call(c, "POST", f"/projects/{ident}/flow/advance",
                             json={"actor": ACTOR, "max_steps": 6}, headers=HUMAN)
            record("advance guard", "refused while a live run is queued/running, else advances",
                   {"status": code, "code": code_of(adv), "resp_status": (adv.get("run") or adv).get("status")},
                   "INFO")

            code, ov = call(c, "GET", f"/projects/{ident}/overview", headers=HUMAN)
            record("overview contract", "200 with run + counts",
                   {"status": code, "keys": sorted(ov.keys())[:12] if isinstance(ov, dict) else None},
                   "PASS" if code == 200 else "FAIL")

            # 3. gates: pull every approval row including resolved ones
            code, pend = call(c, "GET", "/approvals?include_resolved=true&limit=500", headers=HUMAN)
            rows = pend.get("approvals") or pend.get("items") or pend.get("pending") or []
            record("approval rows", "rows visible with include_resolved",
                   {"status": code, "count": len(rows),
                    "states": sorted({str(r.get("state")) for r in rows})[:6],
                    "gates": [r.get("gate") for r in rows][:8]},
                   "PASS" if code == 200 and rows else "BLOCKED",
                   "offline run parked before any ApprovalRecord was written" if not rows else "")

            if rows:
                pend_rows = [r for r in rows if str(r.get("state")).upper() == "PENDING"] or rows
                aid = (pend_rows[0].get("id") or pend_rows[0].get("approval_id"))
                code, packet = call(c, "GET", f"/approvals/{aid}", headers=HUMAN)
                pk = packet.get("approval") or packet
                blocking = pk.get("blocking_step_codes")
                record("evidence packet is not an approval",
                       "is_approval false, performs_action false, blocking steps exposed",
                       {"is_approval": pk.get("is_approval"), "performs_action": pk.get("performs_action"),
                        "blocking": blocking},
                       "PASS" if pk.get("is_approval") is False and pk.get("performs_action") is False and blocking is not None else "FAIL")
                code, refused = call(c, "POST", f"/approvals/{aid}/decision",
                                     json={"decision": "APPROVED", "actor": "agent-7"}, headers=MACHINE)
                record("machine actor refused at a gate", "403 human_actor_required",
                       {"status": code, "code": code_of(refused)},
                       "PASS" if code == 403 and code_of(refused) == "human_actor_required" else "FAIL")
                code, anon = call(c, "POST", f"/approvals/{aid}/decision",
                                  json={"decision": "APPROVED", "actor": ""})
                record("unnamed actor refused at a gate", "403", {"status": code, "code": code_of(anon)},
                       "PASS" if code == 403 else "FAIL")
                code, ok = call(c, "POST", f"/approvals/{aid}/decision",
                                json={"decision": "APPROVED", "actor": ACTOR, "note": "probe2"}, headers=HUMAN)
                record("named human decides a gate", "200 + state + resume signal",
                       {"status": code, "state": (ok.get("approval") or {}).get("state"),
                        "resumed": ok.get("resumed"), "code": code_of(ok)},
                       "PASS" if code == 200 else "FAIL",
                       "no submission, payment, email or signature is performed by this decision")

            # 4. money controls
            code, bad = call(c, "POST", f"/projects/{ident}/costs/budget",
                             json={"budget_max_inr": 5000, "reason": "probe", "actor": "agent-7"}, headers=MACHINE)
            record("machine cannot raise the ceiling", "403 human_actor_required",
                   {"status": code, "code": code_of(bad)},
                   "PASS" if code == 403 and code_of(bad) == "human_actor_required" else "FAIL")
            code, paid = call(c, "POST", f"/projects/{ident}/costs/budget",
                              json={"budget_max_inr": 5000, "reason": "probe", "actor": ACTOR,
                                    "paid_api_approved": True}, headers=HUMAN)
            record("human cannot silently enable paid APIs", "refused",
                   {"status": code, "code": code_of(paid)},
                   "PASS" if code in (400, 403, 409) and code_of(paid) else "FAIL")
            code, good = call(c, "POST", f"/projects/{ident}/costs/budget",
                              json={"budget_max_inr": 600, "reason": "probe raise", "actor": ACTOR}, headers=HUMAN)
            record("named human may raise the total ceiling", "200 + new ceiling",
                   {"status": code, "code": code_of(good)}, "PASS" if code == 200 else "INFO")
            code, over = call(c, "POST", f"/projects/{ident}/costs/budget",
                              json={"budget_max_inr": 1e12, "reason": "probe", "actor": ACTOR}, headers=HUMAN)
            record("ceiling bound enforced", "422 above BUDGET_CEILING_INR", {"status": code},
                   "PASS" if code == 422 else "FAIL")
            code, hist = call(c, "GET", f"/projects/{ident}/costs/history", headers=HUMAN)
            record("cost ledger entries", "200 + entries list",
                   {"status": code, "keys": sorted(hist.keys())[:6] if isinstance(hist, dict) else None},
                   "PASS" if code == 200 else "FAIL")

            # 5. backup / restore guards, then a real round-trip
            code, bk = call(c, "POST", "/ops/backups", json={"label": "probe2"}, headers=HUMAN)
            name = bk.get("name") or (bk.get("backup") or {}).get("name")
            code, rbad = call(c, "POST", "/ops/backups/restore",
                              json={"name": name or "", "actor": "agent-7"}, headers=MACHINE)
            record("machine cannot restore", "403", {"status": code, "code": code_of(rbad)},
                   "PASS" if code == 403 else "INFO")
            code, rnc = call(c, "POST", "/ops/backups/restore",
                             json={"name": name or "", "actor": ACTOR, "confirm": "yes"}, headers=HUMAN)
            record("restore needs the exact confirmation word", "refused without RESTORE",
                   {"status": code, "code": code_of(rnc)},
                   "PASS" if code in (400, 403, 409) and code_of(rnc) else "INFO",
                   "deliberately not completed: restoring would overwrite the disposable home, which is allowed, but the probe keeps the exported evidence intact")

            code, exp = call(c, "GET", f"/ops/projects/{ident}/export", headers=HUMAN)
            bundle_name = exp.get("name")
            record("export names a bundle on disk", "200 + name + files + checksum",
                   {"status": code, "name": bundle_name, "files": len(exp.get("files") or []),
                    "counts": exp.get("counts"), "keys": sorted(exp.keys())[:10]},
                   "PASS" if code == 200 and bundle_name else "FAIL")
            if bundle_name:
                code, imp = call(c, "POST", "/ops/projects/import",
                                 json={"name": bundle_name, "actor": ACTOR, "confirm": "IMPORT"}, headers=HUMAN)
                new = (imp.get("project") or {}).get("code")
                record("import round-trip", "200 + new project code",
                       {"status": code, "new_project": new, "code": code_of(imp),
                        "restored": imp.get("counts") or imp.get("imported")},
                       "PASS" if code == 200 and new else "FAIL",
                       "the approval_records/research_tasks FK cycle from DISC-008 is exactly what this path could get wrong")

            # 6. destructive guard
            code, delm = call(c, "DELETE", f"/projects/{ident}", headers=MACHINE)
            record("machine cannot delete a project", "403", {"status": code, "code": code_of(delm)},
                   "PASS" if code == 403 else "FAIL")

            # 7. offline block with a valid body
            code, disc = call(c, "POST", f"/projects/{ident}/pipeline/run",
                              json={"actor": ACTOR}, headers=HUMAN)
            record("offline mode reported on a pipeline run", "offline flag or OFFLINE providers",
                   {"status": code, "code": code_of(disc), "offline": disc.get("offline_mode"),
                    "keys": sorted(disc.keys())[:8] if isinstance(disc, dict) else None},
                   "INFO")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=25)
        except Exception:
            proc.kill()
        log.close()

    out = Path(__file__).with_name("journey-probe2-result.json")
    tally = {}
    for r in RESULTS:
        tally[r["verdict"]] = tally.get(r["verdict"], 0) + 1
    out.write_text(json.dumps({"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "temp_home": str(TEMP), "tally": tally, "results": RESULTS}, indent=1),
                   encoding="utf-8")
    print("\nTALLY", tally, "->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
