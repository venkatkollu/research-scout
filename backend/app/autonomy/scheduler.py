"""Recurring jobs and the scheduler tick.

Defaults: reply/bounce checks every 15 minutes, follow-ups daily, backup daily.
Saved searches run weekly (new works only -> recent year window).
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import inspect
import json
import time
import uuid
from typing import Any, Callable

from .. import backup, campaigns, campaigns_runner, store
from . import policy, queue, repo

POLL_SECONDS = 15 * 60
FOLLOWUP_SECONDS = 24 * 3600
BACKUP_SECONDS = 24 * 3600
SAVED_SEARCH_SECONDS = 7 * 24 * 3600

DEFAULTS = (
    ("poll_replies", POLL_SECONDS, {}),
    ("followups", FOLLOWUP_SECONDS, {}),
    ("backup", BACKUP_SECONDS, {}),
)


def _row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    item = dict(row)
    try:
        item["payload"] = json.loads(item.get("payload") or "{}")
    except (TypeError, ValueError):
        item["payload"] = {}
    try:
        item["last_result"] = json.loads(item["last_result"]) if item.get("last_result") else None
    except (TypeError, ValueError):
        pass
    return item


def list_jobs() -> list[dict[str, Any]]:
    rows = repo.fetchall("SELECT * FROM recurring_jobs ORDER BY kind, created_at")
    return [_row(row) for row in rows]  # type: ignore[misc]


def get_job(job_id: str) -> dict[str, Any] | None:
    return _row(repo.fetchone("SELECT * FROM recurring_jobs WHERE id=?", (job_id,)))


def register(
    kind: str, schedule_seconds: int, payload: dict[str, Any] | None = None,
    *, job_id: str | None = None, enabled: bool = True,
    next_run_at: float | None = None, now: float | None = None,
    tenant_id: str = "local",
) -> dict[str, Any]:
    now = time.time() if now is None else now
    job_id = job_id or f"rec_{uuid.uuid4().hex[:10]}"
    existing = get_job(job_id)
    if existing:
        repo.execute(
            "UPDATE recurring_jobs SET kind=?, schedule_seconds=?, payload=?, enabled=?,"
            " next_run_at=?, tenant_id=? WHERE id=?",
            (kind, int(schedule_seconds), json.dumps(payload or {}), int(bool(enabled)),
             next_run_at if next_run_at is not None else existing["next_run_at"],
             tenant_id, job_id),
        )
    else:
        repo.execute(
            "INSERT INTO recurring_jobs (id, kind, schedule_seconds, next_run_at, payload,"
            " enabled, tenant_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (job_id, kind, int(schedule_seconds),
             next_run_at if next_run_at is not None else now + int(schedule_seconds),
             json.dumps(payload or {}), int(bool(enabled)), tenant_id, now),
        )
    return get_job(job_id)  # type: ignore[return-value]


def register_defaults(*, now: float | None = None) -> list[dict[str, Any]]:
    """Create the default recurring jobs once. Existing rows keep their schedule."""
    now = time.time() if now is None else now
    existing_kinds = {
        row["kind"] for row in repo.fetchall(
            "SELECT kind FROM recurring_jobs WHERE kind IN ('poll_replies','followups','backup')"
        )
    }
    created: list[dict[str, Any]] = []
    for kind, schedule, payload in DEFAULTS:
        if kind in existing_kinds:
            continue
        created.append(register(
            kind, schedule, payload, job_id=f"rec_{kind}", next_run_at=now + schedule, now=now,
        ))
    return created


def create_saved_search(
    name: str, search: dict[str, Any], *, schedule_seconds: int = SAVED_SEARCH_SECONDS,
    new_only: bool = True, now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    job_id = f"ss_{uuid.uuid4().hex[:10]}"
    return register(
        "saved_search", schedule_seconds,
        {"name": name, "search": search, "new_only": new_only},
        job_id=job_id, next_run_at=now + schedule_seconds, now=now,
    )


def update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    job = get_job(job_id)
    if not job:
        return None
    allowed = {"enabled", "schedule_seconds", "next_run_at", "payload"}
    changes = {k: v for k, v in fields.items() if k in allowed}
    if not changes:
        return job
    sets, values = [], []
    for key, value in changes.items():
        if key == "payload":
            value = json.dumps(value)
        elif key == "enabled":
            value = int(bool(value))
        elif key == "schedule_seconds":
            value = int(value)
        sets.append(f"{key}=?")
        values.append(value)
    repo.execute(f"UPDATE recurring_jobs SET {', '.join(sets)} WHERE id=?", (*values, job_id))
    return get_job(job_id)


def delete_job(job_id: str) -> bool:
    cursor = repo.execute("DELETE FROM recurring_jobs WHERE id=?", (job_id,))
    return bool(getattr(cursor, "rowcount", 0))


# ------------------------------------------------------------------ handlers


def _job_topic(job_id: str) -> str:
    job = store.get_job(job_id)
    return str(job["topic"]) if job else ""


def _handler_poll_replies(payload: dict[str, Any]) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        result = await campaigns_runner.poll_replies(force=True)
        health = []
        for campaign in campaigns.list_campaigns(limit=200):
            if campaign["status"] in ("active", "paused"):
                health.append({"id": campaign["id"], **policy.evaluate_health(campaign["id"])})
        return {"poll": result.get("last") or result, "health": health}

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_run())
    return _run()  # type: ignore[return-value]


def _handler_followups(payload: dict[str, Any]) -> dict[str, Any]:
    drafted = []
    for campaign in campaigns.list_campaigns(limit=200):
        if campaign["status"] != "active":
            continue
        config = campaign.get("config") or {}
        if not config.get("auto_draft_followups"):
            continue
        if policy.paused_reason(campaign["id"]) or policy.kill_switch_on():
            continue
        due = campaigns.due_followups(campaign["id"])
        if due:
            state = campaigns_runner.start_drafting(
                campaign["id"], kind="followup", contact_ids=[c["id"] for c in due]
            )
            drafted.append({"campaign_id": campaign["id"], "due": len(due),
                            "running": state.get("running")})
    return {"campaigns": drafted}


def _handler_backup(payload: dict[str, Any]) -> dict[str, Any]:
    from ..config import DATA_DIR

    backups = DATA_DIR / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    target = backups / f"auto_backup_{int(time.time())}.rsbackup"
    target.write_bytes(backup.create_backup(""))
    return {"path": str(target), "bytes": target.stat().st_size}


def _handler_saved_search(payload: dict[str, Any]) -> dict[str, Any]:
    search = dict(payload.get("search") or {})
    topic = str(search.get("topic") or payload.get("name") or "").strip()
    if not topic:
        return {"skipped": "no topic"}
    if payload.get("new_only", True):
        # "New works only" -> recent window. A year is the smallest window the
        # free source APIs accept, so use the current and previous year.
        year = _dt.datetime.now(_dt.timezone.utc).year
        search["year_from"] = max(int(search.get("year_from") or 0), year - 1)
        search["year_to"] = max(int(search.get("year_to") or year), year)
    job_id = store.new_id()
    search["topic"] = topic
    store.create_job(job_id, topic, search)
    store.add_event(job_id, "queued", "Saved search queued by scheduler")
    queued = queue.enqueue(
        "search.run", {"job_id": job_id, "params": search},
        idempotency_key=f"saved-search:{job_id}",
    )
    return {"job_id": job_id, "queue_id": queued["id"], "name": payload.get("name")}


DEFAULT_HANDLERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "poll_replies": _handler_poll_replies,
    "followups": _handler_followups,
    "backup": _handler_backup,
    "saved_search": _handler_saved_search,
}


async def tick(
    *, now: float | None = None, handlers: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
) -> list[dict[str, Any]]:
    """Run each due recurring job once and advance its next run time."""
    now = time.time() if now is None else now
    handlers = {**DEFAULT_HANDLERS, **(handlers or {})}
    due = repo.fetchall(
        "SELECT * FROM recurring_jobs WHERE enabled=1 AND next_run_at<=? ORDER BY next_run_at",
        (now,),
    )
    ran: list[dict[str, Any]] = []
    for row in due:
        job = _row(row)
        assert job is not None
        handler = handlers.get(job["kind"])
        result: Any = {"skipped": "no handler"}
        error = ""
        if handler is not None:
            try:
                result = handler(job["payload"])
                if inspect.isawaitable(result):
                    result = await result
            except Exception as exc:  # noqa: BLE001 — one failing job must not stop others
                error = f"{type(exc).__name__}: {exc}"
                result = {"error": error}
        next_run = now + max(1, int(job["schedule_seconds"]))
        repo.execute(
            "UPDATE recurring_jobs SET last_run_at=?, next_run_at=?, last_result=? WHERE id=?",
            (now, next_run, json.dumps(result, default=str)[:2000], job["id"]),
        )
        policy.audit(
            action="scheduler.tick", entity="recurring_job", entity_id=job["id"],
            decision="error" if error else "done", reason=error or job["kind"],
            inputs={"kind": job["kind"], "next_run_at": next_run},
        )
        ran.append({"id": job["id"], "kind": job["kind"], "error": error or None,
                    "result": result, "next_run_at": next_run})
    return ran


async def scheduler_loop(
    stop: asyncio.Event | None = None, *, poll_seconds: float = 30.0,
    on_start: Callable[[], Any] | None = None,
) -> None:
    stop = stop or asyncio.Event()
    register_defaults()
    if on_start is not None:
        try:
            value = on_start()
            if inspect.isawaitable(value):
                await value
        except Exception:  # noqa: BLE001
            pass
    while not stop.is_set():
        try:
            await tick()
        except Exception:  # noqa: BLE001 — the loop must keep running
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except asyncio.TimeoutError:
            pass
