"""Local agent-performance analytics and a sanitized OTel-GenAI-shaped export.

Everything here is computed from rows already stored on this workstation: tasks, queue-bound
workflow runs, provider calls, model calls, the cost ledger, approval records and Research
Intelligence activity. Figures are labelled by basis — settled SPEND, ESTIMATE reservations or
pending items — and every section names the tables it read so a researcher can audit a number.

Nothing in this module sends telemetry anywhere. ``otel_export`` returns a JSON document a
researcher may save or inspect; it carries identifiers, timings, counts, statuses and model
names only. Prompt text, claim text, manuscript text and notes are never included.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ApprovalState
from legalresearch.domain.timeutils import utc_now


def _iso(value: Any) -> str:
    if value is None:
        return ""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _seconds(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    try:
        return max(0.0, (end - start).total_seconds())
    except Exception:
        return None


def _stats(values: list[float]) -> dict:
    clean = sorted(float(v) for v in values if v is not None and v >= 0)
    if not clean:
        return {"count": 0, "min": None, "median": None, "p90": None, "max": None,
                "mean": None}

    def pct(p: float) -> float:
        if len(clean) == 1:
            return clean[0]
        index = min(len(clean) - 1, int(round((len(clean) - 1) * p)))
        return clean[index]

    return {
        "count": len(clean),
        "min": round(clean[0], 3),
        "median": round(pct(0.5), 3),
        "p90": round(pct(0.9), 3),
        "max": round(clean[-1], 3),
        "mean": round(sum(clean) / len(clean), 3),
    }


def classify_error(text: Any) -> str:
    lowered = str(text or "").lower()
    if not lowered.strip():
        return "none"
    if any(k in lowered for k in ("timeout", "timed out", "deadline", "time out")):
        return "timeout"
    if any(k in lowered for k in ("rate limit", "429", "too many requests")):
        return "rate_limit"
    if any(k in lowered for k in ("budget", "paid api", "spend", "cost ceiling", "halted")):
        return "budget"
    if any(k in lowered for k in ("permission", "only a named human", "human actor",
                                  "approval", "denied", "forbidden")):
        return "approval_or_permission"
    if any(k in lowered for k in ("offline", "network", "connection", "dns", "ssl",
                                  "unreachable", "http")):
        return "network_or_provider"
    if any(k in lowered for k in ("validation", "invalid", "must be", "required", "not found")):
        return "validation"
    return "other"


def _task_section(session: Session, project_id: int | None) -> tuple[dict, list[str]]:
    stmt = select(models.ResearchTask)
    if project_id is not None:
        stmt = stmt.where(models.ResearchTask.project_id == project_id)
    tasks = list(session.scalars(stmt).all())
    by_status: dict[str, int] = {}
    errors: dict[str, int] = {}
    durations: list[float] = []
    for task in tasks:
        status = str(task.status or "")
        by_status[status] = by_status.get(status, 0) + 1
        if task.last_error:
            kind = classify_error(task.last_error)
            errors[kind] = errors.get(kind, 0) + 1
        seconds = _seconds(task.started_at, task.finished_at)
        if seconds is not None:
            durations.append(seconds)
    completed = by_status.get("COMPLETED", 0) + by_status.get("SKIPPED", 0)
    failed = by_status.get("FAILED", 0) + by_status.get("BLOCKED", 0) + by_status.get(
        "BUDGET_HALTED", 0)
    return {
        "total": len(tasks),
        "by_status": by_status,
        "completed_or_skipped": completed,
        "failed_blocked_or_halted": failed,
        "success_rate": round(completed / len(tasks), 4) if tasks else None,
        "status_basis": "actual (rows in research_tasks)",
        "duration_seconds": _stats(durations),
        "errors": errors,
        "error_taxonomy": "classified from the stored last_error text only",
        "cost_inr": {
            "actual_recorded": round(sum(float(t.actual_cost_inr or 0.0) for t in tasks), 4),
            "estimate_recorded": round(sum(float(t.estimated_cost_inr or 0.0) for t in tasks), 4),
            "pending_work_max": round(sum(
                float(t.estimated_cost_inr or 0.0) for t in tasks
                if str(t.status) in ("PENDING", "RUNNING", "WAITING_APPROVAL")), 4),
        },
        "duration_p90_seconds": _stats(durations).get("p90"),
    }, ["research_tasks"]


def _api_section(session: Session, project_id: int | None) -> tuple[dict, list[str]]:
    stmt = select(models.ApiUsage)
    if project_id is not None:
        stmt = stmt.where(models.ApiUsage.project_id == project_id)
    rows = list(session.scalars(stmt).all())
    latencies = [float(r.latency_ms) for r in rows if r.latency_ms is not None]
    by_provider: dict[str, dict] = {}
    errors: dict[str, int] = {}
    for row in rows:
        bucket = by_provider.setdefault(row.provider or "unknown", {
            "calls": 0, "cache_hits": 0, "blocked": 0, "errors": 0, "cost_inr": 0.0,
        })
        bucket["calls"] += 1
        bucket["cache_hits"] += 1 if row.cache_hit else 0
        bucket["blocked"] += 1 if row.blocked else 0
        bucket["errors"] += 1 if (row.error or str(row.status or "OK") not in ("OK", "CACHED")) else 0
        bucket["cost_inr"] = round(bucket["cost_inr"] + float(row.cost_inr or 0.0), 4)
        if row.error:
            kind = classify_error(row.error)
            errors[kind] = errors.get(kind, 0) + 1
    cache_hits = sum(1 for r in rows if r.cache_hit)
    return {
        "calls": len(rows),
        "cache_hits": cache_hits,
        "cache_hit_rate": round(cache_hits / len(rows), 4) if rows else None,
        "blocked": sum(1 for r in rows if r.blocked),
        "by_provider": by_provider,
        "latency_ms": _stats(latencies),
        "errors": errors,
        "cost_inr": {
            "actual_settled": round(sum(float(r.cost_inr or 0.0) for r in rows
                                        if str(r.approval_state or "") != "PENDING"), 4),
            "pending_approval": round(sum(float(r.cost_inr or 0.0) for r in rows
                                          if str(r.approval_state or "") == "PENDING"), 4),
        },
        "basis": "recorded rows in api_usage; cache hits made no outbound call",
    }, ["api_usage"]


def _llm_section(session: Session, project_id: int | None) -> tuple[dict, list[str]]:
    stmt = select(models.LlmCall)
    if project_id is not None:
        stmt = stmt.where(models.LlmCall.project_id == project_id)
    rows = list(session.scalars(stmt).all())
    by_model: dict[str, dict] = {}
    latencies: list[float] = []
    for row in rows:
        key = f"{row.backend or 'none'}:{row.model or 'unspecified'}"
        bucket = by_model.setdefault(key, {
            "calls": 0, "errors": 0, "fallbacks": 0, "cache_hits": 0,
            "input_tokens": 0, "output_tokens": 0, "latency_ms": 0.0, "cost_inr": 0.0,
        })
        bucket["calls"] += 1
        bucket["errors"] += 1 if str(row.status or "OK").upper() not in ("OK", "CACHED") else 0
        bucket["fallbacks"] += 1 if row.fallback_used else 0
        bucket["cache_hits"] += 1 if row.cache_hit else 0
        bucket["input_tokens"] += int(row.input_tokens or 0)
        bucket["output_tokens"] += int(row.output_tokens or 0)
        bucket["latency_ms"] = round(bucket["latency_ms"] + float(row.latency_ms or 0.0), 2)
        bucket["cost_inr"] = round(bucket["cost_inr"] + float(row.cost_inr or 0.0), 4)
        latencies.append(float(row.latency_ms or 0.0))
    return {
        "calls": len(rows),
        "external_uploads": sum(1 for r in rows if r.external_upload),
        "with_manuscript_text": sum(1 for r in rows if r.includes_manuscript_text),
        "cache_hits": sum(1 for r in rows if r.cache_hit),
        "input_tokens": sum(int(r.input_tokens or 0) for r in rows),
        "output_tokens": sum(int(r.output_tokens or 0) for r in rows),
        "tokens_note": ("token counts are what the backend reported; 0 means the backend did "
                        "not report usage, not that the model used no tokens"),
        "by_model": by_model,
        "latency_ms": _stats(latencies),
        "basis": "actual (rows in llm_calls); prompts and outputs are not stored here",
    }, ["llm_calls"]


def _cost_section(session: Session, project_id: int | None) -> tuple[dict, list[str]]:
    stmt = select(models.CostEntry)
    if project_id is not None:
        stmt = stmt.where(models.CostEntry.project_id == project_id)
    rows = list(session.scalars(stmt).all())
    by_direction: dict[str, float] = {}
    by_class: dict[str, float] = {}
    for row in rows:
        direction = str(row.direction or "SPEND").upper()
        by_direction[direction] = round(by_direction.get(direction, 0.0)
                                        + float(row.amount_inr or 0.0), 4)
        cost_class = str(row.cost_class or "FREE")
        by_class[cost_class] = round(by_class.get(cost_class, 0.0)
                                     + float(row.amount_inr or 0.0), 4)
    settled_spend = sum(float(r.amount_inr or 0.0) for r in rows
                        if str(r.direction or "").upper() == "SPEND" and r.settled)
    unsettled_spend = sum(float(r.amount_inr or 0.0) for r in rows
                          if str(r.direction or "").upper() == "SPEND" and not r.settled)
    estimates = sum(float(r.amount_inr or 0.0) for r in rows
                    if str(r.direction or "").upper() == "ESTIMATE" and not r.settled)
    return {
        "entries": len(rows),
        "by_direction_inr": by_direction,
        "by_cost_class_inr": by_class,
        "actual_settled_spend_inr": round(settled_spend, 4),
        "pending_unsettled_spend_inr": round(unsettled_spend, 4),
        "estimate_reservations_inr": round(estimates, 4),
        "basis": "cost_ledger is the single source of truth; ESTIMATE and pending rows are not spend",
    }, ["cost_ledger"]


def _gate_section(session: Session, project_id: int | None) -> tuple[dict, list[str]]:
    stmt = select(models.ApprovalRecord)
    if project_id is not None:
        stmt = stmt.where(models.ApprovalRecord.project_id == project_id)
    rows = list(session.scalars(stmt).all())
    now = utc_now()
    gates: dict[str, dict] = {}
    decided_seconds: list[float] = []
    pending_seconds: list[float] = []
    for row in rows:
        gate = str(row.gate or "")
        bucket = gates.setdefault(gate, {
            "total": 0, "pending": 0, "approved": 0, "rejected": 0,
            "wait_seconds": [], "pending_age_seconds": [],
        })
        bucket["total"] += 1
        state = str(row.state or "")
        if state == ApprovalState.PENDING.value:
            bucket["pending"] += 1
            age = _seconds(row.created_at, now)
            if age is not None:
                bucket["pending_age_seconds"].append(age)
                pending_seconds.append(age)
        else:
            if state == ApprovalState.APPROVED.value:
                bucket["approved"] += 1
            elif state == ApprovalState.REJECTED.value:
                bucket["rejected"] += 1
            waited = _seconds(row.created_at, row.decided_at)
            if waited is not None:
                bucket["wait_seconds"].append(waited)
                decided_seconds.append(waited)
    by_gate = {}
    for gate, bucket in gates.items():
        by_gate[gate] = {
            "total": bucket["total"], "pending": bucket["pending"],
            "approved": bucket["approved"], "rejected": bucket["rejected"],
            "human_wait_seconds": _stats(bucket["wait_seconds"]),
            "pending_age_seconds": _stats(bucket["pending_age_seconds"]),
        }
    return {
        "total": len(rows),
        "pending": sum(1 for r in rows if str(r.state) == ApprovalState.PENDING.value),
        "resolved": sum(1 for r in rows if str(r.state) in (
            ApprovalState.APPROVED.value, ApprovalState.REJECTED.value)),
        "human_wait_seconds": _stats(decided_seconds),
        "pending_age_seconds": _stats(pending_seconds),
        "by_gate": by_gate,
        "basis": "gate timing is open (created_at) to decision (decided_at); pending age is "
                 "measured to now. No time is attributed to the agent for a human wait.",
    }, ["approval_records"]


def _flow_section(session: Session, project_id: int | None) -> tuple[dict, list[str]]:
    stmt = select(models.FlowRun)
    if project_id is not None and hasattr(models.FlowRun, "project_id"):
        stmt = stmt.where(models.FlowRun.project_id == project_id)
    try:
        rows = list(session.scalars(stmt).all())
    except Exception:
        rows = []
    return {
        "runs": len(rows),
        "by_status": _count_by(rows, "status"),
    }, ["flow_runs"]


def _count_by(rows: list, attr: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        key = str(getattr(row, attr, "") or "unknown")
        out[key] = out.get(key, 0) + 1
    return out


def _intelligence_section(session: Session) -> tuple[dict, list[str]]:
    from legalresearch.services import governance

    feedback = int(session.scalar(select(func.count(models.FeedbackEvent.id))) or 0)
    changes = list(session.scalars(select(models.PreferenceChange)).all())
    evaluated = list(session.scalars(select(models.EvaluationRun)).all())
    proposals = list(session.scalars(select(models.ChangeProposal)).all())
    decided = [c for c in changes if c.status in ("APPLIED", "DISMISSED")]
    return {
        "feedback_events": feedback,
        "preference_proposals": {
            "proposed": sum(1 for c in changes if c.status == "PROPOSED"),
            "applied": sum(1 for c in changes if c.status == "APPLIED"),
            "dismissed": sum(1 for c in changes if c.status == "DISMISSED"),
            "acceptance_rate": (round(sum(1 for c in changes if c.status == "APPLIED") / len(decided), 4)
                                if decided else None),
            "auto_applied": 0,
        },
        "evaluation_runs": {
            "count": len(evaluated),
            "latest_code": evaluated[-1].code if evaluated else "",
            "latest_score": float(evaluated[-1].score or 0.0) if evaluated else None,
            "latest_passed": int(evaluated[-1].passed or 0) if evaluated else None,
            "latest_total": int(evaluated[-1].total or 0) if evaluated else None,
        },
        "change_proposals": {
            "proposed": sum(1 for p in proposals if p.status == "PROPOSED"),
            "approved": sum(1 for p in proposals if p.status == "APPROVED"),
            "rejected": sum(1 for p in proposals if p.status == "REJECTED"),
            "applied_at_runtime": 0,
        },
        "policy_version": governance.policy_version(),
    }, ["feedback_events", "preference_changes", "evaluation_runs", "change_proposals"]


def overview(session: Session, project_id: int | None = None) -> dict:
    """One local analytics payload. Read-only; performs no network call."""
    sections: dict[str, Any] = {}
    tables: list[str] = []

    def add(name: str, pair: tuple[dict, list[str]]) -> None:
        body, used = pair
        sections[name] = body
        tables.extend(used)

    add("tasks", _task_section(session, project_id))
    add("provider_calls", _api_section(session, project_id))
    add("model_calls", _llm_section(session, project_id))
    add("costs", _cost_section(session, project_id))
    add("approval_gates", _gate_section(session, project_id))
    add("flows", _flow_section(session, project_id))
    if project_id is None:
        add("research_intelligence", _intelligence_section(session))
    return {
        "status": "ok",
        "scope": {"project_id": project_id, "local_only": True, "telemetry_sent": False},
        "generated_at": utc_now().isoformat(),
        "sections": sections,
        "data_sources": sorted(set(tables)),
        "label_legend": {
            "actual": "settled row written after the work happened",
            "pending": "not yet resolved or not yet settled",
            "estimate": "reservation recorded before work; not spend",
            "human_wait_seconds": "elapsed time between a gate opening and a human decision",
        },
        "note": ("local analytics only. No prompt, manuscript or claim text is included, and no "
                 "data leaves this workstation."),
    }


def _span_id(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def _trace_id(project_id: int) -> str:
    return hashlib.sha256(f"project:{project_id}".encode("utf-8")).hexdigest()[:32]


def _attr(key: str, value: Any) -> dict:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, (int, float)):
        return {"key": key, "value": {"intValue": str(int(value))}}
    return {"key": key, "value": {"stringValue": str(value)[:160]}}


def _ns(value: datetime | None) -> str:
    if value is None:
        return "0"
    try:
        return str(int(value.timestamp() * 1_000_000_000))
    except Exception:
        return "0"


def otel_export(session: Session, project_id: int | None = None) -> dict:
    """Sanitized, OTel-GenAI-shaped spans for local inspection. Never transmits anything."""
    trace = _trace_id(project_id or 0)
    spans: list[dict] = []
    gate_stmt = select(models.ApprovalRecord)
    task_stmt = select(models.ResearchTask)
    llm_stmt = select(models.LlmCall)
    if project_id is not None:
        gate_stmt = gate_stmt.where(models.ApprovalRecord.project_id == project_id)
        task_stmt = task_stmt.where(models.ResearchTask.project_id == project_id)
        llm_stmt = llm_stmt.where(models.LlmCall.project_id == project_id)
    for row in session.scalars(gate_stmt).all():
        spans.append({
            "traceId": trace, "spanId": _span_id("approval", row.id),
            "name": f"gate {row.gate}",
            "startTimeUnixNano": _ns(row.created_at),
            "endTimeUnixNano": _ns(row.decided_at or row.created_at),
            "attributes": [
                _attr("lrp.gate", str(row.gate or "")),
                _attr("lrp.state", str(row.state or "")),
                _attr("lrp.human_decided", bool(row.decided_at)),
                _attr("lrp.performs_action", False),
            ],
        })
    for row in session.scalars(task_stmt).all():
        spans.append({
            "traceId": trace, "spanId": _span_id("task", row.id),
            "name": f"step {row.code}",
            "startTimeUnixNano": _ns(row.started_at),
            "endTimeUnixNano": _ns(row.finished_at or row.started_at),
            "attributes": [
                _attr("lrp.step.code", str(row.code or "")),
                _attr("lrp.step.kind", str(row.kind or "")),
                _attr("lrp.status", str(row.status or "")),
                _attr("lrp.cost_class", str(row.cost_class or "")),
                _attr("lrp.attempts", int(row.attempts or 0)),
                _attr("lrp.error_kind", classify_error(row.last_error)),
            ],
        })
    for row in session.scalars(llm_stmt).all():
        attrs = [
            _attr("gen_ai.system", str(row.backend or "none")),
            _attr("gen_ai.request.model", str(row.model or "")),
            _attr("gen_ai.usage.input_tokens", int(row.input_tokens or 0)),
            _attr("gen_ai.usage.output_tokens", int(row.output_tokens or 0)),
            _attr("lrp.status", str(row.status or "")),
            _attr("lrp.cache_hit", bool(row.cache_hit)),
            _attr("lrp.external_upload", bool(row.external_upload)),
            _attr("lrp.agent", str(row.agent_name or "")),
        ]
        if row.error:
            attrs.append(_attr("lrp.error_kind", classify_error(row.error)))
        spans.append({
            "traceId": trace, "spanId": _span_id("llm", row.id),
            "name": f"llm {row.purpose or row.prompt_code or 'call'}",
            "startTimeUnixNano": _ns(row.occurred_at),
            "endTimeUnixNano": _ns(row.occurred_at),
            "attributes": attrs,
        })
    return {
        "resourceSpans": [{
            "resource": {"attributes": [
                _attr("service.name", "lexresearch-local"),
                _attr("service.version", "1.3.0"),
                _attr("lrp.export.local_only", True),
            ]},
            "scopeSpans": [{
                "scope": {"name": "legalresearch.analytics", "version": "1"},
                "spans": spans,
            }],
        }],
        "exported_by": "legalresearch.services.analytics.otel_export",
        "local_only": True,
        "telemetry_sent": False,
        "contains_prompt_text": False,
        "contains_manuscript_text": False,
        "sanitization": ("attributes are identifiers, timings, statuses, counts and model names; "
                         "notes, prompts, claims and manuscript text are excluded"),
    }


__all__ = ["classify_error", "otel_export", "overview"]
