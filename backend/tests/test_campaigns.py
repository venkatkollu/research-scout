"""Campaign store, copy rendering, reply triage and the outreach API."""

from __future__ import annotations

import json
import time

import pytest

import app.store as store
from app import campaigns, campaigns_runner
from app.agents import campaign_copy
from app.core import local, mailer


# ------------------------------------------------------------------ fixtures


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """A private SQLite file so campaign tests never touch the real run data."""
    import sqlite3

    path = tmp_path / "campaigns.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    yield conn
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


@pytest.fixture()
def local_file(tmp_path, monkeypatch):
    """A private data/local.json for credential and preference tests."""
    monkeypatch.setattr(local, "LOCAL_PATH", tmp_path / "local.json")
    return tmp_path / "local.json"


def researcher(**overrides):
    row = {
        "researcher_id": "r1",
        "full_name": "Ada Okonkwo",
        "email_public": "ada@example.edu",
        "email_source": "orcid",
        "institution": "Example University",
        "country": "Nigeria",
        "country_code": "NG",
        "orcid": "0000-0002-1825-0097",
        "citation_count": 120,
        "paper_count": 6,
        "primary_topic": "Perovskite Solar Cells",
        "paper_titles": "Stability of perovskite cells|Tandem architectures",
        "position": "Associate Professor",
    }
    row.update(overrides)
    return row


CONFIG = {
    "sender_name": "Sam Rivera",
    "sender_title": "Editorial Office",
    "sender_email": "sam@journal.example",
    "journal_name": "Journal of Applied Materials",
    "journal_scope": "energy materials",
    "journal_url": "https://journal.example/submit",
}


@pytest.fixture()
def campaign(fresh_db):
    store.create_job("job1", "perovskite stability", {"countries": []})
    return campaigns.create_campaign("job1", "Spring outreach", dict(CONFIG))


# ------------------------------------------------------------------ store


def test_import_skips_people_without_an_address(campaign):
    added = campaigns.add_contacts(campaign["id"], [
        researcher(),
        researcher(researcher_id="r2", full_name="No Mail",
                   email_public="  ", citation_count=900),
        researcher(researcher_id="r3", full_name="Ada Okonkwo",  # same address
                   email_public="ada@example.edu"),
        researcher(researcher_id="r4", full_name="Bo Chen",
                   email_public="bo@example.edu", citation_count=300,
                   orcid="0000-0001-1111-2222"),
    ])
    assert added == {"added": 2, "skipped": 2, "suppressed": 0}
    rows, total = campaigns.list_contacts(campaign["id"])
    assert total == 2
    assert {row["name"] for row in rows} == {"Ada Okonkwo", "Bo Chen"}


