"""Phase 3: safety controls, caps, cooldown, country policy, auto-pause, audit."""

from __future__ import annotations

import sqlite3
import time

import pytest

import app.store as store
from app import campaigns
from app.autonomy import policy, repo


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "safety.db"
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


def researcher(email="ada@example.edu", **extra):
    row = {
        "researcher_id": "r1", "full_name": "Ada Okonkwo", "email_public": email,
        "institution": "Example University", "country": "United States",
        "country_code": "US", "citation_count": 100, "paper_count": 4,
        "primary_topic": "Perovskite Solar Cells",
    }
    row.update(extra)
    return row


def make_campaign(config=None, status="active", created_at=None, name="Test"):
    campaign = campaigns.create_campaign("job1", name, config or {"daily_cap": 100})
    if created_at is not None:
        store.db().execute(
            "UPDATE campaigns SET created_at=? WHERE id=?", (created_at, campaign["id"])
        )
    if status != "draft":
        campaigns.update_campaign(campaign["id"], status=status)
    return campaigns.get_campaign(campaign["id"])


def message_for(campaign_id, contact, body=None):
    return {
        "id": "msg1", "campaign_id": campaign_id, "contact_id": contact["id"],
        "kind": "initial", "subject": "Invitation",
        "body": body if body is not None else
        "Dear Ada, please submit. Reply unsubscribe to opt out.",
    }


def enable_sending(**overrides):
    settings = {"dry_run": False, "kill_switch": False, "warmup_enabled": False,
                "daily_cap": 100, "per_domain_cap": 0}
    settings.update(overrides)
    policy.update_policy(**settings)


def test_defaults_dry_run_and_kill_switch(fresh_db):
    data = policy.get_policy()
    assert data["dry_run"] is True
    assert data["kill_switch"] is False
    campaign = make_campaign()
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.all_contacts(campaign["id"])[0]
    assert policy.policy_check(campaign=campaign, contact=contact,
                               message=message_for(campaign["id"], contact))["decision"] == "dry_run"

    enable_sending()
    assert policy.policy_check(campaign=campaign, contact=contact,
                               message=message_for(campaign["id"], contact))["allow"] is True

    policy.set_kill_switch(True)
    result = policy.policy_check(campaign=campaign, contact=contact,
                                 message=message_for(campaign["id"], contact))
    assert not result["allow"] and result["reason"] == "kill_switch"
    entries = policy.audit_log(action="send.decision")
    assert any(entry["decision"] == "deny" and entry["reason"] == "kill_switch" for entry in entries)


def test_suppressed_invalid_and_missing_opt_out_are_denied(fresh_db):
    enable_sending()
    campaign = make_campaign()
    campaigns.add_contacts(campaign["id"], [researcher(), researcher("bad@@x")])
    contacts = campaigns.all_contacts(campaign["id"])
    blocked = [c for c in contacts if c["email"] == "ada@example.edu"][0]
    campaigns.suppress_email("ada@example.edu", reason="test")
    result = policy.policy_check(campaign=campaign, contact=blocked,
                                 message=message_for(campaign["id"], blocked))
    assert result["reason"] == "suppressed"

    other = [c for c in contacts if c["email"] == "bad@@x"][0]
    assert policy.policy_check(campaign=campaign, contact=other,
                               message=message_for(campaign["id"], other))["reason"] == "invalid_email"

    clean_campaign = make_campaign(name="Clean")
    campaigns.add_contacts(clean_campaign["id"], [researcher("bob@example.edu")])
    bob = campaigns.all_contacts(clean_campaign["id"])[0]
    result = policy.policy_check(
        campaign=clean_campaign, contact=bob,
        message=message_for(clean_campaign["id"], bob, body="Please submit your paper."),
    )
    assert result["reason"] == "missing_opt_out"


def test_daily_cap_warmup_and_domain_cap(fresh_db):
    enable_sending(warmup_enabled=True, daily_cap=100, per_domain_cap=0)
    campaign = make_campaign(config={"daily_cap": 500}, created_at=time.time() - 10 * 86400)
    rows = [researcher(f"user{i}@example.edu", researcher_id=f"r{i}") for i in range(160)]
    campaigns.add_contacts(campaign["id"], rows)
    contacts = campaigns.all_contacts(campaign["id"])
    now = time.time()
    for contact in contacts:
        store.db().execute(
            "INSERT INTO messages (id, campaign_id, contact_id, kind, step, subject, body,"
            " status, sent_at, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (f"m{contact['id']}", campaign["id"], contact["id"], "initial", 1, "S", "B",
             "sent", now, now, now),
        )
    new_contact = campaigns.all_contacts(campaign["id"])[0]
    # A fresh contact not yet sent to.
    campaigns.add_contacts(campaign["id"], [researcher("new@example.org", researcher_id="rn")])
    target = [c for c in campaigns.all_contacts(campaign["id"]) if c["email"] == "new@example.org"][0]
    result = policy.policy_check(campaign=campaign, contact=target,
                                 message=message_for(campaign["id"], target))
    assert result["reason"] == "daily_cap" and result["cap"] == 100

    # Turning warm-up off lifts the cap to the configured daily cap.
    policy.update_policy(warmup_enabled=False, daily_cap=200)
    campaign = campaigns.get_campaign(campaign["id"])
    result = policy.policy_check(campaign=campaign, contact=target,
                                 message=message_for(campaign["id"], target))
    assert result["allow"] is True

    # Per-domain cap 1: example.edu already has sends today.
    policy.update_policy(per_domain_cap=1, daily_cap=500)
    campaigns.add_contacts(campaign["id"], [researcher("second@example.edu", researcher_id="r2")])
    second = [c for c in campaigns.all_contacts(campaign["id"]) if c["email"] == "second@example.edu"][0]
    result = policy.policy_check(campaign=campaign, contact=second,
                                 message=message_for(campaign["id"], second))
    assert result["reason"] == "domain_cap" and result["domain"] == "example.edu"


