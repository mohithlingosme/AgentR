"""Atomic claim, lease, heartbeat, reclaim — proven on real SQLite files, no mocks.

Two distinct engines point at the same database file so contention is genuine rather than two
sessions sharing one connection.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from legalresearch.db import base, models
from legalresearch.db.models_queue import RunEvent, RunQueue
from legalresearch.domain.timeutils import utc_now
from legalresearch.services import queue as q

ROOT = Path(__file__).resolve().parents[1]

_CLAIM_SCRIPT = """
import json, sys
from sqlalchemy import create_engine
from legalresearch.services import queue as q
engine = create_engine(f"sqlite:///{sys.argv[1]}", future=True)
row = q.claim(engine, sys.argv[2])
print(json.dumps({"id": row["id"]} if row else None), flush=True)
"""

_HOLD_SCRIPT = """
import json, sys, time
from sqlalchemy import create_engine
from legalresearch.services import queue as q
engine = create_engine(f"sqlite:///{sys.argv[1]}", future=True)
row = q.claim(engine, "killed-worker", lease_seconds=600)
print(json.dumps({"id": row["id"]} if row else None), flush=True)
time.sleep(120)
"""


def _child_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return env



@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "queue.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}", future=True)
    base.init_schema(engine, with_fts=False)
    seed = Session(bind=engine)
    seed.add(models.ResearchProject(code="QTP", title="Queue fixture"))
    seed.commit()
    seed.close()
    return engine


@pytest.fixture()
def session(db):
    s = Session(bind=db, expire_on_commit=False)
    yield s
    s.close()


def _enqueue(session, key="k1", project_id=1, priority=100):
    session.add(RunQueue(project_id=project_id, step_code="S01", state="QUEUED", priority=priority,
                         idempotency_key=key, payload_json={}))
    session.commit()
    return session.query(RunQueue).filter_by(idempotency_key=key).one()


def test_two_engines_claim_the_same_item_once(db, tmp_path, session):
    row = _enqueue(session)
    other = create_engine(f"sqlite:///{tmp_path / 'queue.db'}", future=True)
    first = q.claim(db, "worker-a")
    second = q.claim(other, "worker-b")
    assert first is not None and first["id"] == row.id
    assert second is None


def test_duplicate_enqueue_collapses_to_one_active_row(session):
    first = q.enqueue(session, project_id=1, step_code="S01", idempotency_key="same", payload={})
    second = q.enqueue(session, project_id=1, step_code="S01", idempotency_key="same", payload={})
    session.commit()
    assert first == second
    assert session.query(RunQueue).count() == 1
    assert session.query(RunEvent).filter_by(kind="QUEUED").count() >= 1


def test_expired_lease_is_reclaimed_exactly_once(db, session):
    row = _enqueue(session)
    claimed = q.claim(db, "worker-a", lease_seconds=1)
    assert claimed["state"] == "CLAIMED"
    past = (utc_now() - timedelta(minutes=5))
    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": past.strftime("%Y-%m-%d %H:%M:%S.%f"), "i": row.id})
    assert q.reclaim_expired(db) == 1
    assert q.reclaim_expired(db) == 0
    session.expire_all()
    refreshed = session.get(RunQueue, row.id)
    assert refreshed.state == "QUEUED"
    assert session.query(RunEvent).filter_by(run_queue_id=row.id, kind="RECLAIMED").count() == 1


def test_non_owner_cannot_heartbeat_or_complete(db, session):
    _enqueue(session)
    claimed = q.claim(db, "owner-1")
    assert claimed is not None
    assert q.heartbeat(db, claimed["id"], "owner-2") is False
    assert q.complete(db, claimed["id"], "owner-2", outcome="ok") is False
    assert q.heartbeat(db, claimed["id"], "owner-1") is True
    assert q.complete(db, claimed["id"], "owner-1", outcome="ok") is True


def test_claim_index_is_used_and_partial_unique_index_exists(db):
    with db.connect() as conn:
        plan = " ".join(
            str(r[-1]) for r in conn.execute(text(
                "EXPLAIN QUERY PLAN SELECT id FROM run_queue WHERE state='QUEUED' "
                "AND available_at <= '2099-01-01 00:00:00.000000' "
                "ORDER BY priority DESC, id ASC LIMIT 1")))
    assert "ix_run_queue_claim" in plan
    assert "TEMP B-TREE" not in plan or "COVERING INDEX" in plan

    with db.connect() as conn:
        names = {r[0] for r in conn.execute(text(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='run_queue'"))}
        ddl = conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE name='ux_run_queue_active_idem'")).scalar()
    assert "ux_run_queue_active_idem" in names
    assert ddl is not None and "WHERE state IN" in ddl


def test_fail_requeues_then_gives_up(db, session):
    _enqueue(session)
    claimed = q.claim(db, "w")
    queue_id = claimed["id"]
    assert q.fail(db, queue_id, "w", error="boom", retryable=True) is True

    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET available_at=:p WHERE id=:i"),
                     {"p": (utc_now() - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                      "i": queue_id})
    claimed = q.claim(db, "w")
    assert claimed["attempt"] == 2
    assert q.fail(db, claimed["id"], "w", error="boom again", retryable=True) is True

    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET available_at=:p WHERE id=:i"),
                     {"p": (utc_now() - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                      "i": queue_id})
    claimed = q.claim(db, "w")
    assert claimed["attempt"] == 3
    assert q.fail(db, claimed["id"], "w", error="third", retryable=True) is True
    session.expire_all()
    assert session.get(RunQueue, queue_id).state == "FAILED"


def test_park_and_wake_keep_the_key_active(db, session):
    _enqueue(session)
    claimed = q.claim(db, "w")
    assert q.park(db, claimed["id"], "w", reason="FINAL_THESIS") is True
    assert q.claim(db, "w") is None  # parked rows are not claimable
    assert q.wake(db, claimed["id"]) is True
    assert q.wake(db, claimed["id"]) is False
    assert q.claim(db, "w") is not None


def test_two_os_processes_claim_a_row_once(db, session):
    row = _enqueue(session, key="cross-process")
    path = str(db.url.database)
    procs = [
        subprocess.Popen([sys.executable, "-c", _CLAIM_SCRIPT, path, f"proc-{i}"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, cwd=ROOT, env=_child_env())
        for i in range(2)
    ]
    results = [json.loads(p.communicate(timeout=90)[0].strip().splitlines()[-1])
               for p in procs]
    claimed_ids = [r["id"] if r else None for r in results]
    assert claimed_ids.count(row.id) == 1, f"exactly one process must win, got {claimed_ids}"
    assert claimed_ids.count(None) == 1


def test_a_force_killed_worker_lease_is_reclaimed_once(db, session):
    row = _enqueue(session, key="killed")
    path = str(db.url.database)
    proc = subprocess.Popen([sys.executable, "-c", _HOLD_SCRIPT, path],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=ROOT, env=_child_env())
    try:
        claimed = json.loads(proc.stdout.readline().strip())
        assert claimed is not None and claimed["id"] == row.id
        # Killed from outside, with no chance to clean up: that is the whole point of the test, and
        # `Popen.kill()` does it on every platform (SIGKILL on POSIX, TerminateProcess on Windows).
        # This used to shell out to Windows `taskkill`, which does not exist on the Linux runners,
        # so the release-blocking job errored here instead of proving the reclaim.
        proc.kill()
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:  # pragma: no cover - only reached if the kill above is refused
            proc.kill()
    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                      "i": row.id})
    assert q.reclaim_expired(db) == 1
    assert q.reclaim_expired(db) == 0
    session.expire_all()
    assert session.get(RunQueue, row.id).state == "QUEUED"
    assert session.query(RunEvent).filter_by(run_queue_id=row.id, kind="RECLAIMED").count() == 1


def test_fencing_token_rejects_a_stale_claim_for_every_transition(db, session):
    row = _enqueue(session, key="fenced")
    first = q.claim(db, "worker-a")
    assert first is not None and first["fencing_token"] == 1
    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                      "i": row.id})
    assert q.reclaim_expired(db) == 1

    second = q.claim(db, "worker-a")
    assert second is not None
    assert second["fencing_token"] == 2 and second["attempt"] == 2
    stale_token, live_token = first["fencing_token"], second["fencing_token"]
    assert q.holds_lease(db, row.id, "worker-a", stale_token) is False
    assert q.holds_lease(db, row.id, "worker-a", live_token) is True

    assert q.heartbeat(db, row.id, "worker-a", fencing_token=stale_token) is False
    assert q.complete(db, row.id, "worker-a", outcome="stale", fencing_token=stale_token) is False
    assert q.fail(db, row.id, "worker-a", error="stale", fencing_token=stale_token) is False
    assert q.park(db, row.id, "worker-a", reason="stale", fencing_token=stale_token) is False
    q.release(db, row.id, "worker-a", fencing_token=stale_token)

    session.expire_all()
    still_claimed = session.get(RunQueue, row.id)
    assert still_claimed.state == "CLAIMED"
    assert still_claimed.owner == "worker-a"
    assert still_claimed.fencing_token == live_token
    assert still_claimed.outcome in (None, "")

    assert q.complete(db, row.id, "worker-a", outcome="ok", fencing_token=live_token) is True
    session.expire_all()
    assert session.get(RunQueue, row.id).state == "DONE"
    assert q.complete(db, row.id, "worker-a", outcome="again", fencing_token=live_token) is False


def test_lease_keeper_renews_and_detects_a_lost_lease(db, session):
    row = _enqueue(session, key="keeper")
    claimed = q.claim(db, "keeper-owner", lease_seconds=30)
    assert claimed is not None
    token = claimed["fencing_token"]

    def heartbeat_stamp():
        with db.connect() as conn:
            return conn.execute(
                text("SELECT heartbeat_at FROM run_queue WHERE id=:i"), {"i": row.id}).scalar()

    initial = heartbeat_stamp()
    keeper = q.LeaseKeeper(
        db, row.id, "keeper-owner", token, lease_seconds=30, interval_seconds=0.05).start()
    try:
        deadline = time.time() + 3
        renewed = False
        while time.time() < deadline:
            if heartbeat_stamp() != initial:
                renewed = True
                break
            time.sleep(0.02)
        assert renewed, "the keeper must heartbeat before the lease can expire"

        # Another claim supersedes this one; the old keeper must notice it lost the row.
        with db.begin() as conn:
            conn.execute(text(
                "UPDATE run_queue SET fencing_token=fencing_token+1 WHERE id=:i"), {"i": row.id})
        assert keeper.lost.wait(3), "a superseded keeper must mark its lease lost"
        assert q.holds_lease(db, row.id, "keeper-owner", token) is False
    finally:
        keeper.stop()


def test_fail_event_records_retryable_classification_and_exhaustion(db, session):
    row = _enqueue(session, key="classified")
    claimed = q.claim(db, "w")
    assert q.fail(db, claimed["id"], "w", error="ValueError: bad payload", retryable=False,
                  failure_class="invalid_input", fencing_token=claimed["fencing_token"]) is True
    session.expire_all()
    assert session.get(RunQueue, row.id).state == "FAILED"
    event = session.query(RunEvent).filter_by(run_queue_id=row.id, kind="FAILED").one()
    assert event.detail_json["retryable"] is False
    assert event.detail_json["exhausted"] is True
    assert event.detail_json["failure_class"] == "invalid_input"
    assert event.detail_json["attempt"] == 1


def test_fail_event_marks_a_retryable_requeue_as_not_exhausted(db, session):
    row = _enqueue(session, key="retryable")
    claimed = q.claim(db, "w")
    assert q.fail(db, claimed["id"], "w", error="TimeoutError: slow", retryable=True,
                  failure_class="transient", fencing_token=claimed["fencing_token"]) is True
    session.expire_all()
    assert session.get(RunQueue, row.id).state == "QUEUED"
    event = session.query(RunEvent).filter_by(run_queue_id=row.id, kind="REQUEUED").one()
    assert event.detail_json["retryable"] is True
    assert event.detail_json["exhausted"] is False
    assert event.detail_json["failure_class"] == "transient"


def test_a_stale_owner_cannot_complete_after_reclaim(db, session):
    row = _enqueue(session, key="stale-complete")
    claimed = q.claim(db, "owner-a")
    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                      "i": row.id})
    assert q.reclaim_expired(db) == 1
    assert q.complete(db, row.id, "owner-a", outcome="late",
                      fencing_token=claimed["fencing_token"]) is False
    assert q.heartbeat(db, row.id, "owner-a", fencing_token=claimed["fencing_token"]) is False
    session.expire_all()
    refreshed = session.get(RunQueue, row.id)
    assert refreshed.state == "QUEUED" and refreshed.owner == ""


def test_completing_before_reclaim_wins_and_leaves_nothing_to_reclaim(db, session):
    row = _enqueue(session, key="complete-wins")
    claimed = q.claim(db, "owner-b")
    with db.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f"),
                      "i": row.id})
    assert q.complete(db, row.id, "owner-b", outcome="ok",
                      fencing_token=claimed["fencing_token"]) is True
    assert q.reclaim_expired(db) == 0
    session.expire_all()
    assert session.get(RunQueue, row.id).state == "DONE"
