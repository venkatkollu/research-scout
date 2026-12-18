"""Connectors: storage/masking, OAuth URL, transport resolution and actions."""

from __future__ import annotations

import base64
import sqlite3

import pytest

import app.store as store
from app import campaigns, connectors
from app.core import local


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "connectors.db"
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
    path = tmp_path / "local.json"
    monkeypatch.setattr(local, "LOCAL_PATH", path)
    return path


def researcher(**overrides):
    row = {
        "researcher_id": "r1", "full_name": "Ada Okonkwo",
        "email_public": "ada@example.edu", "email_source": "orcid",
        "institution": "Example University", "country": "Nigeria",
        "country_code": "NG", "orcid": "0000-0002-1825-0097",
        "citation_count": 120, "paper_count": 6,
        "primary_topic": "Perovskite Solar Cells", "paper_titles": "A|B",
    }
    row.update(overrides)
    return row


def _connect_google():
    connectors._mutate("google", {
        "client_id": "client-123",
        "client_secret": "super-secret-value",
        "tokens": {"refresh_token": "r", "access_token": "a",
                   "expires_at": 9_999_999_999, "email": "editor@example.edu"},
    })


# ------------------------------------------------------------------ state


def test_connector_rows_mask_secrets_and_show_redirect(fresh_db, local_file):
    connectors.save_config("gmail", {
        "client_id": "client-123", "client_secret": "super-secret-value",
    })
    connectors.save_config("slack", {"webhook_url": "https://hooks.slack.com/services/T/B/X"})
    rows = {row["id"]: row for row in connectors.connector_rows("http://127.0.0.1:8123")}
    assert rows["gmail"]["connected"] is False
    assert rows["gmail"]["fields"]["client_id"] == "client-123"
    assert rows["gmail"]["secrets"]["client_secret"]["set"] is True
    assert "super-secret-value" not in str(rows["gmail"])
    assert rows["gmail"]["redirect_uri"] == "http://127.0.0.1:8123/api/auth/gmail/callback"
    assert rows["google_drive"]["redirect_uri"] == "http://127.0.0.1:8123/api/auth/google_drive/callback"
    assert rows["notion"]["redirect_uri"] == "http://127.0.0.1:8123/api/auth/notion/callback"
    assert rows["slack"]["connected"] is True
    assert "hooks.slack.com" not in str(rows["slack"]["secrets"]["webhook_url"]["hint"])
    # Blank secret on re-save keeps the stored one.
    connectors.save_config("slack", {"webhook_url": ""})
    assert connectors._section("slack")["webhook_url"].startswith("https://hooks.slack.com")


def test_google_connectors_share_account(fresh_db, local_file):
    _connect_google()
    rows = {row["id"]: row for row in connectors.connector_rows("http://localhost:8000")}
    for cid in ("gmail", "google_sheets", "google_calendar"):
        assert rows[cid]["connected"] is True
        assert rows[cid]["account"] == "editor@example.edu"
    connectors.disconnect("google_sheets")
    rows = {row["id"]: row for row in connectors.connector_rows("")}
    assert rows["gmail"]["connected"] is False
    assert rows["google_sheets"]["fields"]["client_id"] == "client-123"


def test_auth_url_requires_credentials_and_sets_state(local_file):
    with pytest.raises(connectors.ConnectorError):
        connectors.auth_url("gmail", "http://localhost:8000/api/connectors/gmail/callback")
    connectors.save_config("gmail", {"client_id": "cid", "client_secret": "sec"})
    started = connectors.auth_url("gmail", "http://localhost:8000/api/connectors/gmail/callback")
    assert started["url"].startswith(connectors.GOOGLE_AUTH)
    assert "state=" + started["state"] in started["url"]
    assert "gmail.readonly" in started["url"]
    with pytest.raises(connectors.ConnectorError):
        connectors.auth_url("slack", "http://localhost:8000/callback")


# ------------------------------------------------------------------ transport


