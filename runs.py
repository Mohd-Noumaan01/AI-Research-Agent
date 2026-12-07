"""Durable run history and exclusive worker ownership.

One application worker owns the scheduler and pipeline. PostgreSQL uses a
session advisory lock across hosts; SQLite uses an OS lock beside the database.
"""
import json
import os
import time
import uuid
from contextlib import contextmanager
import database as db

_owner = None

@contextmanager
def cursor():
    conn = db.get_connection()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_runs():
    with cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS research_runs (
            id TEXT PRIMARY KEY, started_at DOUBLE PRECISION NOT NULL,
            finished_at DOUBLE PRECISION, state TEXT NOT NULL,
            trigger_name TEXT NOT NULL, snapshot TEXT NOT NULL)""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_runs_started ON research_runs(started_at)")

def acquire_worker():
    global _owner
    if _owner is not None:
        raise RuntimeError("Worker ownership already acquired")
    if db.is_postgres():
        conn = db.get_connection()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(732046219)")
                if not cur.fetchone()[0]:
                    raise RuntimeError("Another research worker is running; use one worker")
            _owner = conn
        except Exception:
            conn.close()
            raise
    else:
        handle = open(db.DB_NAME + ".worker.lock", "a+b")
        try:
            if handle.seek(0, 2) == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise RuntimeError("Another research worker is running; use one worker")
        _owner = handle

def release_worker():
    global _owner
    if _owner is not None:
        _owner.close()
        _owner = None

def save(snapshot, trigger_name="manual"):
    payload = json.dumps(snapshot, default=str)
    with cursor() as cur:
        cur.execute(db._format_query("""INSERT INTO research_runs
            (id, started_at, finished_at, state, trigger_name, snapshot)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET
            finished_at=excluded.finished_at, state=excluded.state, snapshot=excluded.snapshot"""),
            (snapshot["run_id"], snapshot["started_at"], snapshot.get("finished_at"),
             snapshot["state"], trigger_name, payload))

def history(limit=20):
    with cursor() as cur:
        cur.execute(db._format_query("SELECT snapshot FROM research_runs ORDER BY started_at DESC LIMIT ?"), (limit,))
        return [json.loads(row[0]) for row in cur.fetchall()]

def recover_interrupted():
    # Only called after acquiring exclusive ownership: previous worker has exited.
    with cursor() as cur:
        cur.execute("SELECT snapshot FROM research_runs WHERE state='running'")
        snapshots = [json.loads(row[0]) for row in cur.fetchall()]
    for snapshot in snapshots:
        snapshot.update(running=False, state="interrupted", finished_at=time.time(),
                        error="Worker stopped before this run completed.", detail="Run interrupted; start a new run to retry.")
        save(snapshot)

def new_id():
    return uuid.uuid4().hex
