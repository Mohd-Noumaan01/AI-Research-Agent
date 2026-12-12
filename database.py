import os
import config
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Optional, Any

DB_NAME = str(config.ROOT / os.getenv("SQLITE_PATH", "research.db"))
DATABASE_URL = os.getenv("DATABASE_URL")

VALID_STATUSES = [
    "Needs Verification",
    "Verified",
    "Approved",
    "Rejected",
    "Duplicate",
]

VALID_CONFIDENCES = ["high", "medium", "low"]

# Try importing psycopg2 for optional PostgreSQL support (e.g. Render hosted DB)
try:
    import psycopg2
    import psycopg2.extras
    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False


def is_postgres() -> bool:
    """Returns True if DATABASE_URL points to a PostgreSQL database and driver is available."""
    if DATABASE_URL and not HAS_PSYCOPG2:
        raise RuntimeError("DATABASE_URL requires the PostgreSQL driver")
    if not DATABASE_URL:
        return False
    if not DATABASE_URL.startswith(("postgres://", "postgresql://")):
        raise ValueError("DATABASE_URL must use PostgreSQL")
    return DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://")


def get_connection():
    """Helper function to open a database connection with dictionary-like row access."""
    if is_postgres():
        # Standardize connection string for Render (postgres:// -> postgresql://)
        conn_str = DATABASE_URL
        if conn_str.startswith("postgres://"):
            conn_str = "postgresql://" + conn_str[len("postgres://"):]
        conn = psycopg2.connect(conn_str, connect_timeout=10)
        return conn
    else:
        conn = sqlite3.connect(DB_NAME)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.row_factory = sqlite3.Row
        return conn


def _format_query(sql: str) -> str:
    """Translates parameter placeholders between SQLite (?) and PostgreSQL (%s)."""
    if is_postgres():
        return sql.replace("?", "%s")
    return sql


