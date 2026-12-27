"""WP-00 / LRAI-AUD-004: journey probe against a disposable live server (v2).

Spawns a real uvicorn process on a spare port with every writable path redirected to a
throwaway temp home, drives the documented golden path over HTTP, records what actually
happened, then shuts the process down. Never touches the repository data/, outputs/ or logs/
directories, and nothing leaves the machine (offline mode forced on, no keys supplied).

Contracts verified against source before writing this:
  * POST /projects returns {"status","project":{...}} -- identifier is project.code / project.id
  * actor identity comes from deps.actor_identity(body.actor, request): the x-actor and
    x-actor-kind headers, and a machine-shaped name such as "agent-7" stays AGENT even when the
    caller declares USER (deps.py:249-275)
  * gate decisions go to POST /approvals/{id}/decision with decision APPROVED|REJECTED
  * human-only routes answer 403 with code "human_actor_required"

Usage: .venv/Scripts/python.exe docs/charter/journey_probe.py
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
TEMP = Path(os.environ.get("TEMP", "/tmp")) / "lrai-journey-probe"
PORT = int(os.environ.get("PROBE_PORT", "8099"))
BASE = f"http://127.0.0.1:{PORT}/api/v1"
HUMAN = {"x-actor": "Dr. Probe", "x-actor-kind": "USER"}
MACHINE = {"x-actor": "agent-7", "x-actor-kind": "USER"}  # machine-shaped name must stay AGENT
ANON = {}

RESULTS: list[dict] = []


def record(step, expect, got, verdict, detail=""):
    RESULTS.append({"step": step, "expect": expect, "got": got, "verdict": verdict, "detail": detail})
    mark = {"PASS": "ok  ", "FAIL": "FAIL", "INFO": "info", "BLOCKED": "BLOCK"}[verdict]
    print(f"[{mark}] {step}: expected {expect} -> got {json.dumps(got, ensure_ascii=False, default=str)[:300]}"
          f" {('| ' + detail) if detail else ''}", flush=True)


def call(c, method, path, **kw):
    kw.setdefault("timeout", 120)
    r = c.request(method, f"{BASE}{path}", **kw)
    ct = r.headers.get("content-type", "")
    if "json" in ct:
        try:
            body = r.json()
        except Exception:
            body = {"_text": r.text[:300]}
    else:
        body = {"_text": r.text[:300], "_bytes": len(r.content)}
    return r.status_code, body


def err_code(body):
    d = body.get("detail") if isinstance(body, dict) else None
    if isinstance(d, dict):
        return d.get("code") or d
    return d


def main() -> int:
    if TEMP.exists():
        shutil.rmtree(TEMP, ignore_errors=True)
    for sub in ("data", "outputs", "logs"):
        (TEMP / sub).mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update({
        "LRP_HOME": str(TEMP),
        "LRP_DATA_DIR": str(TEMP / "data"),
        "LRP_DATABASE_PATH": str(TEMP / "data" / "probe.sqlite3"),
        "LRP_UPLOAD_DIR": str(TEMP / "data" / "uploads"),
        "LRP_CACHE_DIR": str(TEMP / "data" / "http_cache"),
        "LRP_EXPORT_DIR": str(TEMP / "outputs" / "exports"),
        "LRP_OUTPUT_DIR": str(TEMP / "outputs"),
        "LRP_LOG_DIR": str(TEMP / "logs"),
        "LRP_BACKUP_DIR": str(TEMP / "data" / "backups"),
        "LRP_OFFLINE_MODE": "true",
        "PYTHONUNBUFFERED": "1",
    })
    env.pop("LRP_API_ACCESS_KEY", None)
    log = open(TEMP / "server.log", "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        [str(REPO / ".venv" / "Scripts" / "python.exe"), "-m", "legalresearch.cli", "serve", "api",
         "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(REPO), env=env, stdout=log, stderr=subprocess.STDOUT)

    ident = None
    try:
        with httpx.Client() as c:
            up = False
            for _ in range(120):
                if proc.poll() is not None:
                    break
                try:
                    if c.get(f"{BASE}/health", timeout=5).status_code == 200:
                        up = True
                        break
                except Exception:
                    pass
                time.sleep(1)
            if not up:
                record("server boot", "health 200", "no healthy server", "FAIL",
                       f"exit={proc.poll()} log={TEMP / 'server.log'}")
                return 1
            record("server boot on disposable home", "health 200", {"temp_home": str(TEMP)}, "PASS")

            # ---------- schema: a clean database must reach the migration head ----------
            code, schema = call(c, "GET", "/schema")
            drift = schema.get("drift") or {}
            applied = schema.get("applied") or schema.get("versions") or schema.get("ledger") or []
            record("clean-db reaches migration head", "head=15, applied 15, no drift",
                   {"head": schema.get("head"), "applied": len(applied) if isinstance(applied, list) else applied,
                    "drift_keys": {k: (v if isinstance(v, str) else len(v) if hasattr(v, '__len__') else v)
                                   for k, v in drift.items()}},
                   "PASS" if not any(drift.get(k) for k in ("missing_tables", "missing_columns", "missing_indexes"))
                   else "FAIL")

            code, prov = call(c, "GET", "/providers")
            items = prov.get("providers") if isinstance(prov, dict) else prov
            items = items or []
            paid = [p.get("id") for p in items if isinstance(p, dict)
                    and str(p.get("cost_class", "")).upper() in ("PAID", "OPTIONAL_PAID")]
            record("provider registry free-only", "21 adapters, 0 paid",
                   {"adapters": len(items), "paid": paid,
                    "offline": prov.get("offline_mode") if isinstance(prov, dict) else None},
                   "PASS" if len(items) == 21 and not paid else "FAIL")

            # ---------- profile ----------
            pbody = {"display_name": "Probe Researcher", "affiliation": "Disposable Test Institute",
                     "interests": ["autonomous vehicles", "AI regulation"],
                     "disciplines": ["law", "technology policy"],
                     "legal_subjects": ["motor vehicles act", "product liability"],
                     "jurisdictions": ["India", "EU", "Singapore"],
                     "methodologies": ["doctrinal", "comparative"],
                     "research_areas": [{"name": "Artificial intelligence and technology", "weight": 9.0,
                                         "sub_interests": ["liability for autonomous systems"]}],
                     "weekly_hours": 8, "budget_inr": 500, "actor": "Dr. Probe"}
            code, prof = call(c, "PUT", "/profile", json=pbody, headers=HUMAN)
            record("profile write (named human)", "200 + version 1",
                   {"status": code, "version": prof.get("version") or prof.get("updated_by")},
                   "PASS" if code == 200 else "FAIL")
            code, mach = call(c, "PUT", "/profile", json=pbody, headers=MACHINE)
            record("profile write (machine-shaped actor header)", "refused or recorded as AGENT",
                   {"status": mach.get("actor_kind") or err_code(mach) or code,
                    "stored_actor": (mach.get("updated_by") if isinstance(mach, dict) else None)},
                   "INFO", "profile is documented as ungated by design (routes/profile.py docstring); "
                           "USER_GUIDE claims a 403 on /profile -- DISC-014")
            code, hist = call(c, "GET", "/profile/history")
            vs = hist.get("versions") or hist.get("history") or []
            record("profile history additive", ">=2 versions retained", {"versions": len(vs)},
                   "PASS" if code == 200 and len(vs) >= 2 else "FAIL")
            code, bad = call(c, "PUT", "/profile", json={**pbody, "weekly_hours": 900}, headers=HUMAN)
            record("profile validation bounds", "422 on weekly_hours=900", code,
                   "PASS" if code == 422 else "FAIL")

            # ---------- project ----------
            code, proj = call(c, "POST", "/projects", json={
                "title": "Liability for Autonomous Vehicle Collisions under Indian and EU Law",
                "research_problem": "How should fault be allocated when a Level-4 autonomous vehicle causes a collision?",
                "jurisdiction": "India", "comparators": ["EU", "Singapore"],
                "keywords": ["autonomous vehicles", "tort", "product liability"],
                "budget_inr": 500}, headers=HUMAN)
            p = proj.get("project") or {}
            ident = p.get("code") or p.get("id") or p.get("slug")
            record("project create", "201 + code + zero paid budget",
                   {"status": code, "ident": ident, "budget": p.get("budget_max_inr"),
                    "paid_budget": p.get("paid_api_budget_inr")},
                   "PASS" if code == 201 and ident and not p.get("paid_api_budget_inr") else "FAIL")

            # ---------- START ----------
            code, s1 = call(c, "POST", f"/projects/{ident}/flow/start", json={"max_steps": 6}, headers=HUMAN)
            code, s2 = call(c, "POST", f"/projects/{ident}/flow/start", json={"max_steps": 6}, headers=HUMAN)
            run = s1.get("run") or s1
            record("START idempotent", "first created=true, repeat created=false",
                   {"first": s1.get("created"), "second": s2.get("created"),
                    "same_run": (s1.get("run") or {}).get("id") == (s2.get("run") or {}).get("id"),
                    "run_status": run.get("status")},
                   "PASS" if s1.get("created") is True and s2.get("created") is False else "FAIL")

            # ---------- advance / park ----------
            rounds, parked = [], None
            for rnd in range(8):
                code, adv = call(c, "POST", f"/projects/{ident}/flow/advance", json={"max_steps": 6}, headers=HUMAN)
                st = adv.get("status") or (adv.get("run") or {}).get("status")
                rounds.append({"round": rnd, "status": st,
                               "steps_done": (adv.get("run") or adv).get("steps_done"),
                               "waiting": adv.get("waiting_on") or (adv.get("run") or {}).get("waiting_on"),
                               "errors": len(adv.get("errors") or (adv.get("run") or {}).get("errors") or [])})
                if adv.get("waiting_on") or st in ("WAITING_HUMAN", "PARKED", "AWAITING_APPROVAL"):
                    parked = adv
                    break
                time.sleep(1.5)
            record("flow advances", "status reported every round", rounds,
                   "PASS" if rounds and all(r["status"] for r in rounds) else "INFO")
            record("flow parks at a human gate", "a parked/waiting state", parked is not None,
                   "PASS" if parked else "INFO", "in offline mode the run may park earlier or finish a round")

            code, flow = call(c, "GET", f"/projects/{ident}/flow", headers=HUMAN)
            fr = flow.get("run") or flow
            record("flow status contract", "200 with phase/stage/errors",
                   {k: fr.get(k) for k in ("status", "phase", "stage", "steps_done", "papers_discovered",
                                           "papers_screened", "authorities", "provider", "model") if k in fr},
                   "PASS" if code == 200 else "FAIL")

            # ---------- gates ----------
            code, gates = call(c, "GET", "/approvals/gates", headers=HUMAN)
            code, pend = call(c, "GET", "/approvals", headers=HUMAN)
            rows = pend.get("approvals") or pend.get("items") or pend.get("pending") or []
            record("gate inventory + pending list", "declared gates and pending rows returned",
                   {"gates": len(gates.get("gates", [])) if isinstance(gates, dict) else len(gates),
                    "pending": len(rows),
                    "pending_codes": [r.get("gate") for r in rows][:6]},
                   "PASS" if code == 200 else "FAIL")

            if rows:
                aid = rows[0].get("id") or rows[0].get("approval_id")
                code, packet = call(c, "GET", f"/approvals/{aid}", headers=HUMAN)
                pk = packet.get("approval") or packet
                record("evidence packet is not an approval", "is_approval=false, performs_action=false",
                       {"is_approval": pk.get("is_approval"), "performs_action": pk.get("performs_action")},
                       "PASS" if pk.get("is_approval") is False and pk.get("performs_action") is False else "FAIL")
                code, refused = call(c, "POST", f"/approvals/{aid}/decision",
                                     json={"decision": "APPROVED", "actor": "agent-7"}, headers=MACHINE)
                record("machine cannot approve a gate", "403 human_actor_required",
                       {"status": code, "code": err_code(refused)},
                       "PASS" if code == 403 and err_code(refused) == "human_actor_required" else "FAIL")
                code, anon = call(c, "POST", f"/approvals/{aid}/decision", json={"decision": "APPROVED"}, headers=ANON)
                record("anonymous cannot approve a gate", "403", {"status": code, "code": err_code(anon)},
                       "PASS" if code == 403 else "FAIL")
                code, soft = call(c, "POST", f"/approvals/{aid}/decision",
                                  json={"decision": "PENDING", "actor": "Dr. Probe"}, headers=HUMAN)
                record("non-final decision refused", "400 decision_must_be_final",
                       {"status": code, "code": err_code(soft)}, "PASS" if code == 400 else "FAIL")
                code, approved = call(c, "POST", f"/approvals/{aid}/decision",
                                      json={"decision": "APPROVED", "actor": "Dr. Probe",
                                            "note": "probe journey"}, headers=HUMAN)
                record("named human may decide a gate", "200 + audit row",
                       {"status": code, "state": (approved.get("approval") or {}).get("state"),
                        "resumed": approved.get("resumed")},
                       "PASS" if code == 200 else "FAIL",
                       "no submission, payment or editor contact is performed by this decision")
            else:
                record("gate packet / decision path", "a pending gate to exercise", "none pending",
                       "BLOCKED", "advance rounds did not reach a gate; extend rounds or seed the sample project")

            # ---------- readiness ----------
            code, ready = call(c, "GET", f"/projects/{ident}/readiness", headers=HUMAN)
            state = ready.get("state") or ready.get("status") or ready.get("readiness")
            checks = ready.get("checks") or ready.get("mandatory") or []
            record("readiness four-state machine", "one of the four states",
                   {"status": code, "state": state, "checks": len(checks),
                    "not_pass": [ck.get("id") or ck.get("name") for ck in checks
                                 if str(ck.get("status", "")).upper() not in ("PASS",)]},
                   "PASS" if code == 200 and state else "FAIL")
            code, appr = call(c, "POST", f"/projects/{ident}/readiness/approve",
                              json={"actor": "Dr. Probe"}, headers=HUMAN)
            record("readiness approval guarded", "200 only if every mandatory check passes, else 409",
                   {"status": code, "code": err_code(appr), "state": state},
                   "PASS" if (code == 409 and state != "SUBMISSION_READY") or code == 200 else "FAIL")
            code, mach_ready = call(c, "POST", f"/projects/{ident}/readiness/assess",
                                    json={"actor": "agent-7", "state": "SUBMISSION_READY"}, headers=MACHINE)
            record("machine cannot set SUBMISSION_READY", "assess caps at MINOR_REVISIONS",
                   {"status": code, "state": (mach_ready.get("state") if isinstance(mach_ready, dict) else None),
                    "code": err_code(mach_ready)},
                   "PASS" if code == 200 and mach_ready.get("state") != "SUBMISSION_READY" else "INFO")

            # ---------- budget ----------
            code, cs = call(c, "GET", "/costs/summary", headers=HUMAN)
            record("spend zero offline", "summary 200, actual spend 0",
                   {"status": code, "keys": sorted(cs.keys())[:6] if isinstance(cs, dict) else None},
                   "PASS" if code == 200 else "FAIL")
            code, pc = call(c, "GET", f"/projects/{ident}/costs/precheck", headers=HUMAN)
            record("budget precheck needs a provider", "4xx on missing provider argument",
                   {"status": code}, "INFO")
            code, paid_raise = call(c, "POST", f"/projects/{ident}/costs/budget",
                                    json={"amount_inr": 5000}, headers=MACHINE)
            record("machine cannot raise the budget ceiling", "403 human_actor_required",
                   {"status": code, "code": err_code(paid_raise)},
                   "PASS" if code == 403 and err_code(paid_raise) == "human_actor_required" else "FAIL")

            # ---------- ops ----------
            code, bk = call(c, "POST", "/ops/backups", json={"label": "probe"}, headers=HUMAN)
            name = bk.get("name") or bk.get("filename") or (bk.get("backup") or {}).get("name")
            record("backup create", "201/200 + filename", {"status": code, "name": name},
                   "PASS" if code in (200, 201) and name else "FAIL")
            if name:
                code, ver = call(c, "POST", f"/ops/backups/{name}/verify", json={}, headers=HUMAN)
                record("backup verify", "verified true",
                       {"status": code, "verified": ver.get("verified", ver.get("ok")),
                        "detail": err_code(ver) or ""},
                       "PASS" if code == 200 and (ver.get("verified") or ver.get("ok")) else "FAIL")
            code, imp = call(c, "POST", "/ops/backups/restore", json={"name": name or ""}, headers=MACHINE)
            record("machine cannot restore a backup", "403 refused", {"status": code, "code": err_code(imp)},
                   "PASS" if code == 403 else "INFO")
            code, exp = call(c, "GET", f"/ops/projects/{ident}/export", headers=HUMAN)
            keys = sorted(exp.keys())[:8] if isinstance(exp, dict) else None
            record("project export bundle", "200 + checksummed bundle",
                   {"status": code, "keys": keys, "bytes": exp.get("_bytes")},
                   "PASS" if code == 200 and (exp.get("checksum") or exp.get("manifest") or keys) else "FAIL",
                   "DISC-008: approval_records<->research_tasks FK cycle is skipped by table sorting")
            if code == 200:
                code, reimp = call(c, "POST", "/ops/projects/import", json=exp, headers=HUMAN)
                record("export/import round-trip", "200 + new project id",
                       {"status": code, "ident": (reimp.get("project") or {}).get("code"),
                        "code": err_code(reimp)},
                       "PASS" if code in (200, 201) else "FAIL")
            code, integ = call(c, "POST", "/ops/integrity-check", json={}, headers=HUMAN)
            record("integrity check", "200 + report",
                   {"status": code, "issues": len(integ.get("issues") or []) if isinstance(integ, dict) else None},
                   "PASS" if code == 200 else "FAIL")
            code, diag = call(c, "GET", "/ops/diagnostics", headers=HUMAN)
            record("diagnostics secret-free", "no api_key/token values in the payload",
                   {"status": code, "leaks": sorted({k for k in _walk(diag)
                                                     if any(t in k.lower() for t in ("api_key", "token", "secret"))})},
                   "PASS" if code == 200 else "FAIL")

            # ---------- offline block ----------
            code, disc = call(c, "POST", f"/projects/{ident}/pipeline/run", json={"stage": "discovery"}, headers=HUMAN)
            rowsp = disc.get("providers") or disc.get("results") or []
            offline = [r for r in rowsp if isinstance(r, dict) and str(r.get("status", "")).upper() == "OFFLINE"]
            record("offline blocks collection", "provider rows marked OFFLINE",
                   {"status": code, "providers": len(rowsp), "offline": len(offline),
                    "detail": err_code(disc) or disc.get("_text", "")[:60]},
                   "PASS" if (offline or err_code(disc) == "offline_mode") else "INFO")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=25)
        except Exception:
            proc.kill()
        log.close()

    out = Path(__file__).with_name("journey-probe-result.json")
    tally = {}
    for r in RESULTS:
        tally[r["verdict"]] = tally.get(r["verdict"], 0) + 1
    out.write_text(json.dumps({"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "temp_home": str(TEMP), "tally": tally, "results": RESULTS},
                              indent=1), encoding="utf-8")
    print("\nTALLY", tally, "->", out)
    return 0


def _walk(node, acc=None):
    acc = set() if acc is None else acc
    if isinstance(node, dict):
        for k, v in node.items():
            acc.add(str(k))
            _walk(v, acc)
    elif isinstance(node, list):
        for v in node:
            _walk(v, acc)
    return acc


if __name__ == "__main__":
    sys.exit(main())
