"""Atomic claim / lease / reclaim over SQLite.

The queue is the single execution path. A claim is one ``BEGIN IMMEDIATE`` transaction that
picks the highest-priority available row, marks it ``CLAIMED`` for one owner token and appends
a ``CLAIMED`` event. No transaction is held while a handler runs: the lease, not an open
transaction, is what protects the row.

Only the transitions in this module are legal. A worker that loses its lease (``heartbeat`` or
``complete`` returning ``False``) must abandon the step rather than write through the loss.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.db.models_queue import (
    ACTIVE_STATES, BUDGET_HALTED, CANCELLED, CLAIMED, DONE, FAILED, QUEUED, RUNNING,
    WAITING_APPROVAL,
)
from legalresearch.domain.timeutils import utc_now

_ACTIVE_SQL = ("('QUEUED','CLAIMED','RUNNING','WAITING_APPROVAL')")


def worker_owner() -> str:
    """A token unique to one worker process: host, pid and a random suffix."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _stamp(value: datetime) -> str:
    # SQLAlchemy's SQLite dialect renders datetimes this way; raw comparisons must match.
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")


def _parse(text_value: str | None) -> datetime | None:
    if not text_value:
        return None
    try:
        return datetime.fromisoformat(str(text_value))
    except ValueError:
        return None


def _connect(engine: Engine):
    """A dedicated autocommit connection so ``BEGIN IMMEDIATE`` is a real transaction.

    A pooled connection already inside SQLAlchemy's implicit transaction cannot issue it, so
    file databases get a fresh sqlite3 connection and in-memory databases (tests) borrow the
    pool's single driver connection with isolation temporarily switched off.
    """
    if engine.url.get_backend_name() != "sqlite":
        raise RuntimeError("the durable queue is SQLite-only in this release")
    path = engine.url.database or ""
    if path in ("", ":memory:"):
        raw = engine.raw_connection()
        conn = raw.driver_connection
        previous = conn.isolation_level
        conn.isolation_level = None
        conn.execute("PRAGMA busy_timeout=8000")

        def restore() -> None:
            conn.isolation_level = previous
            raw.close()

        return conn, restore
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA busy_timeout=8000")
    return conn, conn.close


def _row_dict(cursor, row) -> dict:
    names = [d[0] for d in cursor.description]
    data = dict(zip(names, row))
    for key in ("payload_json", "detail_json"):
        if key in data and isinstance(data[key], str):
            try:
                data[key] = json.loads(data[key] or "{}")
            except ValueError:
                data[key] = {}
    for key in ("available_at", "lease_until", "heartbeat_at", "created_at", "updated_at"):
        if key in data:
            data[key] = _parse(data[key])
    return data


def _event(cursor, queue_id: int, project_id: int, kind: str, detail: dict | None,
           now: str) -> None:
    cursor.execute(
        "INSERT INTO run_events (run_queue_id, project_id, kind, detail_json, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (queue_id, project_id, kind, json.dumps(detail or {}), now, now),
    )


# --------------------------------------------------------------------- enqueue


