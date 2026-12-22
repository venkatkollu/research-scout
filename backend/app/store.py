"""SQLite persistence: jobs, progress events, artifacts, campaigns and connector tokens.

One connection, WAL mode, short transactions. At this scale (a handful of concurrent
jobs, a few thousand rows) this is faster and simpler than an ORM. Connector tokens
are stored here encrypted with Fernet (see ``app/oauth.py``).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Any

from .config import DB_PATH
from .core.emails import EMAIL_SOURCE_RANK

_lock = threading.RLock()
#: Public alias so sibling modules (campaigns.py) can share the connection's lock.
db_lock = _lock
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    topic       TEXT NOT NULL,
    params      TEXT NOT NULL,
    status      TEXT NOT NULL,
    stage       TEXT NOT NULL DEFAULT 'queued',
    progress    REAL NOT NULL DEFAULT 0,
    error       TEXT,
    created_at  REAL NOT NULL,
    finished_at REAL,
    stats       TEXT,
    search_key  TEXT
);
CREATE TABLE IF NOT EXISTS events (
    seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id  TEXT NOT NULL,
    ts      REAL NOT NULL,
    stage   TEXT NOT NULL,
    message TEXT NOT NULL,
    data    TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id, seq);
CREATE TABLE IF NOT EXISTS artifacts (
    job_id   TEXT PRIMARY KEY,
    authors  TEXT NOT NULL,
    papers   TEXT NOT NULL,
    coverage TEXT NOT NULL,
    venues   TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS http_cache (
    key        TEXT PRIMARY KEY,
    body       TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cache_age ON http_cache(created_at);
-- Addresses any pass has ever found, keyed by ORCID or by (paper, author name).
-- Deliberately survives runs and cache clears: an address found once is reused for
-- free by every later search, so the contactable lead pool grows over time.
CREATE TABLE IF NOT EXISTS author_emails (
    key        TEXT PRIMARY KEY,
    email      TEXT NOT NULL,
    source     TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS campaigns (
    id          TEXT PRIMARY KEY,
    job_id      TEXT NOT NULL,
    name        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'draft',
    config      TEXT NOT NULL,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_campaigns_job ON campaigns(job_id);
CREATE TABLE IF NOT EXISTS contacts (
    id             TEXT PRIMARY KEY,
    campaign_id    TEXT NOT NULL,
    researcher_id  TEXT,
    name           TEXT NOT NULL,
    email          TEXT NOT NULL,
    institution    TEXT,
    country        TEXT,
    country_code   TEXT,
    topic          TEXT,
    orcid          TEXT,
    citation_count INTEGER NOT NULL DEFAULT 0,
    paper_count    INTEGER NOT NULL DEFAULT 0,
    payload        TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',
    followups_sent INTEGER NOT NULL DEFAULT 0,
    last_sent_at   REAL,
    reply_at       REAL,
    reply_snippet  TEXT,
    reply_from     TEXT,
    bounced_at     REAL,
    handed_off_at  REAL,
    handed_off_to  TEXT,
    reply_class    TEXT,
    reply_confidence REAL,
    relevance_score REAL NOT NULL DEFAULT 0,
    relevance_components TEXT,
    email_checks   TEXT,
    verified       INTEGER NOT NULL DEFAULT 0,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contacts_campaign ON contacts(campaign_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_contacts_email ON contacts(campaign_id, email);
CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    campaign_id     TEXT NOT NULL,
    contact_id      TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'initial',
    step            INTEGER NOT NULL DEFAULT 1,
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    generated_by    TEXT NOT NULL DEFAULT 'template',
    status          TEXT NOT NULL DEFAULT 'draft',
    error           TEXT,
    rfc_message_id  TEXT,
    sent_at         REAL,
    needs_review    INTEGER NOT NULL DEFAULT 0,
    review_note     TEXT,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_campaign ON messages(campaign_id, status);
CREATE INDEX IF NOT EXISTS idx_messages_contact ON messages(contact_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_reply ON messages(rfc_message_id);
CREATE TABLE IF NOT EXISTS campaign_events (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id TEXT NOT NULL,
    contact_id  TEXT,
    ts          REAL NOT NULL,
    kind        TEXT NOT NULL,
    message     TEXT NOT NULL,
    data        TEXT
);
CREATE INDEX IF NOT EXISTS idx_campaign_events ON campaign_events(campaign_id, seq);
-- OAuth connector tokens (Gmail, Google Drive, Notion), encrypted at rest with
-- Fernet before they reach this table. One row per provider per local user.
CREATE TABLE IF NOT EXISTS suppressions (
    email              TEXT PRIMARY KEY,
    name               TEXT NOT NULL DEFAULT '',
    reason             TEXT NOT NULL DEFAULT '',
    source_campaign_id TEXT NOT NULL DEFAULT '',
    created_at         REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS connector_tokens (
    provider      TEXT NOT NULL,
    user_key      TEXT NOT NULL DEFAULT 'local',
    access_token  TEXT NOT NULL DEFAULT '',
    refresh_token TEXT NOT NULL DEFAULT '',
    expires_at    REAL NOT NULL DEFAULT 0,
    account       TEXT NOT NULL DEFAULT '',
    scopes        TEXT NOT NULL DEFAULT '',
    updated_at    REAL NOT NULL,
    PRIMARY KEY (provider, user_key)
);
"""