def test_transport_resolution(fresh_db, local_file, monkeypatch):
    monkeypatch.setattr(connectors.mailer, "smtp_config", lambda: None)
    monkeypatch.setattr(connectors.mailer, "imap_config", lambda: None)
    assert connectors.mail_send_ready() == {"ready": False, "via": ""}
    _connect_google()
    assert connectors.mail_send_ready() == {"ready": True, "via": "gmail"}
    assert connectors.mail_read_ready() == {"ready": True, "via": "gmail"}
    local.set_prefs(mail_transport="smtp")
    assert connectors.mail_send_ready() == {"ready": False, "via": ""}
    local.set_prefs(mail_transport="outlook")
    assert connectors.mail_send_ready() == {"ready": False, "via": ""}
    local.set_prefs(mail_transport="auto")
    monkeypatch.setattr(connectors.mailer, "smtp_config",
                        lambda: {"host": "smtp.example.com", "from_addr": "x@y.z"})
    connectors.disconnect("gmail")
    state = connectors.transport_state()
    assert state["send"] == "smtp" and state["read"] == ""


# ------------------------------------------------------------------ Gmail


def test_gmail_send_builds_mime_and_posts_raw(fresh_db, local_file, monkeypatch):
    _connect_google()
    captured = {}

    async def fake_send(method, url, token, body=None, **kwargs):
        captured.update(url=url, token=token, body=body)
        return {"id": "gmail-1"}

    async def fake_token(cid):
        return "access-token"

    monkeypatch.setattr(connectors, "_send_json", fake_send)
    monkeypatch.setattr(connectors, "_access_token", fake_token)
    rfc_id = __import__("asyncio").run(connectors.gmail_send(
        to_email="ada@example.edu", to_name="Ada", subject="Invitation",
        body="Hello Ada", sender_name="Editor", sender_email="editor@example.edu",
    ))
    assert rfc_id.startswith("<") and rfc_id.endswith(">")
    assert captured["url"].endswith("/gmail/v1/users/me/messages/send")
    assert captured["token"] == "access-token"
    raw = captured["body"]["raw"]
    decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
    assert "Subject: Invitation" in decoded
    assert "ada@example.edu" in decoded


def test_gmail_poll_parses_message_and_advances_cursor(local_file, monkeypatch):
    _connect_google()
    body = base64.urlsafe_b64encode(b"Thanks, we will submit a paper.").decode().rstrip("=")

    async def fake_token(cid):
        return "tok"

    async def fake_get(url, token, params=None):
        if url.endswith("/messages"):
            return {"messages": [{"id": "m1"}]}
        return {
            "internalDate": "1765000000000",
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": "Ada <ada@example.edu>"},
                    {"name": "Subject", "value": "Re: Invitation"},
                    {"name": "Message-ID", "value": "<reply@example.edu>"},
                ],
                "body": {"data": body},
            },
        }

    monkeypatch.setattr(connectors, "_access_token", fake_token)
    monkeypatch.setattr(connectors, "_get_json", fake_get)
    messages = __import__("asyncio").run(connectors.gmail_poll())
    assert len(messages) == 1
    assert messages[0]["from_addr"] == "ada@example.edu"
    assert messages[0]["subject"] == "Re: Invitation"
    assert "submit a paper" in messages[0]["body"]
    assert connectors._section("gmail")["cursor"]["last_ms"] == 1765000000000


# ------------------------------------------------------------------ Sheets


def test_sheets_push_creates_sheet_and_writes_values(local_file, monkeypatch):
    _connect_google()
    calls: list[tuple[str, str, dict]] = []

    async def fake_token(cid):
        return "tok"

    async def fake_send(method, url, token, body=None, params=None, **kwargs):
        calls.append((method, url, body or {}))
        if method == "POST" and url.endswith("/v4/spreadsheets"):
            return {
                "spreadsheetId": "new-id",
                "sheets": [{"properties": {"title": "Sheet1"}}],
            }
        return {}

    monkeypatch.setattr(connectors, "_access_token", fake_token)
    monkeypatch.setattr(connectors, "_send_json", fake_send)
    result = __import__("asyncio").run(connectors.sheets_push(
        "Leads", ["name", "email"], [{"name": "Ada", "email": "ada@example.edu"}],
    ))
    assert result["created"] is True
    assert result["url"].endswith("/spreadsheets/d/new-id/edit")
    assert result["rows"] == 1
    put = next(call for call in calls if call[0] == "PUT")
    assert put[2]["values"] == [["name", "email"], ["Ada", "ada@example.edu"]]