def test_researcher_is_not_imported_again_from_a_later_search(fresh_db, campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    store.create_job("job2", "related topic", {})
    later = campaigns.create_campaign("job2", "Later search", dict(CONFIG))
    result = campaigns.add_contacts(later["id"], [
        researcher(researcher_id="new-run-id", email_public=" ADA@EXAMPLE.EDU "),
        researcher(researcher_id="another-id", email_public="different@example.edu",
                   orcid="0000-0002-1825-0097"),
        researcher(researcher_id="new-person", email_public="new@example.edu",
                   orcid="0000-0001-1111-2222"),
    ])
    assert result == {"added": 1, "skipped": 2, "suppressed": 0}


def test_lead_rows_put_the_most_cited_first():
    rows = campaigns.lead_rows_for_campaign([
        researcher(researcher_id="a", citation_count=5),
        researcher(researcher_id="b", email_public="", citation_count=9000),
        researcher(researcher_id="c", email_public="c@example.edu", citation_count=500),
    ])
    assert [row["citation_count"] for row in rows] == [500, 5]


def test_draft_approve_send_state_machine(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]

    message = campaigns.save_message(
        campaign["id"], contact["id"],
        subject="Invitation", body="Dear Ada,", generated_by="template",
    )
    assert message["status"] == "draft"
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "pending"

    assert campaigns.approve_messages(campaign["id"]) == 1
    assert campaigns.get_message(message["id"])["status"] == "approved"
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "approved"

    assert campaigns.mark_sending(message["id"]) is True
    assert campaigns.mark_sending(message["id"]) is False  # already claimed
    campaigns.mark_sent(message["id"], "<id@journal.example>")
    stored = campaigns.get_message(message["id"])
    assert stored["status"] == "sent"
    assert stored["rfc_message_id"] == "<id@journal.example>"
    assert stored["sent_at"]


def test_a_sent_message_is_never_overwritten_by_a_new_draft(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    first = campaigns.save_message(campaign["id"], contact["id"],
                                   subject="One", body="a")
    campaigns.mark_sent(first["id"], "<one@x>")

    second = campaigns.save_message(campaign["id"], contact["id"],
                                    subject="Two", body="b")
    assert second["id"] != first["id"], "the thread must keep matching a record"
    assert campaigns.get_message(first["id"])["subject"] == "One"


def test_failed_message_can_be_retried(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"], subject="s", body="b")
    campaigns.mark_failed(message["id"], "SMTP 550 relay denied")
    assert campaigns.get_message(message["id"])["status"] == "failed"
    assert campaigns.retry_message(message["id"]) is True
    assert campaigns.get_message(message["id"])["status"] == "draft"


def test_a_hand_edit_rewrites_a_draft_and_reopens_an_approved_one(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="Dear Ada,")

    edited = campaigns.update_message(message["id"], body="Dear Dr Okonkwo,")
    assert edited["body"] == "Dear Dr Okonkwo,"
    assert edited["status"] == "draft"

    with pytest.raises(ValueError, match="subject and a body"):
        campaigns.update_message(message["id"], body="   ")

    campaigns.approve_messages(campaign["id"])
    reopened = campaigns.update_message(message["id"], subject="Better subject")
    assert reopened["status"] == "draft", "a changed message must be approved again"

    campaigns.mark_sent(message["id"], "<x@y>")
    with pytest.raises(ValueError, match="can no longer be edited"):
        campaigns.update_message(message["id"], subject="too late")
    assert campaigns.get_message(message["id"])["subject"] == "Better subject"


def test_cancel_pending_drafts_leaves_sent_messages_alone(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    sent = campaigns.save_message(campaign["id"], contact["id"], subject="s", body="b")
    campaigns.mark_sent(sent["id"], "<s@x>")
    draft = campaigns.save_message(campaign["id"], contact["id"], kind="followup",
                                   step=1, subject="f", body="b")

    assert campaigns.cancel_pending_drafts(campaign["id"], contact["id"], "replied") == 1
    assert campaigns.get_message(sent["id"])["status"] == "sent"
    assert campaigns.get_message(draft["id"])["status"] == "skipped"


def test_creating_a_twice_cannot_duplicate_a_person(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    campaigns.add_contacts(campaign["id"], [researcher()])
    _, total = campaigns.list_contacts(campaign["id"])
    assert total == 1


def test_unknown_contact_status_is_rejected(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    with pytest.raises(ValueError):
        campaigns.update_contact(contact["id"], status="telepathic")


# ------------------------------------------------------------------ follow-ups


def _sent_contact(campaign, *, hours_ago: float, followups: int = 0, **row):
    if "orcid" not in row:
        row["orcid"] = f"0000-0001-{len(campaigns.list_contacts(campaign['id'])[0]) + 1:04d}-2222"
    campaigns.add_contacts(campaign["id"], [researcher(**row)])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<m@x>")
    campaigns.update_contact(
        contact["id"], status="sent", followups_sent=followups,
        last_sent_at=time.time() - hours_ago * 3600,
    )
    return campaigns.get_contact(campaign["id"], contact["id"])


def test_followup_is_due_only_after_its_window(campaign):
    early = _sent_contact(campaign, hours_ago=24, email_public="early@example.edu")
    due = _sent_contact(campaign, hours_ago=4 * 24, email_public="due@example.edu")

    due_ids = {contact["id"] for contact in campaigns.due_followups(campaign["id"])}
    assert due["id"] in due_ids
    assert early["id"] not in due_ids


def test_a_reply_stops_every_followup(campaign):
    contact = _sent_contact(campaign, hours_ago=30 * 24)
    campaigns.update_contact(contact["id"], status="replied", reply_at=time.time())
    assert campaigns.due_followups(campaign["id"]) == []


def test_an_optout_stops_every_followup(campaign):
    contact = _sent_contact(campaign, hours_ago=30 * 24)
    campaigns.update_contact(contact["id"], status="opted_out")
    assert campaigns.due_followups(campaign["id"]) == []


def test_the_schedule_ends_after_the_last_window(campaign):
    # days = [3, 7, 14]; three follow-ups already sent means nothing is left.
    contact = _sent_contact(campaign, hours_ago=90 * 24, followups=3)
    assert campaigns.due_followups(campaign["id"]) == []
    assert contact["followups_sent"] == 3


def test_a_draft_already_waiting_is_not_drafted_again(campaign):
    contact = _sent_contact(campaign, hours_ago=10 * 24)
    campaigns.save_message(campaign["id"], contact["id"], kind="followup", step=1,
                           subject="Re: Invitation", body="b")
    assert campaigns.due_followups(campaign["id"]) == []


def test_followups_can_be_switched_off(campaign):
    _sent_contact(campaign, hours_ago=30 * 24)
    campaigns.update_campaign(campaign["id"],
                              config={**campaign["config"], "followup_enabled": False})
    assert campaigns.due_followups(campaign["id"]) == []


# ------------------------------------------------------------------ copy


def test_every_template_placeholder_is_filled():
    values = campaign_copy.values_for(researcher(), dict(CONFIG), "perovskite stability")
    for key in ("name", "first_name", "institution", "country", "topic", "journal",
                "top_paper", "citation_count", "paper_count", "sender_name",
                "sender_title", "sender_email", "signature", "orcid"):
        assert values[key], f"{key} came back empty"

    body = campaign_copy.render("Dear {name} at {institution}.", values)
    assert body == "Dear Ada Okonkwo at Example University.\n"


def test_an_unknown_placeholder_renders_empty_instead_of_raising():
    values = campaign_copy.values_for(researcher(), dict(CONFIG), "topic")
    assert campaign_copy.render("Hello {not_a_real_key}", values).strip() == "Hello"


def test_template_initial_uses_only_what_we_hold():
    draft = campaign_copy.template_initial(researcher(), dict(CONFIG), "perovskite")
    assert "Dear Ada," in draft["body"]
    assert "Journal of Applied Materials" in draft["body"]
    assert "unsubscribe" in draft["body"]
    assert "submission invitation" in draft["subject"].lower()
    assert "open-access" not in draft["body"]
    assert "usual editorial process" in draft["body"]
    # Nothing invented: no fake phone number, no fake DOI, no invented finding.
    assert "http://example.edu/" not in draft["body"]


def test_template_followup_threads_the_original_subject():
    draft = campaign_copy.template_followup(
        researcher(), dict(CONFIG), "perovskite", "Invitation to submit your work", 2
    )
    assert draft["subject"] == "Re: Invitation to submit your work"
    assert "follow" in draft["body"].lower() or "following up" in draft["body"].lower()
    assert "unsubscribe" in draft["body"]


async def test_drafting_refuses_without_a_sender():
    with pytest.raises(ValueError):
        await campaign_copy.draft_initial(researcher(), dict(CONFIG, sender_name=""), "x")
    with pytest.raises(ValueError):
        await campaign_copy.draft_initial(researcher(), dict(CONFIG, sender_email=""), "x")


async def test_a_keyless_run_still_produces_a_complete_draft():
    """No LLM key configured: the template path must still yield a sendable message."""
    draft = await campaign_copy.draft_initial(researcher(), dict(CONFIG), "perovskite")
    assert draft["via"] == "template"
    assert draft["error"] is None
    assert draft["subject"] and draft["body"]
    assert "Dear Ada," in draft["body"]
    assert "sam@journal.example" in draft["body"]


# --------------------------------------------------- the template as system prompt


def test_the_saved_template_becomes_the_system_prompt():
    config = dict(
        CONFIG,
        subject_template="Your {topic} work and {journal}",
        body_template="Dear {first_name}, our own opening line. {signature}",
    )
    system = campaign_copy._system(config, followup=False)
    # The honesty rules stay; the editor's copy is added for the model to follow.
    assert "JSON object" in system
    assert "Your {topic} work and {journal}" in system
    assert "our own opening line" in system
    # With nothing saved the model keeps the built-in wording.
    assert campaign_copy._system(dict(CONFIG), followup=False) == campaign_copy.SYSTEM_PROMPT
    assert campaign_copy._system(None, followup=False) == campaign_copy.SYSTEM_PROMPT


def test_a_followup_is_driven_by_the_followup_template():
    config = dict(
        CONFIG,
        subject_template="Invitation about {topic}",
        body_template="Dear {first_name}, the invitation.",
        followup_subject="Second look at {journal}",
        followup_body="Dear {first_name}, a short nudge.",
    )
    system = campaign_copy._system(config, followup=True)
    assert "Second look at {journal}" in system
    assert "a short nudge" in system
    assert "the invitation." not in system


async def test_ai_drafts_follow_the_template_and_fill_what_it_left(monkeypatch):
    """The template reaches the system prompt, and no {tag} survives into the email."""
    seen: dict[str, list[dict[str, str]]] = {}

    async def fake_llm(writer, messages):
        seen["messages"] = messages
        return {"subject": "Hello {first_name}",
                "body": "Dear {first_name}, about {top_paper}. Regards, {signature}"}

    monkeypatch.setattr(
        campaign_copy, "active_writer",
        lambda: {"label": "Test", "model": "m", "base_url": "http://x", "api_key": ""},
    )
    monkeypatch.setattr(campaign_copy, "_llm_draft", fake_llm)
    config = dict(
        CONFIG, use_llm=True,
        subject_template="About {topic} at {institution}",
        body_template="Dear {first_name}, our own wording.",
    )
    draft = await campaign_copy.draft_initial(researcher(), config, "perovskite")

    assert draft["via"] == "llm" and draft["error"] is None
    assert seen["messages"][0]["role"] == "system"
    assert "our own wording" in seen["messages"][0]["content"]
    # Leftover tags are rendered with the same values the template path uses.
    assert draft["subject"] == "Hello Ada"
    assert draft["body"].startswith("Dear Ada, about Stability of perovskite cells.")
    assert "{" not in draft["subject"] and "{" not in draft["body"]


async def test_a_malformed_brace_in_a_draft_does_not_crash(monkeypatch):
    async def fake_llm(writer, messages):
        return {"subject": "Hello", "body": "A brace { that is not a tag, kept."}

    monkeypatch.setattr(
        campaign_copy, "active_writer",
        lambda: {"label": "Test", "model": "m", "base_url": "http://x", "api_key": ""},
    )
    monkeypatch.setattr(campaign_copy, "_llm_draft", fake_llm)
    draft = await campaign_copy.draft_initial(researcher(), dict(CONFIG, use_llm=True), "x")
    assert draft["body"] == "A brace { that is not a tag, kept."


def test_handoff_note_carries_the_person_and_their_reply():
    contact = campaigns.contact_from_row(researcher())
    note = campaign_copy.handoff_note(
        contact,
        {"body": "Happy to chat — send guidelines."},
        [{"kind": "initial", "subject": "Invitation", "sent_at": time.time()}],
    )
    assert "Ada Okonkwo" in note
    assert "ada@example.edu" in note
    assert "send guidelines" in note
    assert "Invitation" in note


def test_reply_quotes_are_trimmed_to_what_they_said():
    body = (
        "Thanks for the message.\n\n"
        "On Mon, 1 Jan 2026, Sam Rivera wrote:\n"
        "> We have been following your work\n> and would like to invite you."
    )
    trimmed = campaign_copy.strip_quotes(body)
    assert "Thanks for the message." in trimmed
    assert "would like to invite you" not in trimmed


# ------------------------------------------------------------------ triage


def test_classify_separates_replies_bounces_and_autos():
    base = {"from_addr": "ada@example.edu", "subject": "Re: Invitation", "body": "hi"}
    assert mailer.classify(base) == "reply"

    bounce = dict(base, from_addr="MAILER-DAEMON@mail.example",
                  subject="Undelivered Mail Returned to Sender")
    assert mailer.classify(bounce) == "bounce"

    dsn = dict(base, subject="Mail delivery failed: returning message to sender",
               body="550 5.1.1 user unknown")
    assert mailer.classify(dsn) == "bounce"

    auto = dict(base, subject="Re: Invitation", auto_submitted="auto-replied")
    assert mailer.classify(auto) == "auto"

    vacation = dict(base, subject="Out of Office: Invitation", body="")
    assert mailer.classify(vacation) == "auto"


def test_subject_normalisation_survives_reply_prefixes():
    assert mailer.normalise_subject("Re: Re: Fwd: Invitation to submit") == \
        "invitation to submit"
    assert mailer.normalise_subject("AW: [2] Hello") == "hello"
    assert mailer.normalise_subject("  Invitation  ") == "invitation"


def test_passwords_are_never_reported_whole():
    assert mailer.mask_secret("") == ""
    assert mailer.mask_secret("hunter2") == "…2"
    assert mailer.mask_secret("supersecretvalue") == "su…ue"


def test_credentials_roundtrip_without_echoing_the_secret(local_file):
    mailer.set_smtp(host="smtp.example.com", port=465, user="me", password="hunter2",
                    from_addr="me@example.com", ssl=True, starttls=False)
    state = mailer.settings_state()
    assert state["smtp"]["ready"] is True
    assert "hunter2" not in json.dumps(state)
    assert state["smtp"]["password_hint"]
    assert mailer.smtp_config()["password"] == "hunter2"

    # A blank password means "unchanged", never "cleared".
    mailer.set_smtp(password="")
    assert mailer.smtp_config()["password"] == "hunter2"


def test_saving_imap_resets_the_uid_cursor_only_when_the_mailbox_changes(local_file):
    mailer.set_imap(host="imap.example.com", user="me", password="pw")
    mailer.set_imap_cursor({"uidvalidity": "123", "last_uid": 456})
    assert mailer.imap_cursor()["last_uid"] == 456

    # Re-saving the same mailbox (an ordinary Settings save) must keep the
    # cursor, or every save would replay the whole folder as new replies.
    mailer.set_imap(host="imap.example.com", user="me", password="pw")
    assert mailer.imap_cursor()["last_uid"] == 456

    mailer.set_imap(folder="Archive")
    assert mailer.imap_cursor() == {}, "a different folder must start from scratch"


def test_saving_a_writer_never_wipes_the_stored_key(local_file):
    local.set_key("openrouter", "sk-or-v1-abcdef123456", model="openrouter/auto")
    assert local.active_writer()["api_key"] == "sk-or-v1-abcdef123456"
    # The API may report presence and a hint, never the key itself.
    assert "sk-or-v1-abcdef123456" not in json.dumps(local.stored_keys())

    # Editing only the model must keep the key — the UI never echoes it back.
    local.set_key("openrouter", "", model="anthropic/claude-3.5-haiku")
    writer = local.active_writer()
    assert writer["api_key"] == "sk-or-v1-abcdef123456"
    assert writer["model"] == "anthropic/claude-3.5-haiku"

    row = next(r for r in local.stored_keys() if r["id"] == "openrouter")
    assert row["configured"] and row["source"] == "stored"
    assert local.delete_key("openrouter") is True
    # Only an .env key could still be reported after the stored one is gone.
    assert next(r for r in local.stored_keys() if r["id"] == "openrouter")["source"] != "stored"


# ------------------------------------------------------------------ reply matching


def _inbound(**overrides):
    message = {
        "uid": 10,
        "message_id": "<reply-1@peer.example>",
        "in_reply_to": "",
        "references": [],
        "from_addr": "ada@example.edu",
        "from_name": "Ada Okonkwo",
        "subject": "Re: Invitation to submit",
        "date": time.time(),
        "auto_submitted": "no",
        "body": "Thanks — send me the guidelines.",
    }
    message.update(overrides)
    return message


def test_a_reply_is_matched_by_the_message_id_we_stamped(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([
        _inbound(references=["<ours@journal.example>"]),
    ])
    assert summary["replies"] == 1
    refreshed = campaigns.get_contact(campaign["id"], contact["id"])
    assert refreshed["status"] == "replied"
    assert "guidelines" in refreshed["reply_snippet"]


def test_a_reply_is_also_matched_when_threading_headers_are_lost(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([_inbound(references=[], in_reply_to="")])
    assert summary["replies"] == 1
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "replied"


def test_a_reply_from_the_bare_address_reaches_a_subaddressed_contact(campaign):
    """Gmail rewrites the From to the bare mailbox; we wrote to ``name+tag@``."""
    campaigns.add_contacts(campaign["id"], [researcher(email_public="ada+news@example.edu")])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([
        _inbound(references=[], in_reply_to="", subject="Hello there"),
    ])
    assert summary["replies"] == 1
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "replied"


def test_two_contacts_sharing_a_mailbox_are_not_confused_by_a_reply(campaign):
    campaigns.add_contacts(campaign["id"], [
        researcher(email_public="ada+one@example.edu"),
        researcher(researcher_id="r2", full_name="Bo Chen",
                   email_public="ada+two@example.edu", citation_count=900,
                   orcid="0000-0001-2222-3333"),
    ])
    summary = campaigns_runner._apply_incoming([
        _inbound(references=[], in_reply_to="", subject="Nothing we wrote"),
    ])
    assert summary["unmatched"] == 1
    assert summary["replies"] == 0


def test_a_reply_is_matched_by_the_subject_we_wrote(campaign):
    """Gmail rewrites Message-ID on API sends: the echoed headers name ids
    we never stored, so the subject is the only evidence left."""
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="A submission invitation: Perovskite",
                                     body="b")
    campaigns.mark_sent(message["id"], "<rewritten-by@gmail.com>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([
        _inbound(from_addr="stranger@peer.example", references=[], in_reply_to="",
                 subject="Re: Re: A submission invitation: Perovskite"),
    ])
    assert summary["replies"] == 1
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "replied"


def test_an_ambiguous_subject_is_not_guessed(campaign):
    campaigns.add_contacts(campaign["id"], [
        researcher(),
        researcher(researcher_id="r2", full_name="Bo Chen",
                   email_public="bo@example.edu", citation_count=900,
                   orcid="0000-0001-2222-3333"),
    ])
    for contact in campaigns.list_contacts(campaign["id"])[0]:
        message = campaigns.save_message(campaign["id"], contact["id"],
                                         subject="Invitation", body="b")
        campaigns.mark_sent(message["id"], "<ours@journal.example>")
        campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([
        _inbound(from_addr="stranger@peer.example", references=[], in_reply_to="",
                 subject="Re: Invitation"),
    ])
    assert summary["unmatched"] == 1
    assert summary["replies"] == 0


def test_normalise_subject_strips_only_reply_prefixes():
    assert campaigns.normalise_subject("Re: Re: Invitation") == "invitation"
    assert campaigns.normalise_subject("FW: Invitation") == "invitation"
    assert campaigns.normalise_subject("  Aw:   Invitation  ") == "invitation"
    assert campaigns.normalise_subject("A submission invitation: topic") == (
        "a submission invitation: topic"
    )
    assert campaigns.normalise_subject("") == ""


def test_a_reply_cancels_the_drafts_that_must_never_go_out(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())
    pending = campaigns.save_message(campaign["id"], contact["id"], kind="followup",
                                     step=1, subject="Re: Invitation", body="b")

    campaigns_runner._apply_incoming([_inbound()])
    assert campaigns.get_message(pending["id"])["status"] == "skipped"


def test_a_bounce_marks_the_contact_and_keeps_the_history(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([
        _inbound(from_addr="MAILER-DAEMON@mail.example",
                 subject="Undelivered Mail Returned to Sender", body="",
                 references=["<ours@journal.example>"]),
    ])
    assert summary["bounces"] == 1
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "bounced"
    assert campaigns.get_message(message["id"])["status"] == "sent"


def test_a_bounce_is_detected_even_when_the_bounce_carries_no_threading(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    # Real DSN: the From is the mailer-daemon, the failed recipient is only in the body.
    dsn = (
        "This is the mail system at host mail.peer.example.\n\n"
        "I'm sorry to have to inform you that your message could not be delivered.\n\n"
        "Final-Recipient: rfc822; ada@example.edu\n"
        "Action: failed\nStatus: 5.1.1\n"
    )
    summary = campaigns_runner._apply_incoming([
        _inbound(from_addr="postmaster@mail.example", references=[], in_reply_to="",
                 subject="Mail delivery failed: returning message to sender", body=dsn),
    ])
    assert summary["bounces"] == 1
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "bounced"


def test_an_autoreply_is_recorded_but_does_not_count_as_a_response(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())

    summary = campaigns_runner._apply_incoming([
        _inbound(auto_submitted="auto-replied", subject="Out of Office"),
    ])
    assert summary["auto"] == 1
    assert summary["replies"] == 0
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "sent"


def test_an_optout_survives_their_confirmation_reply(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.list_contacts(campaign["id"])[0][0]
    campaigns.update_contact(contact["id"], status="opted_out")

    campaigns_runner._apply_incoming([_inbound(body="unsubscribe")])
    assert campaigns.get_contact(campaign["id"], contact["id"])["status"] == "opted_out"


def test_mail_from_a_stranger_is_left_alone(campaign):
    summary = campaigns_runner._apply_incoming([
        _inbound(from_addr="someone-else@peer.example"),
    ])
    assert summary["unmatched"] == 1
    assert summary["replies"] == 0


# ------------------------------------------------------------------ stats


def test_campaign_stats_read_as_a_funnel(campaign):
    campaigns.add_contacts(campaign["id"], [
        researcher(),
            researcher(researcher_id="2", email_public="b@example.edu", citation_count=900,
                       orcid="0000-0001-2222-3333"),
            researcher(researcher_id="3", email_public="c@example.edu", citation_count=800,
                       orcid="0000-0001-3333-4444"),
    ])
    rows, _ = campaigns.list_contacts(campaign["id"])
    for index, contact in enumerate(rows):
        message = campaigns.save_message(campaign["id"], contact["id"],
                                         subject="s", body="b")
        if index == 0:
            campaigns.approve_messages(campaign["id"], [message["id"]])
        elif index == 1:
            campaigns.mark_sent(message["id"], f"<{index}@x>")
            campaigns.update_contact(contact["id"], status="sent",
                                     last_sent_at=time.time())
        else:
            campaigns.mark_sent(message["id"], f"<{index}@x>")
            campaigns.update_contact(contact["id"], status="replied", reply_at=time.time())

    stats = campaigns.campaign_stats(campaign["id"])
    assert stats["contacts"] == 3
    assert stats["by_status"]["approved"] == 1
    assert stats["by_status"]["sent"] == 1
    assert stats["by_status"]["replied"] == 1
    assert stats["initial_sent"] == 2
    assert stats["response_rate"] == 50.0  # 1 replied of 2 reached


def test_dashboard_counts_searches_and_campaigns(fresh_db, campaign):
    store.create_job("job2", "federated learning", {})
    dash = campaigns.dashboard_stats()
    assert dash["searches"]["total"] == 2
    assert dash["campaigns"]["total"] == 1
    assert dash["funnel"]["contacts"] == 0
    assert dash["response_rate"] == 0.0


def test_deleting_a_job_removes_its_campaigns(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    store.delete_job("job1")
    assert campaigns.get_campaign(campaign["id"]) is None
    assert campaigns.list_contacts(campaign["id"])[1] == 0
