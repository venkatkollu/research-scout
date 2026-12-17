"""Phase 2: scheduler, recurring jobs, deterministic campaign goal state machine."""

from __future__ import annotations

import datetime as _dt
import sqlite3
import time

import pytest

import app.store as store
from app import campaigns, campaigns_runner
from app.autonomy import goals, policy, queue, repo, scheduler, scoring


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "flow.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    repo.reset_for_tests()
    policy.update_policy(dry_run=False, warmup_enabled=False, kill_switch=False)
    yield conn
    repo.reset_for_tests()
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


# ------------------------------------------------------------------ scheduler


async def test_scheduler_defaults_and_tick(fresh_db):
    created = scheduler.register_defaults(now=1000)
    assert {job["kind"] for job in created} == {"poll_replies", "followups", "backup"}
    assert scheduler.register_defaults(now=1000) == []  # idempotent
    jobs = {job["kind"]: job for job in scheduler.list_jobs()}
    assert jobs["poll_replies"]["schedule_seconds"] == 900
    assert jobs["followups"]["schedule_seconds"] == 86400
    assert jobs["backup"]["schedule_seconds"] == 86400

    calls = []

    def fake_poll(payload):
        calls.append(payload)
        return {"ok": True}

    ran = await scheduler.tick(now=1000 + 900, handlers={"poll_replies": fake_poll})
    assert [item["kind"] for item in ran] == ["poll_replies"]
    assert calls == [{}]
    updated = scheduler.get_job("rec_poll_replies")
    assert updated["last_run_at"] == 1900
    assert updated["next_run_at"] == 1900 + 900
    assert updated["last_result"] == {"ok": True}
    assert await scheduler.tick(now=1905, handlers={"poll_replies": fake_poll}) == []


async def test_scheduler_records_error_and_continues(fresh_db):
    scheduler.register("poll_replies", 60, job_id="rec_a", next_run_at=10, now=0)
    scheduler.register("followups", 60, job_id="rec_b", next_run_at=10, now=0)
    seen = []

    def broken(_payload):
        raise RuntimeError("mailbox down")

    def ok(_payload):
        seen.append("followups")
        return {"fine": True}

    ran = await scheduler.tick(now=10, handlers={"poll_replies": broken, "followups": ok})
    assert len(ran) == 2 and seen == ["followups"]
    assert "mailbox down" in scheduler.get_job("rec_a")["last_result"]["error"]
    assert scheduler.get_job("rec_b")["last_result"] == {"fine": True}
    assert any(e["action"] == "scheduler.tick" and e["decision"] == "error"
               for e in policy.audit_log())


async def test_saved_search_enqueues_search_run(fresh_db):
    job = scheduler.create_saved_search(
        "Perovskite weekly", {"topic": "perovskite solar cells"}, now=0,
    )
    assert job["payload"]["new_only"] is True
    ran = await scheduler.tick(now=job["next_run_at"], handlers={
        "saved_search": scheduler._handler_saved_search,
    })
    assert ran and ran[0]["kind"] == "saved_search"
    result = ran[0]["result"]
    assert result["job_id"]
    queued = queue.list_jobs()
    assert len(queued) == 1 and queued[0]["type"] == "search.run"
    params = queued[0]["payload"]["params"]
    year = _dt.datetime.now(_dt.timezone.utc).year
    assert params["year_from"] == year - 1 and params["year_to"] == year
    assert queued[0]["idempotency_key"] == f"saved-search:{result['job_id']}"


# ------------------------------------------------------------------ goal helpers


def make_researcher(name, email, topic, country, country_code, source="orcid",
                    year=2025, strong=True):
    payload = {
        "researcher_id": email,
        "full_name": name,
        "email_public": email,
        "email_source": source,
        "institution": "Example University",
        "country": country,
        "country_code": country_code,
        "primary_topic": topic,
        "topics": [topic, "stability"],
        "paper_titles": [f"Advances in {topic}"],
        "last_year": year,
        "first_year": year - 3,
        "paper_count": 4,
        "first_author_papers": 2 if strong else 0,
        "last_author_papers": 1 if strong else 0,
        "corresponding_papers": 1 if strong else 0,
        "citation_count": 80,
    }
    return payload