def test_sheets_push_uses_saved_spreadsheet(local_file, monkeypatch):
    _connect_google()
    connectors.save_config("google_sheets", {"spreadsheet_id": "saved-id", "sheet_name": "Tracker"})
    calls: list[tuple[str, str, dict]] = []

    async def fake_token(cid):
        return "tok"

    async def fake_get(url, token, params=None):
        return {"sheets": [{"properties": {"title": "Tracker"}}]}

    async def fake_send(method, url, token, body=None, params=None, **kwargs):
        calls.append((method, url, body or {}))
        return {}

    monkeypatch.setattr(connectors, "_access_token", fake_token)
    monkeypatch.setattr(connectors, "_get_json", fake_get)
    monkeypatch.setattr(connectors, "_send_json", fake_send)
    result = __import__("asyncio").run(connectors.sheets_push(
        "Campaign", ["name"], [{"name": "Ada"}],
    ))
    assert result["created"] is False
    assert result["spreadsheet_id"] == "saved-id"
    assert result["sheet"] == "Tracker"
    assert any(":clear" in call[1] for call in calls)


# ------------------------------------------------------------------ campaign actions


def test_campaign_review_flag_and_sheets_sync(fresh_db, local_file, monkeypatch):
    _connect_google()
    campaign = campaigns.create_campaign("job1", "Test campaign")
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.all_contacts(campaign["id"])[0]
    message = campaigns.save_message(
        campaign["id"], contact["id"], subject="Hi", body="Body", status="draft",
    )
    campaigns.approve_messages(campaign["id"])
    assert campaigns.get_message(message["id"])["status"] == "approved"

    flagged = campaigns.set_message_review(message["id"], True, "check affiliation")
    assert flagged["needs_review"] == 1
    assert flagged["review_note"] == "check affiliation"
    assert flagged["status"] == "draft"  # approval is withdrawn while flagged
    assert campaigns.campaign_stats(campaign["id"])["needs_review"] == 1
    assert campaigns.review_summary(campaign["id"])[contact["id"]]["note"] == "check affiliation"

    cleared = campaigns.set_message_review(message["id"], False)
    assert cleared["needs_review"] == 0
    assert campaigns.campaign_stats(campaign["id"])["needs_review"] == 0

    captured = {}

    async def fake_push(title, columns, rows, spreadsheet_id="", sheet_name=""):
        captured.update(title=title, columns=columns, rows=rows)
        return {"ok": True, "rows": len(rows), "url": "https://sheet", "sheet": "Sheet1"}

    monkeypatch.setattr(connectors, "sheets_push", fake_push)
    result = __import__("asyncio").run(
        connectors.push_campaign_to_sheets(campaign["id"])
    )
    assert result["rows"] == 1
    row = captured["rows"][0]
    assert row["email"] == "ada@example.edu"
    assert row["email_source"] == "orcid"
    assert row["needs_review"] == "no"


def test_calendar_reminders_and_notify(fresh_db, local_file, monkeypatch):
    _connect_google()
    campaign = campaigns.create_campaign(
        "job1", "Reminder campaign", {"followup_days": [3, 7]},
    )
    campaigns.add_contacts(campaign["id"], [researcher()])
    contact = campaigns.all_contacts(campaign["id"])[0]
    campaigns.update_contact(
        contact["id"], status="sent", last_sent_at=__import__("time").time() - 4 * 86400,
    )
    message = campaigns.save_message(
        campaign["id"], contact["id"], subject="Hi", body="Body",
    )
    campaigns.set_message_review(message["id"], True, "verify")

    events: list[dict] = []

    async def fake_token(cid):
        return "tok"

    async def fake_send(method, url, token, body=None, params=None, **kwargs):
        events.append(body)
        return {"id": "ev1", "htmlLink": "https://calendar/ev1"}

    monkeypatch.setattr(connectors, "_access_token", fake_token)
    monkeypatch.setattr(connectors, "_send_json", fake_send)
    result = __import__("asyncio").run(connectors.calendar_reminders(campaign["id"]))
    assert result["created"] == 2
    summaries = " ".join(event["summary"] for event in events)
    assert "Follow-up due" in summaries
    assert "Review draft" in summaries

    posted = {}

    async def fake_post(url, body, headers):
        posted.update(url=url, body=body)

    connectors.save_config("slack", {"webhook_url": "https://hooks.slack.com/x"})
    monkeypatch.setattr(connectors, "_post_raw", fake_post)
    out = __import__("asyncio").run(connectors.notify_campaign(campaign["id"], "slack"))
    assert out["ok"] is True
    assert "review" in posted["body"]["text"].lower()