def init_db() -> None:
    """Initializes the database, creates topics and agent_steps tables,

    runs safe column migrations for both SQLite and PostgreSQL, and backfills confidence fields.
    """
    # Back up an existing SQLite database before upgrading its schema.
    if not is_postgres() and Path(DB_NAME).exists() and Path(DB_NAME).stat().st_size:
        with_backup = sqlite3.connect(DB_NAME)
        try:
            if with_backup.execute("PRAGMA user_version").fetchone()[0] < 3:
                folder = Path(DB_NAME).parent / "backups"
                folder.mkdir(exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
                target = sqlite3.connect(str(folder / f"research_before_v3_{stamp}.db"))
                try:
                    with_backup.backup(target)
                finally:
                    target.close()
        finally:
            with_backup.close()
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # 1. Topics table
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS topics (
                        id SERIAL PRIMARY KEY,
                        title TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        summary TEXT,
                        evidence TEXT,
                        status VARCHAR(50) NOT NULL DEFAULT 'Needs Verification',
                        score REAL DEFAULT 0.0,
                        published_date TEXT,
                        primary_source_url TEXT,
                        primary_source_name TEXT,
                        secondary_source_url TEXT,
                        secondary_source_name TEXT,
                        key_points TEXT,
                        confidence VARCHAR(20) DEFAULT 'medium',
                        confidence_reason TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                # Ensure new columns exist
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS published_date TEXT;")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS primary_source_url TEXT;")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS primary_source_name TEXT;")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS secondary_source_url TEXT;")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS secondary_source_name TEXT;")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS key_points TEXT;")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS confidence VARCHAR(20) DEFAULT 'medium';")
                cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS confidence_reason TEXT;")

                # 2. Agent steps table
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS agent_steps (
                        id SERIAL PRIMARY KEY,
                        record_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
                        run_id VARCHAR(100),
                        step VARCHAR(100) NOT NULL,
                        detail TEXT,
                        result VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                cur.execute("CREATE INDEX IF NOT EXISTS idx_agent_steps_record_id ON agent_steps(record_id);")

                # 3. Safe Backfill confidence for historical rows
                cur.execute(
                    """
                    UPDATE topics SET confidence='low', confidence_reason='Historical record: evidence has not been assessed under the current verification checks.' WHERE confidence_reason IS NULL OR confidence_reason = '' OR confidence IS NULL;
                    """
                )
            conn.commit()
        else:
            with conn:
                # 1. Topics table (SQLite)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS topics (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        summary TEXT,
                        evidence TEXT,
                        status TEXT NOT NULL DEFAULT 'Needs Verification' CHECK(status IN ('Needs Verification', 'Verified', 'Approved', 'Rejected', 'Duplicate')),
                        score REAL DEFAULT 0.0,
                        published_date TEXT,
                        primary_source_url TEXT,
                        primary_source_name TEXT,
                        secondary_source_url TEXT,
                        secondary_source_name TEXT,
                        key_points TEXT,
                        confidence TEXT DEFAULT 'medium',
                        confidence_reason TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )

                # Ensure columns exist in SQLite
                cursor = conn.cursor()
                cursor.execute("PRAGMA table_info(topics)")
                existing_columns = {row["name"] for row in cursor.fetchall()}

                new_columns = [
                    ("published_date", "TEXT"),
                    ("primary_source_url", "TEXT"),
                    ("primary_source_name", "TEXT"),
                    ("secondary_source_url", "TEXT"),
                    ("secondary_source_name", "TEXT"),
                    ("key_points", "TEXT"),
                    ("confidence", "TEXT DEFAULT 'medium'"),
                    ("confidence_reason", "TEXT"),
                ]

                for col_name, col_type in new_columns:
                    if col_name not in existing_columns:
                        conn.execute(f"ALTER TABLE topics ADD COLUMN {col_name} {col_type}")

                # 2. Agent Steps Table (SQLite)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS agent_steps (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        record_id INTEGER NOT NULL,
                        run_id TEXT,
                        step TEXT NOT NULL,
                        detail TEXT,
                        result TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY (record_id) REFERENCES topics(id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_steps_record_id ON agent_steps(record_id);")

                # 3. Safe Backfill confidence for historical rows in SQLite
                conn.execute(
                    """
                    UPDATE topics SET confidence='low', confidence_reason='Historical record: evidence has not been assessed under the current verification checks.' WHERE confidence_reason IS NULL OR confidence_reason = '' OR confidence IS NULL;
                    """
                )
    finally:
        conn.close()
    init_topic_keys()
    if not is_postgres():
        conn = get_connection()
        try:
            conn.execute("PRAGMA user_version=3")
        finally:
            conn.close()


def canonical_url(url):
    parsed = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/") or "/",
                       urlencode(sorted(query)), ""))


