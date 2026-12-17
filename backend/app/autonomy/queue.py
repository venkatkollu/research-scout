"""Durable SQLite/Postgres job queue for autonomy work.

States: ``queued`` -> ``running`` -> ``done`` | ``queued`` (retry, delayed) |
``dead_letter``. A crashed worker's lease expires and the job is claimable again.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import random
import time
import uuid
from typing import Any, Awaitable, Callable

from . import repo

STATES = ("queued", "running", "done", "dead_letter")
DEFAULT_MAX_ATTEMPTS = 5
BACKOFF_BASE = 30.0
BACKOFF_CAP = 3600.0

Handler = Callable[[dict[str, Any]], Any | Awaitable[Any]]


def new_id() -> str:
    return "job_" + uuid.uuid4().hex[:12]


def backoff_delay(
    attempts: int, *, base: float = BACKOFF_BASE, cap: float = BACKOFF_CAP,
    rng: Callable[[], float] | None = None,
) -> float:
    """Exponential backoff with full jitter, bounded by ``cap``."""
    if attempts < 1:
        attempts = 1
    raw = min(cap, base * (2 ** (attempts - 1)))
    rand = (rng or random.random)()
    return round(max(0.0, raw * (0.5 + 0.5 * rand)), 3)


def parse_retry_after(value: Any, now: float | None = None) -> float | None:
    """Seconds to wait from a Retry-After header value or exception attribute."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(text).timestamp()
        return max(0.0, when - (now or time.time()))
    except (TypeError, ValueError, IndexError):
        return None


def enqueue(
    job_type: str,
    payload: dict[str, Any] | None = None,
    *,
    run_after: float | None = None,
    idempotency_key: str | None = None,
    tenant_id: str = "local",
    now: float | None = None,
) -> dict[str, Any]:
    """Add a job. The same idempotency key returns the existing row."""
    now = time.time() if now is None else now
    if idempotency_key:
        existing = repo.fetchone(
            "SELECT * FROM autonomy_jobs WHERE idempotency_key=?", (idempotency_key,)
        )
        if existing:
            return _row(existing)
    job_id = new_id()
    payload = payload or {}
    max_attempts = int(payload.get("max_attempts") or DEFAULT_MAX_ATTEMPTS)
    stored = dict(payload)
    stored.setdefault("max_attempts", max_attempts)
    repo.execute(
        "INSERT INTO autonomy_jobs (id, type, payload, state, attempts, run_after,"
        " idempotency_key, created_at, updated_at, tenant_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            job_id, job_type, json.dumps(stored), "queued", 0,
            now if run_after is None else run_after, idempotency_key, now, now, tenant_id,
        ),
    )
    return get(job_id)  # type: ignore[return-value]


def get(job_id: str) -> dict[str, Any] | None:
    row = repo.fetchone("SELECT * FROM autonomy_jobs WHERE id=?", (job_id,))
    return _row(row) if row else None


def _row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["payload"] = json.loads(out.get("payload") or "{}")
    out["result"] = json.loads(out["result"]) if out.get("result") else None
    return out


def claim(
    worker: str = "worker", *, lease_seconds: float = 60.0,
    now: float | None = None, job_type: str | None = None,
) -> dict[str, Any] | None:
    """Atomically take the next due job."""
    now = time.time() if now is None else now
    params: list[Any] = [now, now]
    if job_type:
        params.append(job_type)
    with repo._lock:
        row = repo.fetchone(
            "SELECT * FROM autonomy_jobs WHERE ("
            " (state='queued' AND run_after<=?)"
            " OR (state='running' AND (lease_until IS NULL OR lease_until<?))"
            f"){' AND type=?' if job_type else ''}"
            " ORDER BY run_after, created_at LIMIT 1",
            params,
        )
        if not row:
            return None
        repo.execute(
            "UPDATE autonomy_jobs SET state='running', attempts=attempts+1, worker=?,"
            " lease_until=?, updated_at=?, last_error=NULL WHERE id=?",
            (worker, now + lease_seconds, now, row["id"]),
        )
        return get(row["id"])


