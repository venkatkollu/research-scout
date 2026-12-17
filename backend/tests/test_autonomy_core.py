"""Phase 1 core: durable queue, checkpoints, circuit breaker, outbox, headers."""

from __future__ import annotations

import sqlite3

import pytest

import app.store as store
from app.autonomy import breaker, checkpoint, outbox, queue, repo
from app.core import mailer


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "autonomy.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    repo.reset_for_tests()
    yield conn
    repo.reset_for_tests()
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


def test_queue_idempotency_and_complete(fresh_db):
    first = queue.enqueue("search", {"topic": "x"}, idempotency_key="k1", now=100)
    second = queue.enqueue("search", {"topic": "y"}, idempotency_key="k1", now=100)
    assert first["id"] == second["id"]
    assert queue.claim("w1", now=100)["state"] == "running"
    assert queue.claim("w2", now=100) is None
    queue.complete(first["id"], {"ok": True}, now=101)
    done = queue.get(first["id"])
    assert done["state"] == "done" and done["result"] == {"ok": True}


def test_queue_lease_expiry_reclaims_job(fresh_db):
    job = queue.enqueue("search", {}, now=100)
    claimed = queue.claim("w1", lease_seconds=10, now=100)
    assert claimed["id"] == job["id"]
    assert queue.claim("w2", now=105) is None
    again = queue.claim("w2", now=111)
    assert again["id"] == job["id"] and again["attempts"] == 2 and again["worker"] == "w2"


def test_queue_backoff_retry_after_and_dead_letter(fresh_db):
    job = queue.enqueue("search", {"max_attempts": 2}, now=100)
    queue.claim("w", now=100)
    failed = queue.fail(job["id"], "boom", now=100, rng=lambda: 0.5)
    # attempts=1 -> base 30 * (0.5 + 0.5*0.5) = 22.5
    assert failed["state"] == "queued" and failed["retry_in"] == pytest.approx(22.5)
    assert queue.claim("w", now=110) is None
    queue.claim("w", now=130)
    dead = queue.fail(job["id"], "boom again", max_attempts=2, now=130)
    assert dead["state"] == "dead_letter"
    assert [j["id"] for j in queue.list_jobs(state="dead_letter")] == [job["id"]]
    revived = queue.retry_dead_letter(job["id"], now=200)
    assert revived["state"] == "queued" and revived["attempts"] == 0

    other = queue.enqueue("search", {}, now=100)
    queue.claim("w", now=100)
    wait = queue.fail(other["id"], "rate limited", retry_after="120", now=100)
    assert wait["retry_in"] == 120.0
    header = queue.fail(other["id"], "rate limited", retry_after=7, now=100)
    assert header["run_after"] == 107.0


async def test_queue_run_once_retries_handler_error(fresh_db):
    calls = {"n": 0}

    def handler(payload):
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("temporary")
        return {"done": payload["topic"]}

    job = queue.enqueue("search", {"topic": "perovskite"}, now=100)
    result = await queue.run_once({"search": handler}, now=100)
    assert result["state"] == "queued" and "temporary" in result["last_error"]
    later = result["run_after"]
    result = await queue.run_once({"search": handler}, now=later + 1)
    assert result["state"] == "done"
    assert result["result"] == {"done": "perovskite"}


def test_checkpoints_round_trip(fresh_db):
    assert checkpoint.load("j1", "harvest") is None
    checkpoint.save("j1", "harvest", {"works": [1, 2]})
    assert checkpoint.load("j1", "harvest") == {"works": [1, 2]}
    assert checkpoint.completed("j1", "harvest")
    checkpoint.save("j1", "harvest", {"works": [3]})
    assert checkpoint.load("j1", "harvest") == {"works": [3]}


def test_circuit_breaker_opens_and_resets(fresh_db):
    source = "api.example.org"
    assert breaker.allow(source, now=100)
    for _ in range(breaker.FAILURE_THRESHOLD):
        breaker.record_failure(source, "HTTP 503", now=100)
    assert not breaker.allow(source, now=100)
    assert not breaker.allow(source, now=100 + breaker.COOLDOWN_SECONDS - 1)
    assert breaker.allow(source, now=100 + breaker.COOLDOWN_SECONDS + 1)
    breaker.record_success(source, now=500)
    state = breaker.state(source)
    assert state["failures"] == 0


async def test_outbox_recovery_never_resends_unknown(fresh_db):
    entry = outbox.prepare(
        campaign_id="c1", contact_id="ct1", message_row_id="m1",
        to_email="ada@example.edu", subject="Hi", body="Hello",
        rfc_message_id="<abc@example.org>", now=100,
    )
    # Preparing the same message row again is idempotent.
    same = outbox.prepare(
        campaign_id="c1", contact_id="ct1", message_row_id="m1",
        to_email="ada@example.edu", subject="Hi", body="Hello",
        rfc_message_id="<other@example.org>", now=101,
    )
    assert same["id"] == entry["id"]
    outbox.mark_sending(entry["id"], now=100)
    summary = await outbox.recover(lambda mid: False, now=200)
    assert summary["needs_review"] == 1
    row = outbox.get(entry["id"])
    assert row["state"] == "needs_review"
    assert "Not resent" in row["last_error"]

    found = outbox.prepare(
        campaign_id="c1", contact_id="ct2", message_row_id="m2",
        to_email="bob@example.edu", subject="Hi", body="Hello",
        rfc_message_id="<def@example.org>", now=100,
    )
    outbox.mark_sending(found["id"])
    summary = await outbox.recover(lambda mid: True, now=201)
    assert summary["found"] == 1
    assert outbox.get(found["id"])["state"] == "sent"


async def test_outbox_recovery_check_error_is_needs_review(fresh_db):
    entry = outbox.prepare(
        campaign_id="c1", contact_id="ct1", message_row_id="m1",
        to_email="ada@example.edu", subject="Hi", body="Hello",
        rfc_message_id="<abc@example.org>",
    )
    outbox.mark_sending(entry["id"])

    def broken(_):
        raise RuntimeError("mailbox unavailable")

    summary = await outbox.recover(broken)
    assert summary["needs_review"] == 1
    assert outbox.get(entry["id"])["state"] == "needs_review"


def test_mailer_build_message_uses_precomputed_id_and_headers():
    message, message_id = mailer._build_message(
        sender_name="Sam", sender_email="sam@journal.example",
        to_email="ada@example.edu", to_name="Ada", subject="Hello", body="Body",
        reply_to="", message_id="<fixed@journal.example>",
        list_unsubscribe="<mailto:sam@journal.example?subject=unsubscribe>",
    )
    assert message_id == "<fixed@journal.example>"
    assert message["Message-ID"] == "<fixed@journal.example>"
    assert message["List-Unsubscribe"].startswith("<mailto:sam@journal.example")

    generated, generated_id = mailer._build_message(
        sender_name="", sender_email="sam@journal.example",
        to_email="ada@example.edu", to_name="", subject="Hello", body="Body",
        reply_to="",
    )
    assert generated["Message-ID"] == generated_id