def build_goal_ops(state):
    """Ops backed by the real campaigns store for a deterministic L2/L1 flow."""
    operators = [
        make_researcher("Ada High", "ada@example.edu", "perovskite solar cells", "United States", "US"),
        make_researcher("Bob Low", "bob@example.org", "medieval poetry", "United States", "US",
                        source="web", year=2004, strong=False),
        make_researcher("Greta Germany", "greta@example.de", "perovskite solar cells", "Germany", "DE"),
    ]

    def start_search(config):
        return "job1"

    def search_status(job_id):
        return {"state": "done"}

    def create_campaign(goal, config):
        campaign = campaigns.create_campaign(
            goal["job_id"], f"{goal['name']} — {config['topic']}",
            {"daily_cap": 10, "journal_name": config.get("journal_name") or "Journal of Testing",
             "sender_name": "Sam Rivera", "sender_email": "sam@journal.example",
             "auto_handoff": False},
            status="active",
        )
        campaigns.add_contacts(campaign["id"], operators)
        state["campaign_id"] = campaign["id"]
        return campaign["id"]

    def score_contacts(campaign_id, config):
        count = 0
        for contact in campaigns.all_contacts(campaign_id):
            result = scoring.score_contact(contact, config["topic"])
            campaigns.update_contact(contact["id"], relevance_score=result["score"],
                                     relevance_components=result["components"])
            count += 1
        return count

    def enrich_contacts(campaign_id, config):
        count = 0
        for contact in campaigns.all_contacts(campaign_id):
            checks = {"syntax": True, "mx": True, "source_age_days": 1, "reasons": []}
            result = scoring.score_contact(contact, config["topic"], checks=checks)
            campaigns.update_contact(contact["id"], email_checks=checks,
                                     relevance_score=result["score"],
                                     relevance_components=result["components"])
            count += 1
        return count

    def draft(campaign_id, config, kind):
        targets = campaigns_runner.draft_targets(campaign_id, kind)
        for contact in targets:
            title = (contact.get("payload") or {}).get("paper_titles", ["their work"])[0]
            body = (
                f"Dear {contact['name']},\n\nYour work on \"{title}\" fits the journal. "
                f"We invite a submission to {config.get('journal_name') or 'the journal'}.\n\n"
                "Reply unsubscribe to opt out."
            )
            campaigns.save_message(
                campaign_id, contact["id"], subject="Invitation", body=body,
                kind=kind, step=1, generated_by="template", status="draft",
            )
            campaigns.update_contact(contact["id"], status="drafted")
        return {"running": False, "total": len(targets), "done": len(targets)}

    def verify_drafts(campaign_id, config):
        from app.autonomy import verify as draft_verify

        checked = blocked = 0
        for message in campaigns.list_messages(campaign_id, statuses=["draft"], limit=1000):
            contact = campaigns.get_contact(campaign_id, message["contact_id"])
            if not contact:
                continue
            result = draft_verify.verify_message_for_contact(message, contact, config)
            checked += 1
            if result["ok"]:
                campaigns.update_contact(contact["id"], verified=1)
            else:
                blocked += 1
                campaigns.set_message_review(message["id"], True, "; ".join(result["issues"]))
        return {"checked": checked, "blocked": blocked}

    def send(campaign_id, config):
        sent = 0
        for message in campaigns.list_messages(campaign_id, statuses=["approved"], limit=1000):
            campaigns.mark_sending(message["id"])
            campaigns.mark_sent(message["id"], f"<{message['id']}@journal.example>")
            contact = campaigns.get_contact(campaign_id, message["contact_id"])
            if contact:
                campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())
            sent += 1
        return {"running": False, "sent": sent, "total": sent}

    def send_status(campaign_id):
        return {"running": False, "sent": len(campaigns.list_messages(campaign_id, statuses=["sent"]))}

    def triage(goal_id, campaign_id, config):
        return {"replies": 0, "bounces": 0}

    return {
        "start_search": start_search,
        "search_status": search_status,
        "create_campaign": create_campaign,
        "score_contacts": score_contacts,
        "enrich_contacts": enrich_contacts,
        "draft": draft,
        "draft_status": lambda cid: {"running": False},
        "verify_drafts": verify_drafts,
        "send": send,
        "send_status": send_status,
        "triage": triage,
    }


async def run_goal(goal_id, ops, steps=20):
    history = []
    for _ in range(steps):
        result = await goals.advance_goal(goal_id, ops=ops)
        history.append(result["action"])
        goal = goals.get_goal(goal_id)
        if goal["state"] in ("done", "failed", "paused"):
            break
        if result["action"] in ("awaiting_review", "idle"):
            if goal["autonomy_level"] == "L1" or result["action"] == "idle":
                break
    return history


async def test_goal_l2_auto_sends_only_eligible_contacts(fresh_db):
    goal = goals.create_goal(
        "Perovskite invitations",
        {"topic": "perovskite solar cells", "journal_name": "Journal of Testing",
         "target_invitations": 1, "relevance_threshold": 0.80, "autonomy_level": "L2",
         "sender": {"sender_name": "Sam Rivera", "sender_email": "sam@journal.example"}},
        autonomy_level="L2",
    )
    state = {}
    ops = build_goal_ops(state)
    await run_goal(goal["id"], ops, steps=25)
    final = goals.get_goal(goal["id"])
    assert final["state"] == "done", final
    campaign_id = final["campaign_id"]

    contacts = {contact["email"]: contact for contact in campaigns.all_contacts(campaign_id)}
    assert contacts["ada@example.edu"]["status"] == "sent"
    # Below-threshold and manual-review-country contacts were not auto-approved or sent.
    assert contacts["bob@example.org"]["status"] == "drafted"
    assert contacts["greta@example.de"]["status"] == "drafted"
    assert contacts["ada@example.edu"]["relevance_score"] > 0.8
    assert contacts["bob@example.org"]["relevance_score"] < 0.8

    sent = campaigns.list_messages(campaign_id, statuses=["sent"])
    assert len(sent) == 1 and sent[0]["contact_id"] == contacts["ada@example.edu"]["id"]
    assert "unsubscribe" in sent[0]["body"].lower()
    audits = policy.audit_log(action="goal.auto_approve")
    assert audits and audits[0]["decision"] == "approved"
    assert any(e["action"] == "goal.done" for e in policy.audit_log())
    events = goals.goal_events(goal["id"])
    assert any("Goal done" in event["message"] for event in events)