def enqueue(session: Session, *, project_id: int, step_code: str, idempotency_key: str,
            payload: dict | None = None, priority: int = 100,
            flow_run_id: int | None = None, workflow_run_id: int | None = None,
            available_at: datetime | None = None, max_attempts: int = 3,
            worker_pool: str = "") -> int:
    """Insert one queued row, or return the id of the active row with the same key."""
    key = (idempotency_key or "").strip()
    if not key:
        raise ValueError("idempotency_key is required: an unkeyed row cannot be deduplicated")
    existing = session.scalar(select(models.RunQueue.id).where(
        models.RunQueue.idempotency_key == key,
        models.RunQueue.state.in_(ACTIVE_STATES),
    ))
    if existing is not None:
        return int(existing)
    row = models.RunQueue(
        project_id=project_id,
        flow_run_id=flow_run_id,
        workflow_run_id=workflow_run_id,
        step_code=step_code or "",
        worker_pool=(worker_pool or "")[:32],
        state=QUEUED,
        priority=int(priority),
        available_at=available_at or utc_now(),
        idempotency_key=key,
        payload_json=payload or {},
        max_attempts=max(1, int(max_attempts)),
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        concurrent = session.scalar(select(models.RunQueue.id).where(
            models.RunQueue.idempotency_key == key,
            models.RunQueue.state.in_(ACTIVE_STATES),
        ))
        if concurrent is None:
            raise
        return int(concurrent)
    session.add(models.RunEvent(
        run_queue_id=row.id, project_id=project_id, kind="QUEUED",
        detail_json={"step": step_code, "key": key[:120]},
    ))
    session.flush()
    return int(row.id)


# ----------------------------------------------------------------------- claim


def _capacity_open(cursor, candidate, pool_caps: dict[str, int] | None) -> bool:
    """Whether this queued row may take a lease without breaking a declared limit.

    Counted inside the caller's ``BEGIN IMMEDIATE``, so the count and the write are one decision:
    two workers asking at the same moment cannot both see "one below the ceiling". A row with no
    pool and no declared parallelism is judged by its own payload alone, which means every row the
    platform queued before manifests exist behaves exactly as it did -- ``pool_caps=None`` skips the
    pool question entirely.
    """
    _queue_id, project_id, step_code, pool, payload_raw = candidate
    if pool and pool_caps:
        ceiling = pool_caps.get(str(pool))
        if ceiling is not None:
            cursor.execute(
                "SELECT COUNT(*) FROM run_queue WHERE worker_pool=? AND state IN ('CLAIMED','RUNNING')",
                (str(pool),))
            if int(cursor.fetchone()[0]) >= max(0, int(ceiling)):
                return False
    try:
        payload = json.loads(payload_raw or "{}") or {}
    except ValueError:
        payload = {}
    allowed = payload.get("max_parallel_instances")
    if isinstance(allowed, int) and allowed >= 1 and step_code:
        cursor.execute(
            "SELECT COUNT(*) FROM run_queue WHERE project_id=? AND step_code=? "
            "AND state IN ('CLAIMED','RUNNING')", (int(project_id), str(step_code)))
        if int(cursor.fetchone()[0]) >= max(1, int(allowed)):
            return False
    return True


def claim(engine: Engine, owner: str, *, lease_seconds: int = 600,
          pool_caps: dict[str, int] | None = None, scan: int = 16) -> dict | None:
    """Claim one available item for ``owner``. Returns None when the queue is empty.

    ``pool_caps`` is a pool-name to concurrent-lease ceiling map, consulted per candidate; a row
    whose pool is full is passed over rather than delayed, so the next tick tries it again once a
    lease ends. Candidates are read in the existing priority order and the first one that fits wins,
    which keeps a full pool from starving the rows behind it.
    """
    now = utc_now()
    stamp = _stamp(now)
    lease = _stamp(now + timedelta(seconds=max(30, int(lease_seconds))))
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute(
            "SELECT id, project_id, step_code, worker_pool, payload_json FROM run_queue "
            "WHERE state='QUEUED' AND available_at <= ? "
            "ORDER BY priority DESC, id ASC LIMIT ?", (stamp, max(1, int(scan))))
        picked = None
        for candidate in cur.fetchall() or []:
            if pool_caps is None:
                picked = candidate
                break
            if _capacity_open(cur, candidate, pool_caps):
                picked = candidate
                break
        if picked is None:
            cur.execute("COMMIT")
            return None
        queue_id = int(picked[0])
        cur.execute(
            "UPDATE run_queue SET state='CLAIMED', owner=?, lease_until=?, heartbeat_at=?, "
            "attempt=attempt+1, fencing_token=fencing_token+1, updated_at=? "
            "WHERE id=? AND state='QUEUED'",
            (owner, lease, stamp, stamp, queue_id))
        if cur.rowcount != 1:  # pragma: no cover - impossible under BEGIN IMMEDIATE
            cur.execute("ROLLBACK")
            return None
        cur.execute("SELECT * FROM run_queue WHERE id=?", (queue_id,))
        data = _row_dict(cur, cur.fetchone())
        _event(cur, queue_id, int(data["project_id"]), "CLAIMED",
               {"owner": owner, "attempt": int(data["attempt"])}, stamp)
        cur.execute("COMMIT")
        return data
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:  # noqa: BLE001 - no transaction left to roll back
            pass
        raise
    finally:
        restore()


def heartbeat(engine: Engine, queue_id: int, owner: str, *, lease_seconds: int = 600,
              fencing_token: int | None = None) -> bool:
    now = utc_now()
    stamp = _stamp(now)
    lease = _stamp(now + timedelta(seconds=max(30, int(lease_seconds))))
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        guard = f"WHERE id=? AND owner=? AND state IN {_ACTIVE_SQL}"
        params: list = [stamp, lease, stamp, int(queue_id), owner]
        if fencing_token is not None:
            guard += " AND fencing_token=?"
            params.append(int(fencing_token))
        cur.execute(
            f"UPDATE run_queue SET heartbeat_at=?, lease_until=?, updated_at=? {guard}",  # nosec B608 - SQL fragments are internal constants with bound parameters
            tuple(params))
        ok = cur.rowcount == 1
        cur.execute("COMMIT")
        return ok
    finally:
        restore()


def holds_lease(engine: Engine, queue_id: int, owner: str, fencing_token: int) -> bool:
    """True only while this exact claim still owns an active row."""
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT 1 FROM run_queue WHERE id=? AND owner=? AND fencing_token=? "  # nosec B608 - SQL fragments are internal constants with bound parameters
            f"AND state IN {_ACTIVE_SQL}",
            (int(queue_id), owner, int(fencing_token)))
        return cur.fetchone() is not None
    finally:
        restore()


