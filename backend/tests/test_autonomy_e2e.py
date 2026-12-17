"""End-to-end and fault tests: fake SMTP + fake IMAP, outbox, opt-out, reply triage."""

from __future__ import annotations

import email as email_lib
import socket
import sqlite3
import threading
import time

import httpx
import pytest

import app.store as store
from app import campaigns, campaigns_runner, connectors
from app.autonomy import outbox, policy, repo
from app.core import http, local, mailer, pdf

BODY = (
    "Dear {name},\n\nWe invite a submission to the Journal of Testing.\n\n"
    "If you prefer not to receive further messages, reply unsubscribe to opt out.\n"
)


class FakeSMTP:
    """Minimal SMTP server for tests. Records each DATA payload as bytes."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.messages: list[bytes] = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                self._handle(conn)

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        stream = conn.makefile("rwb")
        stream.write(b"220 localhost ESMTP\r\n")
        stream.flush()
        data_mode = False
        data_lines: list[bytes] = []
        while True:
            try:
                line = stream.readline()
            except (socket.timeout, OSError):
                break
            if not line:
                break
            if data_mode:
                if line in (b".\r\n", b".\n"):
                    self.messages.append(b"".join(data_lines))
                    data_mode = False
                    data_lines = []
                    stream.write(b"250 OK\r\n")
                    stream.flush()
                else:
                    data_lines.append(line[1:] if line.startswith(b"..") else line)
                continue
            command = line.decode("utf-8", errors="replace").strip()
            upper = command.upper()
            if upper.startswith("EHLO"):
                stream.write(b"250-localhost\r\n250 8BITMIME\r\n")
            elif upper.startswith("HELO"):
                stream.write(b"250 localhost\r\n")
            elif upper.startswith("DATA"):
                data_mode = True
                stream.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
            elif upper.startswith("QUIT"):
                stream.write(b"221 Bye\r\n")
                stream.flush()
                break
            else:
                stream.write(b"250 OK\r\n")
            stream.flush()

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = tmp_path / "e2e.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    repo.reset_for_tests()
    monkeypatch.setattr(local, "LOCAL_PATH", tmp_path / "local.json")
    policy.update_policy(
        dry_run=False, kill_switch=False, warmup_enabled=False, daily_cap=100,
        per_domain_cap=0, consecutive_bounce_limit=3, cooldown_days=90,
    )
    server = FakeSMTP()
    monkeypatch.setattr(mailer, "smtp_config", lambda: {
        "host": "127.0.0.1", "port": server.port, "user": "", "password": "",
        "from_addr": "sam@journal.example", "reply_to": "", "starttls": False, "ssl": False,
    })
    yield {"server": server, "conn": conn, "tmp": tmp_path}
    server.close()
    repo.reset_for_tests()
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


def researcher(name, email):
    return {
        "researcher_id": email, "full_name": name, "email_public": email,
        "institution": "Example University", "country": "United States",
        "country_code": "US", "citation_count": 40, "paper_count": 3,
        "primary_topic": "Perovskite Solar Cells", "email_source": "orcid",
        "last_year": 2025,
    }


def make_campaign(name="E2E"):
    campaign = campaigns.create_campaign(
        "job1", name,
        {"sender_name": "Sam Rivera", "sender_title": "Editor", "sender_email": "sam@journal.example",
         "journal_name": "Journal of Testing", "daily_cap": 100, "delay_seconds": 0,
         "auto_handoff": False, "use_llm": False},
        status="active",
    )
    return campaigns.get_campaign(campaign["id"])


def queue_message(campaign_id, contact, subject="Invitation"):
    message = campaigns.save_message(
        campaign_id, contact["id"], subject=subject, body=BODY.format(name=contact["name"]),
        kind="initial", step=1, generated_by="template", status="draft",
    )
    campaigns.approve_messages(campaign_id, [message["id"]])
    return campaigns.get_message(message["id"])


def empty_state(campaign_id, approved):
    return {
        "running": True, "total": len(approved), "done": 0, "sent": 0, "failed": 0,
        "skipped": 0, "needs_review": 0, "dry_run": 0, "started": time.time(),
        "error": None, "log": [], "stopped_at": None,
    }


async def test_fake_smtp_send_outbox_and_reply_triage(env):
    campaign = make_campaign()
    campaigns.add_contacts(campaign["id"], [
        researcher("Ada Okonkwo", "ada@example.edu"),
        researcher("Bob Blocked", "bob@example.org"),
    ])
    contacts = {c["email"]: c for c in campaigns.all_contacts(campaign["id"])}
    ada_msg = queue_message(campaign["id"], contacts["ada@example.edu"])
    bob_msg = queue_message(campaign["id"], contacts["bob@example.org"])
    campaigns.suppress_email("bob@example.org", reason="test block")

    approved = campaigns.list_messages(campaign["id"], statuses=["approved"])
    state = empty_state(campaign["id"], approved)
    await campaigns_runner._send_loop(campaign["id"], approved, state)

    assert state["sent"] == 1, state
    assert state["skipped"] == 1
    assert len(env["server"].messages) == 1
    raw = env["server"].messages[0]
    parsed = email_lib.message_from_bytes(raw)
    assert parsed["To"].endswith("<ada@example.edu>") or "ada@example.edu" in parsed["To"]
    assert parsed["Message-ID"]
    assert parsed["List-Unsubscribe"].startswith("<mailto:sam@journal.example")
    assert "unsubscribe" in raw.decode("utf-8", errors="replace").lower()

    sent = campaigns.get_message(ada_msg["id"])
    assert sent["status"] == "sent" and sent["rfc_message_id"] == parsed["Message-ID"]
    ada = campaigns.get_contact(campaign["id"], contacts["ada@example.edu"]["id"])
    assert ada["status"] == "sent" and ada["last_sent_at"]
    bob = campaigns.get_message(bob_msg["id"])
    assert bob["status"] in ("skipped", "draft", "approved")
    assert campaigns.list_messages(campaign["id"], statuses=["sent"]) == [sent]
    rows = outbox.list_rows()
    assert len(rows) == 1 and rows[0]["state"] == "sent"
    assert rows[0]["rfc_message_id"] == parsed["Message-ID"]

    # A real reply arrives via the fake mailbox (threaded by In-Reply-To).
    reply_body = (
        "I am interested. Please send the guidelines.\n\n"
        "On Mon, Sam Rivera wrote:\n> Reply unsubscribe to opt out.\n"
    )
    async def fake_poll(_max_new=400):
        return [{
            "uid": 1, "message_id": "<reply@example.edu>",
            "in_reply_to": parsed["Message-ID"], "references": [parsed["Message-ID"]],
            "from_addr": "ada@example.edu", "from_name": "Ada Okonkwo",
            "subject": "Re: Invitation", "date": time.time(),
            "auto_submitted": "", "body": reply_body,
        }]

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(connectors, "poll_mailbox", fake_poll)
    try:
        result = await campaigns_runner.poll_replies(force=True)
    finally:
        monkeypatch.undo()
    assert result["last"]["replies"] == 1
    ada = campaigns.get_contact(campaign["id"], contacts["ada@example.edu"]["id"])
    assert ada["status"] == "replied"
    assert ada["reply_class"] == "interested"
    assert ada["reply_confidence"] >= 0.7
    assert "I am interested" in ada["reply_snippet"]
    entries = policy.audit_log(action="reply.classify")
    assert entries and entries[0]["decision"] == "interested"
    # No automatic reply is sent.
    assert len(env["server"].messages) == 1


async def test_reply_opt_out_is_permanent_and_suppressed(env):
    campaign = make_campaign(name="Optout")
    campaigns.add_contacts(campaign["id"], [researcher("Cara", "cara@example.edu")])
    contact = campaigns.all_contacts(campaign["id"])[0]
    queue_message(campaign["id"], contact)
    incoming = [{
        "uid": 2, "message_id": "<reply2@example.edu>", "in_reply_to": "", "references": [],
        "from_addr": "cara@example.edu", "from_name": "Cara", "subject": "Re: Invitation",
        "date": time.time(), "auto_submitted": "", "body": "Please remove me from your list.",
    }]
    result = campaigns_runner._apply_incoming(incoming)
    assert result["replies"] == 1
    gone = campaigns.get_contact(campaign["id"], contact["id"])
    assert gone["status"] == "opted_out"
    assert gone["reply_class"] == "unsubscribe"
    assert campaigns.is_suppressed("cara@example.edu")
    assert campaigns.list_messages(campaign["id"], statuses=["approved"]) == []


async def test_network_loss_marks_needs_review_and_never_resends(env, monkeypatch):
    campaign = make_campaign(name="Network")
    campaigns.add_contacts(campaign["id"], [researcher("Dan", "dan@example.edu")])
    contact = campaigns.all_contacts(campaign["id"])[0]
    message = queue_message(campaign["id"], contact)

    calls = {"n": 0}
    async def loss(**_kwargs):
        calls["n"] += 1
        raise mailer.MailError("timed out waiting for SMTP server")

    monkeypatch.setattr(connectors, "send_mail", loss)
    approved = campaigns.list_messages(campaign["id"], statuses=["approved"])
    state = empty_state(campaign["id"], approved)
    await campaigns_runner._send_loop(campaign["id"], approved, state)
    assert state["needs_review"] == 1 and state["sent"] == 0
    stored = campaigns.get_message(message["id"])
    assert stored["needs_review"] == 1 and stored["status"] == "failed"
    assert "Not resent" in outbox.list_rows()[0]["last_error"] or \
        outbox.list_rows()[0]["state"] == "needs_review"
    assert campaigns.list_messages(campaign["id"], statuses=["approved"]) == []
    # A second pass has nothing approved; no duplicate send is attempted.
    before = calls["n"]
    await campaigns_runner._send_loop(campaign["id"], [], empty_state(campaign["id"], []))
    assert calls["n"] == before


async def test_auth_failure_auto_pauses_campaign(env, monkeypatch):
    campaign = make_campaign(name="Auth")
    campaigns.add_contacts(campaign["id"], [researcher("Eve", "eve@example.edu")])
    contact = campaigns.all_contacts(campaign["id"])[0]
    queue_message(campaign["id"], contact)

    async def auth_fail(**_kwargs):
        raise mailer.MailError("SMTPAuthenticationError: 535 5.7.8 authentication failed")

    monkeypatch.setattr(connectors, "send_mail", auth_fail)
    approved = campaigns.list_messages(campaign["id"], statuses=["approved"])
    state = empty_state(campaign["id"], approved)
    await campaigns_runner._send_loop(campaign["id"], approved, state)
    assert state["stopped_at"] == "auth_failure"
    assert campaigns.get_campaign(campaign["id"])["status"] == "paused"
    assert "authentication" in policy.paused_reason(campaign["id"])
    assert any(e["action"] == "campaign.auto_pause" for e in policy.audit_log())


async def test_retry_after_header_is_surfaced_on_429(monkeypatch):
    async def fake_send(method, url, **kwargs):
        return httpx.Response(429, headers={"retry-after": "7"}, text="slow down")

    monkeypatch.setattr(http, "send", fake_send)
    with pytest.raises(http.FetchError) as info:
        await http.fetch("https://api.example.org/works", retries=0, ttl=0)
    assert info.value.status == 429
    assert info.value.retry_after == 7.0


def test_malformed_pdf_text_extraction_does_not_crash():
    assert pdf.extract_emails_from_pdf(b"not a pdf at all") == []
    assert pdf.extract_emails_from_pdf(b"%PDF-1.4\n1 0 obj\n<<broken") == []
    assert pdf.attribute_emails([{"name": "Ada Example", "email": ""}],
                                ["adaexample@example.edu"])[0][1] == "adaexample@example.edu"