def heartbeat(job_id: str, *, lease_seconds: float = 60.0, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    cursor = repo.execute(
        "UPDATE autonomy_jobs SET lease_until=?, updated_at=? WHERE id=? AND state='running'",
        (now + lease_seconds, now, job_id),
    )
    return bool(getattr(cursor, "rowcount", 0))


def complete(job_id: str, result: Any = None, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "UPDATE autonomy_jobs SET state='done', result=?, lease_until=NULL,"
        " updated_at=?, finished_at=? WHERE id=?",
        (json.dumps(result) if result is not None else None, now, now, job_id),
    )


def fail(
    job_id: str,
    error: str,
    *,
    retry_after: Any = None,
    max_attempts: int | None = None,
    now: float | None = None,
    rng: Callable[[], float] | None = None,
) -> dict[str, Any] | None:
    """Record a failure. Retry with backoff, or move to dead-letter."""
    now = time.time() if now is None else now
    job = get(job_id)
    if not job:
        return None
    limit = max_attempts or int(job["payload"].get("max_attempts") or DEFAULT_MAX_ATTEMPTS)
    attempts = int(job["attempts"])
    if attempts >= limit:
        repo.execute(
            "UPDATE autonomy_jobs SET state='dead_letter', last_error=?, lease_until=NULL,"
            " updated_at=?, finished_at=? WHERE id=?",
            (error[:2000], now, now, job_id),
        )
        return get(job_id)
    wait = parse_retry_after(retry_after, now)
    if wait is None:
        wait = backoff_delay(attempts, rng=rng)
    repo.execute(
        "UPDATE autonomy_jobs SET state='queued', last_error=?, run_after=?, lease_until=NULL,"
        " updated_at=? WHERE id=?",
        (error[:2000], now + wait, now, job_id),
    )
    out = get(job_id)
    if out is not None:
        out["retry_in"] = wait
    return out


def retry_dead_letter(job_id: str, *, now: float | None = None) -> dict[str, Any] | None:
    now = time.time() if now is None else now
    repo.execute(
        "UPDATE autonomy_jobs SET state='queued', attempts=0, run_after=?, last_error=NULL,"
        " updated_at=?, finished_at=NULL WHERE id=? AND state='dead_letter'",
        (now, now, job_id),
    )
    return get(job_id)


def list_jobs(state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    if state:
        rows = repo.fetchall(
            "SELECT * FROM autonomy_jobs WHERE state=? ORDER BY created_at DESC LIMIT ?",
            (state, limit),
        )
    else:
        rows = repo.fetchall(
            "SELECT * FROM autonomy_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
    return [_row(row) for row in rows]


async def run_once(
    handlers: dict[str, Handler], *, worker: str = "worker",
    lease_seconds: float = 60.0, now: float | None = None,
    job_type: str | None = None,
) -> dict[str, Any] | None:
    """Claim one due job and run its handler. Returns the job after the run."""
    job = claim(worker, lease_seconds=lease_seconds, now=now, job_type=job_type)
    if not job:
        return None
    handler = handlers.get(job["type"])
    if handler is None:
        return fail(job["id"], f"no handler for job type {job['type']}", now=now)
    try:
        value = handler(job["payload"])
        if inspect.isawaitable(value):
            value = await value
    except Exception as exc:  # noqa: BLE001 — a job failure is recorded, never raised
        retry_after = getattr(exc, "retry_after", None)
        return fail(job["id"], f"{type(exc).__name__}: {exc}", retry_after=retry_after, now=now)
    complete(job["id"], value, now=now)
    return get(job["id"])


async def drain(
    handlers: dict[str, Handler], *, worker: str = "worker",
    limit: int = 100, lease_seconds: float = 60.0, job_type: str | None = None,
) -> int:
    ran = 0
    for _ in range(limit):
        job = await run_once(
            handlers, worker=worker, lease_seconds=lease_seconds, job_type=job_type
        )
        if not job:
            break
        ran += 1
        await asyncio.sleep(0)
    return ran


async def worker_loop(
    handlers: dict[str, Handler], *, worker: str = "worker",
    poll_seconds: float = 5.0, stop: asyncio.Event | None = None,
) -> None:
    stop = stop or asyncio.Event()
    while not stop.is_set():
        try:
            ran = await drain(handlers, worker=worker)
        except Exception:  # noqa: BLE001 — loop must survive handler bugs
            ran = 0
        if not ran:
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
            except asyncio.TimeoutError:
                pass