class LeaseKeeper:
    """Renews a claimed row's lease until stopped; a lost lease sets ``lost``."""

    def __init__(self, engine: Engine, queue_id: int, owner: str, fencing_token: int,
                 *, lease_seconds: int = 600, interval_seconds: float | None = None):
        self.engine = engine
        self.queue_id = int(queue_id)
        self.owner = owner
        self.fencing_token = int(fencing_token)
        self.lease_seconds = max(30, int(lease_seconds))
        self.interval_seconds = max(
            0.05, float(interval_seconds if interval_seconds is not None
                        else self.lease_seconds / 3))
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            try:
                ok = heartbeat(self.engine, self.queue_id, self.owner,
                               lease_seconds=self.lease_seconds,
                               fencing_token=self.fencing_token)
            except Exception:  # noqa: BLE001 - a transient lock retries next tick
                continue
            if not ok:
                self.lost.set()
                return

    def start(self) -> "LeaseKeeper":
        self._thread = threading.Thread(target=self._run, name="queue-lease-keeper", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _transition(engine: Engine, queue_id: int, owner: str | None, *, sets: str,
                params: tuple, kind: str, detail: dict, require_owner: bool = True,
                fencing_token: int | None = None) -> bool:
    now = _stamp(utc_now())
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT project_id, state FROM run_queue WHERE id=?", (int(queue_id),))
        row = cur.fetchone()
        if row is None:
            cur.execute("COMMIT")
            return False
        guard = " AND owner=?" if require_owner else ""
        guard += f" AND state IN {_ACTIVE_SQL}"
        extra_params: list = []
        if require_owner:
            extra_params.append(owner)
        if fencing_token is not None:
            guard += " AND fencing_token=?"
            extra_params.append(int(fencing_token))
        cur.execute(
            f"UPDATE run_queue SET {sets}, updated_at=? WHERE id=?{guard}",  # nosec B608 - SQL fragments are internal constants with bound parameters
            (*params, now, int(queue_id), *extra_params))
        if cur.rowcount != 1:
            cur.execute("COMMIT")
            return False
        _event(cur, int(queue_id), int(row[0]), kind, detail, now)
        cur.execute("COMMIT")
        return True
    finally:
        restore()


def complete(engine: Engine, queue_id: int, owner: str, *, outcome: str,
             detail: dict | None = None, fencing_token: int | None = None) -> bool:
    return _transition(
        engine, queue_id, owner,
        sets="state=?, outcome=?, owner='', lease_until=NULL, heartbeat_at=?",
        params=(DONE, (outcome or "")[:32], _stamp(utc_now())),
        kind="DONE", detail={"outcome": outcome, **(detail or {})},
        fencing_token=fencing_token)


def fail(engine: Engine, queue_id: int, owner: str, *, error: str,
         retryable: bool = True, failure_class: str = "",
         fencing_token: int | None = None) -> bool:
    now = utc_now()
    stamp = _stamp(now)
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT project_id, attempt, max_attempts FROM run_queue WHERE id=?",
                    (int(queue_id),))
        row = cur.fetchone()
        if row is None:
            cur.execute("COMMIT")
            return False
        project_id, attempt, max_attempts = int(row[0]), int(row[1]), int(row[2])
        exhausted = (not retryable) or attempt >= max_attempts
        guard = f"id=? AND owner=? AND state IN {_ACTIVE_SQL}"
        guard_params: list = [int(queue_id), owner]
        if fencing_token is not None:
            guard += " AND fencing_token=?"
            guard_params.append(int(fencing_token))
        if exhausted:
            cur.execute(
                "UPDATE run_queue SET state=?, owner='', lease_until=NULL, last_error=?, "  # nosec B608 - SQL fragments are internal constants with bound parameters
                f"updated_at=? WHERE {guard}",
                (FAILED, (error or "")[:4000], stamp, *guard_params))
            kind = FAILED
        else:
            backoff = min(2 ** max(1, attempt), 60)
            available = _stamp(now + timedelta(seconds=backoff))
            cur.execute(
                "UPDATE run_queue SET state=?, owner='', lease_until=NULL, last_error=?, "  # nosec B608 - SQL fragments are internal constants with bound parameters
                f"available_at=?, updated_at=? WHERE {guard}",
                (QUEUED, (error or "")[:4000], available, stamp, *guard_params))
            kind = "REQUEUED"
        if cur.rowcount != 1:
            cur.execute("COMMIT")
            return False
        detail = {"error": (error or "")[:300], "attempt": attempt,
                  "retryable": bool(retryable), "exhausted": bool(exhausted)}
        if failure_class:
            detail["failure_class"] = failure_class[:40]
        _event(cur, int(queue_id), project_id, kind, detail, stamp)
        cur.execute("COMMIT")
        return True
    finally:
        restore()


