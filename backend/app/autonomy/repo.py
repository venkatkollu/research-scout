"""Repository layer for autonomy tables.

SQLite is the default (desktop and local web). Set ``RESEARCH_SCOUT_DATABASE_URL`` to a
PostgreSQL DSN to use Postgres for these tables when ``psycopg`` is installed.

Migrations are versioned and additive. Before a pending migration runs on an existing
SQLite file, a copy of the database is written to ``data/backups/``.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import time
from typing import Any

from .. import store
from ..config import DATA_DIR, DB_PATH

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS autonomy_jobs (
            id TEXT PRIMARY KEY,
            type TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            state TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            run_after REAL NOT NULL DEFAULT 0,
            lease_until REAL,
            worker TEXT,
            idempotency_key TEXT,
            last_error TEXT,
            result TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            finished_at REAL,
            tenant_id TEXT NOT NULL DEFAULT 'local'
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_autonomy_jobs_idem
            ON autonomy_jobs(idempotency_key);
        CREATE INDEX IF NOT EXISTS idx_autonomy_jobs_due
            ON autonomy_jobs(state, run_after);
        CREATE TABLE IF NOT EXISTS stage_checkpoints (
            job_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            data TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (job_id, stage)
        );
        CREATE TABLE IF NOT EXISTS outbox (
            id TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL,
            contact_id TEXT NOT NULL,
            message_row_id TEXT,
            to_email TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            rfc_message_id TEXT NOT NULL UNIQUE,
            in_reply_to TEXT,
            references_hdr TEXT,
            state TEXT NOT NULL DEFAULT 'prepared',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            sent_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_outbox_state ON outbox(state, created_at);
        CREATE TABLE IF NOT EXISTS audit_log (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            tenant_id TEXT NOT NULL DEFAULT 'local',
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT,
            entity_id TEXT,
            decision TEXT,
            reason TEXT,
            inputs TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
        CREATE TABLE IF NOT EXISTS autonomy_settings (
            tenant_id TEXT NOT NULL DEFAULT 'local',
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (tenant_id, key)
        );
        CREATE TABLE IF NOT EXISTS recurring_jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            schedule_seconds INTEGER NOT NULL,
            next_run_at REAL NOT NULL,
            last_run_at REAL,
            last_result TEXT,
            payload TEXT NOT NULL DEFAULT '{}',
            enabled INTEGER NOT NULL DEFAULT 1,
            tenant_id TEXT NOT NULL DEFAULT 'local',
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS goals (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'local',
            name TEXT NOT NULL,
            config TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'search',
            state TEXT NOT NULL DEFAULT 'active',
            autonomy_level TEXT NOT NULL DEFAULT 'L1',
            job_id TEXT,
            campaign_id TEXT,
            last_error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            finished_at REAL
        );
        CREATE TABLE IF NOT EXISTS goal_events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id TEXT NOT NULL,
            ts REAL NOT NULL,
            stage TEXT NOT NULL,
            message TEXT NOT NULL,
            data TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_goal_events ON goal_events(goal_id, seq);
        CREATE TABLE IF NOT EXISTS circuit_breakers (
            source TEXT PRIMARY KEY,
            failures INTEGER NOT NULL DEFAULT 0,
            opened_until REAL NOT NULL DEFAULT 0,
            last_failure REAL,
            last_error TEXT,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS api_budgets (
            source TEXT PRIMARY KEY,
            limit_per_day INTEGER NOT NULL DEFAULT 0,
            used_today INTEGER NOT NULL DEFAULT 0,
            day TEXT NOT NULL DEFAULT '',
            blocked_until REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'member',
            created_at REAL NOT NULL
        );
        """,
    ),
]

_lock = threading.RLock()
#: The connection whose autonomy tables are known to exist. Held by identity
#: (and therefore strongly) — ``id()`` alone is not safe: a new sqlite3
#: connection can land on a freed one's address and silently skip ``migrate``.
_ready_conn: Any = None


class PostgresConnection:
    """Small adapter giving psycopg the sqlite-like methods used by the repo."""

    def __init__(self, dsn: str) -> None:
        import psycopg  # optional dependency, imported only when configured

        self._conn = psycopg.connect(dsn, autocommit=True)
        self._conn.row_factory = psycopg.rows.dict_row

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        return self._conn.execute(_translate(sql), tuple(params))

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def close(self) -> None:
        self._conn.close()


def _translate(sql: str) -> str:
    return (
        sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        .replace("?", "%s")
    )


def _pg_dsn() -> str:
    return os.environ.get("RESEARCH_SCOUT_DATABASE_URL", "").strip()


def _pg_connection() -> PostgresConnection | None:
    dsn = _pg_dsn()
    if not dsn:
        return None
    try:
        return PostgresConnection(dsn)
    except ImportError:
        return None


def backend() -> str:
    return "postgres" if _pg_dsn() and _pg_connection() is not None else "sqlite"


def connection() -> Any:
    """Return the active connection and make sure autonomy tables exist."""
    global _ready_conn
    pg = _pg_connection() if _pg_dsn() else None
    if pg is not None:
        conn = pg
    else:
        conn = store.db()
    if _ready_conn is not conn:
        migrate(conn)
        _ready_conn = conn
    return conn


def _backup_before_migration(conn: Any) -> str:
    """Copy the SQLite database next to the backups before changing its schema."""
    if isinstance(conn, sqlite3.Connection) and DB_PATH.exists():
        backups = DATA_DIR / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        target = backups / f"pre_migrate_{int(time.time())}.db"
        try:
            probe = conn.execute("PRAGMA database_list").fetchone()
            path = probe[2] if probe else ""
            if path and os.path.exists(path):
                shutil.copy2(path, target)
                return str(target)
        except (sqlite3.Error, OSError):
            pass
    return ""


def migrate(conn: Any) -> list[int]:
    """Apply pending migrations. Returns the versions applied in this call."""
    global _ready_conn
    with _lock:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations"
            " (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)"
        )
        applied = {
            row["version"] if isinstance(row, sqlite3.Row) or hasattr(row, "keys") else row[0]
            for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        pending = [(version, sql) for version, sql in MIGRATIONS if version not in applied]
        if not pending:
            return []
        _backup_before_migration(conn)
        done: list[int] = []
        for version, sql in pending:
            if isinstance(conn, sqlite3.Connection):
                conn.executescript(sql)
            else:
                conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?,?)",
                (version, time.time()),
            )
            done.append(version)
        _ready_conn = conn
        return done


def _run(sql: str, params: tuple[Any, ...] = ()) -> Any:
    conn = connection()
    if isinstance(conn, sqlite3.Connection):
        with store.db_lock:
            return conn.execute(sql, params)
    return conn.execute(sql, params)


def execute(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
    return _run(sql, tuple(params))


def fetchone(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
    cursor = _run(sql, tuple(params))
    row = cursor.fetchone()
    if row is None:
        return None
    return dict(row) if not isinstance(row, dict) else row


def fetchall(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
    cursor = _run(sql, tuple(params))
    rows = cursor.fetchall()
    return [dict(row) if not isinstance(row, dict) else row for row in rows]


def reset_for_tests() -> None:
    global _ready_conn
    _ready_conn = None
