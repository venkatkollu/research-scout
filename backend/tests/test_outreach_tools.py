"""Client-outreach helpers: opt-out detection, global suppression, contact import, reply drafts."""

from __future__ import annotations

import sqlite3
import time

import pytest

import app.store as store
from app import campaigns, campaigns_runner
from app.agents import campaign_copy
from app.core import mailer


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "outreach.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    yield conn
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


def researcher(**overrides):
    row = {
        "researcher_id": "r1",
        "full_name": "Ada Okonkwo",
        "email_public": "ada@example.edu",
        "institution": "Example University",
        "country": "Nigeria",
        "country_code": "NG",
        "citation_count": 120,
        "paper_count": 6,
        "primary_topic": "Perovskite Solar Cells",
    }
    row.update(overrides)
    return row


CONFIG = {
    "sender_name": "Sam Rivera",
    "sender_title": "Editorial Office",
    "sender_email": "sam@journal.example",
    "journal_name": "Journal of Applied Materials",
    "use_llm": False,
}


@pytest.fixture()
def campaign(fresh_db):
    store.create_job("job1", "perovskite stability", {"countries": []})
    return campaigns.create_campaign("job1", "Spring outreach", dict(CONFIG))


def _inbound(**overrides):
    message = {
        "uid": 11,
        "message_id": "<reply-2@peer.example>",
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


# ------------------------------------------------------------------ opt-out wording


def test_detect_opt_out_reads_only_the_new_text():
    assert mailer.detect_opt_out("Please unsubscribe me from this list.") is True
    assert mailer.detect_opt_out("Stop emailing me.") is True
    assert mailer.detect_opt_out("Thanks, please send the guidelines.") is False


def test_detect_opt_out_ignores_quoted_original_with_unsubscribe_line():
    body = (
        "Thanks, I would be glad to submit.\n\n"
        "On Mon, 1 Dec 2025 Sam Rivera wrote:\n"
        "> If you would prefer not to receive further messages, reply with "
        "\"unsubscribe\" and we will remove you.\n"
    )
    assert mailer.detect_opt_out(body) is False
    assert mailer.detect_opt_out("> unsubscribe\n") is False


def test_detect_opt_out_reads_a_reply_glued_to_one_line():
    """Gmail's API returns a whole reply as ONE line: their words, then
    ``On ... wrote:``, then our own invitation quoted with ``>`` — whose
    opt-out line must never be read as theirs."""
    body = (
        "Thank you for your email On Fri, 18 Dec, 2026, 13:06 kollu venkat, "
        "<venkatkollu678@gmail.com> wrote: > Dear Diego, > > I'm writing on "
        "behalf of skynext, reaching out because your published work may be "
        "relevant. > > If you would prefer not to receive further messages, "
        "reply with \"unsubscribe\" and we will remove you from our list. >"
    )
    assert mailer.detect_opt_out(body) is False
    assert mailer._own_text(body).strip() == "Thank you for your email"


def test_detect_opt_out_still_sees_an_opt_out_before_a_glued_quote():
    body = (
        "Please unsubscribe me On Fri, 18 Dec, 2026, 13:06 Sam Rivera, "
        "<sam@journal.example> wrote: > Dear Ada, > > Would you consider "
        "submitting an article? > > reply with \"unsubscribe\" if you'd "
        "rather we stopped writing. >"
    )
    assert mailer.detect_opt_out(body) is True


def test_strip_quotes_trims_a_reply_glued_to_one_line():
    body = (
        "Hyy thanks for reaching out to me On Fri, 18 Dec, 2026, 13:06 kollu "
        "venkat, <venkatkollu678@gmail.com> wrote: > Dear Elena, > > I'm kollu "
        "venkat, writing on behalf of skynext. >"
    )
    trimmed = campaign_copy.strip_quotes(body)
    assert trimmed == "Hyy thanks for reaching out to me"
    assert "kollu venkat" not in trimmed


# ------------------------------------------------------------------ suppression list


def test_manual_suppression_roundtrip(fresh_db):
    assert campaigns.suppress_email("Ada@Example.edu", name="Ada", reason="asked") is True
    assert campaigns.is_suppressed("ada@example.edu") is True
    rows = campaigns.list_suppressions()
    assert len(rows) == 1 and rows[0]["email"] == "ada@example.edu"
    assert campaigns.remove_suppression("ADA@example.edu") is True
    assert campaigns.is_suppressed("ada@example.edu") is False
    assert campaigns.suppress_email("not-an-email") is False


def test_suppressed_address_is_never_imported(campaign):
    campaigns.suppress_email("ada@example.edu", reason="opted out earlier")
    added = campaigns.add_contacts(campaign["id"], [
        researcher(),
        researcher(researcher_id="r2", full_name="Bola Ade", email_public="bola@example.edu"),
    ])
    assert added == {"added": 1, "skipped": 0, "suppressed": 1}
    emails = [row["email"] for row in campaigns.all_contacts(campaign["id"])]
    assert emails == ["bola@example.edu"]


def test_optout_reply_marks_contact_suppresses_and_cancels_drafts(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.all_contacts(campaign["id"])[0]
    message = campaigns.save_message(campaign["id"], contact["id"],
                                     subject="Invitation", body="b")
    campaigns.mark_sent(message["id"], "<ours@journal.example>")
    campaigns.update_contact(contact["id"], status="sent", last_sent_at=time.time())
    pending = campaigns.save_message(campaign["id"], contact["id"], kind="followup",
                                     step=1, subject="Re: Invitation", body="b")

    summary = campaigns_runner._apply_incoming([
        _inbound(body="Please unsubscribe me.\n\nOn Mon, Sam wrote:\n> reply unsubscribe"),
    ])
    assert summary["replies"] == 1
    refreshed = campaigns.get_contact(campaign["id"], contact["id"])
    assert refreshed["status"] == "opted_out"
    assert campaigns.get_message(pending["id"])["status"] == "skipped"
    assert campaigns.is_suppressed("ada@example.edu") is True
    kinds = [event["kind"] for event in campaigns.campaign_events(campaign["id"])]
    assert "opted_out" in kinds


# ------------------------------------------------------------------ contact import


def test_parse_contacts_text_header_and_plain_lines():
    text = (
        "Name,Email,Institution,Country,Topic\n"
        "Ada Okonkwo,Ada@Example.edu,Example University,Nigeria,Perovskite\n"
        "Bad row,not-an-email,Nope,Nowhere,\n"
        ",missingname@example.edu,Uni,Kenya,\n"
    )
    rows = campaigns.parse_contacts_text(text)
    assert len(rows) == 2
    assert rows[0]["full_name"] == "Ada Okonkwo"
    assert rows[0]["email_public"] == "ada@example.edu"
    assert rows[1]["full_name"] == "missingname"

    plain = campaigns.parse_contacts_text(
        "Bola Ade, bola@example.edu, Bola University, Kenya\n"
    )
    assert plain[0]["full_name"] == "Bola Ade"
    assert plain[0]["email_public"] == "bola@example.edu"
    assert plain[0]["institution"] == "Bola University"
    assert plain[0]["country"] == "Kenya"


def test_imported_contacts_can_be_drafted(campaign):
    rows = campaigns.parse_contacts_text(
        "Name,Email,Institution,Country\nBola Ade,bola@example.edu,Bola University,Kenya\n"
    )
    added = campaigns.add_contacts(campaign["id"], rows)
    assert added["added"] == 1
    contact = campaigns.all_contacts(campaign["id"])[0]
    assert contact["name"] == "Bola Ade"
    assert contact["institution"] == "Bola University"


# ------------------------------------------------------------------ reply draft


@pytest.mark.asyncio
async def test_template_reply_draft_and_thread_record(campaign):
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.all_contacts(campaign["id"])[0]
    row = {**(contact.get("payload") or {}), "full_name": contact["name"],
           "primary_topic": contact["topic"], "email_public": contact["email"]}
    draft = await campaign_copy.reply_draft(
        row, dict(CONFIG), "perovskite stability", "Yes, send the guidelines.",
        "Invitation to submit",
    )
    assert draft["via"] == "template"
    assert draft["subject"] == "Re: Invitation to submit"
    assert "Ada Okonkwo" in draft["body"]
    assert "guidelines" in draft["body"]

    sent = campaigns.record_sent_reply(
        campaign["id"], contact["id"], subject=draft["subject"], body=draft["body"],
        rfc_message_id="<reply-ours@journal.example>",
    )
    assert sent["kind"] == "reply"
    assert sent["status"] == "sent"
    assert sent["rfc_message_id"] == "<reply-ours@journal.example>"
    assert sent["sent_at"] is not None