def release(engine: Engine, queue_id: int, owner: str, *, delay_seconds: int = 0,
            fencing_token: int | None = None) -> None:
    """Return a claimed row to the queue without consuming an attempt.

    ``delay_seconds`` pushes ``available_at`` out, which is how a row that is waiting on a sibling
    comes back later instead of being claimed again the instant it is released.
    """
    sets = "state=?, owner='', lease_until=NULL"
    params: tuple = (QUEUED,)
    if int(delay_seconds or 0) > 0:
        sets += ", available_at=?"
        params = (QUEUED, _stamp(utc_now() + timedelta(seconds=int(delay_seconds))))
    _transition(engine, queue_id, owner, sets=sets, params=params, kind="RELEASED",
                detail={"delay_seconds": int(delay_seconds)} if int(delay_seconds or 0) > 0 else {},
                fencing_token=fencing_token)


def park(engine: Engine, queue_id: int, owner: str, *, reason: str = "",
         fencing_token: int | None = None) -> bool:
    """Park a claimed row on a human gate. The active key stays taken until a decision wakes it."""
    return _transition(engine, queue_id, owner,
                       sets="state=?, owner='', lease_until=NULL, outcome=?",
                       params=(WAITING_APPROVAL, reason[:32]),
                       kind=WAITING_APPROVAL, detail={"reason": reason},
                       fencing_token=fencing_token)


