"""Generic pipeline engine: dependencies, retries, checkpoints, gates, budget stops.

The engine owns *control flow* only. Every unit of work is a `Step` with a handler name
resolved through `HANDLERS`, so orchestration never imports analysis code directly and a
step can be swapped, skipped or re-run without touching this file.

Three kinds of work are tracked separately, as required:
  * DETERMINISTIC  — pure computation over local data; always allowed to run.
  * EXTERNAL_FETCH — network I/O; routed through the cost controller and HTTP gateway.
  * LLM_ANALYTICAL — model inference; falls back to a deterministic path when no model.
  * HUMAN_APPROVAL — cannot be completed by code; parks in WAITING_APPROVAL.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import random
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch import deadline as step_deadline
from legalresearch.cancellation import RequestCancelled, checkpoint as cancellation_checkpoint
from legalresearch.config import Settings, get_settings
from legalresearch.cost.ledger import CostController
from legalresearch.db import models
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, CostClass, StageId, TaskKind, TaskStatus,
)
from legalresearch.domain.timeutils import utc_now
from legalresearch.failures import classify_failure
from legalresearch.services.projects import audit, is_approved, request_approval

log = logging.getLogger(__name__)

Handler = Callable[["StepContext"], dict]
HANDLERS: dict[str, Handler] = {}

_PROJECT_LOCKS: dict[int, threading.RLock] = {}
_PROJECT_LOCKS_GUARD = threading.Lock()


def project_lock(project_id: int) -> threading.RLock:
    """Serialize planning and execution per project inside this process.

    The API can run a directed-flow chunk while the queue worker wakes an approved step;
    both touch the same shared ``research_tasks`` rows. Without one lock, the second
    planner sees a live step as RUNNING and resets it to PENDING as if its process had died,
    and the handler runs twice. The lock is re-entrant so nested engine calls are safe.
    """
    with _PROJECT_LOCKS_GUARD:
        lock = _PROJECT_LOCKS.get(project_id)
        if lock is None:
            lock = threading.RLock()
            _PROJECT_LOCKS[project_id] = lock
        return lock


def _serialized(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with project_lock(self.project_id):
            return method(self, *args, **kwargs)
    return wrapper


def register_handler(name: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn
    return deco


def handler_for(name: str) -> Handler | None:
    return HANDLERS.get(name)


@dataclass
class Step:
    code: str
    name: str
    stage: StageId
    kind: TaskKind = TaskKind.DETERMINISTIC
    handler: str = ""
    agent: str = ""
    provider: str = ""
    cost_class: CostClass = CostClass.FREE
    estimated_cost_inr: float = 0.0
    depends_on: tuple[str, ...] = ()
    requires_approval: bool = False
    approval_gate: ApprovalGate | None = None
    max_attempts: int = 3
    #: A handler that overruns this deadline is failed and retried under the task's budget.
    #: The check runs after the call: a Python thread cannot be pre-empted mid-handler.
    timeout_seconds: int = 600
    resumable: bool = True
    payload: dict = field(default_factory=dict)
    optional: bool = False
    description: str = ""

    def idempotency_key(self, payload: dict | None = None) -> str:
        blob = json.dumps({"code": self.code, "payload": payload or self.payload},
                          sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]


@dataclass
class StepContext:
    engine: "Orchestrator"
    task: models.ResearchTask
    step: Step

    @property
    def session(self) -> Session:
        return self.engine.session

    @property
    def project(self) -> models.ResearchProject:
        return self.engine.project

    @property
    def settings(self) -> Settings:
        return self.engine.settings

    @property
    def payload(self) -> dict:
        return dict(self.task.input_payload or {})

    def done_already(self, key: str) -> bool:
        return bool((self.task.checkpoint or {}).get("done", {}).get(key))

    def effect_key(self, name: str = "") -> str:
        """Reconciliation key for a handler that writes externally or persists an effect.

        It combines the task's own idempotency key with the caller-chosen effect name so a
        repeated delivery of the same task produces the same key at the effect boundary.
        """
        base = self.task.idempotency_key or self.step.idempotency_key(self.payload)
        return f"{base}:{name or self.step.code}"[:120]

    def mark_done(self, key: str) -> None:
        cp = dict(self.task.checkpoint or {})
        done = dict(cp.get("done", {}))
        done[key] = utc_now().isoformat()
        cp["done"] = done
        self.task.checkpoint = cp
        flag_modified(self.task, "checkpoint")
        self.session.flush()

    def checkpoint(self, payload: dict, scope: str = "") -> None:
        """Append a versioned progress snapshot (survives a crash mid-step)."""
        self.engine.save_checkpoint(
            scope or self.step.code, self.task.code, payload, task_id=self.task.id)

    def load_checkpoint(self, scope: str = "") -> dict:
        return self.engine.load_checkpoint(scope or self.step.code, self.task.code)

    def note(self, text: str) -> None:
        self.engine.notes.append(f"[{self.step.code}] {text}")
        log.info("step %s: %s", self.step.code, text)

    def record_llm(self, result, purpose: str) -> dict:
        """Standard annotation for model-derived output: provenance + fallback state.

        ``origin`` is the field the dashboard and the step payload both need: it separates a
        sentence a model wrote from one this program derived from stored rows. Guessing that from
        ``fallback_used`` alone is wrong in both directions — a cached model answer is still a
        model answer, and a skipped step used no model at all.

        ``provenance`` carries the content digests of the instructions that produced the text
        (LRAI-PRD-006/ENG-006): which prompt library and which prompt, the query and screening
        recipes, the rubric and the gate catalogue in force. They are digests of the code that ran,
        not release tags, so a reviewer can tell whether two records were produced by the same
        instructions — and a record written before stamping existed reads ``untracked``.
        """
        from legalresearch.services import versions

        compact = versions.compact()
        return {
            "generated_by": self.step.agent or "pipeline",
            "step": self.step.code,
            "model_backend": getattr(result, "backend", "none"),
            "model": getattr(result, "model", ""),
            "model_status": getattr(result, "status", ""),
            "fallback_used": bool(getattr(result, "fallback_used", True)),
            "fallback_reason": getattr(result, "fallback_reason", ""),
            "origin": getattr(result, "origin", "DETERMINISTIC"),
            "latency_ms": int(getattr(result, "latency_ms", 0) or 0),
            "input_tokens": int(getattr(result, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(result, "output_tokens", 0) or 0),
            "model_profile": getattr(result, "model_profile", "") or "",
            "provenance": {
                "app_version": compact["app_version"],
                "purpose": purpose or "",
                "prompt_version": versions.prompt_version(purpose) if purpose else versions.UNTRACKED,
                "prompt_library_version": compact["prompt_library"],
                "query_templates": compact["query_templates"],
                "screening_rules": compact["screening_rules"],
                "model_profiles": compact["model_profiles"],
                "rubric": compact["rubric"],
                "thresholds": compact["thresholds"],
                "gate_policy": compact["gate_policy"],
                "providers": compact["providers"],
            },
            "machine_generated": True,
            "requires_human_review": True,
        }


def flag_modified(obj: Any, attr: str) -> None:
    from sqlalchemy.orm.attributes import flag_modified as _fm

    _fm(obj, attr)


class StepHalt(Exception):
    """Raised by a handler to stop the run without marking the step FAILED."""

    def __init__(self, reason: str, status: TaskStatus = TaskStatus.BLOCKED,
                 detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.detail = detail


class ApprovalRequired(StepHalt):
    def __init__(self, gate: ApprovalGate | str, reason: str = "", approval_id: int | None = None):
        super().__init__(reason or f"approval gate {gate} is not satisfied",
                         TaskStatus.WAITING_APPROVAL)
        self.gate = gate
        self.approval_id = approval_id


class BudgetHalt(StepHalt):
    def __init__(self, reason: str):
        super().__init__(reason, TaskStatus.BUDGET_HALTED)


# --------------------------------------------------------------------- engine


class Orchestrator:
    def __init__(self, session: Session, project_id: int, steps: list[Step],
                 *, run_name: str = "pipeline", settings: Settings | None = None,
                 max_steps: int = 60, halt_on_block: bool = True,
                 actor: str = "orchestrator", commit_steps: bool = True,
                 dependency_check: Callable[[Step, Any], bool] | None = None):
        self.session = session
        self.project_id = project_id
        self.steps = steps
        self.by_code = {s.code: s for s in steps}
        self.run_name = run_name
        self.settings = settings or get_settings()
        self.max_steps = max_steps
        self.halt_on_block = halt_on_block
        self.actor = actor
        #: A step outcome is only a checkpoint if it survives the process. `False` keeps the
        #: engine flush-only, which is what a caller running a trial pass inside its own
        #: transaction wants.
        self.commit_steps = commit_steps
        #: A caller that needs a stricter dependency rule than "my dependency reached a settled
        #: state" supplies it here. ``None`` keeps the engine's own meaning, which is what every
        #: existing workflow relies on: a manifest asks for a *validated* output and a settled human
        #: gate, and that judgement belongs to the layer that can read artifacts and approvals.
        self.dependency_check = dependency_check
        self.notes: list[str] = []
        self.project = session.get(models.ResearchProject, project_id)
        if self.project is None:  # pragma: no cover - guarded by callers
            raise ValueError(f"project {project_id} not found")
        self.tasks_by_code: dict[str, models.ResearchTask] = {}
        self.run_row = session.scalars(
            select(models.WorkflowRun)
            .where(models.WorkflowRun.project_id == project_id,
                   models.WorkflowRun.name == run_name)
            .order_by(models.WorkflowRun.id.desc())
        ).first()

    # ------------------------------------------------------------------ plan

    @_serialized
    def plan(self, *, reset_failed: bool = True,
             release_approved: bool = False) -> models.WorkflowRun:
        """Create or refresh the task rows for this step list.

        ``release_approved`` is for the directed flow only. A human gate, once decided, must let
        its own bookkeeping step run: without this, ``A01-thesis`` never copies the decision onto
        the thesis row and ``S36-package`` (which depends on ``A04``) can never start. Releasing
        is safe by construction — it only moves a ``WAITING_APPROVAL`` task back to ``PENDING``
        when an APPROVED record for that task's gate already exists — and it is opt-in, so the
        pipeline's documented "a parked step stays parked" contract is unchanged for every other
        caller.
        """
        run = self.session.scalars(
            select(models.WorkflowRun)
            .where(models.WorkflowRun.project_id == self.project_id,
                   models.WorkflowRun.name == self.run_name)
            .order_by(models.WorkflowRun.id.desc())
        ).first()
        fresh_run = run is None
        if run is None:
            run = models.WorkflowRun(project_id=self.project_id, name=self.run_name,
                                     status=TaskStatus.PENDING, completed_stages=[],
                                     state={}, summary={})
            self.session.add(run)
            self.session.flush()
        self.run_row = run
        # A run name that did not exist before is the operator asking for another go, which is the
        # only way a step that used up its attempt budget can move again. Continuing the *same*
        # run never refills that budget, so a retry is always a deliberate, named act.
        retried: list[str] = []
        released: list[str] = []

        for step in self.steps:
            task = self.session.scalars(
                select(models.ResearchTask).where(
                    models.ResearchTask.project_id == self.project_id,
                    models.ResearchTask.code == step.code)
                .execution_options(populate_existing=True)
            ).first()
            if task is None:
                task = models.ResearchTask(
                    project_id=self.project_id, code=step.code, name=step.name,
                    description=step.description, stage=step.stage, kind=step.kind,
                    agent_name=step.agent, provider=step.provider,
                    cost_class=step.cost_class, depends_on=list(step.depends_on),
                    input_payload=dict(step.payload), max_attempts=step.max_attempts,
                    resumable=step.resumable, requires_approval=step.requires_approval,
                    approval_gate=step.approval_gate,
                    estimated_cost_inr=step.estimated_cost_inr,
                    idempotency_key=step.idempotency_key(),
                    status=TaskStatus.PENDING,
                )
                self.session.add(task)
                self.tasks_by_code[step.code] = task
            else:
                task.name = step.name
                task.stage = step.stage
                task.kind = step.kind
                task.depends_on = list(step.depends_on)
                task.max_attempts = step.max_attempts
                task.requires_approval = step.requires_approval
                task.approval_gate = step.approval_gate
                task.agent_name = step.agent or task.agent_name
                if reset_failed and task.status == TaskStatus.FAILED and (
                        fresh_run or task.attempts < step.max_attempts):
                    if task.attempts >= step.max_attempts:
                        retried.append(task.code)
                    task.attempts = 0 if fresh_run else task.attempts
                    task.status = TaskStatus.PENDING
                if (release_approved and task.status == TaskStatus.WAITING_APPROVAL
                        and task.approval_id):
                    approval = self.session.get(models.ApprovalRecord, task.approval_id)
                    if approval is not None and approval.state == ApprovalState.APPROVED:
                        task.status = TaskStatus.PENDING
                        task.attempts = 0
                        task.last_error = ""
                        released.append(task.code)
                if task.status == TaskStatus.RUNNING:
                    # a previous process died mid-step; make it runnable again
                    task.status = TaskStatus.PENDING
                self.tasks_by_code[step.code] = task
        self.session.flush()
        if retried:
            self.notes.append(
                f"run {self.run_name!r} is new, so {len(retried)} exhausted step(s) were reset to "
                f"give them another attempt: {', '.join(retried[:12])}")
        if released:
            self.notes.append(
                f"{len(released)} gate step(s) released because the human decision already exists: "
                f"{', '.join(released[:12])}")
            audit(self.session, self.project_id, "pipeline.gate_released", "workflow_runs", run.id,
                  after={"steps": released, "run": self.run_name}, actor=self.actor)
        audit(self.session, self.project_id, "pipeline.planned", "workflow_runs", run.id,
              after={"steps": len(self.steps), "run": self.run_name,
                     "retried_exhausted": retried}, actor=self.actor)
        return run

    # ------------------------------------------------------------------ ready

    def task(self, code: str) -> models.ResearchTask | None:
        return self.tasks_by_code.get(code) or self.session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == self.project_id,
                models.ResearchTask.code == code)
        ).first()

    def ready(self) -> list[models.ResearchTask]:
        out = []
        now = time.time()
        for step in self.steps:
            task = self.task(step.code)
            if task is None or task.status != TaskStatus.PENDING:
                continue
            # A failed step's backoff is enforced, not merely recorded: without this the next
            # loop iteration retried a flaky provider or model instantly.
            retry_at = float((task.checkpoint or {}).get("retry_at") or 0.0)
            if retry_at > now:
                continue
            if not all(self._dep_state(d) in ("COMPLETED", "SKIPPED")
                       for d in step.depends_on):
                continue
            if self.dependency_check is not None and not self.dependency_check(step, task):
                continue
            out.append(task)
        return out

    def _retry_wait(self) -> float:
        """Seconds until the earliest deferred retry, 0 when nothing is waiting on backoff."""
        now = time.time()
        waits = [
            float((self.task(step.code).checkpoint or {}).get("retry_at") or 0.0) - now
            for step in self.steps
            if self.task(step.code) is not None
            and self.task(step.code).status == TaskStatus.PENDING
        ]
        waits = [w for w in waits if w > 0]
        return min(waits) if waits else 0.0

    def _dep_state(self, code: str) -> str:
        dep = self.by_code.get(code)
        if dep is None:
            return "COMPLETED"
        task = self.task(code)
        return task.status.value if task else "PENDING"

    def blocked(self) -> list[dict]:
        out = []
        for step in self.steps:
            task = self.task(step.code)
            if task is None:
                continue
            if task.status in (TaskStatus.WAITING_APPROVAL, TaskStatus.BUDGET_HALTED,
                               TaskStatus.BLOCKED, TaskStatus.FAILED):
                out.append({"code": step.code, "status": task.status.value,
                            "reason": task.last_error or "", "kind": step.kind.value,
                            "gate": step.approval_gate.value if step.approval_gate else "",
                            "optional": step.optional})
        return out

    # ----------------------------------------------------------------- execute

    def _mirror_state(self, task: models.ResearchTask) -> None:
        """Copy a step's real outcome into the project's pipeline snapshot.

        Handlers already write their summary there, and the dashboard, `cli status` and
        `cli pipeline` all read that snapshot — but the *status* lives on the task row, so
        without this mirror every reader saw a completed step as having no status at all.
        """
        data = dict(self.project.settings_overrides or {})
        pipe = dict(data.get("pipeline") or {})
        steps = dict(pipe.get("steps") or {})
        entry = dict(steps.get(task.code) or {})
        output = task.output_payload or {}
        entry.update({
            "status": task.status.value,
            "headline": str(output.get("headline") or "")[:300],
            "error": (task.last_error or "")[:400],
            "at": (task.finished_at or task.started_at or utc_now()).isoformat(),
            "attempts": task.attempts or 0,
        })
        steps[task.code] = entry
        pipe["steps"] = steps
        data["pipeline"] = pipe
        self.project.settings_overrides = data
        flag_modified(self.project, "settings_overrides")

    def _settle(self, task: models.ResearchTask | None = None) -> None:
        """Persist everything up to this step boundary.

        A step is the durability unit of a workflow: if the process dies after S07, the
        researcher resumes from S08 rather than re-fetching what already succeeded. Flushing
        alone would lose the whole run when the caller's session closes.
        """
        if task is not None:
            self._mirror_state(task)
        self.session.flush()
        if self.commit_steps:
            self.session.commit()

    @_serialized
    def execute(self, task: models.ResearchTask) -> TaskStatus:
        step = self.by_code[task.code]
        context = StepContext(engine=self, task=task, step=step)

        if step.kind == TaskKind.HUMAN_APPROVAL or step.requires_approval:
            gate = step.approval_gate
            if gate and not is_approved(self.session, self.project_id, gate, "task", task.code):
                approval = request_approval(
                    self.session, self.project_id, gate,
                    title=step.name,
                    detail=step.description or "This stage requires an explicit human decision "
                                               "before the pipeline may continue.",
                    subject_type="task", subject_id=task.code,
                    payload={"estimated_cost_inr": step.estimated_cost_inr},
                    requested_by=self.actor, task_id=task.id,
                    estimated_cost_inr=step.estimated_cost_inr,
                )
                task.approval_id = approval.id
                task.status = TaskStatus.WAITING_APPROVAL
                task.last_error = f"awaiting human approval: {gate.value}"
                task.finished_at = utc_now()
                self._settle(task)
                audit(self.session, self.project_id, "approval.requested", "research_tasks",
                      task.id, after={"gate": gate.value}, actor=self.actor)
                self.notes.append(f"[{step.code}] parked: waiting for approval {gate.value}")
                return TaskStatus.WAITING_APPROVAL

        if step.cost_class in (CostClass.PAID, CostClass.OPTIONAL_PAID) or step.kind == TaskKind.EXTERNAL_FETCH:
            decision = CostController(self.session, self.project_id).precheck(
                step.provider or step.code, cost_class=step.cost_class,
                estimated_inr=step.estimated_cost_inr,
                purpose=step.name,
                run_id=getattr(self.run_row, "id", None),
            )
            if not decision.allowed:
                no_access = bool(self.settings.offline_mode) or not self.project.allow_network
                if no_access and not decision.approval_id:
                    # Network is switched off, not the money: the fetch is skipped so the
                    # deterministic steps can still run over whatever is already stored.
                    task.status = TaskStatus.SKIPPED
                    task.last_error = f"external work skipped: {decision.reason}"
                    task.finished_at = utc_now()
                    self._settle(task)
                    audit(self.session, self.project_id, "pipeline.network_skipped",
                          "research_tasks", task.id, after={"reason": decision.reason},
                          actor=self.actor)
                    self.notes.append(f"[{step.code}] skipped, no network access: {decision.reason}")
                    return task.status
                task.status = (TaskStatus.WAITING_APPROVAL if decision.approval_id
                               else TaskStatus.BUDGET_HALTED)
                task.approval_id = decision.approval_id or task.approval_id
                task.last_error = decision.reason
                self._settle(task)
                audit(self.session, self.project_id, "pipeline.cost_blocked",
                      "research_tasks", task.id,
                      after={"reason": decision.reason, "class": step.cost_class.value},
                      actor=self.actor)
                self.notes.append(f"[{step.code}] refused by cost controller: {decision.reason}")
                return task.status

        handler = handler_for(step.handler or step.code)
        if handler is None:
            task.status = TaskStatus.SKIPPED
            task.last_error = f"no handler registered for {step.handler or step.code!r}"
            task.finished_at = utc_now()
            self._settle(task)
            return TaskStatus.SKIPPED

        # duplicate prevention: identical inputs already processed by a completed step
        prior = self.session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == self.project_id,
                models.ResearchTask.idempotency_key == task.idempotency_key,
                models.ResearchTask.status == TaskStatus.COMPLETED,
                models.ResearchTask.id != task.id,
            )
        ).first()
        if prior is not None:
            task.status = TaskStatus.SKIPPED
            task.last_error = f"duplicate of completed task {prior.code}"
            task.finished_at = utc_now()
            self._settle(task)
            return TaskStatus.SKIPPED

        # The step boundary is where a cancellation is honoured: whatever the previous step produced
        # stands, and this one never starts. Asking here rather than only inside a handler means a
        # step whose handler never checks still stops, and no thread is cut off mid-write.
        cancellation_checkpoint()

        task.status = TaskStatus.RUNNING
        task.started_at = task.started_at or utc_now()
        task.attempts = (task.attempts or 0) + 1
        if (task.checkpoint or {}).get("cancellation"):
            checkpoint = dict(task.checkpoint or {})
            checkpoint.pop("cancellation", None)
            task.checkpoint = checkpoint
            flag_modified(task, "checkpoint")
        # Commit the RUNNING marker *before* the handler. A handler may wait minutes on a local
        # model, and SQLite allows a single writer; holding this transaction open would make
        # every concurrent write — an approval, a profile edit, a seed — fail as "database is
        # locked" for the duration of the call.
        if self.commit_steps:
            self.session.commit()
        else:
            self.session.flush()

        try:
            started = time.monotonic()
            token = step_deadline.begin(step.timeout_seconds)
            try:
                output = handler(context) or {}
            finally:
                step_deadline.clear(token)
            elapsed = time.monotonic() - started
            if elapsed > step.timeout_seconds:
                raise TimeoutError(
                    f"step {step.code} ran {elapsed:.0f}s, over its {step.timeout_seconds}s deadline")
        except RequestCancelled as cancelled:
            # The run was stopped between two calls. This is not a step failure and must not
            # consume the attempt budget as one.
            task.status = TaskStatus.BLOCKED
            task.last_error = f"cancelled: {cancelled}"
            checkpoint = dict(task.checkpoint or {})
            checkpoint.pop("retry_at", None)
            checkpoint.pop("next_retry_after_seconds", None)
            checkpoint["cancellation"] = {
                "state": "cancelled", "reason": str(cancelled)[:300],
                "at": utc_now().isoformat(),
            }
            task.checkpoint = checkpoint
            flag_modified(task, "checkpoint")
            self._settle(task)
            audit(self.session, self.project_id, "pipeline.cancelled", "research_tasks",
                  task.id, after={"reason": str(cancelled)[:300]}, actor=self.actor)
            return task.status
        except StepHalt as halt:
            task.status = halt.status
            task.last_error = halt.reason
            if halt.status == TaskStatus.WAITING_APPROVAL:
                gate = ApprovalGate.coerce(halt.gate, None)  # type: ignore[attr-defined]
                if gate and not is_approved(self.session, self.project_id, gate, "task", task.code):
                    approval = request_approval(self.session, self.project_id, gate,
                                                title=step.name, detail=halt.reason,
                                                subject_type="task", subject_id=task.code,
                                                requested_by=self.actor, task_id=task.id)
                    task.approval_id = approval.id
            self._settle(task)
            return task.status
        except Exception as exc:  # retry handling with recorded error history
            failure = classify_failure(exc)
            retryable = bool(failure["retryable"])
            failure_class = str(failure["category"])
            attempts = task.attempts
            entry = {"attempt": attempts, "at": utc_now().isoformat(),
                     "error": f"{type(exc).__name__}: {exc}",
                     "retryable": retryable, "failure_class": failure_class,
                     "trace": traceback.format_exc(limit=6)}
            history = list(task.error_log or [])
            history.append(entry)
            task.error_log = history[-20:]
            flag_modified(task, "error_log")
            task.last_error = entry["error"][:2000]
            if attempts >= step.max_attempts or not retryable:
                task.status = TaskStatus.FAILED
                task.finished_at = utc_now()
                checkpoint = dict(task.checkpoint or {})
                checkpoint.pop("retry_at", None)
                checkpoint.pop("next_retry_after_seconds", None)
                checkpoint["last_failure"] = {
                    "attempt": attempts, "class": failure_class, "retryable": retryable,
                    "exhausted": True, "at": entry["at"],
                }
                task.checkpoint = checkpoint
                flag_modified(task, "checkpoint")
                log.exception("step %s failed permanently (%s)", step.code, failure_class)
            else:
                task.status = TaskStatus.PENDING
                base = 2 ** attempts * 2
                # Jitter keeps a roomful of runs from retrying the same provider in lockstep;
                # `next_retry_after_seconds` stays the nominal base for reporting.
                delay = round(base * (1 + random.uniform(0, 0.5)), 2)
                task.checkpoint = {**(task.checkpoint or {}),
                                   "next_retry_after_seconds": base,
                                   "retry_at": round(time.time() + delay, 3),
                                   "last_failure": {
                                       "attempt": attempts, "class": failure_class,
                                       "retryable": True, "exhausted": False,
                                       "at": entry["at"],
                                   }}
                flag_modified(task, "checkpoint")
                log.warning("step %s failed (attempt %s/%s, class=%s): %s",
                            step.code, attempts, step.max_attempts, failure_class, exc)
            self._settle(task)
            audit(self.session, self.project_id, "pipeline.step_error", "research_tasks",
                  task.id, after={"attempt": attempts, "error": entry["error"][:500],
                                  "retryable": retryable, "failure_class": failure_class,
                                  "exhausted": task.status == TaskStatus.FAILED},
                  actor=self.actor)
            return task.status

        task.output_payload = _compact(output)
        flag_modified(task, "output_payload")
        task.status = TaskStatus.COMPLETED
        task.last_error = ""
        task.finished_at = utc_now()
        stages = list(self.run_row.completed_stages or [])
        if step.stage.value not in stages:
            stages.append(step.stage.value)
            self.run_row.completed_stages = stages
            flag_modified(self.run_row, "completed_stages")
        self._settle(task)
        audit(self.session, self.project_id, "pipeline.step_done", "research_tasks", task.id,
              after={"keys": sorted(list(task.output_payload.keys()))[:12]}, actor=self.actor)
        return TaskStatus.COMPLETED

    # --------------------------------------------------------------------- run

    @_serialized
    def run(self, *, only: str = "", max_steps: int | None = None,
            commit: bool = True) -> dict:
        if not self.tasks_by_code:
            self.plan()
        run = self.run_row
        run.status = TaskStatus.RUNNING
        run.started_at = run.started_at or utc_now()
        budget = CostController(self.session, self.project_id)
        executed = 0
        stop_reason = ""
        limit = max_steps or self.max_steps

        while executed < limit:
            pending_budget = budget.summary()
            if pending_budget.remaining_inr <= 0:
                stop_reason = "project budget exhausted — no further billable work"
                run.status = TaskStatus.BUDGET_HALTED
                break
            candidates = self.ready()
            if only:
                candidates = [t for t in candidates if t.code == only]
            if not candidates:
                wait = self._retry_wait()
                if wait > 0 and executed < limit:
                    time.sleep(min(max(wait, 0.05), 10.0))
                    continue
                break
            task = candidates[0]
            step = self.by_code[task.code]
            run.current_stage = step.stage
            status = self.execute(task)
            executed += 1
            if status in (TaskStatus.BUDGET_HALTED, TaskStatus.WAITING_APPROVAL) and self.halt_on_block:
                stop_reason = f"stopped at {step.code}: {task.last_error}"
                run.status = status
                break
            if status == TaskStatus.FAILED and self.halt_on_block and not step.optional:
                stop_reason = f"step {step.code} failed: {task.last_error}"
                run.status = TaskStatus.FAILED
                break
        else:
            stop_reason = "max_steps reached for this invocation (resumable)"

        if commit:
            self.finalise(stop_reason)
        return self.summary(stop_reason)

    @_serialized
    def resume(self, **kw) -> dict:
        self.plan()
        return self.run(**kw)  # the method, not the row

    def finalise(self, stop_reason: str = "") -> None:
        run = self.run_row
        states = [self.task(s.code).status.value for s in self.steps if self.task(s.code)]
        remaining = sum(1 for st in states if st in (TaskStatus.PENDING.value,
                                                     TaskStatus.RUNNING.value))
        if run.status in (TaskStatus.BUDGET_HALTED, TaskStatus.WAITING_APPROVAL,
                          TaskStatus.FAILED):
            pass
        elif remaining == 0:
            run.status = TaskStatus.COMPLETED
            run.finished_at = utc_now()
        else:
            run.status = TaskStatus.BLOCKED
        run.error = stop_reason[:4000]
        run.summary = self.summary(stop_reason)
        flag_modified(run, "summary")
        self._settle()
        audit(self.session, self.project_id, "pipeline.finished", "workflow_runs", run.id,
              after={"status": run.status.value, "reason": stop_reason[:400]},
              actor=self.actor)

    # ----------------------------------------------------------------- reports

    def summary(self, stop_reason: str = "") -> dict:
        rows = []
        for step in self.steps:
            task = self.task(step.code)
            if task is None:
                rows.append({"code": step.code, "name": step.name, "status": "PLANNED",
                             "kind": step.kind.value, "stage": step.stage.value})
                continue
            out = task.output_payload or {}
            rows.append({
                "code": step.code, "name": step.name, "stage": step.stage.value,
                "kind": step.kind.value, "status": task.status.value,
                "attempts": task.attempts, "agent": step.agent,
                "error": task.last_error if task.status == TaskStatus.FAILED else "",
                "waiting": task.last_error if task.status == TaskStatus.WAITING_APPROVAL else "",
                "headline": _headline(out),
                "llm_fallback": bool(out.get("fallback_used")) if isinstance(out, dict) else False,
            })
        done = sum(1 for r in rows if r["status"] in ("COMPLETED", "SKIPPED"))
        return {
            "run": self.run_name,
            "run_id": getattr(self.run_row, "id", None),
            "run_status": self.run_row.status.value if self.run_row is not None else "PLANNED",
            "steps_total": len(rows), "steps_done": done,
            "stop_reason": stop_reason,
            "blocked": self.blocked(),
            "notes": self.notes[-25:],
            "steps": rows,
        }

    # ------------------------------------------------------------- checkpoints

    def save_checkpoint(self, scope: str, key: str, payload: dict,
                       task_id: int | None = None) -> models.CheckpointRecord:
        current = self.session.scalars(
            select(models.CheckpointRecord).where(
                models.CheckpointRecord.project_id == self.project_id,
                models.CheckpointRecord.scope == scope,
                models.CheckpointRecord.key == key,
                models.CheckpointRecord.is_current.is_(True),
            )
        ).all()
        version = max([c.version for c in current] or [0]) + 1
        for row in current:
            row.is_current = False
        record = models.CheckpointRecord(project_id=self.project_id, scope=scope, key=key,
                                        version=version, payload=_compact(payload),
                                        is_current=True)
        self.session.add(record)
        self.session.flush()
        keep = self.settings.checkpoint_keep_versions
        stale = self.session.scalars(
            select(models.CheckpointRecord).where(
                models.CheckpointRecord.project_id == self.project_id,
                models.CheckpointRecord.scope == scope,
                models.CheckpointRecord.key == key,
                models.CheckpointRecord.version <= version - keep,
            )
        ).all()
        for row in stale:
            self.session.delete(row)
        self._settle()  # a checkpoint that dies with the transaction is not a checkpoint
        return record

    def load_checkpoint(self, scope: str, key: str) -> dict:
        row = self.session.scalars(
            select(models.CheckpointRecord).where(
                models.CheckpointRecord.project_id == self.project_id,
                models.CheckpointRecord.scope == scope,
                models.CheckpointRecord.key == key,
                models.CheckpointRecord.is_current.is_(True),
            ).order_by(models.CheckpointRecord.version.desc())
        ).first()
        return dict(row.payload or {}) if row else {}


# ---------------------------------------------------------------------- utils

_LARGE_KEYS = {"records", "raw", "html", "text", "chunks", "rows", "items"}


def _compact(payload: dict, limit: int = 4000) -> dict:
    """Keep task output small: lists become counts + a bounded preview."""
    out: dict[str, Any] = {}
    for key, value in (payload or {}).items():
        if isinstance(value, (list, tuple)):
            out[key] = list(value[:limit]) if len(value) <= limit else list(value[:limit])
            out[f"{key}_count"] = len(value)
        elif isinstance(value, str) and len(value) > 20000:
            out[key] = value[:20000]
            out[f"{key}_truncated"] = True
        else:
            out[key] = value
    return out


def _headline(output: dict) -> str:
    for key in ("headline", "summary", "message", "result", "note"):
        value = output.get(key) if isinstance(output, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()[:220]
    if isinstance(output, dict):
        numbers = {k: v for k, v in output.items()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)}
        if numbers:
            return ", ".join(f"{k}={v}" for k, v in list(numbers.items())[:4])
    return ""


def steps_overview(steps: list[Step]) -> list[dict]:
    return [
        {"code": s.code, "name": s.name, "stage": s.stage.value, "kind": s.kind.value,
         "agent": s.agent, "handler": s.handler or s.code,
         "depends_on": list(s.depends_on),
         "cost_class": s.cost_class.value,
         "requires_approval": bool(s.requires_approval or s.kind == TaskKind.HUMAN_APPROVAL),
         "gate": s.approval_gate.value if s.approval_gate else "",
         "optional": s.optional, "description": s.description}
        for s in steps
    ]
