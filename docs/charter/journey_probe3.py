"""WP-00 / LRAI-AUD-004: journey probe part 3 -- the park-without-a-gate question.

Part 2 showed the durable run moving to WAITING_HUMAN at steps_done=0 while
GET /approvals?include_resolved=true returned zero rows. This decides whether that is a real gap
(a human is told to decide but nothing was created to decide on) or an artefact of the API query,
by reading the queue tables directly on the disposable database, and it re-tests the refusal
envelope with the correct shape (deps.refuse returns error_state(code, ...) at the top level, not a
FastAPI "detail").

Also included: the export -> import round-trip that part 2 crashed before reaching, the
machine-actor delete guard, and a read-only drift measurement of the user's own live database.

Usage: .venv/Scripts/python.exe docs/charter/journey_probe3.py
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
TEMP = Path(os.environ.get("TEMP", "/tmp")) / "lrai-journey-probe3"
PORT = int(os.environ.get("PROBE_PORT", "8097"))
BASE = f"http://127.0.0.1:{PORT}/api/v1"
HUMAN = {"x-actor": "Dr. Probe", "x-actor-kind": "USER"}
MACHINE = {"x-actor": "agent-7", "x-actor-kind": "USER"}
ACTOR = "Dr. Probe"
RESULTS = []


def record(step, got, verdict, detail=""):
    RESULTS.append({"step": step, "got": got, "verdict": verdict, "detail": detail})
    mark = {"PASS": "ok  ", "FAIL": "FAIL", "INFO": "info", "BLOCKED": "BLOCK"}[verdict]
    print(f"[{mark}] {step}: -> {json.dumps(got, ensure_ascii=False, default=str)[:280]}"
          f" {('| ' + detail) if detail else ''}", flush=True)


def call(c, method, path, **kw):
    kw.setdefault("timeout", 120)
    r = c.request(method, f"{BASE}{path}", **kw)
    if "json" in r.headers.get("content-type", ""):
        try:
            return r.status_code, r.json()
        except Exception:
            return r.status_code, {"_text": r.text[:300]}
    return r.status_code, {"_text": r.text[:300]}


def code_of(body):
    if not isinstance(body, dict):
        return None
    for key in ("code", "error", "detail"):
        v = body.get(key)
        if isinstance(v, str):
            return v
        if isinstance(v, dict) and isinstance(v.get("code"), str):
            return v["code"]
    return None


def main() -> int:
    if TEMP.exists():
        shutil.rmtree(TEMP, ignore_errors=True)
    for sub in ("data", "outputs", "logs"):
        (TEMP / sub).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({"LRP_HOME": str(TEMP), "LRP_DATA_DIR": str(TEMP / "data"),
                "LRP_DATABASE_PATH": str(TEMP / "data" / "probe3.sqlite3"),
                "LRP_UPLOAD_DIR": str(TEMP / "data" / "uploads"),
                "LRP_CACHE_DIR": str(TEMP / "data" / "http_cache"),
                "LRP_EXPORT_DIR": str(TEMP / "outputs" / "exports"),
                "LRP_OUTPUT_DIR": str(TEMP / "outputs"), "LRP_LOG_DIR": str(TEMP / "logs"),
                "LRP_BACKUP_DIR": str(TEMP / "data" / "backups"),
                "LRP_OFFLINE_MODE": "true", "PYTHONUNBUFFERED": "1"})
    env.pop("LRP_API_ACCESS_KEY", None)
    dbfile = TEMP / "data" / "probe3.sqlite3"
    log = open(TEMP / "server.log", "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        [str(REPO / ".venv" / "Scripts" / "python.exe"), "-m", "legalresearch.cli", "serve", "api",
         "--host", "127.0.0.1", "--port", str(PORT)], cwd=str(REPO), env=env,
        stdout=log, stderr=subprocess.STDOUT)
    ident = None
    try:
        with httpx.Client() as c:
            for _ in range(120):
                if proc.poll() is not None:
                    record("server boot", "process exited", "FAIL", str(TEMP / "server.log"))
                    return 1
                try:
                    if c.get(f"{BASE}/health", timeout=5).status_code == 200:
                        break
                except Exception:
                    pass
                time.sleep(1)
            record("server boot", {"temp_home": str(TEMP)}, "PASS")

            code, proj = call(c, "POST", "/projects", json={
                "title": "Enforceability of Smart Contracts under the Indian Contract Act",
                "research_problem": "When does an automated on-chain execution satisfy offer, acceptance and intention to create legal relations?",
                "jurisdiction": "India", "comparators": ["Singapore"],
                "keywords": ["smart contracts", "contract law", "blockchain"],
                "budget_inr": 500}, headers=HUMAN)
            ident = (proj.get("project") or {}).get("code")
            code, st = call(c, "POST", f"/projects/{ident}/flow/start",
                            json={"actor": ACTOR, "max_steps": 24}, headers=HUMAN)
            record("flow start", {"status": code, "created": st.get("created"),
                                   "run": (st.get("run") or {}).get("status")}, "PASS" if st.get("created") else "FAIL")

            last = {}
            for tick in range(20):
                time.sleep(3)
                code, flow = call(c, "GET", f"/projects/{ident}/flow", headers=HUMAN)
                last = flow.get("run") or flow
                if (last.get("status") or "") in ("WAITING_HUMAN", "PAUSED", "FAILED", "COMPLETED", "PARKED"):
                    break
            code, gates = call(c, "GET", "/approvals/gates", headers=HUMAN)
            glist = gates.get("gates") or []
            code, pend = call(c, "GET", "/approvals?include_resolved=true&limit=500", headers=HUMAN)
            rows = pend.get("approvals") or pend.get("items") or pend.get("pending") or []
            record("flow parked", {"status": last.get("status"), "detail": str(last.get("detail"))[:120],
                                   "code": last.get("code"), "steps_done": last.get("steps_done"),
                                   "current_phase": last.get("current_phase"),
                                   "waiting_on": last.get("waiting_on") or last.get("blocked_on"),
                                   "last_error": str(last.get("last_error"))[:120]},
                   "INFO", f"keys={sorted(last.keys())}")
            record("API-visible approval rows", {"count": len(rows),
                   "states": sorted({str(r.get("state")) for r in rows})},
                   "PASS" if rows else "BLOCKED",
                   "zero rows while the run reports a human wait")
            ov = call(c, "GET", f"/projects/{ident}/overview", headers=HUMAN)[1]
            record("overview pending approval count",
                   {"count": ov.get("pending_approval_count"),
                    "rows": len(ov.get("pending_approvals") or []),
                    "readiness": ov.get("publication_readiness"),
                    "stage": ov.get("stage") if isinstance(ov.get("stage"), (str, int)) else sorted((ov.get("stage") or {}).keys())[:8]},
                   "INFO")

            if dbfile.exists():
                con = sqlite3.connect(f"file:{dbfile.as_posix()}?mode=ro", uri=True)
                cur = con.cursor()
                def table(name, cols="*"):
                    try:
                        return [dict(zip((d[0] for d in cur.description), r))
                                for r in cur.execute(f"select {cols} from {name} limit 20")]
                    except Exception as e:
                        return [{"_err": str(e)[:80]}]
                record("queue tables (direct read)",
                       {"run_queue": table("run_queue", "*"),
                        "run_events_count": (cur.execute("select count(*) from run_events").fetchone()[0]
                                             if "run_events" in [r[0] for r in cur.execute(
                                                 "select name from sqlite_master where type='table'")] else None),
                        "flow_runs": table("flow_runs", "id,status,steps_done,current_phase,last_error"),
                        "approval_records": table("approval_records", "id,gate,state,task_id")},
                       "INFO")
                record("workflow steps executed", {"tasks": table("research_tasks", "*")[:3]},
                       "INFO")
                con.close()

            # refusal envelope, correctly read
            code, r1 = call(c, "POST", f"/projects/{ident}/costs/budget",
                            json={"budget_max_inr": 5000, "reason": "probe", "actor": "agent-7"}, headers=MACHINE)
            record("machine budget raise refused", {"status": code, "code": code_of(r1),
                   "message": str((r1.get("message") if isinstance(r1, dict) else ""))[:90]},
                   "PASS" if code == 403 and code_of(r1) == "human_actor_required" else "FAIL",
                   f"envelope keys={sorted(r1.keys()) if isinstance(r1, dict) else None}")
            code, r2 = call(c, "POST", f"/projects/{ident}/costs/budget",
                            json={"budget_max_inr": 5000, "reason": "probe", "actor": ACTOR,
                                  "paid_api_approved": True}, headers=HUMAN)
            record("paid-API enable refused", {"status": code, "code": code_of(r2)},
                   "PASS" if code in (400, 403, 409) and code_of(r2) else "FAIL")
            code, r3 = call(c, "DELETE", f"/projects/{ident}", headers=MACHINE)
            record("machine project delete refused", {"status": code, "code": code_of(r3)},
                   "PASS" if code == 403 else ("FAIL" if code in (200, 204) else "INFO"))

            # export -> import round trip
            code, exp = call(c, "GET", f"/ops/projects/{ident}/export", headers=HUMAN)
            bundle = exp.get("name")
            record("export bundle", {"status": code, "name": bundle, "files": exp.get("files"),
                                     "counts": exp.get("counts"), "checksum": bool(exp.get("checksum") or exp.get("sha256")),
                                     "keys": sorted(exp.keys())},
                   "PASS" if code == 200 and bundle else "FAIL")
            if bundle:
                code, imp = call(c, "POST", "/ops/projects/import",
                                 json={"name": bundle, "actor": ACTOR, "confirm": "IMPORT"}, headers=HUMAN)
                record("import round-trip", {"status": code, "new": imp.get("code"),
                       "error": code_of(imp), "tables": imp.get("tables"),
                       "reset": imp.get("reset"), "verified": (imp.get("verification") or {}).get("ok"),
                       "keys": sorted(imp.keys())[:10]},
                       "PASS" if code in (200, 201) and imp.get("code") else "FAIL",
                       "DISC-008 concerns exactly this ordering path")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=25)
        except Exception:
            proc.kill()
        log.close()

    # -------- read-only drift measurement of the user's LIVE database (no writes) ----
    live = REPO / "data" / "legalresearch.sqlite3"
    if live.exists():
        con = sqlite3.connect(f"file:{live.as_posix()}?mode=ro", uri=True)
        have = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        con.close()
        sys.path.insert(0, str(REPO / "src"))
        from legalresearch.db import models  # noqa: F401  -- registers every mapper
        from legalresearch.db.base import Base as _Base
        want = set(_Base.metadata.tables)
        record("LIVE db drift vs model", {"tables_present": len(have), "tables_modelled": len(want),
               "missing": sorted(want - have)[:30], "missing_count": len(want - have),
               "extra": sorted(have - want)[:10]}, "INFO",
               "read-only sqlite_master comparison; no migration, no write")

    out = Path(__file__).with_name("journey-probe3-result.json")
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