def init_topic_keys():
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS topic_keys (canonical_url TEXT PRIMARY KEY)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_topics_status_created ON topics(status, created_at)")
        identity = "SERIAL PRIMARY KEY" if is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
        cur.execute(f"""CREATE TABLE IF NOT EXISTS review_events (
            id {identity}, topic_id INTEGER NOT NULL REFERENCES topics(id),
            previous_status TEXT NOT NULL, new_status TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        if is_postgres():
            cur.execute("ALTER TABLE topics ADD COLUMN IF NOT EXISTS evidence_status TEXT")
        else:
            cur.execute("PRAGMA table_info(topics)")
            if "evidence_status" not in {row[1] for row in cur.fetchall()}:
                cur.execute("ALTER TABLE topics ADD COLUMN evidence_status TEXT")
        cur.execute("""UPDATE topics SET evidence_status=CASE
            WHEN status='Verified' THEN 'Source supported'
            WHEN status IN ('Approved','Rejected') AND
              (SELECT previous_status FROM review_events WHERE topic_id=topics.id
               AND previous_status IN ('Verified','Needs Verification') ORDER BY id DESC LIMIT 1)='Verified'
              THEN 'Source supported'
            ELSE 'Needs verification' END WHERE evidence_status IS NULL""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_steps_run_record ON agent_steps(run_id,record_id)")
        cur.execute("SELECT source_url FROM topics")
        urls = [row[0] for row in cur.fetchall()]
        for url in urls:
            cur.execute(_format_query("INSERT INTO topic_keys(canonical_url) VALUES (?) ON CONFLICT DO NOTHING"), (canonical_url(url),))
        conn.commit()
    finally:
        conn.close()


def _insert_trace(cur, record_id, trace_steps):
    for step in trace_steps or []:
        cur.execute(_format_query("INSERT INTO agent_steps(record_id,run_id,step,detail,result) VALUES (?,?,?,?,?)"),
                    (record_id, step.get("run_id"), step["step"], step.get("detail"), step.get("result")))
    if trace_steps is not None:
        cur.execute(_format_query("INSERT INTO agent_steps(record_id,run_id,step,detail,result) VALUES (?,?,?,?,?)"),
                    (record_id, trace_steps[0].get("run_id") if trace_steps else None,
                     "save_record", f"Saved topic #{record_id} and its recorded steps in one transaction", "saved"))


def update_brief(original, changes):
    """Save refreshed text and an audit step together; reject stale updates."""
    conn = get_connection()
    try:
        fields = ["summary", "key_points", "evidence", "confidence", "confidence_reason", "status"]
        cur = conn.cursor()
        cur.execute(_format_query("UPDATE topics SET " + ",".join(field + "=?" for field in fields) + ",evidence_status=?"
                    + " WHERE id=? AND status=? AND COALESCE(summary,'')=?"),
                    [changes[field] for field in fields] + ["Source supported" if changes["status"] == "Verified" else "Needs verification", original["id"], original["status"], original.get("summary") or ""])
        if not cur.rowcount:
            raise ValueError("The record changed while refreshing. Reload it before trying again.")
        cur.execute(_format_query("INSERT INTO agent_steps(record_id,step,detail,result) VALUES (?,?,?,?)"),
                    (original["id"], "refresh_brief", "Refreshed content brief from retrieved source. Previous editorial approval requires renewed review. " + changes["evidence"], "updated"))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def page_topics(status=None, query="", source="", since=None, until=None, page=1, page_size=20, run_id=None):
    query, source = query.strip(), source.strip()
    conditions, params = [], []
    if run_id:
        conditions.append("id IN (SELECT record_id FROM agent_steps WHERE run_id=? AND step='save_record')")
        params.append(run_id)
    if status == "Pending":
        conditions.append("status IN ('Needs Verification','Verified')")
    elif status == "All":
        conditions.append("status != 'Duplicate'")
    elif status:
        conditions.append("status = ?")
        params.append(status)
    if query:
        conditions.append("(LOWER(title) LIKE ? OR LOWER(COALESCE(summary,'')) LIKE ? OR LOWER(COALESCE(evidence,'')) LIKE ?)")
        params.extend(["%" + query.lower() + "%"] * 3)
    if source:
        conditions.append("(LOWER(COALESCE(primary_source_name,'')) LIKE ? OR LOWER(COALESCE(secondary_source_name,'')) LIKE ?)")
        params.extend(["%" + source.lower() + "%"] * 2)
    for bound, operator in ((since, ">="), (until, "<=")):
        if bound:
            conditions.append(f"published_date {operator} ?")
            params.append(bound)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_format_query("SELECT COUNT(*) FROM topics" + where), params)
        total = cur.fetchone()[0]
        cur.execute("SELECT status,COUNT(*) FROM topics GROUP BY status")
        counts = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute(_format_query("SELECT * FROM topics" + where + " ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?"),
                    params + [page_size, (page - 1) * page_size])
        columns = [col[0] for col in cur.description]
        items = [dict(zip(columns, row)) for row in cur.fetchall()]
        return {"items":items,"total":total,"page":page,"page_size":page_size,"counts":counts}
    finally:
        conn.close()


