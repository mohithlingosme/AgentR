"""Command line entry point: ``python -m legalresearch.cli`` or the ``legalresearch`` script.

The dashboard and the HTTP API are the everyday interfaces. This exists for the things a
person does from a terminal on Windows — initialise the database, seed the labelled sample
project, run or resume the pipeline, read the ledger, decide an approval gate, export, and
launch the two UIs. Every command prints what it did in plain terms and exits non-zero on a
refusal, so it is safe to put in a scheduled task.

No command here can pay, submit, email an editor, or mark a claim verified as a machine.
Verification and approval require ``--actor`` naming a human.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

from legalresearch import APP_NAME, __version__
from legalresearch.config import get_settings


# --------------------------------------------------------------------- helpers


def _echo(text: str = "") -> None:
    print(text)


def _kv(label: str, value: object) -> None:
    _echo(f"  {label + ':':<34} {value}")


def _open_session():
    from legalresearch.db.base import get_session_factory

    return get_session_factory()()


def _project_arg(session, ident: str):
    from legalresearch.services import projects as project_service

    project = project_service.get_project(session, ident)
    if project is None:
        raise SystemExit(f"no research project matching '{ident}'")
    return project


def _bool_env(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"} or (
        default and name not in os.environ)


_QUEUE_DONE = {"DONE", "FAILED", "CANCELLED", "BUDGET_HALTED"}


def _queue_row(queue_id: int):
    from legalresearch.db import models
    from legalresearch.db.base import get_session_factory

    session = get_session_factory()()
    try:
        return session.get(models.RunQueue, queue_id)
    finally:
        session.close()


def _drain_until_settled(queue_id: int, wait_seconds: float) -> str:
    """Execute queued work in this process until the row settles or the wait elapses.

    The queue row is the source of truth, not a handler return value: a row parked on an
    approval gate stays ``WAITING_APPROVAL`` until a named human decides it, so waiting
    longer cannot help and the command returns instead of hanging.
    """
    from legalresearch.orchestration import flow_runner

    started = time.monotonic()
    while True:
        flow_runner.drain_queue(max_items=1)
        row = _queue_row(queue_id)
        state = str(row.state) if row is not None else "MISSING"
        if state in _QUEUE_DONE or state in ("WAITING_APPROVAL", "MISSING"):
            return state
        if wait_seconds > 0 and time.monotonic() - started >= wait_seconds:
            return state
        time.sleep(0.25)


def _report_settled(queue_id: int, run_id: int, state: str) -> int:
    from legalresearch.db import models
    from legalresearch.db.base import get_session_factory

    session = get_session_factory()()
    try:
        row = session.get(models.RunQueue, queue_id)
        run = session.get(models.WorkflowRun, run_id)
        _kv("queue row", f"#{queue_id} {state}")
        if row is not None and row.outcome:
            _kv("outcome", row.outcome)
        if row is not None and row.last_error:
            _kv("error", str(row.last_error)[:400])
        if run is not None:
            _kv("run status", str(run.status))
            if run.error:
                _kv("run error", str(run.error)[:400])
            if run.summary:
                _echo(json.dumps(dict(run.summary), indent=2, default=str))
    finally:
        session.close()
    if state == "WAITING_APPROVAL":
        _echo("parked on an approval gate: a named human decides it with "
              "`legalresearch approvals approve`; the queued step then continues.")
        return 0
    if state == "DONE":
        return 0
    if state == "MISSING":
        _echo("the queue row no longer exists; inspect the run before retrying.")
        return 1
    if state in ("FAILED", "CANCELLED", "BUDGET_HALTED"):
        _echo(f"the queued request ended as {state}; read the error above before retrying.")
        return 1
    _echo(f"the row is still {state} after the wait; `legalresearch worker` (or the API) "
          "will execute it.")
    return 3


# --------------------------------------------------------------------- commands


def cmd_init(args: argparse.Namespace) -> int:
    from legalresearch.db import migrations as mig
    from legalresearch.db.base import db_stats, init_schema

    settings = get_settings()
    result = init_schema()
    ledger = mig.migrate()
    stats = db_stats()
    _echo(f"{APP_NAME} {__version__} — schema ready")
    _kv("database", settings.database_url)
    _kv("tables", stats.get("tables") and len(stats["tables"]))
    _kv("created now", result["tables_created"] or "nothing (already present)")
    _kv("schema version", f"{ledger['after']['version']} of {mig.plan()['head_version']}")
    _kv("migrations applied",
        ", ".join(f"{s['version']}:{s['name']}" for s in ledger["applied_steps"]) or "none needed")
    _kv("full-text search (FTS5)", result["fts_enabled"])
    _kv("data dir", settings.data_dir)
    _kv("export dir", settings.export_dir)
    _kv("upload dir", settings.upload_dir)
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    from legalresearch.cost.ledger import CostController
    from legalresearch.services import projects as project_service

    session = _open_session()
    try:
        if args.projects_command == "create":
            if not args.title or not args.code:
                _echo("--title and --code are required")
                return 2
            project = project_service.create_project(
                session, title=args.title, code=args.code,
                research_problem=args.problem or "",
                jurisdiction=args.jurisdiction or "India",
                comparators=[c.strip() for c in (args.comparators or "").split(",") if c.strip()],
                budget_inr=args.budget,
                keywords=[k.strip() for k in (args.keywords or "").split(",") if k.strip()],
                is_sample_data=args.sample)
            session.commit()
            _echo(f"created project {project.code} (id {project.id})")
            return 0
        rows = project_service.list_projects(session, status=args.status, limit=args.limit)
        if not rows:
            _echo("no projects yet — run: python -m legalresearch.cli seed")
            return 0
        for project in rows:
            budget = CostController(session, project.id).summary()
            flag = " [SAMPLE DATA]" if (project.settings_overrides or {}).get("is_sample_data") else ""
            _echo(f"- {project.code}{flag}  stage={project.current_stage}  "
                  f"thesis={project.thesis_state}  "
                  f"spend=INR {budget.spent_inr:.2f}/{budget.budget_max_inr:.2f}")
            _echo(f"    {project.title[:150]}")
        return 0
    finally:
        session.close()


def cmd_status(args: argparse.Namespace) -> int:
    from legalresearch.cost.ledger import CostController
    from legalresearch.evidence import ledger
    from legalresearch.legal import statutes
    from legalresearch.manuscript import export as ms_export
    from legalresearch.services import ingest, projects as project_service

    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        from legalresearch.orchestration.workflow import recorded_states

        budget = CostController(session, project.id).summary().as_dict()
        state = recorded_states(session, project.id)
        pending = project_service.pending_approvals(session, project.id)
        _echo(f"# {project.code} — {project.title}")
        _kv("stage", project.current_stage)
        _kv("thesis", f"{project.thesis_state}")
        _kv("publication readiness", getattr(project, "publication_readiness", None))
        _kv("steps recorded", len(state))
        done = sum(1 for v in state.values() if v.get("status") == "COMPLETED")
        skipped = sum(1 for v in state.values() if v.get("status") == "SKIPPED")
        waiting = sum(1 for v in state.values() if v.get("status") == "WAITING_APPROVAL")
        failed = sum(1 for v in state.values() if v.get("status") == "FAILED")
        _kv("completed / skipped / waiting / failed", f"{done} / {skipped} / {waiting} / {failed}")
        lib = ingest.library_stats(session, project.id)
        _kv("library", json.dumps(lib, default=str)[:400])
        _kv("unconfirmed authorities", len(statutes.unconfirmed_authorities(session, project.id)))
        _kv("unverified core claims", len(ledger.unverified_core_claims(session, project.id)))
        _kv("spend", f"INR {budget['spent_inr']:.2f} of {budget['budget_max_inr']:.2f} "
                     f"(paid APIs {'enabled' if budget['paid_apis_enabled'] else 'disabled'})")
        # One decision per gate: a domain service may have opened the same gate against its own
        # record (the originality report, say), which the single decision now settles too.
        gates: dict[str, int] = {}
        for p in pending:
            gates[str(p.gate)] = gates.get(str(p.gate), 0) + 1
        _kv("pending approvals",
            ", ".join(f"{g}{' (×%d)' % n if n > 1 else ''}" for g, n in gates.items()) or "none")
        _kv("posture", json.dumps(ms_export.posture(session, project.id), default=str)[:400])
        return 0
    finally:
        session.close()


def cmd_topics(args: argparse.Namespace) -> int:
    from legalresearch.planning import topics as topic_service

    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        if args.topics_command == "generate":
            out = topic_service.generate(session, project.id,
                                         model_used="cli:deterministic",
                                         note=args.note or "")
            session.commit()
            _echo(f"# {project.code} — {out['candidate_count']} candidate topics "
                  f"(floor {out['floor']}, met={out['floor_met']})")
            _kv("rubric", json.dumps(out["rubric_weights"]))
            for cand in out["candidates"][:args.limit]:
                _echo(f"  {cand['rank']:>2}. [{cand['composite']:.2f}] {cand['working_title'][:96]}")
                _echo(f"      from {cand['origin']} · {cand['friction_type']}")
            _echo(out["note"])
            return 0
        if args.topics_command == "list":
            rows = topic_service.list_topics(session, project.id, status=args.status,
                                              limit=args.limit)
            if not rows:
                _echo("no topic candidates recorded yet — run: legalresearch topics generate "
                      f"{args.project}")
                return 0
            for row in rows:
                _echo(f"  {row['code']} [{row['status']}] {row['composite']:.2f} — "
                      f"{row['working_title'][:88]}")
            _kv("tally", json.dumps(topic_service.summary(session, project.id)["by_status"]))
            return 0
        if args.topics_command == "show":
            row = topic_service.get_topic(session, project.id, args.code)
            if row is None:
                _echo(f"no topic candidate {args.code}")
                return 2
            _echo(json.dumps(topic_service.candidate_row(row), indent=2, default=str))
            return 0
        # decide / promote — both are authorial acts, so a named human is mandatory
        if not args.actor:
            _echo(f"--actor naming a human is required to {args.topics_command} a topic")
            return 2
        if args.topics_command == "decide":
            row = topic_service.decide(session, project.id, args.code, approve=not args.reject,
                                       actor=args.actor, actor_kind="USER", note=args.note or "")
            session.commit()
            _echo(f"{row['code']} → {row['status']} ({args.actor})")
            _echo("Approval of a topic is not a finding of originality; that is a separate report.")
            return 0
        out = topic_service.promote(session, project.id, args.code, actor=args.actor,
                                    actor_kind="USER")
        session.commit()
        _echo(json.dumps(out, indent=2, default=str))
        return 0
    finally:
        session.close()


def cmd_protocol(args: argparse.Namespace) -> int:
    from legalresearch.planning import protocol as protocol_service

    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        command = args.protocol_command
        if command == "generate":
            out = protocol_service.generate(session, project.id, actor=args.actor or "cli",
                                            actor_kind="USER" if args.actor else "SYSTEM",
                                            note=args.note or "")
            session.commit()
            return _print_protocol(out, "generated")
        if command == "show":
            row = (protocol_service.current(session, project.id) if args.code == "current"
                   else protocol_service.get(session, project.id, args.code))
            if row is None:
                _echo("no protocol yet — run: legalresearch protocol generate " + args.project)
                return 2
            return _print_protocol(protocol_service.protocol_dict(row), "on record")
        if command == "markdown":
            row = protocol_service.current(session, project.id)
            if row is None:
                _echo("no protocol yet")
                return 2
            body = protocol_service.markdown(row)
            if args.output:
                Path(args.output).write_text(body, encoding="utf-8")
                _echo(f"wrote {args.output} ({len(body)} chars)")
            else:
                _echo(body)
            return 0
        if command == "history":
            for row in protocol_service.history(session, project.id, limit=args.limit):
                _echo(f"  {row['code']} v{row['version']} [{row['state']}] current={row['is_current']}"
                      f" missing={row['missing_fields']}")
            return 0
        if command == "edit":
            if not args.actor:
                _echo("--actor naming a human is required to edit a protocol")
                return 2
            try:
                changes = json.loads(args.fields or "{}")
            except json.JSONDecodeError as exc:
                _echo(f"--fields must be JSON: {exc}")
                return 2
            out = protocol_service.edit(session, project.id, args.code, changes=changes,
                                        actor=args.actor, actor_kind="USER", note=args.note or "")
            session.commit()
            return _print_protocol(out, "edited")
        if command in ("approve", "reject"):
            if not args.actor:
                _echo(f"--actor naming a human is required to {command} a protocol")
                return 2
            out = protocol_service.approve(session, project.id, args.code,
                                           approve=(command == "approve"),
                                           actor=args.actor, actor_kind="USER",
                                           note=args.note or "")
            session.commit()
            return _print_protocol(out, command + "d")
        _echo(f"unknown protocol command {command}")
        return 2
    finally:
        session.close()


def _print_protocol(row: dict, verb: str) -> int:
    _echo(f"# {row['code']} version {row['version']} — {verb}, state {row['state']}")
    _kv("title", row["title"])
    _kv("fields filled", f"{row['filled']} of {len(row['field_order'])}")
    _kv("needs a researcher", row["missing_fields"] or "nothing")
    for key in row["field_order"]:
        field = row["fields"].get(key) or {}
        first = (field.get("value") or field.get("why_empty") or "").strip().replace("\n", " ⏎ ")
        _echo(f"  {field.get('label', key)} [{field.get('state', '')}]: {first[:110]}")
    _echo(row["note"])
    if row["state"] == "PENDING":
        _echo("Nothing is approved. A researcher must run: legalresearch protocol approve "
              "<project> <code> --actor <name>")
    return 0


def cmd_jobs(args: argparse.Namespace) -> int:
    from legalresearch.scheduler import runner

    session = _open_session()
    try:
        project = _project_arg(session, args.project) if args.project else None
        command = args.jobs_command
        if command == "list":
            from sqlalchemy import select

            from legalresearch.db import models

            stmt = select(models.ScheduledJob).order_by(models.ScheduledJob.id)
            if project:
                stmt = stmt.where(models.ScheduledJob.project_id == project.id)
            rows = list(session.scalars(stmt).all())
            state = runner.timer_state()
            installed = "available" if state["library_installed"] else "not installed"
            _echo(f"# {len(rows)} job definition(s) — timer {installed}, "
                  f"switch {state['switch']}={str(state['switch_value']).lower()}")
            for row in rows:
                planned = runner._when(row.next_run_at or runner.next_run_at(row))
                cap = f"/{row.max_runs}" if row.max_runs else ""
                _echo(f"  {row.code} [{row.kind}] {'ON' if row.enabled else 'off'} "
                      f"{row.name[:48]:<48} next={planned or 'never'}")
                _echo(f"      runs={row.runs_count}{cap} last={row.last_status or 'NOT_RUN'} "
                      f"{(row.last_error or '')[:56]}")
            _echo("an enabled job still needs something to call it: the in-process timer "
                  "(LRP_ENABLE_SCHEDULER=true) or `legalresearch jobs run-due` in a scheduled task")
            return 0
        if command == "create":
            if not project:
                _echo("jobs create needs a project")
                return 2
            from legalresearch.db import models
            from legalresearch.services import projects as project_service

            try:
                payload = json.loads(args.payload or "{}")
            except json.JSONDecodeError as exc:
                _echo(f"--payload must be JSON: {exc}")
                return 2
            kind = (args.kind or "PIPELINE_RUN").upper()
            if kind not in runner.KIND_CONTRACT:
                _echo(f"unknown kind {kind}; pick one of {sorted(runner.KIND_CONTRACT)}")
                return 2
            row = models.ScheduledJob(
                project_id=project.id,
                code=project_service.next_code(session, models.ScheduledJob, project.id, "job"),
                name=(args.name or f"{kind.lower()}-{args.schedule}")[:160],
                kind=kind, schedule_type=args.schedule,
                interval_minutes=max(0, int(args.every or 0)),
                cron=(args.cron or "").strip(),
                run_at=runner.parse_time(args.at) if args.at else None,
                payload=payload, max_runs=args.max_runs,
                enabled=False, runs_count=0, history=[],
                created_by=args.actor or "cli",
                created_by_kind="USER" if args.actor else "SYSTEM")
            if row.schedule_type == "interval" and row.interval_minutes <= 0:
                _echo("an interval job needs --every MINUTES")
                return 2
            if row.schedule_type == "once" and row.run_at is None:
                _echo("a one-shot job needs --at as an ISO timestamp")
                return 2
            if row.schedule_type == "cron" and len((row.cron or "").split()) != 5:
                _echo("a cron job needs five fields, e.g. --cron '30 2 * * *'")
                return 2
            session.add(row)
            session.flush()
            project_service.audit(session, project.id, "cli.job_created", "scheduled_job", row.code,
                                  after={"kind": row.kind, "schedule": row.schedule_type},
                                  actor=row.created_by, actor_kind=row.created_by_kind)
            session.commit()
            _echo(f"{row.code} created (disabled) — would next run "
                  f"{runner._when(runner.next_run_at(row)) or 'never'}")
            _echo(runner.KIND_CONTRACT[kind]["never"])
            return 0
        if command in ("enable", "disable"):
            from legalresearch.db import models
            from legalresearch.services import projects as project_service

            row = session.get(models.ScheduledJob, int(args.job_id))
            if row is None:
                _echo(f"no scheduled job {args.job_id}")
                return 2
            if command == "enable" and not args.actor:
                _echo("--actor naming a human is required to enable a job; it then runs unattended")
                return 2
            if command == "enable":
                row.enabled = True
                row.next_run_at = runner.next_run_at(row)
                if row.next_run_at is None:
                    row.enabled = False
                    _echo("this job has no computable next run; fix its schedule first")
                    return 2
                message = f"{row.code} enabled, next {runner._when(row.next_run_at)}"
            else:
                row.enabled = False
                row.next_run_at = None
                message = f"{row.code} disabled"
            project_service.audit(session, row.project_id, f"cli.job_{command}ed", "scheduled_job",
                                  row.code, after={"enabled": bool(row.enabled)},
                                  actor=args.actor or "cli",
                                  actor_kind="USER" if args.actor else "SYSTEM")
            session.commit()
            _echo(message)
            if command == "enable":
                _echo("A timed run acts as a machine: it cannot approve a gate, verify a claim, "
                      "contact an editor, or pay.")
            return 0
        if command == "run-due":
            out = runner.run_due(session, project_id=project.id if project else None,
                                 respect_switch=not args.allow, limit=args.limit)
            session.commit()
            if out["status"] == "refused":
                _echo(out["reason"])
                return 2
            for record in out["ran"]:
                _echo(f"  {record['job']} {record['kind']} -> {record['status']} "
                      f"({record['detail'][:70]})")
            if not out["ran"]:
                _echo("nothing was due")
            _echo(out["guarantee"])
            return 0
        _echo(f"unknown jobs command {command}")
        return 2
    finally:
        session.close()


def cmd_migrate(args: argparse.Namespace) -> int:
    from legalresearch.db import migrations as mig

    engine = None
    plan = mig.plan(engine)
    if args.dry_run:
        result = mig.migrate(engine, apply=False)
        _echo(f"schema version {plan['current_version']} of {plan['head_version']} — nothing changed")
    else:
        result = mig.migrate(engine)
        _echo(f"schema version {result['before']['version']} → {result['after']['version']}")
    _kv("pending steps", ", ".join(p["name"] for p in plan["pending"]) or "none")
    # A dry run reports what it would do; saying "applied now" for steps that were never applied is
    # how an operator ends up believing their database is at head when it is at version 0.
    _kv("would apply" if args.dry_run else "applied now",
        ", ".join(f"{s['version']}:{s['name']}" for s in result["applied_steps"])
        or "nothing (already recorded)")
    repair = result.get("repair") or {}
    _kv("tables re-created", repair.get("tables_recreated") or "none")
    _kv("columns added", repair.get("columns", {}).get("columns_added") or "none")
    _kv("blocked", repair.get("columns", {}).get("blocked") or "none")
    _kv("ledger", ", ".join(f"{a['version']}:{a['name']}" for a in plan["applied"]) or "empty")
    if plan["modified_steps"]:
        _kv("edited steps", plan["modified_steps"])
        _echo("A step's text changed since it ran. Its effects are not re-derived; review the diff.")
    _echo(result["policy"])
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from legalresearch.db import migrations as mig
    from legalresearch.db.base import init_schema
    from legalresearch.orchestration import workflow as wf
    from legalresearch.services import pipeline_requests
    from legalresearch.services import projects as project_service

    if args.offline:
        os.environ["LRP_OFFLINE_MODE"] = "1"
    init_schema()
    mig.migrate()
    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        if not args.yes:
            _echo(f"This will queue and run the research pipeline for {project.code}.")
            _echo("Free providers only unless LRP_ALLOW_PAID_APIS is set and a paid budget exists.")
            _echo("Re-run with --yes to proceed.")
            return 2
        queue_id, run, attempt = pipeline_requests.enqueue_request(
            session, project, kind="pipeline", run_name=args.run_name or wf.WORKFLOW_NAME,
            only=args.only or "", max_steps=args.max_steps, halt_on_block=False,
            actor=args.actor or "cli")
        project_service.audit(session, project.id, "cli.pipeline_queued", "workflow_runs", run.id,
                              after={"queue_id": queue_id, "attempt": attempt,
                                     "only": (args.only or "").strip()},
                              actor=args.actor or "cli", actor_kind="SYSTEM")
        session.commit()
        _kv("queue row", f"#{queue_id} (attempt {attempt or 'already queued'})")
        _kv("run", f"#{run.id} {run.name}")
        state = _drain_until_settled(queue_id, float(args.wait))
        return _report_settled(queue_id, run.id, state)
    finally:
        session.close()


def cmd_resume(args: argparse.Namespace) -> int:
    from legalresearch.db import migrations as mig
    from legalresearch.db.base import init_schema
    from legalresearch.orchestration import workflow as wf
    from legalresearch.services import pipeline_requests
    from legalresearch.services import projects as project_service

    init_schema()
    mig.migrate()
    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        queue_id, run, attempt = pipeline_requests.enqueue_request(
            session, project, kind="resume", run_name=args.run_name or wf.WORKFLOW_NAME,
            max_steps=200, halt_on_block=False, actor=args.actor or "cli")
        project_service.audit(session, project.id, "cli.pipeline_resume_queued",
                              "workflow_runs", run.id,
                              after={"queue_id": queue_id, "attempt": attempt},
                              actor=args.actor or "cli", actor_kind="SYSTEM")
        session.commit()
        _kv("queue row", f"#{queue_id} (attempt {attempt or 'already queued'})")
        _kv("run", f"#{run.id} {run.name}")
        state = _drain_until_settled(queue_id, float(args.wait))
        return _report_settled(queue_id, run.id, state)
    finally:
        session.close()


def cmd_pipeline(args: argparse.Namespace) -> int:
    from legalresearch.orchestration.workflow import build_workflow, gates_in_workflow, workflow_overview

    session = _open_session()
    try:
        project = _project_arg(session, args.project) if args.project else None
        steps = build_workflow()
        overview = workflow_overview(steps)
        recorded = {}
        if project is not None:
            from legalresearch.orchestration.workflow import recorded_states

            recorded = recorded_states(session, project.id)
        for row in overview:
            state = recorded.get(row["code"], {})
            _echo(f"  {row['code']:<20} {state.get('status', 'PLANNED'):<16} "
                  f"{row['kind']:<15} {row['name'][:52]:<54} "
                  f"{str(state.get('headline', ''))[:90]}")
        if args.gates:
            _echo("\napproval gates in this workflow:")
            for gate in gates_in_workflow(steps):
                _echo(f"  {gate['code']:<20} {gate.get('gate', '')} — {gate.get('name', '')}")
                _echo(f"  {'':<20} {gate.get('blocks_note', '')}")
        return 0
    finally:
        session.close()


def cmd_ledger(args: argparse.Namespace) -> int:
    from legalresearch.evidence import ledger

    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        rows = ledger.ledger_rows(session, project.id)
        if not rows:
            _echo("the ledger is empty: no claims with evidence have been recorded")
            return 0
        for row in rows[: args.limit]:
            _echo(f"  {row.get('claim_code')} [{row.get('importance')}/{row.get('verification_status')}] "
                  f"{str(row.get('claim_text'))[:90]}")
            _echo(f"      source={row.get('source_code') or '-'} locator={row.get('locator') or '-'} "
                  f"provenance={row.get('provenance') or '-'}")
        _echo(f"\n{len(rows)} row(s). Nothing here is verified unless a named person recorded it.")
        return 0
    finally:
        session.close()


def cmd_approvals(args: argparse.Namespace) -> int:
    from legalresearch.services import projects as project_service

    session = _open_session()
    try:
        project = _project_arg(session, args.project) if args.project else None
        if args.approvals_command == "list":
            rows = project_service.pending_approvals(session, project.id if project else None)
            if not rows:
                _echo("nothing is waiting on an approval")
                return 0
            for approval in rows:
                _echo(f"  #{approval.id} {approval.gate} [{approval.state}] — {approval.title[:80]}")
            return 0
        if args.approvals_command == "show":
            from legalresearch.db import models

            row = session.get(models.ApprovalRecord, args.approval_id)
            if row is None:
                _echo(f"no approval {args.approval_id}")
                return 2
            _echo(json.dumps({column.name: getattr(row, column.name, None)
                              for column in models.ApprovalRecord.__table__.columns},
                            indent=2, default=str))
            return 0
        # approve / reject
        if not args.actor:
            _echo("--actor naming a human is required to decide an approval gate")
            return 2
        approval = project_service.decide_approval(
            session, args.approval_id,
            approve=(args.approvals_command == "approve"),
            decided_by=args.actor, note=args.note or "", actor_kind="USER")
        session.commit()
        _echo(f"approval {args.approval_id} recorded as {approval.state} by {args.actor}")
        _echo("The platform has not performed the gated action. It only lifted the block; "
              "submission, editor contact and payment stay manual.")
        return 0
    finally:
        session.close()


def cmd_seed(args: argparse.Namespace) -> int:
    from legalresearch.samples.seed import seed

    result = seed(force=args.force, dry_run=args.dry_run)
    _echo("\nSample data is synthetic and unverified. It is not legal authority and must not "
          "be cited in a manuscript.")
    return 0 if result.get("status") in (None, "ok", "dry-run", "created", "updated") else 1


def cmd_export(args: argparse.Namespace) -> int:
    from legalresearch.manuscript import export as ms_export

    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        out_dir = Path(args.dir or (get_settings().export_dir / project.code))
        bundle = ms_export.export_bundle(session, project.id, out_dir, style=args.style or "OSCOLA")
        _echo(f"exported to {bundle['directory']}")
        for name in sorted(bundle["files"]):
            _kv("file", name)
        for warning in bundle.get("warnings") or []:
            _echo(f"  warning: {warning}")
        return 0
    finally:
        session.close()


def cmd_costs(args: argparse.Namespace) -> int:
    from legalresearch.cost.ledger import CostController

    session = _open_session()
    try:
        project = _project_arg(session, args.project)
        controller = CostController(session, project.id)
        summary = controller.summary().as_dict()
        _echo(json.dumps(summary, indent=2, default=str))
        if args.history:
            _echo("\nrecent cost entries:")
            for row in controller.history(args.history):
                _echo("  " + json.dumps(row, default=str)[:200])
            _echo("\nrecent api calls:")
            for row in controller.api_history(args.history):
                _echo("  " + json.dumps(row, default=str)[:200])
        if args.manual is not None:
            if not args.actor:
                _echo("--actor and --item are required with --manual")
                return 2
            entry = controller.record_manual_cost(item=args.item or "manual cost",
                                                 amount_inr=args.manual,
                                                 purpose=args.note or "",
                                                 approved_by=args.actor)
            session.commit()
            _echo(f"recorded a human-declared cost of INR {args.manual:.2f} "
                  f"(entry {getattr(entry, 'id', '?')}); no payment was made by this platform")
        return 0
    finally:
        session.close()


def cmd_serve(args: argparse.Namespace) -> int:
    settings = get_settings()
    from legalresearch.ops import logsetup

    logsetup.configure_logging(settings)
    if args.target in ("api", "web"):
        from legalresearch.config import BindRefused, effective_bind

        try:
            args.host = effective_bind(args.host, settings)
        except BindRefused as exc:
            _echo(str(exc))
            _echo("Exposing the API with no key would make every gate and record reachable.")
            return 2
        if str(args.host) not in {"127.0.0.1", "localhost", "::1"}:
            _echo(f"warning: binding {args.host} with an API key configured")
    if args.target in ("api", "web"):
        if args.target == "web":
            dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
            if not (dist / "index.html").is_file():
                _echo("no built web client found at frontend/dist/index.html")
                _echo("build it once:  cd frontend && npm install && npm run build")
                _echo("or run the dev server with hot reload:  cd frontend && npm run dev")
                return 1
            os.environ["LRP_WEB_DIR"] = str(dist)
            from legalresearch.config import reload_settings

            settings = reload_settings()
        _echo(f"API on http://{args.host}:{args.port}/api/v1 — docs at /api/v1/docs")
        if str(getattr(settings, "web_dir", "") or "").strip():
            _echo(f"web client on http://{args.host}:{args.port}/ (served from {settings.web_dir})")
        else:
            _echo("web client: not served by this process. Set LRP_WEB_DIR=frontend/dist, or use "
                  "`npm --prefix frontend run dev`, which proxies /api here.")
        _echo(f"database: {settings.database_url}")
        _kv("offline mode", settings.offline_mode)
        _kv("paid APIs", settings.allow_paid_apis)
        try:
            import uvicorn
        except ImportError:
            _echo("uvicorn is not installed")
            return 1
        uvicorn.run("legalresearch.api.app:app", host=args.host, port=args.port,
                    reload=args.reload, log_config=None)
        return 0
    _echo(f"dashboard on http://{args.host}:{args.port}")
    app = Path(__file__).resolve().parent / "ui" / "app.py"
    if not app.exists():
        _echo(f"missing {app}")
        return 1
    try:
        import streamlit  # noqa: F401
    except ImportError:
        _echo("the legacy Streamlit dashboard is deprecated and not installed by default.")
        _echo("use the React workbench (legalresearch serve web), or install the legacy extra:")
        _echo("  pip install .[legacy-ui]")
        return 1
    env = dict(os.environ)
    env.setdefault("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    return subprocess.call([
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.port", str(args.port), "--server.address", args.host,
        *(["--server.headless", "true"] if args.headless else [])], env=env)


def cmd_worker(args: argparse.Namespace) -> int:
    """Run the one queue worker. A second invocation contends on the same rows safely."""
    from legalresearch.db import migrations as mig
    from legalresearch.db.base import init_schema
    from legalresearch.ops import logsetup
    from legalresearch.orchestration import flow_runner

    settings = get_settings()
    settings.ensure_dirs()
    logsetup.configure_logging(settings)
    init_schema()
    mig.migrate()
    _echo(f"{APP_NAME} queue worker — polling every {float(args.poll):g}s; Ctrl-C to stop")
    _kv("database", settings.database_url)
    _kv("offline mode", settings.offline_mode)
    flow_runner.run_worker_loop(poll_seconds=max(0.05, float(args.poll)))
    _echo("worker stopped")
    return 0


def cmd_workflow(args: argparse.Namespace) -> int:
    from legalresearch.orchestration.workflow import build_workflow, gates_in_workflow

    steps = build_workflow()
    _echo(f"{len(steps)} steps, {len(gates_in_workflow(steps))} approval gates")
    for gate in gates_in_workflow(steps):
        _echo(f"  {gate['code']:<20} {gate.get('gate', '')}")
    return 0


# --------------------------------------------------------------------- parser


def cmd_ops(args: argparse.Namespace) -> int:
    from legalresearch.ops import backup as backup_ops
    from legalresearch.ops import diagnostics as diag_ops
    from legalresearch.ops import export_project as bundle_ops
    from legalresearch.ops import logsetup
    from legalresearch.ops import recovery as recovery_ops
    from legalresearch.ops import storage as storage_ops

    settings = get_settings()
    logsetup.configure_logging(settings)
    action = args.action

    if action == "diagnose":
        session = _open_session()
        try:
            if args.preview:
                preview = diag_ops.preview_report(session, settings)
                if args.json:
                    _echo(json.dumps(preview, indent=2, default=str))
                    return 0
                _kv("preview sha256", preview["preview_sha256"])
                _kv("report format", f"{preview['report_format']} · schema {preview['schema_version']}")
                _kv("health", (preview.get("health") or {}).get("status"))
                _kv("sections", ", ".join(preview["sections"]))
                _kv("evidence", ", ".join(preview["evidence"].get("labels") or []))
                _kv("excludes", "; ".join(preview["excludes"]))
                _kv("writes file", "no")
                _echo("")
                _echo("  confirm export with: ops diagnose --export --confirm-sha256 "
                      + preview["preview_sha256"])
                return 0
            token = str(getattr(args, "confirm_sha256", "") or "").strip()
            if args.export:
                expected = diag_ops.preview_fingerprint()
                if not token or token != expected:
                    _echo("export refused: preview required. Run `ops diagnose --preview` and "
                          "pass --confirm-sha256 <preview_sha256>.")
                    _echo(f"  preview sha256: {expected}")
                    return 2
            report = diag_ops.collect(session, settings)
            if args.export:
                written = diag_ops.export_report(session, settings, preview_sha256=token,
                                                 require_preview=True)
                _kv("report", written["path"])
                _kv("sha256", written["sha256"])
                _kv("integrity", written["integrity"].get("payload_sha256"))
            if args.json:
                _echo(json.dumps(report, indent=2, default=str))
                return 0
            _kv("application", f"{report['app']['name']} {report['app']['version']}")
            _kv("database", ("reachable" if report["database"].get("reachable") else "DOWN")
                + f" · {report['database'].get('bytes', 0)} bytes · FTS "
                + ("yes" if report["database"].get("fts") else "no (LIKE fallback)"))
            _kv("model", f"{report['model'].get('status')} "
                         f"({report['model'].get('configured_model') or 'none'})")
            _kv("schema", f"version {report['schema'].get('current_version')} of "
                          f"{report['schema'].get('head_version')}; up to date="
                          f"{report['schema'].get('up_to_date')}")
            _kv("runs", f"active={report['runs'].get('active')} failed={report['runs'].get('failed')}")
            _kv("approvals pending", (report.get("approvals") or {}).get("pending"))
            _kv("backups", f"{(report.get('backups') or {}).get('count')} · newest age "
                           f"{(report.get('backups') or {}).get('age_hours')} h")
            _kv("disk free", f"{(report.get('storage') or {}).get('disk', {}).get('free_gb')} GB")
            _kv("spent", f"INR {(report.get('spend') or {}).get('spent_inr')}")
            _echo("")
            if not report["alerts"]:
                _echo("  no alerts")
            for alert in report["alerts"]:
                _echo(f"  [{alert['level']}] {alert['message']}")
                _echo(f"         fix: {alert['fix']}")
            return 0
        finally:
            session.close()

    if action == "storage":
        info = storage_ops.scan(settings)
        _kv("total", f"{info['total_mb']} MB")
        _kv("database", f"{info['database']['mb']} MB")
        for name in ("uploads", "documents", "exports", "cache", "backups", "logs"):
            row = info["directories"][name]
            _kv(name, f"{row['mb']} MB · {row['files']} files")
        _kv("disk free", f"{info['disk']['free_gb']} GB")
        _kv("largest", info["largest_files"][0]["path"] if info["largest_files"] else "none")
        _echo("")
        _echo("  never removed automatically: " + "; ".join(info["never_removed_automatically"]))
        return 0

    if action == "backup":
        sub = args.backup_action
        if sub == "list":
            status = backup_ops.backup_status(settings)
            _kv("directory", status["backup_dir"])
            _kv("retention", status["retention"])
            for row in status["backups"]:
                _kv(str(row.get("name")), f"{row.get('created_at')} · "
                                          f"{(row.get('database') or {}).get('bytes', 0)} bytes")
            if not status["backups"]:
                _echo("  no backups yet")
            return 0
        if sub == "create":
            result = backup_ops.create_backup(
                settings, label=args.label,
                include_uploads=False if args.no_uploads else None)
            _kv("created", result["backup"]["name"])
            _kv("database bytes", result["backup"]["database"]["bytes"])
            _kv("sha256", result["backup"]["database"]["sha256"])
            _kv("tables", len(result["backup"].get("tables") or {}))
            _kv("pruned", ", ".join(result.get("pruned") or []) or "none")
            return 0
        if sub == "verify":
            result = backup_ops.verify_backup(args.name, settings)
            _echo(json.dumps(result, indent=2, default=str))
            return 0 if result.get("ok") else 1
        if sub == "restore":
            session = _open_session()
            try:
                result = backup_ops.restore_backup(
                    args.name, settings, confirm=args.confirm,
                    restore_uploads=args.restore_uploads)
                from legalresearch.services import projects as project_service
                project_service.audit(session, None, "cli.backup_restored", "backup", args.name,
                                      after={"safety_backup": result.get("safety_backup")},
                                      actor=args.actor or "cli", actor_kind="USER")
                session.commit()
                _kv("restored", result["from"])
                _kv("safety backup", result["safety_backup"])
                _kv("restart", "required")
                return 0
            finally:
                session.close()
        if sub == "prune":
            removed = backup_ops.prune_backups(settings, keep=args.keep)
            _kv("removed", ", ".join(removed) or "none")
            return 0

    if action == "integrity":
        result = storage_ops.integrity_check(settings)
        _echo(json.dumps(result, indent=2, default=str))
        return 0 if result.get("ok") else 1

    if action == "cleanup":
        result = storage_ops.cleanup_caches(
            settings, dry_run=not args.yes, confirm=args.confirm,
            older_than_days=args.days, max_mb=args.max_mb)
        _echo(json.dumps(result, indent=2, default=str))
        return 0

    if action == "recovery":
        session = _open_session()
        try:
            if args.reconcile:
                result = recovery_ops.reconcile_stale_runs(
                    session, settings, confirm=args.confirm, dry_run=args.dry_run,
                    stale_minutes=args.stale_minutes)
                if not args.dry_run:
                    session.commit()
            else:
                result = recovery_ops.report(session, settings,
                                             stale_minutes=args.stale_minutes)
            _echo(json.dumps(result, indent=2, default=str))
            return 0
        finally:
            session.close()

    if action == "project-export":
        session = _open_session()
        try:
            project = _project_arg(session, args.project)
            result = bundle_ops.export_project(
                session, project, settings, include_uploads=args.uploads, label=args.label)
            from legalresearch.services import projects as project_service
            project_service.audit(session, project.id, "cli.project_exported", "research_project",
                                  project.code, after={"bundle": result["name"]},
                                  actor=args.actor or "cli", actor_kind="USER")
            session.commit()
            _kv("bundle", result["path"])
            _kv("files", result["files"])
            _kv("uploads", (result["uploads"] or {}).get("included"))
            return 0
        finally:
            session.close()

    if action == "project-import":
        session = _open_session()
        try:
            path = Path(args.bundle).resolve()
            result = bundle_ops.import_project(
                session, path, settings, actor=args.actor, confirm=args.confirm)
            session.commit()
            _kv("new project", f"{result['code']} (id {result['project_id']})")
            for table, count in sorted(result["tables"].items()):
                _kv(table, count)
            _kv("paid API approval", "reset — grant it again on this workstation")
            return 0
        finally:
            session.close()

    raise SystemExit(f"unknown ops action {action!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="legalresearch", description=f"{APP_NAME} — low-budget legal research automation")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create directories, tables and full-text indexes")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("projects", help="list or create research projects")
    p.add_argument("projects_command", choices=["list", "create"], nargs="?", default="list")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--code")
    p.add_argument("--title")
    p.add_argument("--problem")
    p.add_argument("--jurisdiction", default="India")
    p.add_argument("--comparators", default="")
    p.add_argument("--keywords", default="")
    p.add_argument("--budget", type=float, default=200.0)
    p.add_argument("--sample", action="store_true", help="mark the project as sample data")
    p.set_defaults(func=cmd_projects)

    p = sub.add_parser("seed", help="load the clearly-labelled §11 sample project")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("status", help="one project's state, counts and spend")
    p.add_argument("project")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("run", help="plan and execute the research workflow")
    p.add_argument("project")
    p.add_argument("--max-steps", type=int, default=200)
    p.add_argument("--only", default="", help="run a single step code")
    p.add_argument("--run-name", default="")
    p.add_argument("--actor", default="cli")
    p.add_argument("--offline", action="store_true", help="force LRP_OFFLINE_MODE for this call")
    p.add_argument("--yes", action="store_true", help="confirm the run")
    p.add_argument("--wait", type=float, default=3600.0,
                   help="seconds to keep executing queued work in this process; 0 waits forever")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("resume", help="continue a checkpointed run")
    p.add_argument("project")
    p.add_argument("--run-name", default="")
    p.add_argument("--actor", default="cli")
    p.add_argument("--wait", type=float, default=3600.0,
                   help="seconds to keep executing queued work in this process; 0 waits forever")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("pipeline", help="show the workflow and its recorded step states")
    p.add_argument("project", nargs="?")
    p.add_argument("--gates", action="store_true")
    p.set_defaults(func=cmd_pipeline)

    p = sub.add_parser("ledger", help="print the claim/evidence ledger")
    p.add_argument("project")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(func=cmd_ledger)

    p = sub.add_parser("approvals", help="list, show or decide an approval gate")
    p.add_argument("approvals_command", choices=["list", "show", "approve", "reject"])
    p.add_argument("--project")
    p.add_argument("--approval-id", type=int, dest="approval_id")
    p.add_argument("--actor", default="", help="named human; required to decide")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_approvals)

    p = sub.add_parser("export", help="write manuscript and data exports")
    p.add_argument("project")
    p.add_argument("--dir", default="")
    p.add_argument("--style", default="OSCOLA")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("costs", help="budget summary, history, or a human-declared cost")
    p.add_argument("project")
    p.add_argument("--history", type=int, default=0)
    p.add_argument("--manual", type=float, default=None)
    p.add_argument("--item", default="")
    p.add_argument("--note", default="")
    p.add_argument("--actor", default="")
    p.set_defaults(func=cmd_costs)

    p = sub.add_parser("workflow", help="print the workflow definition and its gates")
    p.set_defaults(func=cmd_workflow)

    p = sub.add_parser("topics", help="candidate research topics, scored from this project's rows")
    p.add_argument("project")
    p.add_argument("topics_command", choices=["generate", "list", "show", "decide", "promote"],
                   nargs="?", default="list")
    p.add_argument("code", nargs="?", default="")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--actor", default="")
    p.add_argument("--note", default="")
    p.add_argument("--reject", action="store_true", help="with decide: reject instead of approve")
    p.set_defaults(func=cmd_topics)

    p = sub.add_parser("protocol", help="the research protocol: generate, edit, approve, print")
    p.add_argument("project")
    p.add_argument("protocol_command",
                   choices=["generate", "show", "markdown", "history", "edit", "approve", "reject"],
                   nargs="?", default="show")
    p.add_argument("code", nargs="?", default="current")
    p.add_argument("--actor", default="")
    p.add_argument("--note", default="")
    p.add_argument("--fields", default="", help="JSON object of field key → new text (edit)")
    p.add_argument("--output", default="", help="write the markdown to this file instead of stdout")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_protocol)

    p = sub.add_parser("jobs", help="timed job definitions: list, create, enable, run-due")
    p.add_argument("jobs_command", choices=["list", "create", "enable", "disable", "run-due"])
    p.add_argument("project", nargs="?", default="")
    p.add_argument("--job-id", type=int, default=0)
    p.add_argument("--name", default="")
    p.add_argument("--kind", default="PIPELINE_RUN")
    p.add_argument("--schedule", default="interval", choices=["interval", "cron", "once"])
    p.add_argument("--every", type=int, default=0, help="minutes between runs (interval jobs)")
    p.add_argument("--cron", default="", help="five fields, e.g. '30 2 * * *'")
    p.add_argument("--at", default="", help="ISO timestamp for a one-shot job")
    p.add_argument("--payload", default="{}", help='JSON, e.g. {"only": "S07-discovery"}')
    p.add_argument("--max-runs", type=int, default=None)
    p.add_argument("--actor", default="")
    p.add_argument("--allow", action="store_true",
                   help="with run-due: ignore LRP_ENABLE_SCHEDULER because you scheduled this run")
    p.add_argument("--limit", type=int, default=10)
    p.set_defaults(func=cmd_jobs)

    p = sub.add_parser("ops", help="backups, diagnostics, storage, recovery and project bundles")
    p.add_argument("action", choices=["diagnose", "storage", "backup", "integrity", "cleanup",
                                      "recovery", "project-export", "project-import"])
    p.add_argument("--json", action="store_true", help="diagnose: print the full report")
    p.add_argument("--preview", action="store_true",
                   help="diagnose: print the export preview and preview_sha256 without writing")
    p.add_argument("--export", action="store_true",
                   help="diagnose: write a report file (needs --confirm-sha256 from --preview)")
    p.add_argument("--confirm-sha256", default="", dest="confirm_sha256",
                   help="diagnose: preview_sha256 confirmed by the operator before export")
    p.add_argument("--backup-action", choices=["list", "create", "verify", "restore", "prune"],
                   default="list")
    p.add_argument("--name", default="", help="backup name for verify/restore")
    p.add_argument("--label", default="manual")
    p.add_argument("--no-uploads", action="store_true", help="backup/export without uploaded files")
    p.add_argument("--uploads", action="store_true", help="project-export: include uploaded files")
    p.add_argument("--restore-uploads", action="store_true")
    p.add_argument("--keep", type=int, default=10)
    p.add_argument("--actor", default="")
    p.add_argument("--confirm", default="")
    p.add_argument("--yes", action="store_true", help="cleanup: actually remove (CLEAN CACHE)")
    p.add_argument("--days", type=int, default=None, dest="days")
    p.add_argument("--max-mb", type=int, default=None, dest="max_mb")
    p.add_argument("--stale-minutes", type=int, default=30, dest="stale_minutes")
    p.add_argument("--reconcile", action="store_true", help="recovery: mark stale runs FAILED")
    p.add_argument("--dry-run", action="store_true", help="recovery: report only")
    p.add_argument("--project", default="", help="project code for export")
    p.add_argument("--bundle", default="", help="bundle directory for import")
    p.set_defaults(func=cmd_ops)

    p = sub.add_parser("migrate", help="show or apply the additive schema ledger")
    p.add_argument("--dry-run", action="store_true", help="report what would be applied, change nothing")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("serve", help="launch the API, the API plus the built web client, or the legacy dashboard")
    p.add_argument("target", choices=["api", "web", "ui"])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--reload", action="store_true")
    p.add_argument("--headless", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("worker", help="run the durable queue worker (claims and executes queued work)")
    p.add_argument("--poll", type=float, default=0.5, help="seconds between empty-queue polls")
    p.set_defaults(func=cmd_worker)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    # Reports carry em dashes and rupee signs. On the default Windows code page those become
    # replacement characters the moment output is redirected to a file, and the logs a
    # researcher keeps are unreadable, so the streams are asked for UTF-8 explicitly.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "port", 0) == 0:
        # 8030 is what the Vite dev proxy and the installer both point at for the API, so the
        # default has to match or the dashboard silently talks to nothing.
        args.port = 8501 if getattr(args, "target", "") == "ui" else 8030
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        _echo("interrupted")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