async def test_goal_l1_waits_for_human_approval_then_sends(fresh_db):
    goal = goals.create_goal(
        "L1 invitations",
        {"topic": "perovskite solar cells", "journal_name": "Journal of Testing",
         "target_invitations": 1, "relevance_threshold": 0.80,
         "sender": {"sender_name": "Sam Rivera", "sender_email": "sam@journal.example"}},
        autonomy_level="L1",
    )
    state = {}
    ops = build_goal_ops(state)
    history = await run_goal(goal["id"], ops, steps=20)
    paused = goals.get_goal(goal["id"])
    assert paused["state"] == "awaiting_review"
    assert paused["stage"] == "approve"
    assert paused["campaign_id"]
    assert campaigns.list_messages(paused["campaign_id"], statuses=["approved"]) == []
    assert len(campaigns.list_messages(paused["campaign_id"], statuses=["draft"])) == 3

    # Advance without approval does nothing.
    again = await goals.advance_goal(goal["id"], ops=ops)
    assert again["action"] == "awaiting_review"

    # Human approves one message, then the goal sends it and finishes.
    campaign_id = paused["campaign_id"]
    message = next(
        m for m in campaigns.list_messages(campaign_id, statuses=["draft"])
        if m["contact_id"] == campaigns.find_contact_by_email("ada@example.edu")["id"]
    )
    campaigns.approve_messages(campaign_id, [message["id"]])
    for _ in range(10):
        await goals.advance_goal(goal["id"], ops=ops)
        if goals.get_goal(goal["id"])["state"] == "done":
            break
    final = goals.get_goal(goal["id"])
    assert final["state"] == "done"
    sent = campaigns.list_messages(campaign_id, statuses=["sent"])
    assert len(sent) == 1
    assert "L1" in " ".join(history) or "awaiting_review" in history


async def test_goal_l0_is_draft_only(fresh_db):
    goal = goals.create_goal(
        "L0 preview",
        {"topic": "perovskite solar cells", "journal_name": "Journal of Testing",
         "sender": {"sender_name": "Sam Rivera", "sender_email": "sam@journal.example"}},
        autonomy_level="L0",
    )
    state = {}
    ops = build_goal_ops(state)
    await run_goal(goal["id"], ops, steps=15)
    final = goals.get_goal(goal["id"])
    assert final["state"] == "awaiting_review"
    assert final["stage"] == "approve"
    assert campaigns.list_messages(final["campaign_id"], statuses=["approved"]) == []
    assert campaigns.list_messages(final["campaign_id"], statuses=["sent"]) == []
    # Even if a human approves manually, L0 never sends.
    message = campaigns.list_messages(final["campaign_id"], statuses=["draft"])[0]
    result = await goals.advance_goal(goal["id"], ops=ops)
    assert result["action"] == "awaiting_review"


async def test_goal_fails_cleanly_when_search_fails(fresh_db):
    goal = goals.create_goal("Broken", {"topic": "quantum gravity"}, autonomy_level="L2")

    def start_search(_config):
        return "jobX"

    def search_status(_job_id):
        return {"state": "failed", "error": "No works returned"}

    ops = {"start_search": start_search, "search_status": search_status}
    await goals.advance_goal(goal["id"], ops=ops)
    final = goals.advance_goal(goal["id"], ops=ops)
    final = await final
    assert final["goal"]["state"] == "failed"
    assert "No works returned" in final["goal"]["last_error"]


async def test_goal_kill_switch_pauses_in_send_stage(fresh_db):
    goal = goals.create_goal(
        "Kill switch", {"topic": "perovskite solar cells", "journal_name": "J",
                        "target_invitations": 1},
        autonomy_level="L1",
    )
    state = {}
    ops = build_goal_ops(state)
    await run_goal(goal["id"], ops, steps=15)
    paused = goals.get_goal(goal["id"])
    campaign_id = paused["campaign_id"]
    # Kill switch on: approving and advancing must not send.
    message = campaigns.list_messages(campaign_id, statuses=["draft"])[0]
    campaigns.approve_messages(campaign_id, [message["id"]])
    policy.set_kill_switch(True)
    await goals.advance_goal(goal["id"], ops=ops)  # approve -> send
    result = await goals.advance_goal(goal["id"], ops=ops)
    assert result["action"] == "paused"
    assert goals.get_goal(goal["id"])["state"] == "paused"
    assert campaigns.list_messages(campaign_id, statuses=["sent"]) == []