def close_db() -> None:
    """Close the shared connection so a restored database file can replace it."""
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            try:
                _conn.close()
            except sqlite3.Error:
                pass
            _conn = None


def db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.execute("PRAGMA busy_timeout=5000")
        _conn.executescript(SCHEMA)
        _migrate(_conn)
    return _conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive migrations; old saved runs keep schema_version 1 and still render."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(artifacts)")}
    if "venues" not in columns:
        conn.execute("ALTER TABLE artifacts ADD COLUMN venues TEXT")
    if "schema_version" not in columns:
        conn.execute("ALTER TABLE artifacts ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1")
    message_columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
    if message_columns:
        if "needs_review" not in message_columns:
            conn.execute("ALTER TABLE messages ADD COLUMN needs_review INTEGER NOT NULL DEFAULT 0")
        if "review_note" not in message_columns:
            conn.execute("ALTER TABLE messages ADD COLUMN review_note TEXT")
    job_columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    if "search_key" not in job_columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN search_key TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_search ON jobs(search_key, status, finished_at)"
    )
    contact_columns = {row["name"] for row in conn.execute("PRAGMA table_info(contacts)")}
    if contact_columns:
        for name, ddl in (
            ("reply_class", "TEXT"),
            ("reply_confidence", "REAL"),
            ("relevance_score", "REAL NOT NULL DEFAULT 0"),
            ("relevance_components", "TEXT"),
            ("email_checks", "TEXT"),
            ("verified", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in contact_columns:
                conn.execute(f"ALTER TABLE contacts ADD COLUMN {name} {ddl}")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------- jobs


def create_job(
    job_id: str, topic: str, params: dict[str, Any], search_key: str | None = None,
) -> None:
    with _lock:
        db().execute(
            "INSERT INTO jobs (id, topic, params, status, created_at, search_key)"
            " VALUES (?,?,?,?,?,?)",
            (job_id, topic, json.dumps(params), "queued", time.time(), search_key),
        )


def set_job_search_key(job_id: str, search_key: str) -> None:
    with _lock:
        db().execute("UPDATE jobs SET search_key=? WHERE id=?", (search_key, job_id))


def jobs_missing_search_key() -> list[dict[str, Any]]:
    """Existing rows stored before the repeat-search cache existed."""
    with _lock:
        rows = db().execute(
            "SELECT id, params FROM jobs WHERE search_key IS NULL OR search_key=''"
        ).fetchall()
    out = []
    for row in rows:
        try:
            params = json.loads(row["params"])
        except (TypeError, ValueError):
            params = {}
        out.append({"id": row["id"], "params": params})
    return out


def find_cached_job(search_key: str) -> dict[str, Any] | None:
    """Newest finished run with a saved artifact for this exact search."""
    if not search_key:
        return None
    with _lock:
        row = db().execute(
            "SELECT j.* FROM jobs j JOIN artifacts a ON a.job_id = j.id"
            " WHERE j.search_key=? AND j.status IN ('done','partial')"
            " ORDER BY COALESCE(j.finished_at, j.created_at) DESC LIMIT 1",
            (search_key,),
        ).fetchone()
    if not row:
        return None
    job = dict(row)
    job["params"] = json.loads(job["params"])
    job["stats"] = json.loads(job["stats"]) if job["stats"] else None
    return job


def find_active_job_for_key(search_key: str) -> dict[str, Any] | None:
    """A queued or running run for this search, used to avoid duplicate refreshes."""
    if not search_key:
        return None
    with _lock:
        row = db().execute(
            "SELECT id, status FROM jobs"
            " WHERE search_key=? AND status IN ('queued','running')"
            " ORDER BY created_at DESC LIMIT 1",
            (search_key,),
        ).fetchone()
    return dict(row) if row else None


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    allowed = {"status", "stage", "progress", "error", "finished_at", "stats"}
    sets, values = [], []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"cannot update {key}")
        sets.append(f"{key}=?")
        values.append(json.dumps(value) if key == "stats" else value)
    with _lock:
        db().execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", (*values, job_id))


def get_job(job_id: str) -> dict[str, Any] | None:
    with _lock:
        row = db().execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    job = dict(row)
    job["params"] = json.loads(job["params"])
    job["stats"] = json.loads(job["stats"]) if job["stats"] else None
    return job


def list_jobs(limit: int = 20) -> list[dict[str, Any]]:
    with _lock:
        rows = db().execute(
            "SELECT id, topic, status, stage, created_at, finished_at, stats"
            " FROM jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["stats"] = json.loads(item["stats"]) if item["stats"] else None
        out.append(item)
    return out


def delete_job(job_id: str) -> None:
    with _lock:
        for campaign in _campaign_ids(job_id):
            delete_campaign(campaign)
        for table in ("events", "artifacts"):
            db().execute(f"DELETE FROM {table} WHERE job_id=?", (job_id,))
        db().execute("DELETE FROM jobs WHERE id=?", (job_id,))


def _campaign_ids(job_id: str) -> list[str]:
    rows = db().execute("SELECT id FROM campaigns WHERE job_id=?", (job_id,)).fetchall()
    return [row["id"] for row in rows]


def delete_campaign(campaign_id: str) -> None:
    """Drop a campaign and everything hangs off it (contacts, messages, events)."""
    with _lock:
        for table in ("messages", "contacts", "campaign_events"):
            db().execute(f"DELETE FROM {table} WHERE campaign_id=?", (campaign_id,))
        db().execute("DELETE FROM campaigns WHERE id=?", (campaign_id,))


# ---------------------------------------------------------------- events


def add_event(job_id: str, stage: str, message: str, data: dict[str, Any] | None = None) -> int:
    with _lock:
        cur = db().execute(
            "INSERT INTO events (job_id, ts, stage, message, data) VALUES (?,?,?,?,?)",
            (job_id, time.time(), stage, message, json.dumps(data) if data else None),
        )
        return int(cur.lastrowid or 0)


def get_events(job_id: str, after: int = 0) -> list[dict[str, Any]]:
    with _lock:
        rows = db().execute(
            "SELECT seq, ts, stage, message, data FROM events WHERE job_id=? AND seq>? ORDER BY seq",
            (job_id, after),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["data"] = json.loads(item["data"]) if item["data"] else None
        out.append(item)
    return out


# ---------------------------------------------------------------- artifacts


def save_artifact(
    job_id: str,
    authors: Any,
    papers: Any,
    coverage: Any,
    venues: Any = None,
    schema_version: int = 1,
) -> None:
    with _lock:
        db().execute(
            "INSERT OR REPLACE INTO artifacts"
            " (job_id, authors, papers, coverage, venues, schema_version)"
            " VALUES (?,?,?,?,?,?)",
            (
                job_id, json.dumps(authors), json.dumps(papers), json.dumps(coverage),
                json.dumps(venues or []), schema_version,
            ),
        )


def get_artifact(job_id: str) -> dict[str, Any] | None:
    with _lock:
        row = db().execute("SELECT * FROM artifacts WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        return None
    artifact = {k: json.loads(row[k]) for k in ("authors", "papers", "coverage")}
    artifact["venues"] = json.loads(row["venues"]) if row["venues"] else []
    artifact["schema_version"] = int(row["schema_version"] or 1)
    return artifact


def get_artifact_sections(job_id: str, *sections: str) -> dict[str, Any] | None:
    """Decode only requested artifact sections for lightweight API reads.

    A finished run can contain thousands of paper rows. Results endpoints should not
    parse and allocate every table just to return one view.
    """
    allowed = {"authors", "papers", "coverage", "venues"}
    requested = tuple(dict.fromkeys(sections))
    if not requested or any(section not in allowed for section in requested):
        raise ValueError("unknown or empty artifact section")
    columns = ", ".join((*requested, "schema_version"))
    with _lock:
        row = db().execute(
            f"SELECT {columns} FROM artifacts WHERE job_id=?", (job_id,)
        ).fetchone()
    if not row:
        return None
    artifact = {
        section: (json.loads(row[section]) if row[section] else [])
        for section in requested
    }
    artifact["schema_version"] = int(row["schema_version"] or 1)
    return artifact


# ---------------------------------------------------------------- http cache


def cache_get(key: str, ttl: int) -> str | None:
    with _lock:
        row = db().execute(
            "SELECT body, created_at FROM http_cache WHERE key=?", (key,)
        ).fetchone()
    if not row:
        return None
    if time.time() - row["created_at"] > ttl:
        return None
    return row["body"]


def cache_put(key: str, body: str) -> None:
    with _lock:
        db().execute(
            "INSERT OR REPLACE INTO http_cache (key, body, created_at) VALUES (?,?,?)",
            (key, body, time.time()),
        )


# ---------------------------------------------------------- author email memory


def remember_author_email(key: str, email: str, source: str) -> bool:
    """Store one address under ``key`` so later runs can reuse it.

    A weaker provenance never replaces a stronger one (``orcid``/``pmc`` beat
    ``affiliation``/``pdf`` beat ``web``), and re-remembering the same pair is a no-op.
    """
    if not key or not email:
        return False
    email = email.strip().lower()
    if not email:
        return False
    with _lock:
        row = db().execute(
            "SELECT email, source FROM author_emails WHERE key=?", (key,)
        ).fetchone()
        if row and (
            row["email"] == email
            or EMAIL_SOURCE_RANK.get(row["source"] or "", 0) >= EMAIL_SOURCE_RANK.get(source, 0)
        ):
            return False
        db().execute(
            "INSERT OR REPLACE INTO author_emails (key, email, source, updated_at) VALUES (?,?,?,?)",
            (key, email, source or "", time.time()),
        )
    return True


def known_author_emails(keys: list[str]) -> dict[str, dict[str, str]]:
    """``{key: {email, source}}`` for the keys that a previous run already resolved."""
    unique = [key for key in dict.fromkeys(keys) if key]
    out: dict[str, dict[str, str]] = {}
    if not unique:
        return out
    with _lock:
        for start in range(0, len(unique), 400):
            chunk = unique[start : start + 400]
            marks = ",".join("?" * len(chunk))
            rows = db().execute(
                f"SELECT key, email, source FROM author_emails WHERE key IN ({marks})", chunk
            ).fetchall()
            for row in rows:
                out[row["key"]] = {"email": row["email"], "source": row["source"] or ""}
    return out


def email_memory_stats() -> dict[str, Any]:
    with _lock:
        row = db().execute("SELECT COUNT(*) AS n FROM author_emails").fetchone()
    return {"entries": row["n"]}


def cache_stats() -> dict[str, Any]:
    with _lock:
        row = db().execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(body)),0) AS bytes FROM http_cache"
        ).fetchone()
    return {"entries": row["n"], "bytes": row["bytes"]}


def cache_clear() -> None:
    with _lock:
        db().execute("DELETE FROM http_cache")


# ------------------------------------------------------------ connector tokens


def save_connector_token(
    provider: str,
    user_key: str,
    access_token: str,
    refresh_token: str,
    expires_at: float,
    account: str = "",
    scopes: str = "",
) -> None:
    """Insert or replace one provider's encrypted tokens for a user."""
    with _lock:
        db().execute(
            """
            INSERT INTO connector_tokens
                (provider, user_key, access_token, refresh_token, expires_at,
                 account, scopes, updated_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(provider, user_key) DO UPDATE SET
                access_token=excluded.access_token,
                refresh_token=excluded.refresh_token,
                expires_at=excluded.expires_at,
                account=excluded.account,
                scopes=excluded.scopes,
                updated_at=excluded.updated_at
            """,
            (
                provider, user_key, access_token, refresh_token, float(expires_at),
                account, scopes, time.time(),
            ),
        )


def get_connector_token(provider: str, user_key: str = "local") -> dict[str, Any] | None:
    with _lock:
        row = db().execute(
            "SELECT * FROM connector_tokens WHERE provider=? AND user_key=?",
            (provider, user_key),
        ).fetchone()
    return dict(row) if row else None


def delete_connector_token(provider: str, user_key: str = "local") -> bool:
    with _lock:
        cursor = db().execute(
            "DELETE FROM connector_tokens WHERE provider=? AND user_key=?",
            (provider, user_key),
        )
    return bool(cursor.rowcount)
