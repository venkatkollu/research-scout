"""Instant repeat search: saved results by exact query, with stale background refresh."""

from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest

import app.store as store
from app import main
from app.agents.plan import build_plan


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "repeat.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    store._migrate(conn)
    monkeypatch.setattr(store, "_conn", conn)
    yield conn
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


def test_cache_key_ignores_case_whitespace_and_list_order():
    first = build_plan({
        "topic": "Perovskite Stability",
        "depth": 2,
        "countries": ["US", "GB"],
        "sources": ["openalex", "crossref"],
    })
    second = build_plan({
        "topic": "  perovskite   stability ",
        "depth": 2,
        "countries": ["gb", "us"],
        "sources": ["crossref", "openalex"],
    })
    assert first.cache_key() == second.cache_key()
    assert first.cache_key() != build_plan({"topic": "perovskite stability", "depth": 3}).cache_key()


@pytest.mark.asyncio
async def test_repeat_search_reuses_fresh_result_and_refreshes_stale(fresh_db, monkeypatch):
    ran: list[str] = []

    async def fake_run(job_id: str, payload: dict) -> None:
        ran.append(job_id)
        store.save_artifact(job_id, [], [], {})
        store.update_job(
            job_id, status="done", stage="done", progress=100,
            finished_at=time.time(), stats={"authors": 0},
        )

    monkeypatch.setattr(main, "run_job", fake_run)
    monkeypatch.setattr(main.settings, "search_cache_ttl_seconds", 3600)
    payload = main.JobRequest(topic="perovskite stability", depth=2, email_only=True)

    first = await main.create(payload)
    await asyncio.sleep(0.02)
    repeat = await main.create(payload)
    assert first["cached"] is False
    assert repeat["cached"] is True and repeat["stale"] is False
    assert repeat["id"] == first["id"]
    assert len(ran) == 1

    # Make the saved run stale: the user still gets it at once, and a refresh starts.
    monkeypatch.setattr(main.settings, "search_cache_ttl_seconds", 0.001)
    await asyncio.sleep(0.02)
    stale = await main.create(payload)
    assert stale["cached"] is True and stale["stale"] is True
    assert stale["id"] == first["id"]
    assert stale["refresh_id"] and stale["refresh_id"] != first["id"]
    await asyncio.sleep(0.02)
    assert len(ran) == 2

    # Once the refresh finishes, the newest run is served and is fresh again.
    monkeypatch.setattr(main.settings, "search_cache_ttl_seconds", 3600)
    refreshed = await main.create(payload)
    assert refreshed["cached"] is True and refreshed["stale"] is False
    assert refreshed["id"] == stale["refresh_id"]


@pytest.mark.asyncio
async def test_stale_search_does_not_start_two_refreshes(fresh_db, monkeypatch):
    started: list[str] = []
    gate = asyncio.Event()

    async def slow_run(job_id: str, payload: dict) -> None:
        started.append(job_id)
        await gate.wait()
        store.save_artifact(job_id, [], [], {})
        store.update_job(
            job_id, status="done", stage="done", progress=100,
            finished_at=time.time(), stats={"authors": 0},
        )

    monkeypatch.setattr(main, "run_job", slow_run)
    monkeypatch.setattr(main.settings, "search_cache_ttl_seconds", 3600)
    payload = main.JobRequest(topic="federated learning", depth=2)

    first = await main.create(payload)
    gate.set()
    await asyncio.sleep(0.02)
    assert len(started) == 1

    gate.clear()
    monkeypatch.setattr(main.settings, "search_cache_ttl_seconds", 0.001)
    await asyncio.sleep(0.02)
    one = await main.create(payload)
    two = await main.create(payload)
    assert one["cached"] is True and one["stale"] is True
    assert one["refresh_id"] == two["refresh_id"]
    assert one["id"] == first["id"]
    await asyncio.sleep(0.02)
    assert len(started) == 2  # the refresh started once, not twice
    gate.set()
    await asyncio.sleep(0.02)
