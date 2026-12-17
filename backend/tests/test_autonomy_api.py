"""API contract tests for autonomy routes (no lifespan, fresh temp database)."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

import app.store as store
from app.autonomy import repo, unsubscribe
from app.core import local


@pytest.fixture()
def client(tmp_path, monkeypatch):
    path = tmp_path / "api.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    monkeypatch.setattr(local, "LOCAL_PATH", tmp_path / "local.json")
    repo.reset_for_tests()
    from app.main import app

    yield TestClient(app)
    repo.reset_for_tests()
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


def test_autonomy_settings_kill_switch_and_audit(client):
    response = client.get("/api/autonomy/settings")
    assert response.status_code == 200
    assert response.json()["dry_run"] is True
    assert response.json()["kill_switch"] is False

    updated = client.put("/api/autonomy/settings", json={
        "dry_run": False, "daily_cap": 25, "per_domain_cap": 2, "cooldown_days": 30,
        "country_policy": {"DE": "manual_review"},
    })
    assert updated.status_code == 200
    data = updated.json()
    assert data["dry_run"] is False and data["daily_cap"] == 25
    assert data["per_domain_cap"] == 2 and data["cooldown_days"] == 30

    killed = client.post("/api/autonomy/kill-switch", json={"on": True})
    assert killed.json()["kill_switch"] is True
    audit = client.get("/api/autonomy/audit?action=policy.update").json()["entries"]
    assert audit and audit[0]["decision"] == "updated"


def test_health_scheduler_and_goals_routes(client):
    health = client.get("/api/autonomy/health")
    assert health.status_code == 200
    body = health.json()
    assert body["ok"] is True and "queue" in body and "outbox" in body

    created = client.post("/api/scheduler/saved-searches", json={
        "name": "Weekly perovskite", "topic": "perovskite solar cells",
    })
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert any(job["id"] == job_id for job in client.get("/api/scheduler").json()["jobs"])
    patched = client.patch(f"/api/scheduler/{job_id}", json={"enabled": False})
    assert patched.status_code == 200 and patched.json()["enabled"] == 0
    assert client.delete(f"/api/scheduler/{job_id}").status_code == 200

    goal = client.post("/api/goals", json={
        "name": "Goal", "topic": "perovskite solar cells", "autonomy_level": "L2",
        "target_invitations": 10,
    })
    assert goal.status_code == 201
    goal_id = goal.json()["id"]
    assert goal.json()["autonomy_level"] == "L2"
    listed = client.get("/api/goals").json()["goals"]
    assert any(item["id"] == goal_id for item in listed)
    assert client.get(f"/api/goals/{goal_id}").status_code == 200
    assert client.post(f"/api/goals/{goal_id}/pause").json()["state"] == "paused"
    assert client.post(f"/api/goals/{goal_id}/resume").json()["state"] == "active"
    assert client.delete(f"/api/goals/{goal_id}").json()["deleted"] is True

    bad = client.post("/api/goals", json={"name": "Bad", "topic": "   "})
    assert bad.status_code == 400


def test_unsubscribe_link_is_signed_and_suppresses(client):
    token = unsubscribe.token("ada@example.edu")
    bad = client.get("/api/unsubscribe", params={"email": "ada@example.edu", "token": "nope"})
    assert bad.status_code == 400

    ok = client.get("/api/unsubscribe", params={"email": "ada@example.edu", "token": token})
    assert ok.status_code == 200
    assert "unsubscribed" in ok.text.lower()
    from app import campaigns

    assert campaigns.is_suppressed("ada@example.edu")
    entries = client.get("/api/autonomy/audit?action=unsubscribe.one_click").json()["entries"]
    assert entries and entries[0]["decision"] == "suppressed"


def test_outbox_and_queue_listing_and_setup(client):
    assert client.get("/api/autonomy/jobs").status_code == 200
    assert client.get("/api/outbox").status_code == 200
    setup = client.get("/api/setup/status")
    assert setup.status_code == 200
    assert setup.json()["dry_run"] is True
    budgets = client.put("/api/autonomy/budgets", json={"source": "api.openalex.org", "limit_per_day": 100})
    assert budgets.status_code == 200 and budgets.json()["limit_per_day"] == 100
    assert any(b["source"] == "api.openalex.org" for b in client.get("/api/autonomy/budgets").json()["budgets"])
