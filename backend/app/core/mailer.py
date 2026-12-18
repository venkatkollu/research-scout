"""SMTP sending and IMAP reply polling for outreach campaigns.

Credentials live in ``data/local.json`` (mode 0600) beside the AI writer key, never in
``.env``, and are never returned whole: the API reports a host, a user and a masked
hint only. Every blocking socket call runs in a worker thread so the event loop stays
free for the rest of the app.

Nothing here decides *whether* a mail goes out. The caller has already reviewed and
approved the message; this module only transports it and records what came back.
"""

from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
import uuid
from email import policy as email_policy
from email.message import EmailMessage, Message
from email.utils import formataddr, make_msgid, parseaddr, parsedate_to_datetime
from typing import Any

from . import local

_SMTP_FIELDS = ("host", "port", "user", "password", "from_addr", "reply_to",
                "starttls", "ssl")
_IMAP_FIELDS = ("host", "port", "user", "password", "folder", "ssl")

DEFAULT_SMTP_PORT = 587
DEFAULT_IMAP_PORT = 993


class MailError(RuntimeError):
    """A transport-level failure the UI should show verbatim, never a crash."""


# ------------------------------------------------------------------ storage


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "…" + value[-1:]
    return f"{value[:2]}…{value[-2:]}"


def _clean(section: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in fields:
        value = section.get(field)
        if isinstance(value, bool):
            out[field] = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            out[field] = int(value)
        elif isinstance(value, str):
            out[field] = value.strip()
        else:
            out[field] = "" if field not in ("starttls", "ssl", "port") else value
    return out


def smtp_config() -> dict[str, Any] | None:
    """The stored SMTP settings, or None when sending has never been set up."""
    with local.local_lock:
        section = local.read_local().get("smtp")
    if not isinstance(section, dict) or not section.get("host"):
        return None
    cfg = _clean(section, _SMTP_FIELDS)
    cfg["port"] = int(cfg.get("port") or DEFAULT_SMTP_PORT)
    cfg["starttls"] = bool(cfg.get("starttls", True)) and not bool(cfg.get("ssl"))
    cfg["ssl"] = bool(cfg.get("ssl"))
    return cfg


def imap_config() -> dict[str, Any] | None:
    with local.local_lock:
        section = local.read_local().get("imap")
    if not isinstance(section, dict) or not section.get("host"):
        return None
    cfg = _clean(section, _IMAP_FIELDS)
    cfg["port"] = int(cfg.get("port") or DEFAULT_IMAP_PORT)
    cfg["folder"] = cfg.get("folder") or "INBOX"
    cfg["ssl"] = bool(cfg.get("ssl", True))
    return cfg


def set_smtp(**fields: Any) -> dict[str, Any] | None:
    with local.local_lock:
        data = local.read_local()
        stored = data.get("smtp") if isinstance(data.get("smtp"), dict) else {}
        for field in _SMTP_FIELDS:
            if field not in fields:
                continue
            value = fields[field]
            # A blank password means "unchanged": the UI cannot echo a stored
            # secret back, so an empty value must never clear one.
            if field == "password" and not value and stored.get("password"):
                continue
            if field in ("starttls", "ssl"):
                stored[field] = bool(value)
            elif field == "port":
                stored[field] = int(value or DEFAULT_SMTP_PORT)
            elif value is None:
                stored[field] = ""
            else:
                stored[field] = str(value).strip()
        if stored.get("host"):
            data["smtp"] = stored
        else:
            data.pop("smtp", None)
        local.write_local(data)
    return smtp_config()


def set_imap(**fields: Any) -> dict[str, Any] | None:
    with local.local_lock:
        data = local.read_local()
        stored = data.get("imap") if isinstance(data.get("imap"), dict) else {}

        def norm(field: str, value: Any) -> str:
            if field == "port":
                return str(int(value or DEFAULT_IMAP_PORT))
            if field == "ssl":
                return str(bool(value))
            return str(value or "").strip()

        # The UID cursor belongs to one mailbox. Only a real change of mailbox
        # (account, folder or connection) invalidates it — otherwise every
        # Settings save would replay the whole folder as if it were new mail.
        changed = any(
            field in fields and norm(field, stored.get(field, "")) != norm(field, fields[field])
            for field in ("host", "user", "folder", "port", "ssl")
        )

        for field in _IMAP_FIELDS:
            if field not in fields:
                continue
            value = fields[field]
            if field == "password" and not value and stored.get("password"):
                continue  # blank means "unchanged", never "cleared"
            if field == "ssl":
                stored[field] = bool(value)
            elif field == "port":
                stored[field] = int(value or DEFAULT_IMAP_PORT)
            elif value is None:
                stored[field] = ""
            else:
                stored[field] = str(value).strip()
        if changed:
            stored.pop("cursor", None)
        if stored.get("host"):
            data["imap"] = stored
        else:
            data.pop("imap", None)
        local.write_local(data)
    return imap_config()


def imap_cursor() -> dict[str, Any]:
    with local.local_lock:
        section = local.read_local().get("imap")
    if isinstance(section, dict) and isinstance(section.get("cursor"), dict):
        return dict(section["cursor"])
    return {}


def set_imap_cursor(cursor: dict[str, Any]) -> None:
    with local.local_lock:
        data = local.read_local()
        section = data.get("imap") if isinstance(data.get("imap"), dict) else {}
        section["cursor"] = cursor
        data["imap"] = section
        local.write_local(data)


def settings_state() -> dict[str, Any]:
    """What the settings screen may see: presence and hints, never a secret."""
    smtp = smtp_config()
    imap = imap_config()
    cursor = imap_cursor()
    return {
        "smtp": None if smtp is None else {
            "host": smtp["host"], "port": smtp["port"], "user": smtp["user"],
            "from_addr": smtp["from_addr"], "reply_to": smtp["reply_to"],
            "starttls": smtp["starttls"], "ssl": smtp["ssl"],
            "password_set": bool(smtp["password"]),
            "password_hint": mask_secret(smtp["password"]),
            "ready": bool(smtp["host"] and smtp["from_addr"]),
        },
        "imap": None if imap is None else {
            "host": imap["host"], "port": imap["port"], "user": imap["user"],
            "folder": imap["folder"], "ssl": imap["ssl"],
            "password_set": bool(imap["password"]),
            "password_hint": mask_secret(imap["password"]),
            "last_uid": cursor.get("last_uid"),
            "ready": bool(imap["host"] and imap["user"]),
        },
    }


# ------------------------------------------------------------------ sending


def _build_message(
    *,
    sender_name: str,
    sender_email: str,
    to_email: str,
    to_name: str,
    subject: str,
    body: str,
    reply_to: str,
    in_reply_to: str = "",
    references: str = "",
    message_id: str = "",
    list_unsubscribe: str = "",
) -> tuple[EmailMessage, str]:
    if not message_id:
        message_id = make_msgid(domain=(sender_email.split("@")[-1] if "@" in sender_email else None))
    # A wide line length keeps long one-click headers (List-Unsubscribe) literal
    # instead of RFC 2047 encoded-words, which mail clients do not parse as URLs.
    message = EmailMessage(policy=email_policy.SMTP.clone(max_line_length=998))
    message["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
    message["To"] = formataddr((to_name, to_email)) if to_name else to_email
    message["Subject"] = subject
    message["Message-ID"] = message_id
    if reply_to:
        message["Reply-To"] = reply_to
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    if references:
        message["References"] = references
    if list_unsubscribe:
        message["List-Unsubscribe"] = list_unsubscribe
        if list_unsubscribe.startswith("<http"):
            message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    # A campaign mail must never be classified as bulk by the receiving filter.
    message["Auto-Submitted"] = "no"
    message.set_content(body)
    return message, message_id


def _smtp_send(cfg: dict[str, Any], message: EmailMessage) -> None:
    context = ssl.create_default_context()
    try:
        if cfg["ssl"]:
            server: Any = smtplib.SMTP_SSL(cfg["host"], cfg["port"], context=context, timeout=40)
        else:
            server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=40)
            if cfg["starttls"]:
                server.starttls(context=context)
        with server:
            if cfg["user"]:
                server.login(cfg["user"], cfg["password"])
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise MailError(f"{type(exc).__name__}: {exc}") from exc


async def send_mail(
    *,
    to_email: str,
    to_name: str = "",
    subject: str,
    body: str,
    sender_name: str = "",
    sender_email: str = "",
    reply_to: str = "",
    in_reply_to: str = "",
    references: str = "",
    message_id: str = "",
    list_unsubscribe: str = "",
    cfg: dict[str, Any] | None = None,
) -> str:
    """Send one message. Returns the Message-ID header we stamped on it.

    Raises MailError with a human-readable reason; the caller records it against
    the message row instead of failing the whole batch.
    """
    config = cfg or smtp_config()
    if not config:
        raise MailError("SMTP is not configured — add it in Settings first.")
    from_addr = sender_email or config.get("from_addr") or ""
    if not from_addr:
        raise MailError("No sender address configured.")
    message, message_id = _build_message(
        sender_name=sender_name, sender_email=from_addr,
        to_email=to_email, to_name=to_name,
        subject=subject, body=body,
        reply_to=reply_to or config.get("reply_to") or "",
        in_reply_to=in_reply_to, references=references,
        message_id=message_id, list_unsubscribe=list_unsubscribe,
    )
    await asyncio.to_thread(_smtp_send, config, message)
    return message_id


async def test_smtp(send_to: str = "") -> dict[str, Any]:
    """Connect, optionally send a probe, and report exactly what happened."""
    config = smtp_config()
    if not config:
        raise MailError("SMTP is not configured.")
    started = asyncio.get_running_loop().time()

    def _probe() -> str:
        context = ssl.create_default_context()
        try:
            if config["ssl"]:
                server: Any = smtplib.SMTP_SSL(config["host"], config["port"], context=context, timeout=30)
            else:
                server = smtplib.SMTP(config["host"], config["port"], timeout=30)
                if config["starttls"]:
                    server.starttls(context=context)
            with server:
                banner = getattr(server, "ehlo", lambda: None)()
                if config["user"]:
                    server.login(config["user"], config["password"])
                if send_to:
                    message = EmailMessage()
                    message["From"] = config["from_addr"]
                    message["To"] = send_to
                    message["Subject"] = "Research Scout SMTP test"
                    message.set_content(
                        "This is a test message from Research Scout. "
                        "Sending and reply tracking are working."
                    )
                    server.send_message(message)
                return ""
        except (OSError, smtplib.SMTPException) as exc:
            raise MailError(f"{type(exc).__name__}: {exc}") from exc

    await asyncio.to_thread(_probe)
    return {
        "ok": True,
        "host": config["host"],
        "port": config["port"],
        "sent_to": send_to,
        "ms": int((asyncio.get_running_loop().time() - started) * 1000),
    }


# ------------------------------------------------------------------ polling


def _decode_part(part: Any) -> str:
    try:
        payload = part.get_payload(decode=True)
    except Exception:  # noqa: BLE001 — a malformed part costs that part only
        return ""
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except (LookupError, UnicodeDecodeError):
        return payload.decode("utf-8", errors="replace")


def _body_snippet(message: Message, limit: int = 1500) -> str:
    text = ""
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in (
                part.get("Content-Disposition") or ""
            ):
                text = _decode_part(part)
                if text:
                    break
        if not text:
            for part in message.walk():
                if part.get_content_type() == "text/html":
                    text = re.sub(r"<[^>]+>", " ", _decode_part(part))
                    if text:
                        break
    else:
        text = _decode_part(message)
    text = re.sub(r"[ \t]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


def _header(message: Message, name: str) -> str:
    value = message.get(name)
    return str(value).strip() if value else ""


def _parse_incoming(raw: bytes, uid: int) -> dict[str, Any]:
    message = email_policy.default.parsebytes(raw)
    from_name, from_addr = parseaddr(_header(message, "From") or "")
    date_header = _header(message, "Date")
    when: float | None = None
    if date_header:
        try:
            when = parsedate_to_datetime(date_header).timestamp()
        except (TypeError, ValueError, IndexError):
            when = None
    references = _header(message, "References")
    in_reply_to = _header(message, "In-Reply-To")
    return {
        "uid": uid,
        "message_id": _header(message, "Message-ID").strip("<> "),
        "in_reply_to": in_reply_to.strip("<> "),
        "references": [ref.strip("<> ") for ref in references.split() if ref.strip()],
        "from_addr": from_addr.strip().lower(),
        "from_name": from_name.strip(),
        "subject": _header(message, "Subject"),
        "date": when,
        "auto_submitted": _header(message, "Auto-Submitted").lower(),
        "body": _body_snippet(message),
    }


def _imap_connect(cfg: dict[str, Any]) -> Any:
    import imaplib

    try:
        if cfg["ssl"]:
            client = imaplib.IMAP4_SSL(cfg["host"], cfg["port"], timeout=40)
        else:
            client = imaplib.IMAP4(cfg["host"], cfg["port"], timeout=40)
        if cfg["user"]:
            client.login(cfg["user"], cfg["password"])
        return client
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailError(f"IMAP {type(exc).__name__}: {exc}") from exc


def _imap_fetch(cfg: dict[str, Any], cursor: dict[str, Any], max_new: int = 400) -> list[dict[str, Any]]:
    """Read messages newer than the stored UID cursor without touching any flags."""
    import imaplib

    client = _imap_connect(cfg)
    try:
        typ, _ = client.select(cfg["folder"], readonly=True)
        if typ != "OK":
            raise MailError(f"IMAP folder {cfg['folder']!r} could not be selected")

        uidvalidity = ""
        typ, data = client.response("UIDVALIDITY")
        if typ == "OK" and data and data[0]:
            uidvalidity = str(data[0]).strip()

        # A mailbox reset (new UIDVALIDITY) or a first sync starts from the tail,
        # never from message 1 — that would replay years of unrelated mail.
        previous = str(cursor.get("uidvalidity") or "")
        last_uid = int(cursor.get("last_uid") or 0)
        if previous and previous == uidvalidity and last_uid:
            criterion = f"UID {last_uid + 1}:*"
        else:
            criterion = None

        typ, data = client.uid("search", None, criterion or "ALL")
        if typ != "OK":
            raise MailError("IMAP search failed")
        uids = [int(value) for value in (data[0] or b"").split() if value]
        if criterion is None and len(uids) > max_new:
            uids = uids[-max_new:]
        uids = [uid for uid in uids if uid > last_uid][-max_new:]

        messages: list[dict[str, Any]] = []
        for uid in uids:
            typ, fetched = client.uid("fetch", str(uid), "(BODY.PEEK[])")
            if typ != "OK" or not fetched or fetched[0] is None:
                continue
            raw = None
            for item in fetched:
                if isinstance(item, tuple) and len(item) > 1:
                    raw = item[1]
                    break
            if not raw:
                continue
            try:
                messages.append(_parse_incoming(raw, uid))
            except Exception:  # noqa: BLE001 — one unparsable mail must not stop the poll
                continue

        new_cursor = {"uidvalidity": uidvalidity, "last_uid": max([*uids, last_uid])}
        return {"messages": messages, "cursor": new_cursor}
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailError(f"IMAP {type(exc).__name__}: {exc}") from exc
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001 — logout failures are irrelevant
            pass


async def poll_imap(max_new: int = 400) -> list[dict[str, Any]]:
    """Fetch messages that arrived since the last poll. Raises MailError when unset."""
    config = imap_config()
    if not config:
        raise MailError("IMAP is not configured — add it in Settings to track replies.")
    cursor = imap_cursor()
    result = await asyncio.to_thread(_imap_fetch, config, cursor, max_new)
    if not result:
        return []
    set_imap_cursor(result["cursor"])
    return result["messages"]


async def test_imap() -> dict[str, Any]:
    config = imap_config()
    if not config:
        raise MailError("IMAP is not configured.")
    started = asyncio.get_running_loop().time()

    def _probe() -> dict[str, Any]:
        import imaplib

        client = _imap_connect(config)
        try:
            typ, _ = client.select(config["folder"], readonly=True)
            if typ != "OK":
                raise MailError(f"folder {config['folder']!r} could not be selected")
            typ, data = client.status(config["folder"], "(MESSAGES UNSEEN)")
            detail = (data[0] or b"").decode() if data and data[0] else ""
            return {"status": detail}
        finally:
            try:
                client.logout()
            except Exception:  # noqa: BLE001
                pass

    info = await asyncio.to_thread(_probe)
    return {
        "ok": True,
        "host": config["host"],
        "folder": config["folder"],
        "status": info.get("status", ""),
        "ms": int((asyncio.get_running_loop().time() - started) * 1000),
    }


def imap_sent_contains(rfc_message_id: str) -> bool:
    """Check the Sent folder for a Message-ID without changing flags."""
    cfg = imap_config()
    if not cfg or not rfc_message_id:
        return False
    client = _imap_connect(cfg)
    try:
        chosen = False
        for folder in ("Sent", "Sent Items", "Sent Messages", "INBOX.Sent"):
            status, _ = client.select(folder, readonly=True)
            if status == "OK":
                chosen = True
                break
        if not chosen:
            return False
        status, data = client.search(None, "HEADER", "Message-ID", rfc_message_id)
        if status != "OK":
            return False
        return bool((data[0] or b"").strip())
    except Exception:  # noqa: BLE001 — recovery treats an error as unknown delivery
        return False
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass


def new_message_id(sender_email: str) -> str:
    domain = sender_email.split("@")[-1] if "@" in sender_email else "localhost"
    return f"<{uuid.uuid4().hex}@{domain}>"


# ------------------------------------------------------------------ triage


BOUNCE_SENDERS = ("mailer-daemon", "postmaster", "mail delivery", "bounce", "no-reply-daemon")
BOUNCE_SUBJECTS = (
    "undelivered", "delivery status notification", "mail delivery failed",
    "delivery failure", "returned mail", "returned to sender", "undeliverable",
    "failure notice",
)
BOUNCE_BODY_MARKERS = (
    "550 5.1.1", "550 5.1.2", "550 5.7.1", "552 5.2.2", "delivery has failed",
    "does not exist", "user unknown", "mailbox unavailable", "address rejected",
    "account has been disabled",
)
AUTO_SUBJECTS = ("out of office", "automatic reply", "auto-reply", "autoreply",
                 "vacation reply", "away from the office")


def classify(message: dict[str, Any]) -> str:
    """``reply`` | ``bounce`` | ``auto`` — what this inbound message means to us."""
    sender = (message.get("from_addr") or "").lower()
    subject = (message.get("subject") or "").lower()
    body = (message.get("body") or "").lower()

    if any(marker in sender for marker in BOUNCE_SENDERS):
        return "bounce"
    if any(subject.startswith(prefix) or prefix in subject for prefix in BOUNCE_SUBJECTS):
        return "bounce"
    if any(marker in body for marker in BOUNCE_BODY_MARKERS):
        return "bounce"

    auto = (message.get("auto_submitted") or "").strip().lower()
    if auto and auto != "no":
        return "auto"
    if any(prefix in subject for prefix in AUTO_SUBJECTS):
        return "auto"
    return "reply"


OPT_OUT_PHRASES = (
    "unsubscribe", "remove me", "remove my email", "remove my address",
    "take me off", "stop emailing", "stop sending", "stop contacting",
    "do not contact", "don't contact", "do not email", "don't email",
    "no further emails", "no more emails", "delete my data", "delete my details",
    "opt me out", "opt-out", "opt out of",
)


#: Where a mail client attaches the quoted original they replied to. Gmail's API
#: hands back a whole reply as ONE line — ``mine On <who>, <addr> wrote: > theirs``
#: — so this must match without relying on a newline in front of the header.
_QUOTE_HEADER = re.compile(
    r"\bon\s+.{8,160}?\s+wrote\s*:\s*(?=>|$)"
    r"|-{3,}\s*(?:original|forwarded) message"
    r"|_{5,}"
    r"|\bfrom:\s+.{0,60}?<?[^<>\s]+@[^<>\s]+",
    re.IGNORECASE | re.MULTILINE,
)


def cut_quoted(body: str) -> str:
    """Everything written before the quoted original, newlines or not.

    Conservative: it only ever removes text, never keeps quoted text in — a
    missed header leaves the quote in (no opt-out invented), an early cut only
    shortens what we read.
    """
    text = body or ""
    match = _QUOTE_HEADER.search(text)
    return text[: match.start()] if match else text


def _own_text(body: str) -> str:
    """Only the new text a person typed: drop quoted lines and the quoted original."""
    text = cut_quoted(body or "")
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if re.match(r"^on .{8,140}\s+wrote:\s*$", stripped, re.I):
            break
        if stripped.lower() == "from:" or re.match(r"^from:\s+.+@", stripped, re.I):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def detect_opt_out(body: str) -> bool:
    """True when the person's own reply asks us to stop writing to them."""
    own = _own_text(body).lower()
    if not own:
        return False
    compact = re.sub(r"\s+", " ", own)
    return any(phrase in compact for phrase in OPT_OUT_PHRASES)


def normalise_subject(subject: str) -> str:
    """Strip reply/forward prefixes so "Re: Re: Fwd: X" matches "X".

    Both ``AW: [2] X`` (bracket after the colon, Outlook/Gmail) and ``Re [2]: X``
    (bracket before it, Thunderbird) are handled.
    """
    value = (subject or "").strip().lower()
    previous = None
    while value != previous:
        previous = value
        value = re.sub(
            r"^((re|fwd|fw|aw)\s*(\[\d+\])?\s*:\s*(\[\d+\])?\s*)+", "", value
        )
    return re.sub(r"\s+", " ", value).strip()
