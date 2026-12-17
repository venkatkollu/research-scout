"""Headless CLI: one backend for desktop, web, workers and schedulers.

Usage (from ``backend`` with ``PYTHONPATH=.``)::

    python -m app.autonomy.cli serve --host 127.0.0.1 --port 8000
    python -m app.autonomy.cli worker
    python -m app.autonomy.cli scheduler
    python -m app.autonomy.cli tick
    python -m app.autonomy.cli health
    python -m app.autonomy.cli goals
    python -m app.autonomy.cli advance <goal_id>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any


def _serve(host: str, port: int) -> int:
    import uvicorn

    uvicorn.run("app.main:app", host=host, port=port, log_level="info")
    return 0


async def _search_handler(payload: dict[str, Any]) -> dict[str, Any]:
    from ..pipeline import run_job
    from ..store import add_event, get_job

    job_id = payload["job_id"]
    if not get_job(job_id):
        add_event(job_id, "failed", "search job row missing")
        return {"job_id": job_id, "error": "missing"}
    await run_job(job_id, payload["params"])
    job = get_job(job_id)
    return {"job_id": job_id, "status": job["status"] if job else "unknown"}


def _worker() -> int:
    from . import queue, repo

    repo.connection()
    stop = asyncio.Event()
    handlers = {"search.run": _search_handler}
    try:
        asyncio.run(queue.worker_loop(handlers, worker="cli-worker", stop=stop))
    except KeyboardInterrupt:
        stop.set()
    return 0


def _scheduler() -> int:
    from . import repo, scheduler

    repo.connection()
    stop = asyncio.Event()
    try:
        asyncio.run(scheduler.scheduler_loop(stop, poll_seconds=15.0))
    except KeyboardInterrupt:
        stop.set()
    return 0


async def _tick_once() -> dict[str, Any]:
    from . import goals, queue, repo, scheduler

    repo.connection()
    scheduler.register_defaults()
    ran = await scheduler.tick()
    drained = await queue.drain({"search.run": _search_handler}, worker="cli-tick")
    advanced = []
    for goal in goals.list_goals(200):
        if goal["state"] == "active":
            result = await goals.advance_goal(goal["id"])
            advanced.append({"goal_id": goal["id"], "action": result["action"],
                             "message": result["message"]})
    return {"scheduler": ran, "queue_jobs": drained, "goals": advanced}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research-scout", description="Research Scout autonomy CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="run the API and web UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)

    sub.add_parser("worker", help="run the durable job queue worker")
    sub.add_parser("scheduler", help="run the recurring-job scheduler")
    sub.add_parser("tick", help="run one scheduler/queue/goal pass and exit")
    sub.add_parser("health", help="print a health snapshot as JSON")
    sub.add_parser("goals", help="list campaign goals")

    p_advance = sub.add_parser("advance", help="advance one campaign goal by a step")
    p_advance.add_argument("goal_id")
    p_advance.add_argument("--steps", type=int, default=1)

    args = parser.parse_args(argv)
    if args.command == "serve":
        return _serve(args.host, args.port)
    if args.command == "worker":
        return _worker()
    if args.command == "scheduler":
        return _scheduler()
    if args.command == "tick":
        print(json.dumps(asyncio.run(_tick_once()), indent=2, default=str))
        return 0
    if args.command == "health":
        from . import health, repo

        repo.connection()
        print(json.dumps(health.health_snapshot(), indent=2, default=str))
        return 0
    if args.command == "goals":
        from . import goals, repo

        repo.connection()
        print(json.dumps(goals.list_goals(), indent=2, default=str))
        return 0
    if args.command == "advance":
        from . import goals, repo

        repo.connection()
        async def _advance() -> dict[str, Any]:
            result: dict[str, Any] = {}
            for _ in range(max(1, min(args.steps, 12))):
                result = await goals.advance_goal(args.goal_id)
                if result["action"] in ("waiting", "awaiting_review", "done", "failed", "paused", "idle"):
                    break
            return result

        print(json.dumps(asyncio.run(_advance()), indent=2, default=str))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
