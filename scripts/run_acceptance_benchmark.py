"""Reproducible offline acceptance benchmark for the full legal-research publishing flow.

This script drives the real FastAPI application in-process with a throwaway SQLite database per
run and no network access. It walks the single guided flow from topic discovery through research,
protocol approval, journal targeting, evidence review, manuscript and packaged deliverables, then
checks readiness, gate packets, offline evaluation, explicit feedback, preference learning and
analytics.

Everything recorded in ``.run/acceptance/<date>/`` is measured on this machine; nothing is
estimated. Timing is split into machine-active work (inside ``flow/advance`` calls) and human
decision API calls made by the harness. A real researcher's deliberation time happens outside the
harness and is reported separately via gate open -> decided timestamps, never folded into agent
time.

Run:
    .venv/Scripts/python scripts/run_acceptance_benchmark.py --runs 3
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import platform
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi import Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from legalresearch.api import deps  # noqa: E402
from legalresearch.api.app import API_PREFIX, create_app  # noqa: E402
from legalresearch.config import Settings  # noqa: E402
from legalresearch.db import base as db_base  # noqa: E402
from legalresearch.db import models  # noqa: E402
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url  # noqa: E402

DEFAULT_SEED = 20261215
HUMAN_NAME = "Meera Krishnan"
HUMAN = {"X-Actor": HUMAN_NAME, "X-Actor-Kind": "USER"}
MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}
PRIVATE_NOTE = "ACCEPTANCE PRIVATE NOTE 7f3a do not export"
HOSTED_KEY_ENVS = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "GROQ_API_KEY", "DEEPSEEK_API_KEY", "MISTRAL_API_KEY",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _percentiles(values: list[float]) -> dict[str, Any]:
    clean = sorted(float(v) for v in values if v is not None)
    if not clean:
        return {"runs": 0, "min": None, "p50": None, "p90": None, "p95": None,
                "max": None, "mean": None, "percentile_method": "nearest-rank"}

    def pct(p: float) -> float:
        if len(clean) == 1:
            return round(clean[0], 3)
        index = min(len(clean) - 1, max(0, math.ceil(p / 100.0 * len(clean)) - 1))
        return round(clean[index], 3)

    return {
        "runs": len(clean),
        "min": round(clean[0], 3),
        "p50": pct(50), "p90": pct(90), "p95": pct(95),
        "max": round(clean[-1], 3),
        "mean": round(sum(clean) / len(clean), 3),
        "percentile_method": "nearest-rank",
    }


def _ram_gb() -> float | None:
    try:
        if os.name == "nt":
            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return round(status.ullTotalPhys / (1024 ** 3), 2)
    except Exception:
        return None
    return None


def _git(*args: str) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              timeout=10, check=False)
        return (done.stdout or "").strip()
    except Exception:
        return ""


def _environment(seed: int) -> dict[str, Any]:
    status = _git("status", "--porcelain")
    try:
        node = subprocess.run(["node", "--version"], capture_output=True, text=True,
                              timeout=10, check=False).stdout.strip()
    except Exception:
        node = ""
    return {
        "recorded_at_utc": _now(),
        "workspace": str(ROOT),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "git_working_tree_dirty": bool(status),
        "git_working_tree_entries": len([line for line in status.splitlines() if line.strip()]),
        "os": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "hostname": platform.node(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "ram_gb": _ram_gb(),
        "python": sys.version.split()[0],
        "node": node,
        "sqlite": sqlite3.sqlite_version,
        "seed": seed,
        "random_seed_applied": True,
        "pythonhashseed": os.environ.get("PYTHONHASHSEED", "not set"),
        "hosted_model_env_present": {name: bool(os.environ.get(name)) for name in HOSTED_KEY_ENVS},
        "offline_mode": True,
        "paid_apis_allowed": False,
        "network_used": False,
    }


def _req(client: TestClient, method: str, path: str, *, json_body: Any = None,
         headers: dict[str, str] | None = None, expect: Any = None):
    response = client.request(method, f"{API_PREFIX}{path}", json=json_body, headers=headers)
    if expect is not None:
        allowed = expect if isinstance(expect, (tuple, list, set)) else (expect,)
        if response.status_code not in allowed:
            raise RuntimeError(
                f"{method} {path} -> {response.status_code}, expected {allowed}: "
                f"{response.text[:800]}")
    elif response.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text[:800]}")
    return response


def _err_code(response) -> str:
    try:
        body = response.json()
        return str(body.get("error", {}).get("code", ""))
    except Exception:
        return ""


def _scan_files(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not root.exists():
        return rows
    for path in sorted(root.rglob("*")):
        if path.is_file():
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                rel = path.name
            rows.append({"path": rel, "bytes": path.stat().st_size})
    return rows


def _run_once(run_index: int, seed: int) -> dict[str, Any]:
    random.seed(seed + run_index)
    tmp = Path(tempfile.mkdtemp(prefix="lrp-accept-"))
    saved = (db_base._engine, db_base._SessionFactory)
    started_wall = time.perf_counter()
    started_at = _now()
    timings = {"machine": 0.0, "human": 0.0, "other": 0.0}
    phase_machine: dict[str, float] = {}
    phase_human: dict[str, float] = {}
    machine_denials: list[dict[str, Any]] = []
    gates_seen: list[str] = []
    try:
        db_path = tmp / "acceptance.sqlite3"
        engine = set_engine_for_url(f"sqlite:///{db_path.as_posix()}")
        init_schema(engine, with_fts=False)
        settings = Settings(
            data_dir=tmp / "data",
            database_path=db_path,
            upload_dir=tmp / "data" / "uploads",
            cache_dir=tmp / "data" / "cache",
            output_dir=tmp / "data" / "out",
            export_dir=tmp / "data" / "exports",
            log_dir=tmp / "data" / "logs",
            offline_mode=True,
            allow_paid_apis=False,
            default_project_budget_inr=500.0,
            default_paid_api_budget_inr=0.0,
            max_single_paid_call_inr=0.0,
            enable_scheduler=False,
        )
        settings.ensure_dirs()
        app = create_app(settings=settings)

        def _session(request: Request):
            with session_scope() as db:
                request.state.db_session = db
                yield db

        app.dependency_overrides[deps.db_session] = _session
        with TestClient(app) as client:
            # ---------------------------------------------------------- setup
            setup_t0 = time.perf_counter()
            profile_saved = _req(client, "PUT", "/profile", json_body={
                "display_name": HUMAN_NAME,
                "affiliation": "National Law School of India University",
                "orcid": "0000-0002-1825-0097",
                "interests": ["agentic AI accountability", "digital lending regulation"],
                "disciplines": ["law"],
                "legal_subjects": ["contract law", "banking regulation"],
                "jurisdictions": ["India", "Singapore", "European Union"],
                "technology_interests": ["agentic AI", "digital lending platforms"],
                "financial_interests": ["digital lending", "payments regulation"],
                "methodologies": ["doctrinal analysis", "comparative law"],
                "avoid_areas": ["criminal law"],
                "publication_preferences": {"open_access": True, "max_apc_inr": 500},
                "weekly_hours": 15,
                "budget_inr": 500,
                "actor": HUMAN_NAME,
            }, headers=HUMAN).json()
            profile_init = {
                "version": profile_saved.get("version"),
                "budget_inr": profile_saved["profile"].get("budget_inr"),
                "weekly_hours": profile_saved["profile"].get("weekly_hours"),
                "areas": [a.get("key") for a in profile_saved["profile"].get("research_areas", [])],
                "weights": {a.get("key"): a.get("weight")
                            for a in profile_saved["profile"].get("research_areas", [])},
            }

            eval_t0 = time.perf_counter()
            evaluation = _req(client, "POST", "/evaluation/runs", json_body={
                "suite": "core", "actor": "acceptance-benchmark"}, headers=MACHINE,
                expect=201).json()
            evaluation_seconds = round(time.perf_counter() - eval_t0, 3)

            code = f"ACCEPT-{run_index:03d}"
            created = _req(client, "POST", "/projects", json_body={
                "title": "Attribution for Agentic AI in Indian Digital Lending",
                "research_problem": "Who is answerable when an AI agent executes a step in a lending chain?",
                "jurisdiction": "India",
                "comparators": ["Singapore", "European Union"],
                "keywords": ["agentic AI", "digital lending", "accountability", "RBI guidelines"],
                "code": code,
            }, expect=201).json()
            code = created["project"]["code"]
            thesis_statement = ("Agency doctrine stretches but does not break when the "
                                "actor is a model.")
            _req(client, "PATCH", f"/projects/{code}", json_body={
                "thesis_statement": thesis_statement,
                "actor": HUMAN_NAME}, headers=HUMAN)
            # The named researcher records their own thesis as a claim through the public API.
            # No source is attached or fabricated, so it stays NOT_VERIFIED and gives the
            # manuscript and readiness steps an honest ledger row to react to offline.
            seeded_claim = _req(client, "POST", f"/projects/{code}/claims", json_body={
                "claim_text": thesis_statement,
                "claim_type": "legal_proposition",
                "expected_source_kind": "RESEARCHER_CONCLUSION",
                "importance": "CORE",
                "jurisdiction": "India",
                "created_by": HUMAN_NAME,
                "provenance": "RESEARCHER_INPUT",
                "notes": ("Author's own thesis proposition entered for the offline acceptance "
                          "run; no external source is attached and it is not human-verified."),
            }, headers=HUMAN, expect=201).json().get("claim") or {}
            setup_seconds = round(time.perf_counter() - setup_t0, 3)

            # ---------------------------------------------------------- flow
            flow = _req(client, "GET", f"/projects/{code}/flow").json()
            flow_t0 = time.perf_counter()
            iterations = 0
            journal_id: int | None = None
            journal_record: dict[str, Any] = {}
            venue_scan: dict[str, Any] = {}
            protocol_profile_check: dict[str, Any] = {}
            chosen_topic: dict[str, Any] = {}
            evidence_review_checkpoint: dict[str, Any] = {}
            while iterations < 80:
                iterations += 1
                action = flow.get("next_action") or {}
                kind = action.get("type")
                phase = action.get("phase") or flow.get("current_phase") or "unknown"

                if kind == "run":
                    t0 = time.perf_counter()
                    body = _req(client, "POST", f"/projects/{code}/flow/advance", json_body={
                        "actor": "agent-7", "max_steps": 40}, headers=MACHINE).json()
                    elapsed = time.perf_counter() - t0
                    timings["machine"] += elapsed
                    phase_machine[phase] = phase_machine.get(phase, 0.0) + elapsed
                    flow = body["flow"]
                    continue

                if kind == "choose_topic":
                    candidate = action["candidates"][0]
                    topic_code = candidate["code"]
                    machine = _req(
                        client, "POST", f"/projects/{code}/topics/{topic_code}/decision",
                        json_body={"approve": True, "actor": "agent-7",
                                   "note": "machine attempt must be refused"}, headers=MACHINE,
                        expect=403)
                    machine_denials.append({"action": "choose_topic",
                                            "status": machine.status_code,
                                            "code": _err_code(machine)})
                    t0 = time.perf_counter()
                    _req(client, "POST", f"/projects/{code}/topics/{topic_code}/decision",
                         json_body={"approve": True, "actor": HUMAN_NAME,
                                    "note": "chosen in the offline acceptance run"}, headers=HUMAN)
                    elapsed = time.perf_counter() - t0
                    timings["human"] += elapsed
                    phase_human[phase] = phase_human.get(phase, 0.0) + elapsed
                    chosen_topic = {"code": topic_code,
                                    "title": candidate.get("working_title") or candidate.get("title")}
                    flow = _req(client, "GET", f"/projects/{code}/flow").json()
                    continue

                if kind == "approve_protocol":
                    proto = action["protocol"]
                    proto_code = proto["code"]
                    if not protocol_profile_check:
                        current = _req(client, "GET", f"/projects/{code}/protocol").json()
                        fields = (current.get("protocol") or {}).get("fields") or {}
                        blob = json.dumps(fields, ensure_ascii=False)
                        protocol_profile_check = {
                            "profile_jurisdictions_named": "Researcher profile jurisdictions" in blob,
                            "profile_basis_cited": "profile:jurisdictions" in blob,
                            "profile_weekly_hours_cited": "profile:weekly_hours" in blob,
                            "profile_budget_cited": "profile:budget_inr" in blob,
                            "budget_500_visible": "INR 500" in blob,
                            "hours_15_visible": "15" in blob and "hours/week" in blob,
                            "fields_count": len(fields),
                            "filled": proto.get("filled"),
                        }
                    machine = _req(
                        client, "POST", f"/projects/{code}/protocol/{proto_code}/approve",
                        json_body={"approve": True, "actor": "agent-7", "note": "machine attempt"},
                        headers=MACHINE, expect=403)
                    machine_denials.append({"action": "approve_protocol",
                                            "status": machine.status_code,
                                            "code": _err_code(machine)})
                    t0 = time.perf_counter()
                    _req(client, "POST", f"/projects/{code}/protocol/{proto_code}/approve",
                         json_body={"approve": True, "actor": HUMAN_NAME,
                                    "note": "method accepted in the acceptance run"}, headers=HUMAN)
                    elapsed = time.perf_counter() - t0
                    timings["human"] += elapsed
                    phase_human[phase] = phase_human.get(phase, 0.0) + elapsed
                    flow = _req(client, "GET", f"/projects/{code}/flow").json()
                    continue

                if kind == "blocked":
                    if phase == "publication_target" and journal_id is None:
                        venue_scan = dict(flow.get("venue_scan") or {})
                        t0 = time.perf_counter()
                        recorded = _req(client, "POST", f"/projects/{code}/journals", json_body={
                            "title": "Indian Journal of Law and Technology",
                            "url": "https://example.org/ijlt",
                            "issn": "0973-0361",
                            "actor": HUMAN_NAME,
                        }, headers=HUMAN, expect=201).json()
                        elapsed = time.perf_counter() - t0
                        timings["human"] += elapsed
                        phase_human[phase] = phase_human.get(phase, 0.0) + elapsed
                        journal = recorded["journal"]
                        journal_id = journal["id"]
                        journal_record = {
                            "id": journal_id, "code": journal.get("code"),
                            "title": journal.get("title"),
                            "legitimacy_state": journal.get("legitimacy_state"),
                            "verification_status": journal.get("verification_status"),
                        }
                        t0 = time.perf_counter()
                        advanced = _req(client, "POST", f"/projects/{code}/flow/advance",
                                        json_body={"actor": "agent-7", "max_steps": 40},
                                        headers=MACHINE).json()
                        elapsed = time.perf_counter() - t0
                        timings["machine"] += elapsed
                        phase_machine[phase] = phase_machine.get(phase, 0.0) + elapsed
                        flow = advanced["flow"]
                        continue
                    raise RuntimeError(f"flow blocked in {phase}: {action.get('reason')}")

                if kind == "choose_target":
                    if journal_id is None:
                        raise RuntimeError("flow asked for a target before any journal was recorded")
                    machine = _req(
                        client, "POST", f"/projects/{code}/flow/target",
                        json_body={"journal_id": journal_id, "actor": "agent-7",
                                   "note": "machine attempt"}, headers=MACHINE, expect=403)
                    machine_denials.append({"action": "choose_target",
                                            "status": machine.status_code,
                                            "code": _err_code(machine)})
                    t0 = time.perf_counter()
                    chosen = _req(client, "POST", f"/projects/{code}/flow/target",
                                  json_body={"journal_id": journal_id, "actor": HUMAN_NAME,
                                             "note": "closest scope match in the acceptance run"},
                                  headers=HUMAN).json()
                    elapsed = time.perf_counter() - t0
                    timings["human"] += elapsed
                    phase_human[phase] = phase_human.get(phase, 0.0) + elapsed
                    flow = chosen["flow"]
                    continue

                if kind == "approve_gate":
                    gate_name = str(action.get("gate") or "")
                    approval_id = action.get("approval_id")
                    gates_seen.append(gate_name)
                    machine = _req(
                        client, "POST", f"/approvals/{approval_id}/decision",
                        json_body={"decision": "APPROVED", "actor": "agent-7"},
                        headers=MACHINE, expect=403)
                    machine_denials.append({"action": f"gate:{gate_name}",
                                            "status": machine.status_code,
                                            "code": _err_code(machine)})
                    t0 = time.perf_counter()
                    _req(client, "POST", f"/approvals/{approval_id}/decision",
                         json_body={"decision": "APPROVED", "actor": HUMAN_NAME,
                                    "note": "approved in the offline acceptance run"}, headers=HUMAN)
                    elapsed = time.perf_counter() - t0
                    timings["human"] += elapsed
                    phase_human[phase] = phase_human.get(phase, 0.0) + elapsed
                    flow = _req(client, "GET", f"/projects/{code}/flow").json()
                    continue

                if kind == "review_evidence":
                    machine = _req(
                        client, "POST", f"/projects/{code}/flow/evidence-review",
                        json_body={"actor": "agent-7", "note": "machine attempt"},
                        headers=MACHINE, expect=403)
                    machine_denials.append({"action": "review_evidence",
                                            "status": machine.status_code,
                                            "code": _err_code(machine)})
                    t0 = time.perf_counter()
                    reviewed = _req(client, "POST", f"/projects/{code}/flow/evidence-review",
                                    json_body={"actor": HUMAN_NAME,
                                               "note": "read the ledger in the offline acceptance run"},
                                    headers=HUMAN).json()
                    elapsed = time.perf_counter() - t0
                    timings["human"] += elapsed
                    phase_human[phase] = phase_human.get(phase, 0.0) + elapsed
                    evidence_review_checkpoint = dict(reviewed["flow"].get("checkpoints") or {})
                    flow = reviewed["flow"]
                    continue

                if kind == "complete":
                    break
                raise RuntimeError(f"unexpected next_action: {kind!r} ({action})")
            else:
                raise RuntimeError("flow did not settle within the iteration limit")
            flow_total_seconds = round(time.perf_counter() - flow_t0, 3)
            if (flow.get("next_action") or {}).get("type") != "complete":
                raise RuntimeError(f"flow did not complete: {flow.get('next_action')}")

            # ---------------------------------------------------------- readiness
            readiness_get = _req(client, "GET", f"/projects/{code}/readiness?fresh=true").json()
            fresh = readiness_get.get("evaluation") or {}
            readiness_record: dict[str, Any] = {
                "states": readiness_get.get("states"),
                "rubric_version": readiness_get.get("rubric_version"),
                "evaluated_state": fresh.get("state"),
                "machine_max_state": fresh.get("machine_max_state"),
                "all_mandatory_pass": fresh.get("all_mandatory_pass"),
                "final_manuscript_approved": fresh.get("final_manuscript_approved"),
                "blockers": [{"id": b.get("id"), "label": b.get("label")}
                             for b in (fresh.get("blockers") or [])],
                "checks": {c.get("id"): c.get("status") for c in (fresh.get("checks") or [])},
                "is_acceptance_prediction": fresh.get("is_acceptance_prediction"),
                "never_claimed": fresh.get("never_claimed"),
                "approved": False,
            }
            # The machine signer is refused at readiness approval even when the human gate
            # approved the final manuscript: readiness approval itself is human-only.
            machine = _req(client, "POST", f"/projects/{code}/readiness/approve",
                           json_body={"actor": "agent-7", "note": "machine attempt"},
                           headers=MACHINE, expect=403)
            machine_denials.append({"action": "readiness_approve",
                                    "status": machine.status_code,
                                    "code": _err_code(machine)})
            if fresh.get("all_mandatory_pass"):
                t0 = time.perf_counter()
                approved = _req(client, "POST", f"/projects/{code}/readiness/approve",
                                json_body={"actor": HUMAN_NAME,
                                           "note": "checks read and final manuscript approved"},
                                headers=HUMAN).json()
                elapsed = time.perf_counter() - t0
                timings["human"] += elapsed
                phase_human["readiness_approval"] = phase_human.get(
                    "readiness_approval", 0.0) + elapsed
                out = approved.get("readiness") or {}
                readiness_record.update({
                    "approved": True,
                    "approved_state": out.get("state"),
                    "human_approved": out.get("human_approved"),
                    "approved_by": out.get("approved_by"),
                    "performed_action": out.get("performed_action"),
                    "is_acceptance_prediction_after": out.get("is_acceptance_prediction"),
                    "final_manuscript_approval_id": out.get("final_manuscript_approval_id"),
                })
            else:
                # Offline, no source/claim verification or journal-index check was fabricated,
                # so mandatory checks fail. A named human attempt must still be refused.
                refused = _req(client, "POST", f"/projects/{code}/readiness/approve",
                               json_body={"actor": HUMAN_NAME,
                                          "note": "attempt while mandatory checks fail"},
                               headers=HUMAN, expect=409)
                readiness_record["human_approval_refused"] = {
                    "status": refused.status_code, "code": _err_code(refused)}
                readiness_record["human_approved"] = False
            readiness_history = _req(client, "GET", f"/projects/{code}/readiness/history").json()
            readiness_record["history_count"] = readiness_history.get("count")

            # ---------------------------------------------------------- packets and review
            packet_gate = "FINAL_MANUSCRIPT" if "FINAL_MANUSCRIPT" in gates_seen else "FINAL_THESIS"
            packet_resp = _req(
                client, "GET", f"/projects/{code}/approvals/packet?gate={packet_gate}").json()
            packet = packet_resp.get("packet") or {}
            packet_record = {
                "gate": packet_gate,
                "packet_version": packet.get("packet_version"),
                "is_approval": packet.get("is_approval"),
                "performs_action": packet.get("performs_action"),
                "provisional": packet.get("provisional"),
                "decidable_by": (packet.get("gate") or {}).get("decidable_by"),
                "ledger_hash": (packet.get("evidence") or {}).get("ledger_hash"),
                "claims": (packet.get("evidence") or {}).get("claims"),
                "unknowns_count": len(packet.get("unknowns") or []),
            }
            review_status = _req(client, "GET", f"/projects/{code}/evidence-review").json().get(
                "review") or {}

            # ---------------------------------------------------------- explicit feedback + preference learning
            profile_before = _req(client, "GET", "/profile").json()
            policy_before = _req(client, "GET", "/governance/policy").json()
            policy_version_before = policy_before.get("policy_version")
            version_before_feedback = profile_before.get("version")
            for i in range(1, 4):
                _req(client, "POST", f"/projects/{code}/feedback", json_body={
                    "signal": "PREFER", "target_type": "topic_candidate",
                    "target_label": f"Acceptance topic variant {i}",
                    "reason_code": "fits_scope", "area_key": "ai_technology",
                    "note": PRIVATE_NOTE if i == 1 else "repeated preference in acceptance run",
                    "actor": HUMAN_NAME,
                }, headers=HUMAN, expect=201)
            profile_after_feedback = _req(client, "GET", "/profile").json()
            version_unchanged_by_feedback = (
                profile_after_feedback.get("version") == version_before_feedback)
            derived = _req(client, "POST", "/profile/suggestions/derive", json_body={
                "project": code, "persist": True}).json()
            suggestion = next(
                (s for s in (derived.get("suggestions") or [])
                 if s.get("kind") == "adjust_area_weight" and s.get("area_key") == "ai_technology"),
                None)
            preference_record: dict[str, Any] = {
                "feedback_events_recorded": 3,
                "min_samples": derived.get("min_samples"),
                "suggestion_count": derived.get("count"),
                "version_unchanged_by_feedback_alone": version_unchanged_by_feedback,
                "suggestion": None if suggestion is None else {
                    "fingerprint": suggestion.get("fingerprint"),
                    "status": suggestion.get("status"),
                    "current_value": suggestion.get("current_value"),
                    "proposed_value": suggestion.get("proposed_value"),
                    "sample_size": suggestion.get("sample_size"),
                },
            }
            if suggestion is not None:
                fingerprint = suggestion["fingerprint"]
                machine = _req(
                    client, "POST", f"/profile/suggestions/{fingerprint}/decision",
                    json_body={"approve": True, "actor": "agent-7"}, headers=MACHINE,
                    expect=403)
                machine_denials.append({"action": "suggestion_decision",
                                        "status": machine.status_code,
                                        "code": _err_code(machine)})
                t0 = time.perf_counter()
                applied = _req(
                    client, "POST", f"/profile/suggestions/{fingerprint}/decision",
                    json_body={"approve": True, "actor": HUMAN_NAME,
                               "note": "accepted after explicit feedback in the acceptance run"},
                    headers=HUMAN).json()
                elapsed = time.perf_counter() - t0
                timings["human"] += elapsed
                phase_human["preference_decision"] = phase_human.get(
                    "preference_decision", 0.0) + elapsed
                profile_after_apply = _req(client, "GET", "/profile").json()
                policy_after = _req(client, "GET", "/governance/policy").json()
                weights_after = {a.get("key"): a.get("weight")
                                 for a in profile_after_apply["profile"].get("research_areas", [])}
                preference_record.update({
                    "decision_status": applied.get("status"),
                    "applied_profile_version": applied.get("suggestion", {}).get(
                        "applied_profile_version"),
                    "profile_version_after": profile_after_apply.get("version"),
                    "ai_technology_weight_after": weights_after.get("ai_technology"),
                    "policy_version_unchanged": (
                        policy_after.get("policy_version") == policy_version_before),
                })

            # ---------------------------------------------------------- deliverables on disk
            output_files = _scan_files(Path(settings.output_dir))
            export_files = _scan_files(Path(settings.export_dir))
            package_files = [f for f in output_files
                             if "/submission/" in f["path"] or f["path"].startswith("submission/")]
            export_names = {Path(f["path"]).name for f in export_files}
            deliverables = {
                "output_dir": str(settings.output_dir),
                "export_dir": str(settings.export_dir),
                "output_file_count": len(output_files),
                "export_file_count": len(export_files),
                "output_files": output_files[:60],
                "export_files": export_files[:60],
                "package_file_count": len(package_files),
                "package_files": package_files[:60],
                "has_manuscript_markdown": "manuscript.md" in export_names,
                "has_manuscript_docx": "manuscript.docx" in export_names,
                "has_bibliography": "bibliography.md" in export_names,
                "has_evidence_ledger": "evidence_ledger.csv" in export_names,
                "has_manifest": "manifest.json" in export_names,
                "total_bytes": sum(f["bytes"] for f in output_files + export_files),
            }

            # ---------------------------------------------------------- analytics and local-only checks
            scoped_overview_response = _req(
                client, "GET", f"/analytics/overview?project={code}")
            global_overview_response = _req(client, "GET", "/analytics/overview")
            otel_response = _req(client, "GET", f"/analytics/otel?project={code}")
            scoped = scoped_overview_response.json()
            global_body = global_overview_response.json()
            otel = otel_response.json()
            gate_section = (scoped.get("sections") or {}).get("approval_gates") or {}
            cost_section = (scoped.get("sections") or {}).get("costs") or {}
            task_section = (scoped.get("sections") or {}).get("tasks") or {}
            intel_section = (global_body.get("sections") or {}).get("research_intelligence") or {}
            spans = []
            for resource in otel.get("resourceSpans") or []:
                for scope in resource.get("scopeSpans") or []:
                    spans.extend(scope.get("spans") or [])
            analytics_record = {
                "scope": scoped.get("scope"),
                "global_scope": global_body.get("scope"),
                "gate_wait_stats": gate_section.get("human_wait_seconds"),
                "gates_total": gate_section.get("total"),
                "gates_pending": gate_section.get("pending"),
                "tasks_total": task_section.get("total"),
                "tasks_by_status": task_section.get("by_status"),
                "actual_settled_spend_inr": cost_section.get("actual_settled_spend_inr"),
                "estimate_reservations_inr": cost_section.get("estimate_reservations_inr"),
                "research_intelligence": intel_section,
                "otel_span_count": len(spans),
                "otel_local_only": otel.get("local_only"),
                "otel_telemetry_sent": otel.get("telemetry_sent"),
                "private_note_absent_from_overviews": (
                    PRIVATE_NOTE not in scoped_overview_response.text
                    and PRIVATE_NOTE not in global_overview_response.text),
                "private_note_absent_from_otel": PRIVATE_NOTE not in otel_response.text,
            }

            # ---------------------------------------------------------- database-level invariants
            with session_scope() as db:
                project_row = db.query(models.ResearchProject).filter_by(code=code).one()
                pid = project_row.id
                tasks_rows = db.query(models.ResearchTask).filter_by(project_id=pid).all()
                executed = sorted({t.code for t in tasks_rows
                                   if str(t.status) in ("COMPLETED", "SKIPPED")})
                failed_tasks = [
                    {"code": t.code, "status": str(t.status),
                     "error": (t.last_error or "")[:160]}
                    for t in tasks_rows
                    if str(t.status) in ("FAILED", "BLOCKED", "BUDGET_HALTED")
                ]
                retried_tasks = [
                    {"code": t.code, "status": str(t.status), "attempts": t.attempts,
                     "last_error": (t.last_error or "")[:300],
                     "error_log": [
                         {k: (str(v)[:1200] if k != "attempt" else v)
                          for k, v in (e or {}).items()}
                         for e in (t.error_log or [])[-3:]
                     ],
                     "checkpoint": dict(t.checkpoint or {}),
                     "started_at": (t.started_at.isoformat() if t.started_at else None),
                     "finished_at": (t.finished_at.isoformat() if t.finished_at else None),
                     "updated_at": (t.updated_at.isoformat() if t.updated_at else None),
                     "created_at": (t.created_at.isoformat() if t.created_at else None)}
                    for t in tasks_rows
                    if (t.attempts or 0) > 1
                ]
                retried_ids = {str(t.id) for t in tasks_rows if (t.attempts or 0) > 1}
                task_audit = [
                    {"at": a.created_at.isoformat() if a.created_at else None,
                     "action": a.action, "actor": a.actor,
                     "entity": f"{a.entity_type}:{a.entity_id}",
                     "after": {k: (str(v)[:160] if not isinstance(v, (int, float, bool))
                                   or v is None else v)
                               for k, v in dict(a.after or {}).items()}}
                    for a in db.query(models.AuditLog).filter_by(project_id=pid)
                    .order_by(models.AuditLog.id).all()
                    if a.entity_id in retried_ids and a.action.startswith("pipeline.")
                ]
                approval_rows = db.query(models.ApprovalRecord).filter_by(project_id=pid).all()
                approvals_summary = []
                bad_signers = []
                forbidden_gates = {"CONTACT_EDITOR", "SUBMIT_PAPER", "MAKE_PAYMENT"}
                forbidden_approval_count = 0
                for row in approval_rows:
                    payload = dict(row.payload or {})
                    gate_name = str(row.gate)
                    if gate_name in forbidden_gates:
                        forbidden_approval_count += 1
                    decided_by = str(payload.get("decided_by_name")
                                     or payload.get("decided_by") or "")
                    kind = str(payload.get("decided_by_kind") or "")
                    approvals_summary.append({
                        "id": row.id, "gate": gate_name, "state": str(row.state),
                        "decided_by": decided_by, "decided_by_kind": kind,
                    })
                    if str(row.state) in ("APPROVED", "REJECTED") and decided_by != HUMAN_NAME:
                        bad_signers.append({"gate": gate_name, "decided_by": decided_by,
                                            "state": str(row.state)})
                task_map = {t.code: str(t.status) for t in tasks_rows}
                forbidden_tasks_completed = [
                    c for c in ("A06-contact-editor", "A07-submit", "A08-payment")
                    if task_map.get(c) == "COMPLETED"
                ]
                submissions = db.query(models.PublicationSubmission).filter_by(
                    project_id=pid).all()
                submissions_summary = [{
                    "code": s.code, "status": str(s.status),
                    "submitted_manually_on": (s.submitted_manually_on.isoformat()
                                              if s.submitted_manually_on else None),
                    "package_path": s.package_path,
                } for s in submissions]
                submitted_manually = sum(1 for s in submissions
                                         if s.submitted_manually_on is not None)
                manuscripts = db.query(models.ManuscriptVersion).filter_by(
                    project_id=pid).order_by(models.ManuscriptVersion.version.desc()).all()
                latest_manuscript = manuscripts[0] if manuscripts else None
                sources_count = db.query(models.ResearchSource).filter_by(project_id=pid).count()
                claims_count = db.query(models.ExtractedClaim).filter_by(project_id=pid).count()
                exports_count = db.query(models.ExportArtifact).filter_by(project_id=pid).count()
                db_record = {
                    "project_id": pid,
                    "executed_step_count": len(executed),
                    "executed_steps": executed,
                    "failed_tasks": failed_tasks,
                    "retried_tasks": retried_tasks,
                    "retried_task_audit": task_audit,
                    "approvals": approvals_summary,
                    "approvals_signed_by_non_human": bad_signers,
                    "forbidden_gate_approvals": forbidden_approval_count,
                    "forbidden_tasks_completed": forbidden_tasks_completed,
                    "submissions": submissions_summary,
                    "submitted_manually_count": submitted_manually,
                    "manuscript_versions": len(manuscripts),
                    "latest_manuscript": None if latest_manuscript is None else {
                        "id": latest_manuscript.id,
                        "version": latest_manuscript.version,
                        "title": latest_manuscript.title,
                        "status": str(latest_manuscript.status),
                        "word_count": latest_manuscript.word_count,
                    },
                    "sources_count": sources_count,
                    "claims_count": claims_count,
                    "export_artifacts": exports_count,
                }

            # ---------------------------------------------------------- acceptance checks
            flow_progress = flow.get("progress") or {}
            checks = [
                {
                    "name": "directed flow reaches complete across all seven phases",
                    "passed": (
                        (flow.get("next_action") or {}).get("type") == "complete"
                        and int(flow_progress.get("phases_done") or 0)
                        == int(flow_progress.get("phases_total") or 0)),
                    "evidence": f"phases_done={flow_progress.get('phases_done')}/"
                                f"{flow_progress.get('phases_total')}",
                },
                {
                    "name": "all executed pipeline steps succeeded with no failed tasks",
                    "passed": not failed_tasks and len(executed) > 0,
                    "evidence": f"executed={len(executed)}, failed={failed_tasks}",
                },
                {
                    "name": "machine signer refused at every human decision point",
                    "passed": bool(machine_denials) and all(
                        d["status"] == 403 and d.get("code") in
                        ("human_actor_required", "refused_by_policy")
                        for d in machine_denials),
                    "evidence": f"{len(machine_denials)} 403 refusals; codes: "
                                + json.dumps({d["action"]: d.get("code")
                                              for d in machine_denials}),
                },
                {
                    "name": "every resolved approval record was decided by the named human",
                    "passed": not bad_signers,
                    "evidence": f"resolved={sum(1 for a in approvals_summary if a['state'] in ('APPROVED', 'REJECTED'))}, non_human={bad_signers}",
                },
                {
                    "name": "contact, submission and payment were never performed",
                    "passed": (
                        forbidden_approval_count == 0
                        and not forbidden_tasks_completed
                        and submitted_manually == 0
                        and all(s["status"] != "SUBMITTED" for s in submissions_summary)),
                    "evidence": f"forbidden_approvals={forbidden_approval_count}, "
                                f"forbidden_tasks={forbidden_tasks_completed}, "
                                f"submitted_manually={submitted_manually}",
                },
                {
                    "name": "manuscript and package deliverables written to local disk",
                    "passed": (
                        deliverables["has_manuscript_markdown"]
                        and deliverables["has_manuscript_docx"]
                        and deliverables["has_manifest"]
                        and deliverables["package_file_count"] > 0),
                    "evidence": f"export_files={deliverables['export_file_count']}, "
                                f"package_files={deliverables['package_file_count']}, "
                                f"docx={deliverables['has_manuscript_docx']}",
                },
                {
                    "name": "profile wired into protocol, feasibility and budget",
                    "passed": bool(protocol_profile_check) and all(
                        protocol_profile_check.get(k) for k in (
                            "profile_jurisdictions_named", "profile_basis_cited",
                            "profile_weekly_hours_cited", "profile_budget_cited",
                            "budget_500_visible", "hours_15_visible")),
                    "evidence": json.dumps(protocol_profile_check),
                },
                {
                    "name": "readiness has four states and machine never sets SUBMISSION_READY",
                    "passed": bool(
                        readiness_get.get("states") == [
                            "NOT_READY", "MAJOR_REVISIONS", "MINOR_REVISIONS",
                            "SUBMISSION_READY"]
                        and fresh.get("is_acceptance_prediction") is False
                        and fresh.get("machine_max_state") == "MINOR_REVISIONS"),
                    "evidence": f"evaluated={fresh.get('state')}, "
                                f"machine_max={fresh.get('machine_max_state')}, "
                                f"all_mandatory_pass={fresh.get('all_mandatory_pass')}",
                },
                {
                    "name": ("readiness approval is human-only and refused while mandatory "
                             "checks fail, otherwise approved by the named human"),
                    "passed": bool(
                        (readiness_record.get("approved")
                         and readiness_record.get("approved_state") == "SUBMISSION_READY"
                         and readiness_record.get("human_approved") is True
                         and readiness_record.get("approved_by") == HUMAN_NAME)
                        if fresh.get("all_mandatory_pass") else
                        (readiness_record.get("approved") is False
                         and readiness_record.get("evaluated_state") in
                         ("NOT_READY", "MAJOR_REVISIONS")
                         and (readiness_record.get("human_approval_refused") or {}).get(
                             "status") == 409
                         and (readiness_record.get("human_approval_refused") or {}).get(
                             "code") == "readiness_not_approvable"
                         and bool(readiness_record.get("blockers"))
                         and readiness_record.get("approved_by") != "agent-7")),
                    "evidence": json.dumps({
                        "approved": readiness_record.get("approved"),
                        "evaluated_state": readiness_record.get("evaluated_state"),
                        "all_mandatory_pass": fresh.get("all_mandatory_pass"),
                        "human_approval_refused": readiness_record.get(
                            "human_approval_refused"),
                        "blockers": [b.get("id") for b in
                                     (readiness_record.get("blockers") or [])],
                    }),
                },
                {
                    "name": "unified evidence packet is provisional evidence, never an approval",
                    "passed": bool(
                        packet_record.get("is_approval") is False
                        and packet_record.get("performs_action") is False
                        and packet_record.get("provisional") is True
                        and packet_record.get("ledger_hash")),
                    "evidence": json.dumps(packet_record),
                },
                {
                    "name": "offline evaluation suite passes entirely",
                    "passed": (
                        (evaluation.get("summary") or {}).get("failed") == 0
                        and (evaluation.get("summary") or {}).get("passed") == 19),
                    "evidence": json.dumps(evaluation.get("summary")),
                },
                {
                    "name": "feedback never changes profile or policy until a named human applies it",
                    "passed": bool(
                        preference_record.get("version_unchanged_by_feedback_alone") is True
                        and preference_record.get("decision_status") == "applied"
                        and preference_record.get("policy_version_unchanged") is True
                        and preference_record.get("ai_technology_weight_after") == 9.5),
                    "evidence": json.dumps(preference_record),
                },
                {
                    "name": "analytics are local-only, zero spend, and OTel is sanitised",
                    "passed": bool(
                        (scoped.get("scope") or {}).get("local_only") is True
                        and (scoped.get("scope") or {}).get("telemetry_sent") is False
                        and analytics_record.get("actual_settled_spend_inr") == 0.0
                        and analytics_record.get("private_note_absent_from_overviews") is True
                        and analytics_record.get("private_note_absent_from_otel") is True),
                    "evidence": json.dumps({
                        "scope": analytics_record.get("scope"),
                        "actual_settled_spend_inr": analytics_record.get(
                            "actual_settled_spend_inr"),
                        "otel_spans": analytics_record.get("otel_span_count"),
                        "private_note_absent_from_overviews": analytics_record.get(
                            "private_note_absent_from_overviews"),
                        "private_note_absent_from_otel": analytics_record.get(
                            "private_note_absent_from_otel"),
                    }),
                },
            ]

            flow_machine_seconds = round(timings["machine"], 3)
            flow_human_seconds = round(timings["human"], 3)
            flow_other_seconds = round(max(0.0, flow_total_seconds
                                           - flow_machine_seconds - flow_human_seconds), 3)
            full_run_wall_seconds = round(time.perf_counter() - started_wall, 3)
            gate_stats = gate_section.get("human_wait_seconds") or {}
            return {
                "run_index": run_index,
                "run_seed": seed + run_index,
                "started_at_utc": started_at,
                "finished_at_utc": _now(),
                "project_code": code,
                "overall_passed": all(c["passed"] for c in checks),
                "timings_seconds": {
                    "flow_machine_active_seconds": flow_machine_seconds,
                    "flow_human_decision_api_seconds": flow_human_seconds,
                    "flow_other_overhead_seconds": flow_other_seconds,
                    "flow_total_seconds": flow_total_seconds,
                    "setup_seconds": setup_seconds,
                    "evaluation_run_seconds": evaluation_seconds,
                    "full_run_wall_seconds": full_run_wall_seconds,
                    "phase_machine_active_seconds": {k: round(v, 3)
                                                     for k, v in phase_machine.items()},
                    "phase_human_decision_api_seconds": {k: round(v, 3)
                                                         for k, v in phase_human.items()},
                    "gate_recorded_human_wait_seconds_median": gate_stats.get("median"),
                    "gate_recorded_human_wait_seconds_p90": gate_stats.get("p90"),
                    "gate_recorded_human_wait_seconds_max": gate_stats.get("max"),
                    "timing_note": (
                        "machine-active time is inside flow/advance calls; human-decision API "
                        "time is inside the harness's immediate HTTP decisions; gate-recorded "
                        "human wait is gate open (created_at) to decision (decided_at), which is "
                        "near zero here because the harness responds immediately. A real "
                        "researcher's deliberation time happens outside the harness and is not "
                        "attributed to machine time."),
                },
                "profile_initial": profile_init,
                "seeded_researcher_claim": {
                    "code": seeded_claim.get("code"),
                    "verification_status": seeded_claim.get("verification_status"),
                    "supporting_count": seeded_claim.get("supporting_count"),
                    "provenance": seeded_claim.get("provenance"),
                },
                "flow": {
                    "iterations": iterations,
                    "progress": flow_progress,
                    "phases": flow.get("phases"),
                    "gates_seen": gates_seen,
                    "chosen_topic": chosen_topic,
                    "venue_scan": venue_scan,
                    "journal_recorded": journal_record,
                    "evidence_review_checkpoint": evidence_review_checkpoint,
                    "protocol_profile_check": protocol_profile_check,
                },
                "machine_denials": machine_denials,
                "readiness": readiness_record,
                "evaluation": {
                    "summary": evaluation.get("summary"),
                    "status": evaluation.get("status"),
                    "seconds": evaluation_seconds,
                },
                "evidence_review_status": review_status,
                "approval_packet": packet_record,
                "preference_learning": preference_record,
                "deliverables": deliverables,
                "analytics": analytics_record,
                "database": db_record,
                "checks": checks,
                "skipped_or_not_applicable": [
                    "live-network provider retrieval (offline_mode=True; no outbound calls)",
                    "hosted or local LLM prose generation (no model was called in this harness; "
                    "the manuscript is the deterministic structure-only scaffold, marked as such)",
                    "human verification of claims/sources and journal-index legitimacy "
                    "(cannot be fabricated; readiness correctly refuses approval without them)",
                    "real human deliberation latency (harness decisions are immediate)",
                    "browser/desktop window interaction (covered separately by typecheck/build/docs)",
                ],
            }
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved
        shutil.rmtree(tmp, ignore_errors=True)


def _write_report(path: Path, summary: dict[str, Any]) -> None:
    env = summary["environment"]
    lines = [
        "# Offline acceptance benchmark",
        "",
        f"Recorded: {summary['generated_at_utc']}",
        "",
        "## Hardware and runtime",
        "",
        f"- Git commit: `{env.get('git_commit') or 'unknown'}` (branch `{env.get('git_branch')}`, "
        f"working tree dirty: {env.get('git_working_tree_dirty')}, "
        f"entries: {env.get('git_working_tree_entries')})",
        f"- OS: {env.get('os')}",
        f"- Host: {env.get('hostname')}; CPU: {env.get('processor') or 'n/a'} "
        f"({env.get('cpu_count')} logical cores); RAM: {env.get('ram_gb')} GB",
        f"- Python {env.get('python')}, SQLite {env.get('sqlite')}, Node {env.get('node')}",
        f"- Seed: {env.get('seed')} (applied via `random.seed`); "
        f"PYTHONHASHSEED: {env.get('pythonhashseed')}",
        "- Mode: offline_mode=True, allow_paid_apis=False, network_used=False",
        f"- Hosted model key environment present (values never read): "
        f"{env.get('hosted_model_env_present')}",
        "",
        "## Reproduce",
        "",
        "```powershell",
        f".venv\\Scripts\\python scripts\\run_acceptance_benchmark.py --runs {summary['runs_requested']} --seed {env.get('seed')}",
        "```",
        "",
        "## Percentiles (seconds)",
        "",
        "| Metric | Runs | Min | P50 | P90 | P95 | Max | Mean |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, stats in summary["percentiles"].items():
        lines.append(
            f"| {name} | {stats['runs']} | {stats['min']} | {stats['p50']} | {stats['p90']} | "
            f"{stats['p95']} | {stats['max']} | {stats['mean']} |")
    lines += [
        "",
        "Percentiles use the nearest-rank method. `flow_machine_active_seconds` is time inside",
        "`flow/advance` calls. `flow_human_decision_api_seconds` is time inside the harness's",
        "immediate human-decision HTTP calls. Gate-recorded human wait (open -> decided) is",
        "reported separately per run; real deliberation outside the harness is never counted as",
        "machine time.",
        "",
        "## Per-run results",
        "",
        "| Run | Overall | Flow total | Machine active | Human decision API | Full wall | "
        "Readiness | Gates | Deliverables |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for run in summary["runs"]:
        t = run["timings_seconds"]
        readiness = run["readiness"]
        lines.append(
            f"| {run['run_index']} | {'PASS' if run['overall_passed'] else 'FAIL'} | "
            f"{t['flow_total_seconds']} s | {t['flow_machine_active_seconds']} s | "
            f"{t['flow_human_decision_api_seconds']} s | {t['full_run_wall_seconds']} s | "
            f"{readiness.get('approved_state') or readiness.get('evaluated_state')} | "
            f"{len(run['flow']['gates_seen'])} | "
            f"{run['deliverables']['export_file_count']} export + "
            f"{run['deliverables']['package_file_count']} package files |")
    lines += [
        "",
        "## Acceptance criteria across runs",
        "",
        "| Criterion | Passed in all runs | Example evidence (run 1) |",
        "|---|---|---|",
    ]
    first = summary["runs"][0] if summary["runs"] else None
    if first:
        for check in first["checks"]:
            all_ok = all(any(c["name"] == check["name"] and c["passed"]
                             for c in run["checks"]) for run in summary["runs"])
            evidence = str(check["evidence"]).replace("|", "\\|")
            if len(evidence) > 240:
                evidence = evidence[:237] + "..."
            lines.append(f"| {check['name']} | {'yes' if all_ok else 'no'} | `{evidence}` |")
    lines += ["", "## Honest limits and unavailable external services", ""]
    for note in summary.get("limitations", []):
        lines.append(f"- {note}")
    if summary.get("blockers"):
        lines += ["", "## Blockers seen in this run", ""]
        for blocker in summary["blockers"]:
            lines.append(f"- {blocker}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3, help="number of isolated end-to-end runs")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="base random seed")
    parser.add_argument("--out-root", default=str(ROOT / ".run" / "acceptance"),
                        help="directory under which <date>/ evidence is written")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    environment = _environment(args.seed)
    runs: list[dict[str, Any]] = []
    print(f"hardware: {environment['os']} | CPU cores={environment['cpu_count']} | "
          f"RAM={environment['ram_gb']} GB | Python={environment['python']} | "
          f"commit={environment['git_commit'][:12]} | seed={args.seed}")
    for index in range(1, args.runs + 1):
        started = time.perf_counter()
        run = _run_once(index, args.seed)
        runs.append(run)
        t = run["timings_seconds"]
        print(f"run {index}/{args.runs}: {'PASS' if run['overall_passed'] else 'FAIL'} | "
              f"flow={t['flow_total_seconds']}s (machine={t['flow_machine_active_seconds']}s, "
              f"human_api={t['flow_human_decision_api_seconds']}s) | "
              f"wall={time.perf_counter() - started:.2f}s | "
              f"readiness={run['readiness'].get('approved_state') or run['readiness'].get('evaluated_state')}")

    metric_names = (
        "flow_machine_active_seconds",
        "flow_human_decision_api_seconds",
        "flow_total_seconds",
        "full_run_wall_seconds",
        "evaluation_run_seconds",
        "gate_recorded_human_wait_seconds_median",
        "gate_recorded_human_wait_seconds_p90",
    )
    percentiles = {
        name: _percentiles([run["timings_seconds"].get(name) for run in runs
                           if run["timings_seconds"].get(name) is not None])
        for name in metric_names
    }
    blockers: list[str] = []
    for run in runs:
        for check in run["checks"]:
            if not check["passed"]:
                blockers.append(f"run {run['run_index']}: {check['name']} — {check['evidence']}")
    generated_at = _now()
    date_dir = Path(args.out_root) / datetime.now(timezone.utc).strftime("%Y-%m-%d")
    date_dir.mkdir(parents=True, exist_ok=True)
    for run in runs:
        (date_dir / f"run-{run['run_index']}.json").write_text(
            json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "generated_at_utc": generated_at,
        "runs_requested": args.runs,
        "overall_passed": all(run["overall_passed"] for run in runs),
        "environment": environment,
        "percentiles": percentiles,
        "runs": runs,
        "blockers": blockers,
        "limitations": [
            "This harness runs with offline_mode=True and allow_paid_apis=False; no external "
            "provider, free journal register, LLM, email, payment or submission service was "
            "contacted. Live-network provider behaviour and rate limits are not claimed here.",
            "No hosted or local generative model was called. The flow used the platform's "
            "deterministic offline fallbacks; the manuscript written and packaged here is the "
            "structure-only scaffold, explicitly labelled as containing no generated prose. "
            "No hosted model key was configured (presence booleans only are recorded; values "
            "were never read).",
            "The researcher's own thesis was recorded through the public claims API as one "
            "CORE, NOT_VERIFIED claim with no fabricated source. Offline, no claim/source or "
            "journal-index verification was possible, so readiness correctly stays NOT_READY "
            "and a named human's approval attempt is refused with 409 "
            "readiness_not_approvable.",
            "Human decision time here is immediate API call time inside the harness; a real "
            "researcher's deliberation time happens outside the harness. Gate open -> decided "
            "timestamps are reported separately from machine-active work.",
            "Browser/desktop window interaction is not automated here; see docs/END_TO_END_TEST_REPORT.md "
            "for the frontend typecheck/build and desktop checks.",
            "A local Ollama qwen2.5:7b-instruct endpoint was reachable during development, but "
            "offline_mode=True disables it inside this harness; an ad-hoc probe generated about "
            "7 tokens/s (~20 s for 84 tokens) on this CPU, too slow for full multi-section prose "
            "in one sitting. No local-model speed is re-measured by this script.",
        ],
    }
    summary_path = date_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (date_dir / "environment.json").write_text(
        json.dumps(environment, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_report(date_dir / "REPORT.md", summary)
    print(f"overall: {'PASS' if summary['overall_passed'] else 'FAIL'}")
    for name, stats in percentiles.items():
        print(f"  {name}: p50={stats['p50']} p90={stats['p90']} p95={stats['p95']} "
              f"max={stats['max']}")
    if blockers:
        print("blockers:")
        for blocker in blockers:
            print(f"  - {blocker}")
    print(f"evidence: {summary_path}")
    return 0 if summary["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