def review_topic(topic_id, new_status=None, undo_event=None):
    """Record a human decision or reverse the latest decision atomically."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        if not is_postgres():
            cur.execute("BEGIN IMMEDIATE")
        cur.execute(_format_query("SELECT * FROM topics WHERE id = ?" + (" FOR UPDATE" if is_postgres() else "")), (topic_id,))
        row = cur.fetchone()
        if not row:
            return None
        topic = dict(zip([column[0] for column in cur.description], row))
        previous = topic["status"]
        if undo_event is not None:
            cur.execute(_format_query("SELECT id,previous_status,new_status FROM review_events WHERE topic_id=? ORDER BY id DESC LIMIT 1"), (topic_id,))
            event = cur.fetchone()
            if not event or event[0] != undo_event or event[2] != previous:
                raise ValueError("A newer decision exists; refresh before undoing")
            new_status = event[1]
        if new_status not in VALID_STATUSES:
            raise ValueError("Invalid review status")
        if new_status == previous == "Approved" and undo_event is None:
            cur.execute(_format_query("SELECT id,previous_status FROM review_events WHERE topic_id=? ORDER BY id DESC LIMIT 1"), (topic_id,))
            existing = cur.fetchone()
            if existing:
                conn.commit()
                return {"topic_id":topic_id,"status":previous,"previous_status":existing[1],"event_id":existing[0]}

        cur.execute(_format_query("UPDATE topics SET status=? WHERE id=?"), (new_status, topic_id))
        sql = "INSERT INTO review_events(topic_id,previous_status,new_status) VALUES (?,?,?)"
        cur.execute(_format_query(sql) + (" RETURNING id" if is_postgres() else ""), (topic_id, previous, new_status))
        event_id = cur.fetchone()[0] if is_postgres() else cur.lastrowid
        conn.commit()
        return {"topic_id": topic_id, "status": new_status, "previous_status": previous, "event_id": event_id}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_topic(
    title: str,
    source_url: str,
    summary: str = "",
    evidence: str = "",
    status: str = "Needs Verification",
    score: float = 0.0,
    published_date: Optional[str] = None,
    primary_source_url: Optional[str] = None,
    primary_source_name: Optional[str] = None,
    secondary_source_url: Optional[str] = None,
    secondary_source_name: Optional[str] = None,
    key_points: Optional[str] = None,
    confidence: str = "medium",
    confidence_reason: Optional[str] = None,
    trace_steps: Optional[List[Dict[str, Any]]] = None,
) -> int:
    """Inserts a new topic into the database and returns its new ID."""
    if isinstance(status, (int, float)) and isinstance(score, str):
        score, status = status, score

    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Must be one of: {', '.join(VALID_STATUSES)}")

    conf_clean = (confidence or "medium").lower()
    if conf_clean not in VALID_CONFIDENCES:
        conf_clean = "medium"

    sql = """
        INSERT INTO topics (
            title, source_url, summary, evidence, status, score,
            published_date, primary_source_url, primary_source_name,
            secondary_source_url, secondary_source_name, key_points,
            confidence, confidence_reason, evidence_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = (
        title, source_url, summary, evidence, status, score,
        published_date, primary_source_url, primary_source_name,
        secondary_source_url, secondary_source_name, key_points,
        conf_clean, confidence_reason, "Source supported" if status == "Verified" else "Needs verification"
    )

    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(_format_query("INSERT INTO topic_keys(canonical_url) VALUES (?)"), (canonical_url(source_url),))
                cur.execute(_format_query(sql) + " RETURNING id;", params)
                new_id = cur.fetchone()["id"]
                _insert_trace(cur, new_id, trace_steps)
            conn.commit()
            return new_id
        else:
            with conn:
                conn.execute("INSERT INTO topic_keys(canonical_url) VALUES (?)", (canonical_url(source_url),))
                cursor = conn.execute(sql, params)
                new_id = cursor.lastrowid
                _insert_trace(conn.cursor(), new_id, trace_steps)
                return new_id
    finally:
        conn.close()


def add_agent_step(
    record_id: int,
    step: str,
    detail: Optional[str] = None,
    result: Optional[str] = None,
    run_id: Optional[str] = None,
) -> int:
    """Records an action step for a research topic in agent_steps table."""
    sql = """
        INSERT INTO agent_steps (record_id, run_id, step, detail, result)
        VALUES (?, ?, ?, ?, ?)
    """
    params = (record_id, run_id, step, detail, result)

    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(_format_query(sql) + " RETURNING id;", params)
                new_id = cur.fetchone()["id"]
            conn.commit()
            return new_id
        else:
            with conn:
                cursor = conn.execute(sql, params)
                return cursor.lastrowid
    finally:
        conn.close()


def add_agent_steps_batch(steps: List[Dict[str, Any]]) -> None:
    """Inserts a list of step dictionaries into agent_steps table."""
    if not steps:
        return
    sql = """
        INSERT INTO agent_steps (record_id, run_id, step, detail, result)
        VALUES (?, ?, ?, ?, ?)
    """
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor() as cur:
                data = [
                    (s["record_id"], s.get("run_id"), s["step"], s.get("detail"), s.get("result"))
                    for s in steps
                ]
                psycopg2.extras.execute_batch(cur, _format_query(sql), data)
            conn.commit()
        else:
            with conn:
                data = [
                    (s["record_id"], s.get("run_id"), s["step"], s.get("detail"), s.get("result"))
                    for s in steps
                ]
                conn.executemany(sql, data)
    finally:
        conn.close()


def get_topics(status: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieves topics from the database, optionally filtered by status."""
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if status:
                    cur.execute("SELECT * FROM topics WHERE status = %s ORDER BY created_at DESC", (status,))
                else:
                    cur.execute("SELECT * FROM topics ORDER BY created_at DESC")
                return [dict(r) for r in cur.fetchall()]
        else:
            cursor = conn.cursor()
            if status:
                cursor.execute("SELECT * FROM topics WHERE status = ? ORDER BY created_at DESC", (status,))
            else:
                cursor.execute("SELECT * FROM topics ORDER BY created_at DESC")
            return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def get_topic_by_id(topic_id: int) -> Optional[Dict[str, Any]]:
    """Retrieves a single topic by its integer ID."""
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM topics WHERE id = %s LIMIT 1", (topic_id,))
                row = cur.fetchone()
                return dict(row) if row else None
        else:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM topics WHERE id = ? LIMIT 1", (topic_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def get_topic_trace(record_id: int) -> List[Dict[str, Any]]:
    """Retrieves all agent action steps for a topic ordered by creation."""
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM agent_steps WHERE record_id = %s ORDER BY id ASC", (record_id,))
                return [dict(r) for r in cur.fetchall()]
        else:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM agent_steps WHERE record_id = ? ORDER BY id ASC", (record_id,))
            return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def update_status(id: int, status: str) -> bool:
    """Updates the status of an existing topic by its ID."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Must be one of: {', '.join(VALID_STATUSES)}")

    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor() as cur:
                cur.execute("UPDATE topics SET status = %s WHERE id = %s", (status, id))
                updated = cur.rowcount > 0
            conn.commit()
            return updated
        else:
            with conn:
                cursor = conn.execute("UPDATE topics SET status = ? WHERE id = ?", (status, id))
                return cursor.rowcount > 0
    finally:
        conn.close()


def url_exists(url: str) -> bool:
    """Checks if a topic with the given source URL already exists."""
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM topic_keys WHERE canonical_url = %s LIMIT 1", (canonical_url(url),))
                return cur.fetchone() is not None
        else:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM topic_keys WHERE canonical_url = ? LIMIT 1", (canonical_url(url),))
            return cursor.fetchone() is not None
    finally:
        conn.close()


def get_last_run_time() -> Optional[str]:
    """Returns the newest created_at timestamp from topics, or None if table is empty."""
    conn = get_connection()
    try:
        if is_postgres():
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT created_at FROM topics ORDER BY created_at DESC LIMIT 1")
                row = cur.fetchone()
                return str(row["created_at"]) if row else None
        else:
            cursor = conn.cursor()
            cursor.execute("SELECT created_at FROM topics ORDER BY created_at DESC LIMIT 1")
            row = cursor.fetchone()
            return str(row["created_at"]) if row else None
    finally:
        conn.close()


if __name__ == "__main__":
    print("Testing database setup and safe migration...")
    init_db()
    print("[OK] Database initialized.")
    topics = get_topics()
    print(f"[OK] Total topics in DB: {len(topics)}")
    if topics:
        sample = topics[0]
        print(f"Sample Topic #{sample['id']}: '{sample['title'][:40]}...'")
        print(f"  Confidence: {sample.get('confidence')} | Reason: {sample.get('confidence_reason')}")
        trace = get_topic_trace(sample["id"])
        print(f"  Trace steps count: {len(trace)}")
