"""Per-source circuit breaker, persisted so a restart does not forget an outage."""

from __future__ import annotations

import time
from typing import Any

from . import repo

FAILURE_THRESHOLD = 5
COOLDOWN_SECONDS = 300.0


def state(source: str) -> dict[str, Any]:
    row = repo.fetchone("SELECT * FROM circuit_breakers WHERE source=?", (source,))
    return row or {
        "source": source, "failures": 0, "opened_until": 0.0,
        "last_failure": None, "last_error": None, "updated_at": None,
    }


def allow(source: str, *, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    row = state(source)
    return float(row.get("opened_until") or 0) <= now


def record_success(source: str, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "INSERT INTO circuit_breakers (source, failures, opened_until, updated_at)"
        " VALUES (?,?,?,?) ON CONFLICT(source) DO UPDATE SET failures=0,"
        " opened_until=0, updated_at=excluded.updated_at",
        (source, 0, 0.0, now),
    )


def record_failure(
    source: str, error: str = "", *, now: float | None = None,
    threshold: int = FAILURE_THRESHOLD, cooldown: float = COOLDOWN_SECONDS,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    current = state(source)
    failures = int(current.get("failures") or 0) + 1
    opened_until = float(current.get("opened_until") or 0)
    if failures >= threshold:
        opened_until = now + cooldown
    repo.execute(
        "INSERT INTO circuit_breakers (source, failures, opened_until, last_failure,"
        " last_error, updated_at) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(source) DO UPDATE SET failures=excluded.failures,"
        " opened_until=excluded.opened_until, last_failure=excluded.last_failure,"
        " last_error=excluded.last_error, updated_at=excluded.updated_at",
        (source, failures, opened_until, now, str(error)[:500], now),
    )
    return state(source)


def reset(source: str) -> None:
    repo.execute("DELETE FROM circuit_breakers WHERE source=?", (source,))