def test_country_policy_germany_unknown_and_block(fresh_db):
    enable_sending()
    campaign = make_campaign()
    campaigns.add_contacts(campaign["id"], [
        researcher("de@example.de", researcher_id="de", country="Germany", country_code="DE"),
        researcher("unk@example.org", researcher_id="unk", country="", country_code=""),
        researcher("ir@example.ir", researcher_id="ir", country="Iran", country_code="IR"),
    ])
    contacts = {c["email"]: c for c in campaigns.all_contacts(campaign["id"])}
    de = contacts["de@example.de"]
    unknown = contacts["unk@example.org"]
    assert policy.country_decision("Germany", "DE") == "manual_review"
    assert policy.country_decision("", "") == "manual_review"
    result = policy.policy_check(campaign=campaign, contact=de,
                                 message=message_for(campaign["id"], de), auto=True)
    assert result["reason"] == "country_manual_review"
    # A human-approved batch (auto=False) may proceed for a manual-review country.
    assert policy.policy_check(campaign=campaign, contact=de,
                               message=message_for(campaign["id"], de), auto=False)["allow"] is True
    assert policy.policy_check(campaign=campaign, contact=unknown,
                               message=message_for(campaign["id"], unknown), auto=True)["reason"] == "country_manual_review"

    policy.update_policy(blocked_countries=["IR"])
    ir = contacts["ir@example.ir"]
    assert policy.policy_check(campaign=campaign, contact=ir,
                               message=message_for(campaign["id"], ir))["reason"] == "country_blocked"


def test_one_active_campaign_and_cooldown(fresh_db):
    enable_sending()
    first = make_campaign(name="First", status="active")
    campaigns.add_contacts(first["id"], [researcher("ada@example.edu")])
    contact_a = campaigns.all_contacts(first["id"])[0]
    now = time.time()
    campaigns.update_contact(contact_a["id"], status="sent", last_sent_at=now)

    second = make_campaign(name="Second", status="active")
    campaigns.add_contacts(second["id"], [researcher("ada@example.edu")])
    contact_b = campaigns.all_contacts(second["id"])[0]
    result = policy.policy_check(campaign=second, contact=contact_b,
                                 message=message_for(second["id"], contact_b))
    assert result["reason"] == "active_campaign"

    # Once the first campaign is done, the 90-day cooldown still applies.
    campaigns.update_campaign(first["id"], status="done")
    result = policy.policy_check(campaign=second, contact=contact_b,
                                 message=message_for(second["id"], contact_b))
    assert result["reason"] == "cooldown"

    # A contact from over 90 days ago is allowed again.
    campaigns.update_contact(contact_a["id"], last_sent_at=now - 91 * 86400)
    assert policy.policy_check(campaign=second, contact=contact_b,
                               message=message_for(second["id"], contact_b))["allow"] is True


def test_auto_pause_bounce_rate_and_consecutive_bounces(fresh_db):
    enable_sending()
    campaign = make_campaign()
    rows = [researcher(f"u{i}@example.edu", researcher_id=f"r{i}") for i in range(50)]
    campaigns.add_contacts(campaign["id"], rows)
    contacts = campaigns.all_contacts(campaign["id"])
    now = time.time()
    for index, contact in enumerate(contacts):
        bounced = index < 2
        campaigns.update_contact(
            contact["id"], status="bounced" if bounced else "sent", last_sent_at=now - index,
            bounced_at=now if bounced else None,
        )
    result = policy.evaluate_health(campaign["id"])
    assert result["sent"] == 50 and result["bounced"] == 2
    assert result["paused"] is True
    assert "bounce rate" in result["reason"]
    assert campaigns.get_campaign(campaign["id"])["status"] == "paused"
    assert policy.paused_reason(campaign["id"])

    # 3 consecutive hard bounces pause even below the 50-send minimum.
    other = make_campaign(name="Other")
    campaigns.add_contacts(other["id"], [researcher(f"v{i}@example.edu", researcher_id=f"v{i}") for i in range(4)])
    other_contacts = campaigns.all_contacts(other["id"])
    for index, contact in enumerate(other_contacts):
        bounced = index < 3
        campaigns.update_contact(
            contact["id"], status="bounced" if bounced else "sent",
            last_sent_at=now - index, bounced_at=now if bounced else None,
        )
    result = policy.evaluate_health(other["id"])
    assert result["paused"] is True and "consecutive" in result["reason"]


def test_complaint_suppresses_and_pauses(fresh_db):
    enable_sending()
    campaign = make_campaign()
    campaigns.add_contacts(campaign["id"], [researcher("ada@example.edu")])
    policy.record_spam_complaint("ada@example.edu", campaign_id=campaign["id"])
    assert campaigns.is_suppressed("ada@example.edu")
    assert campaigns.get_campaign(campaign["id"])["status"] == "paused"
    assert any(e["action"] == "complaint" for e in policy.audit_log())


def test_auth_failure_markers():
    assert policy.looks_like_auth_failure("SMTPAuthenticationError: 535 5.7.8 bad credentials")
    assert policy.looks_like_auth_failure("invalid_grant: token expired")
    assert not policy.looks_like_auth_failure("550 5.1.1 user unknown")


def test_health_settings_never_return_secrets(fresh_db):
    data = policy.get_policy()
    assert set(data) >= {"kill_switch", "dry_run", "daily_cap", "country_policy"}
    assert "smtp" not in data and "password" not in data