def wake(engine: Engine, queue_id: int) -> bool:
    """Move a parked row back to QUEUED after a human decision. Idempotent and ownerless."""
    now = _stamp(utc_now())
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT project_id FROM run_queue WHERE id=?", (int(queue_id),))
        row = cur.fetchone()
        if row is None:
            cur.execute("COMMIT")
            return False
        cur.execute(
            "UPDATE run_queue SET state=?, available_at=?, updated_at=? "
            "WHERE id=? AND state=?",
            (QUEUED, now, now, int(queue_id), WAITING_APPROVAL))
        if cur.rowcount != 1:
            cur.execute("COMMIT")
            return False
        _event(cur, int(queue_id), int(row[0]), "WOKEN", {}, now)
        cur.execute("COMMIT")
        return True
    finally:
        restore()


def cancel(engine: Engine, queue_id: int, *, reason: str = "") -> bool:
    now = _stamp(utc_now())
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT project_id FROM run_queue WHERE id=?", (int(queue_id),))
        row = cur.fetchone()
        if row is None:
            cur.execute("COMMIT")
            return False
        cur.execute(
            "UPDATE run_queue SET state=?, outcome=?, owner='', lease_until=NULL, updated_at=? "  # nosec B608 - SQL fragments are internal constants with bound parameters
            f"WHERE id=? AND state IN {_ACTIVE_SQL}",
            (CANCELLED, "cancelled", now, int(queue_id)))
        if cur.rowcount != 1:
            cur.execute("COMMIT")
            return False
        _event(cur, int(queue_id), int(row[0]), CANCELLED, {"reason": reason}, now)
        cur.execute("COMMIT")
        return True
    finally:
        restore()


def reclaim_expired(engine: Engine, *, limit: int = 50) -> int:
    """Re-queue (or fail) rows whose lease expired. Exactly one event per row."""
    now = utc_now()
    stamp = _stamp(now)
    conn, restore = _connect(engine)
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute(
            "SELECT id, project_id, attempt, max_attempts FROM run_queue "
            "WHERE state IN ('CLAIMED','RUNNING') AND lease_until IS NOT NULL AND lease_until < ? "
            "ORDER BY lease_until LIMIT ?", (stamp, max(1, int(limit))))
        rows = cur.fetchall()
        touched = 0
        for queue_id, project_id, attempt, max_attempts in rows:
            queue_id, project_id = int(queue_id), int(project_id)
            if int(attempt) >= int(max_attempts):
                cur.execute(
                    "UPDATE run_queue SET state=?, owner='', lease_until=NULL, last_error=?, "
                    "updated_at=? WHERE id=? AND state IN ('CLAIMED','RUNNING')",
                    (FAILED, "lease expired with no attempts left", stamp, queue_id))
                kind = FAILED
            else:
                cur.execute(
                    "UPDATE run_queue SET state=?, owner='', lease_until=NULL, updated_at=? "
                    "WHERE id=? AND state IN ('CLAIMED','RUNNING')",
                    (QUEUED, stamp, queue_id))
                kind = "RECLAIMED"
            if cur.rowcount == 1:
                _event(cur, queue_id, project_id, kind, {"attempt": int(attempt)}, stamp)
                touched += 1
        cur.execute("COMMIT")
        return touched
    finally:
        restore()


__all__ = ["BUDGET_HALTED", "CANCELLED", "CLAIMED", "DONE", "FAILED", "LeaseKeeper", "QUEUED",
           "RUNNING", "WAITING_APPROVAL", "cancel", "claim", "complete", "enqueue", "fail",
           "heartbeat", "holds_lease", "park", "reclaim_expired", "release", "wake", "worker_owner"]
