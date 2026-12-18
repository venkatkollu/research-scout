"""Outreach campaigns: contacts, message drafts, approvals and the event log.

A campaign is one outreach effort built on one search run. It owns the people
(imported from the run's researchers who published an address), the message copy
(a template, optionally rewritten per person by an LLM), and the state machine a
message travels through:

    pending -> drafted -> approved -> sent -> replied / bounced / opted_out

Nothing is sent from here. This module is the record; ``campaigns_runner`` is the
only thing that moves a message from ``approved`` to ``sent``.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid
from typing import Any, Iterable

from .store import db, db_lock, delete_campaign, new_id  # noqa: F401 — re-exported

#: Contact states. ``sent`` means "waiting for a reply", not "finished".
CONTACT_STATUSES = (
    "pending", "drafted", "approved", "sent",
    "replied", "bounced", "opted_out", "do_not_contact",
)
#: States from which a follow-up may still be due.
LIVE_STATUSES = ("sent",)

MESSAGE_STATUSES = ("draft", "approved", "sending", "sent", "failed", "skipped")

DEFAULT_SUBJECT = "A submission invitation from {journal}: {topic}"

DEFAULT_BODY = """\
Dear {first_name},

I’m {sender_name}, writing on behalf of {journal}. I’m reaching out because your \
published work in {topic} may be relevant to the journal.

Would you consider submitting a {invite} for consideration? {scope} The choice to \
submit is entirely yours, and every submission is assessed through the journal’s usual \
editorial process. No invitation guarantees acceptance.

If you’d like to explore this, reply and I’ll send the author guidelines and details \
about the submission process. {url}

Thank you for considering it.

Best regards,
{signature}

If you would prefer not to receive further messages from us, reply with "unsubscribe" \
and we will remove you from our list.
"""

DEFAULT_FOLLOWUP_SUBJECT = "Re: {subject}"

DEFAULT_FOLLOWUP_BODY = """\
Dear {first_name},

I’m following up once on my invitation to consider a {invite} for {journal}. I know \
you have many demands on your time, so there’s no need to reply if it isn’t a fit.

If useful, I can send the author guidelines or answer questions about the journal’s \
scope and submission process. There is no obligation to submit.

Best regards,
{signature}

If you would prefer not to receive further messages from us, reply with "unsubscribe" \
and we will remove you from our list.
"""

#: Days after the last send at which follow-up N becomes due.
DEFAULT_FOLLOWUP_DAYS = [3, 7, 14]

DEFAULT_CONFIG: dict[str, Any] = {
    "sender_name": "",
    "sender_title": "Editorial Office",
    "sender_email": "",
    "reply_to": "",
    "journal_name": "",
    "journal_scope": "",
    "journal_url": "",
    "invite_kind": "article",
    "subject_template": DEFAULT_SUBJECT,
    "body_template": DEFAULT_BODY,
    "followup_subject": DEFAULT_FOLLOWUP_SUBJECT,
    "followup_body": DEFAULT_FOLLOWUP_BODY,
    "use_llm": True,
    "followup_enabled": True,
    "followup_days": list(DEFAULT_FOLLOWUP_DAYS),
    "auto_draft_followups": False,
    "auto_handoff": True,
    "handoff_email": "",
    "daily_cap": 50,
    "delay_seconds": 20,
    "max_initial": 0,
}

CAMPAIGN_STATUSES = ("draft", "active", "paused", "done")


# ------------------------------------------------------------------ helpers


def new_campaign_id() -> str:
    return "cmp_" + uuid.uuid4().hex[:10]


def new_contact_id() -> str:
    return "ct_" + uuid.uuid4().hex[:10]


def new_message_id() -> str:
    return "msg_" + uuid.uuid4().hex[:10]


def merge_config(stored: dict[str, Any] | None, **overrides: Any) -> dict[str, Any]:
    """Defaults <- stored <- explicit overrides. Unknown keys are dropped."""
    config = dict(DEFAULT_CONFIG)
    for key, value in (stored or {}).items():
        if key in DEFAULT_CONFIG:
            config[key] = value
    for key, value in overrides.items():
        if key in DEFAULT_CONFIG and value is not None:
            config[key] = value
    if not isinstance(config["followup_days"], list) or not config["followup_days"]:
        config["followup_days"] = list(DEFAULT_FOLLOWUP_DAYS)
    config["followup_days"] = [int(days) for days in config["followup_days"] if int(days) > 0]
    for numeric in ("daily_cap", "delay_seconds", "max_initial"):
        try:
            config[numeric] = max(0, int(config[numeric]))
        except (TypeError, ValueError):
            config[numeric] = DEFAULT_CONFIG[numeric]
    return config


def _loads(raw: Any, fallback: Any) -> Any:
    if raw is None or raw == "":
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _campaign_row(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["config"] = _loads(item.get("config"), dict(DEFAULT_CONFIG))
    return item


# ------------------------------------------------------------------ campaigns


def create_campaign(
    job_id: str, name: str, config: dict[str, Any] | None = None, status: str = "draft"
) -> dict[str, Any]:
    campaign_id = new_campaign_id()
    now = time.time()
    merged = merge_config(config)
    with db_lock:
        db().execute(
            "INSERT INTO campaigns (id, job_id, name, status, config, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (campaign_id, job_id, name.strip() or "Untitled campaign", status,
             json.dumps(merged), now, now),
        )
    return get_campaign(campaign_id)  # type: ignore[return-value]


def get_campaign(campaign_id: str) -> dict[str, Any] | None:
    with db_lock:
        row = db().execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
    return _campaign_row(row) if row else None


def list_campaigns(limit: int = 50) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT * FROM campaigns ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_campaign_row(row) for row in rows]


def campaigns_for_job(job_id: str) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT * FROM campaigns WHERE job_id=? ORDER BY created_at DESC", (job_id,)
        ).fetchall()
    return [_campaign_row(row) for row in rows]


def update_campaign(campaign_id: str, *, name: str | None = None,
                    status: str | None = None, config: dict[str, Any] | None = None) -> None:
    sets, values = ["updated_at=?"], [time.time()]
    if name is not None:
        sets.append("name=?")
        values.append(name.strip())
    if status is not None:
        if status not in CAMPAIGN_STATUSES:
            raise ValueError(f"unknown campaign status: {status}")
        sets.append("status=?")
        values.append(status)
    if config is not None:
        sets.append("config=?")
        values.append(json.dumps(merge_config(config)))
    values.append(campaign_id)
    with db_lock:
        db().execute(f"UPDATE campaigns SET {', '.join(sets)} WHERE id=?", values)


def remove_campaign(campaign_id: str) -> None:
    delete_campaign(campaign_id)


# ------------------------------------------------------------------ suppressions


def normalize_email(email: str) -> str:
    return str(email or "").strip().lower()


def suppress_email(
    email: str,
    *,
    name: str = "",
    reason: str = "opted out",
    campaign_id: str = "",
) -> bool:
    """Add an address to the global do-not-contact list. Idempotent."""
    address = normalize_email(email)
    if not address or "@" not in address:
        return False
    now = time.time()
    with db_lock:
        db().execute(
            "INSERT INTO suppressions (email, name, reason, source_campaign_id, created_at)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(email) DO UPDATE SET name=CASE WHEN excluded.name != ''"
            " THEN excluded.name ELSE suppressions.name END,"
            " reason=excluded.reason",
            (address, str(name or "").strip(), str(reason or "").strip()[:200],
             campaign_id or "", now),
        )
    return True


def remove_suppression(email: str) -> bool:
    with db_lock:
        cursor = db().execute(
            "DELETE FROM suppressions WHERE email=?", (normalize_email(email),)
        )
        return bool(cursor.rowcount)


def is_suppressed(email: str) -> bool:
    with db_lock:
        row = db().execute(
            "SELECT 1 FROM suppressions WHERE email=?", (normalize_email(email),)
        ).fetchone()
    return row is not None


def list_suppressions(limit: int = 1000) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT email, name, reason, source_campaign_id, created_at"
            " FROM suppressions ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


# ------------------------------------------------------------------ contacts


def lead_rows_for_campaign(authors: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Researchers we may actually write to: a published address, most cited first."""
    rows = [
        row for row in authors
        if str(row.get("email_public") or "").strip() and str(row.get("full_name") or "").strip()
    ]
    return sorted(rows, key=lambda row: int(row.get("citation_count") or 0), reverse=True)


def contact_from_row(row: dict[str, Any]) -> dict[str, Any]:
    """One researcher row from a run -> a campaign contact record."""
    email = str(row.get("email_public") or "").strip().lower()
    return {
        "id": new_contact_id(),
        "researcher_id": str(row.get("researcher_id") or ""),
        "name": str(row.get("full_name") or "").strip(),
        "email": email,
        "institution": str(row.get("institution") or ""),
        "country": str(row.get("country") or ""),
        "country_code": str(row.get("country_code") or ""),
        "topic": str(row.get("primary_topic") or ""),
        "orcid": str(row.get("orcid") or ""),
        "citation_count": int(row.get("citation_count") or 0),
        "paper_count": int(row.get("paper_count") or 0),
        # The whole researcher row travels with the contact: it is what the copy
        # generator reads and what the UI shows in the record panel.
        "payload": dict(row),
    }


def add_contacts(campaign_id: str, rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Import researchers, skipping anyone already imported in any campaign.

    Normalized email and ORCID are stable cross-run identities. This prevents a
    later search from creating a second outreach record for the same researcher.
    """
    added = skipped = suppressed = 0
    now = time.time()
    with db_lock:
        prior = db().execute("SELECT email, orcid FROM contacts").fetchall()
        existing_emails = {str(row["email"] or "").strip().casefold() for row in prior}
        existing_orcids = {str(row["orcid"] or "").strip().lower() for row in prior if row["orcid"]}
        blocked = {
            row["email"]
            for row in db().execute("SELECT email FROM suppressions").fetchall()
        }
        for row in rows:
            record = contact_from_row(row)
            if not record["email"] or not record["name"]:
                skipped += 1
                continue
            if record["email"] in blocked:
                suppressed += 1
                continue
            email_key = record["email"].strip().casefold()
            orcid_key = record["orcid"].strip().lower()
            if email_key in existing_emails or (orcid_key and orcid_key in existing_orcids):
                skipped += 1
                continue
            existing_emails.add(email_key)
            if orcid_key:
                existing_orcids.add(orcid_key)
            db().execute(
                "INSERT INTO contacts (id, campaign_id, researcher_id, name, email,"
                " institution, country, country_code, topic, orcid, citation_count,"
                " paper_count, payload, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
                (
                    record["id"], campaign_id, record["researcher_id"], record["name"],
                    record["email"], record["institution"], record["country"],
                    record["country_code"], record["topic"], record["orcid"],
                    record["citation_count"], record["paper_count"],
                    json.dumps(record["payload"]),
                    now, now,
                ),
            )
            added += 1
    return {"added": added, "skipped": skipped, "suppressed": suppressed}


def parse_contacts_text(text: str) -> list[dict[str, Any]]:
    """Parse pasted rows or CSV into researcher-shaped rows for ``add_contacts``.

    Accepts a header row with name/email (any order) or plain lines in the order
    ``name, email, institution, country, topic``. An email-only row needs a name,
    so those are skipped later by ``add_contacts``.
    """
    raw = (text or "").strip()
    if not raw:
        return []
    sample = raw.splitlines()[0]
    delimiter = "\t" if "\t" in sample else (";" if ";" in sample and "," not in sample else ",")
    parsed = list(csv.reader(io.StringIO(raw), delimiter=delimiter))
    parsed = [row for row in parsed if any(cell.strip() for cell in row)]
    if not parsed:
        return []
    header = [cell.strip().lower() for cell in parsed[0]]
    aliases = {
        "name": "full_name", "full_name": "full_name", "full name": "full_name",
        "researcher": "full_name", "email": "email_public", "e-mail": "email_public",
        "email_public": "email_public", "mail": "email_public",
        "institution": "institution", "affiliation": "institution",
        "university": "institution", "organization": "institution",
        "country": "country", "country_code": "country_code",
        "topic": "primary_topic", "primary_topic": "primary_topic", "field": "primary_topic",
        "orcid": "orcid",
    }
    mapped = [aliases.get(cell) for cell in header]
    has_header = "email_public" in mapped
    records: list[dict[str, Any]] = []
    data_rows = parsed[1:] if has_header else parsed
    email_re = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    for row in data_rows:
        if has_header:
            record: dict[str, Any] = {}
            for index, key in enumerate(mapped):
                if key and index < len(row):
                    record[key] = row[index].strip()
        else:
            cells = [cell.strip() for cell in row]
            record = {
                "full_name": cells[0] if len(cells) > 0 else "",
                "email_public": cells[1] if len(cells) > 1 else "",
                "institution": cells[2] if len(cells) > 2 else "",
                "country": cells[3] if len(cells) > 3 else "",
                "primary_topic": cells[4] if len(cells) > 4 else "",
            }
        address = normalize_email(record.get("email_public") or "")
        if not email_re.match(address):
            continue
        record["email_public"] = address
        record["full_name"] = str(record.get("full_name") or "").strip()
        if not record["full_name"]:
            record["full_name"] = address.split("@")[0]
        records.append(record)
    return records


def get_contact(campaign_id: str, contact_id: str) -> dict[str, Any] | None:
    with db_lock:
        row = db().execute(
            "SELECT * FROM contacts WHERE id=? AND campaign_id=?",
            (contact_id, campaign_id),
        ).fetchone()
    return _contact_row(row) if row else None


def _contact_row(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["payload"] = _loads(item.get("payload"), {})
    item["relevance_components"] = _loads(item.get("relevance_components"), {})
    item["email_checks"] = _loads(item.get("email_checks"), {})
    return item


def list_contacts(
    campaign_id: str,
    *,
    statuses: Iterable[str] = (),
    query: str = "",
    country: str = "",
    sort: str = "created_at",
    descending: bool = True,
    limit: int = 200,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where = ["campaign_id=?"]
    params: list[Any] = [campaign_id]
    wanted = [status for status in statuses if status in CONTACT_STATUSES]
    if wanted:
        where.append(f"status IN ({','.join('?' * len(wanted))})")
        params.extend(wanted)
    if query.strip():
        needle = f"%{query.strip().lower()}%"
        where.append("(LOWER(name) LIKE ? OR LOWER(email) LIKE ? OR LOWER(institution) LIKE ?"
                     " OR LOWER(topic) LIKE ?)")
        params.extend([needle] * 4)
    if country.strip():
        where.append("UPPER(country_code)=UPPER(?)")
        params.append(country.strip())

    clause = " AND ".join(where)
    with db_lock:
        total = db().execute(
            f"SELECT COUNT(*) AS n FROM contacts WHERE {clause}", params
        ).fetchone()["n"]
        column = sort if sort in (
            "created_at", "name", "citation_count", "paper_count", "last_sent_at",
            "reply_at", "followups_sent", "status", "relevance_score",
        ) else "created_at"
        direction = "DESC" if descending else "ASC"
        rows = db().execute(
            f"SELECT * FROM contacts WHERE {clause} ORDER BY {column} {direction}, name ASC"
            " LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [_contact_row(row) for row in rows], total


def all_contacts(campaign_id: str) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT * FROM contacts WHERE campaign_id=? ORDER BY created_at", (campaign_id,)
        ).fetchall()
    return [_contact_row(row) for row in rows]


def update_contact(contact_id: str, **fields: Any) -> None:
    allowed = {
        "status", "followups_sent", "last_sent_at", "reply_at", "reply_snippet",
        "reply_from", "bounced_at", "handed_off_at", "handed_off_to",
        "reply_class", "reply_confidence", "relevance_score", "relevance_components",
        "email_checks", "verified",
    }
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"cannot update {', '.join(sorted(unknown))}")
    if "status" in fields and fields["status"] not in CONTACT_STATUSES:
        raise ValueError(f"unknown contact status: {fields['status']}")
    if not fields:
        return
    fields["updated_at"] = time.time()
    values = [
        json.dumps(value) if key in ("relevance_components", "email_checks")
        and isinstance(value, (dict, list)) else value
        for key, value in fields.items()
    ]
    sets = ", ".join(f"{key}=?" for key in fields)
    with db_lock:
        db().execute(
            f"UPDATE contacts SET {sets} WHERE id=?",
            (*values, contact_id),
        )


def _bare_address(address: str) -> str:
    """``name+tag@host`` and ``name@host`` are one mailbox (RFC 5233 subaddressing).

    A reply is rewritten to the bare address by the provider, so an invitation
    sent to ``name+tag@`` often comes back from ``name@``.
    """
    text = str(address or "").strip().lower()
    local, sep, domain = text.partition("@")
    if sep and "+" in local:
        local = local.split("+", 1)[0]
    return f"{local}@{domain}" if sep else text


def find_contact_by_email(email: str) -> dict[str, Any] | None:
    address = str(email or "").strip()
    if not address:
        return None
    with db_lock:
        row = db().execute(
            "SELECT * FROM contacts WHERE LOWER(email)=LOWER(?) ORDER BY created_at DESC",
            (address,),
        ).fetchone()
        if row is None:
            # The subaddressed form of the same mailbox — but only when exactly
            # one contact owns it: two people sharing an address is not a match.
            bare = _bare_address(address)
            local, sep, domain = bare.partition("@")
            if sep and local:
                escaped = (local.replace("\\", "\\\\").replace("%", "\\%")
                           .replace("_", "\\_"))
                rows = db().execute(
                    "SELECT * FROM contacts WHERE LOWER(email)=? OR LOWER(email) LIKE ?"
                    " ESCAPE '\\'",
                    (bare, f"{escaped}+%@{domain}"),
                ).fetchall()
                if len(rows) == 1:
                    row = rows[0]
    return _contact_row(row) if row else None


def contacts_needing_handoff(campaign_id: str) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT * FROM contacts WHERE campaign_id=? AND status='replied'"
            " AND handed_off_at IS NULL",
            (campaign_id,),
        ).fetchall()
    return [_contact_row(row) for row in rows]


# ------------------------------------------------------------------ messages


def save_message(
    campaign_id: str,
    contact_id: str,
    *,
    subject: str,
    body: str,
    kind: str = "initial",
    step: int = 1,
    generated_by: str = "template",
    status: str = "draft",
) -> dict[str, Any]:
    """Write (or replace) the current draft of this kind for this contact."""
    now = time.time()
    with db_lock:
        existing = db().execute(
            "SELECT id, status FROM messages WHERE campaign_id=? AND contact_id=?"
            " AND kind=? AND step=? ORDER BY created_at DESC LIMIT 1",
            (campaign_id, contact_id, kind, step),
        ).fetchone()
        if existing:
            message_id = existing["id"]
            # A message that already went out is never overwritten — a new version
            # is a new row, so the thread in the mailbox still matches a record.
            if existing["status"] in ("sent", "sending"):
                message_id = new_message_id()
                db().execute(
                    "INSERT INTO messages (id, campaign_id, contact_id, kind, step, subject,"
                    " body, generated_by, status, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (message_id, campaign_id, contact_id, kind, step, subject, body,
                     generated_by, status, now, now),
                )
            else:
                db().execute(
                    "UPDATE messages SET subject=?, body=?, generated_by=?, status=?,"
                    " updated_at=? WHERE id=?",
                    (subject, body, generated_by, status, now, message_id),
                )
        else:
            message_id = new_message_id()
            db().execute(
                "INSERT INTO messages (id, campaign_id, contact_id, kind, step, subject,"
                " body, generated_by, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (message_id, campaign_id, contact_id, kind, step, subject, body,
                 generated_by, status, now, now),
            )
    return get_message(message_id)  # type: ignore[return-value]


def get_message(message_id: str) -> dict[str, Any] | None:
    with db_lock:
        row = db().execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
    return dict(row) if row else None


def list_messages(
    campaign_id: str,
    *,
    contact_id: str = "",
    statuses: Iterable[str] = (),
    kind: str = "",
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    where = ["campaign_id=?"]
    params: list[Any] = [campaign_id]
    if contact_id:
        where.append("contact_id=?")
        params.append(contact_id)
    wanted = [status for status in statuses if status in MESSAGE_STATUSES]
    if wanted:
        where.append(f"status IN ({','.join('?' * len(wanted))})")
        params.extend(wanted)
    if kind:
        where.append("kind=?")
        params.append(kind)
    with db_lock:
        rows = db().execute(
            f"SELECT * FROM messages WHERE {' AND '.join(where)}"
            " ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [dict(row) for row in rows]


def message_by_rfc_id(rfc_message_id: str) -> dict[str, Any] | None:
    with db_lock:
        row = db().execute(
            "SELECT * FROM messages WHERE rfc_message_id=?", (rfc_message_id,)
        ).fetchone()
    return dict(row) if row else None


def messages_by_rfc_ids(ids: Iterable[str]) -> list[dict[str, Any]]:
    values = [value for value in ids if value]
    if not values:
        return []
    with db_lock:
        rows = db().execute(
            f"SELECT * FROM messages WHERE rfc_message_id IN ({','.join('?' * len(values))})",
            values,
        ).fetchall()
    return [dict(row) for row in rows]


_REPLY_PREFIX = re.compile(r"^\s*(?:re|fwd?|aw|sv)\s*:\s*", re.IGNORECASE)


def normalise_subject(subject: str) -> str:
    """A subject as a reply carries it: Re:/Fwd: prefixes stripped, folded."""
    text = re.sub(r"\s+", " ", str(subject or "")).strip()
    while True:
        stripped = _REPLY_PREFIX.sub("", text, count=1)
        if stripped == text:
            return text.casefold()
        text = stripped


def messages_by_subject(subject: str) -> list[dict[str, Any]]:
    """Sent messages written with this subject, Re:/Fwd: prefixes ignored.

    Gmail rewrites Message-ID on API sends, so a reply's threading headers
    name ids we never stored; the subject we wrote is then the only evidence
    of whose thread it is. Callers must treat more than one owner as no match.
    """
    key = normalise_subject(subject)
    if not key:
        return []
    with db_lock:
        rows = db().execute(
            "SELECT campaign_id, contact_id, subject FROM messages WHERE status='sent'"
        ).fetchall()
    return [dict(row) for row in rows if normalise_subject(row["subject"]) == key]


def approve_messages(campaign_id: str, message_ids: Iterable[str] | None = None) -> int:
    """Move drafts to ``approved`` so the send worker may pick them up."""
    now = time.time()
    # Base filter (campaign + optional ids) is shared by the update and the
    # contact lookup; the status predicate belongs only to the update.
    base = ["campaign_id=?"]
    params: list[Any] = [campaign_id]
    if message_ids is not None:
        ids = list(message_ids)
        if not ids:
            return 0
        base.append(f"id IN ({','.join('?' * len(ids))})")
        params.extend(ids)
    base_clause = " AND ".join(base)

    with db_lock:
        cursor = db().execute(
            f"UPDATE messages SET status='approved', updated_at=?"
            f" WHERE {base_clause} AND status='draft'",
            (now, *params),
        )
        count = cursor.rowcount or 0
        if not count:
            return 0
        contact_rows = db().execute(
            f"SELECT DISTINCT contact_id FROM messages WHERE {base_clause}"
            " AND status='approved'",
            params,
        ).fetchall()
        for row in contact_rows:
            db().execute(
                "UPDATE contacts SET status='approved', updated_at=? WHERE id=?"
                " AND status IN ('pending','drafted')",
                (now, row["contact_id"]),
            )
    return count


def update_message(
    message_id: str, *, subject: str | None = None, body: str | None = None
) -> dict[str, Any] | None:
    """Edit an unsent draft by hand before it is approved.

    A sent message is immutable — its copy lives in the recipient's mailbox and
    the thread headers must keep matching. Editing an ``approved`` message drops
    it back to ``draft``: approval covers the exact text the approver saw, so a
    changed message has to be approved again.
    """
    with db_lock:
        row = db().execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        if not row:
            return None
        if row["status"] not in ("draft", "approved"):
            raise ValueError(
                f"This message is {row['status']} and can no longer be edited."
            )
        new_subject = row["subject"] if subject is None else str(subject).strip()[:200]
        new_body = row["body"] if body is None else str(body)
        if not new_subject or not new_body.strip():
            raise ValueError("A message needs both a subject and a body.")
        status = "draft" if row["status"] == "approved" else row["status"]
        db().execute(
            "UPDATE messages SET subject=?, body=?, status=?, updated_at=? WHERE id=?",
            (new_subject, new_body, status, time.time(), message_id),
        )
    return get_message(message_id)


def set_message_review(message_id: str, needs_review: bool, note: str = "") -> dict[str, Any] | None:
    """Flag or unflag a message for human verification. A flagged approval is withdrawn."""
    with db_lock:
        row = db().execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        if not row:
            return None
        status = row["status"]
        if needs_review and status == "approved":
            status = "draft"
        db().execute(
            "UPDATE messages SET needs_review=?, review_note=?, status=?, updated_at=? WHERE id=?",
            (1 if needs_review else 0, (note or "").strip()[:300], status, time.time(), message_id),
        )
    return get_message(message_id)


def review_summary(campaign_id: str) -> dict[str, dict[str, Any]]:
    """``{contact_id: {needs_review, note}}`` from each contact's latest flagged draft."""
    with db_lock:
        rows = db().execute(
            "SELECT contact_id, needs_review, review_note FROM messages"
            " WHERE campaign_id=? AND needs_review=1 AND status IN ('draft','approved')"
            " ORDER BY updated_at DESC",
            (campaign_id,),
        ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["contact_id"] not in out:
            out[row["contact_id"]] = {
                "needs_review": True, "note": row["review_note"] or "",
            }
    return out


def mark_sending(message_id: str) -> bool:
    with db_lock:
        cursor = db().execute(
            "UPDATE messages SET status='sending', updated_at=? WHERE id=? AND status='approved'",
            (time.time(), message_id),
        )
        return bool(cursor.rowcount)


def mark_sent(message_id: str, rfc_message_id: str) -> None:
    now = time.time()
    with db_lock:
        db().execute(
            "UPDATE messages SET status='sent', rfc_message_id=?, sent_at=?, updated_at=?"
            " WHERE id=?",
            (rfc_message_id, now, now, message_id),
        )


def record_sent_reply(
    campaign_id: str, contact_id: str, *, subject: str, body: str,
    rfc_message_id: str, generated_by: str = "manual",
) -> dict[str, Any]:
    """Store a reply we sent from the contact panel in the contact's thread."""
    message = save_message(
        campaign_id, contact_id, subject=subject, body=body, kind="reply",
        step=1, generated_by=generated_by, status="sent",
    )
    mark_sent(message["id"], rfc_message_id)
    return get_message(message["id"]) or message


def mark_failed(message_id: str, error: str) -> None:
    now = time.time()
    with db_lock:
        db().execute(
            "UPDATE messages SET status='failed', error=?, updated_at=? WHERE id=?",
            (error[:500], now, message_id),
        )


def cancel_pending_drafts(campaign_id: str, contact_id: str, reason: str) -> int:
    """Retire drafts that must never go out (a reply, an opt-out, a do-not-contact)."""
    with db_lock:
        cursor = db().execute(
            "UPDATE messages SET status='skipped', error=?, updated_at=?"
            " WHERE campaign_id=? AND contact_id=? AND status IN ('draft','approved')",
            (reason[:200], time.time(), campaign_id, contact_id),
        )
        return cursor.rowcount or 0


def retry_message(message_id: str) -> bool:
    with db_lock:
        cursor = db().execute(
            "UPDATE messages SET status='draft', error=NULL, updated_at=?"
            " WHERE id=? AND status='failed'",
            (time.time(), message_id),
        )
        return bool(cursor.rowcount)


def sent_today(campaign_id: str) -> int:
    """Messages already sent by this campaign since local midnight (the daily cap)."""
    now = time.time()
    midnight = now - (now % 86400)
    with db_lock:
        row = db().execute(
            "SELECT COUNT(*) AS n FROM messages WHERE campaign_id=? AND status='sent'"
            " AND sent_at>=?",
            (campaign_id, midnight),
        ).fetchone()
    return int(row["n"])


def due_followups(campaign_id: str, now: float | None = None) -> list[dict[str, Any]]:
    """Contacts whose next follow-up window has opened and who never replied.

    A reply, a bounce, an opt-out or a do-not-contact always wins: the schedule
    only ever applies to people still waiting.
    """
    now = now if now is not None else time.time()
    campaign = get_campaign(campaign_id)
    if not campaign:
        return []
    config = campaign["config"]
    if not config["followup_enabled"]:
        return []
    days = config["followup_days"]
    if not days:
        return []

    due: list[dict[str, Any]] = []
    for contact in all_contacts(campaign_id):
        if contact["status"] != "sent":
            continue
        if not contact["last_sent_at"]:
            continue
        step = int(contact["followups_sent"] or 0)
        if step >= len(days):
            continue
        if now - contact["last_sent_at"] < days[step] * 86400:
            continue
        if contact_has_draft(campaign_id, contact["id"], "followup", step + 1):
            continue
        due.append(contact)
    return due


def contact_has_draft(campaign_id: str, contact_id: str, kind: str, step: int) -> bool:
    with db_lock:
        row = db().execute(
            "SELECT 1 FROM messages WHERE campaign_id=? AND contact_id=? AND kind=?"
            " AND step=? AND status IN ('draft','approved','sending','sent') LIMIT 1",
            (campaign_id, contact_id, kind, step),
        ).fetchone()
    return row is not None


def contacts_awaiting_reply(campaign_id: str) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT * FROM contacts WHERE campaign_id=? AND status='sent'",
            (campaign_id,),
        ).fetchall()
    return [_contact_row(row) for row in rows]


# ------------------------------------------------------------------ events


def add_campaign_event(
    campaign_id: str, kind: str, message: str,
    contact_id: str | None = None, data: dict[str, Any] | None = None,
) -> int:
    with db_lock:
        cursor = db().execute(
            "INSERT INTO campaign_events (campaign_id, contact_id, ts, kind, message, data)"
            " VALUES (?,?,?,?,?,?)",
            (campaign_id, contact_id, time.time(), kind, message,
             json.dumps(data) if data else None),
        )
        return int(cursor.lastrowid or 0)


def campaign_events(campaign_id: str, limit: int = 100, after: int = 0) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT seq, campaign_id, contact_id, ts, kind, message, data"
            " FROM campaign_events WHERE campaign_id=? AND seq>? ORDER BY seq DESC LIMIT ?",
            (campaign_id, after, limit),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["data"] = _loads(item.get("data"), None)
        out.append(item)
    return out


def recent_events(limit: int = 40) -> list[dict[str, Any]]:
    with db_lock:
        rows = db().execute(
            "SELECT seq, campaign_id, contact_id, ts, kind, message, data"
            " FROM campaign_events ORDER BY seq DESC LIMIT ?", (limit,)
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["data"] = _loads(item.get("data"), None)
        out.append(item)
    return out


# ------------------------------------------------------------------ stats


def campaign_stats(campaign_id: str) -> dict[str, Any]:
    with db_lock:
        status_rows = db().execute(
            "SELECT status, COUNT(*) AS n FROM contacts WHERE campaign_id=? GROUP BY status",
            (campaign_id,),
        ).fetchall()
        message_rows = db().execute(
            "SELECT kind, status, COUNT(*) AS n FROM messages WHERE campaign_id=?"
            " GROUP BY kind, status",
            (campaign_id,),
        ).fetchall()
        totals = db().execute(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN handed_off_at IS NOT NULL THEN 1 ELSE 0 END)"
            " AS handed, SUM(CASE WHEN reply_at IS NOT NULL THEN 1 ELSE 0 END) AS replied,"
            " SUM(followups_sent) AS followups, MAX(last_sent_at) AS last_sent"
            " FROM contacts WHERE campaign_id=?",
            (campaign_id,),
        ).fetchone()

    by_status = {row["status"]: row["n"] for row in status_rows}
    for status in CONTACT_STATUSES:
        by_status.setdefault(status, 0)

    messages: dict[str, dict[str, int]] = {}
    for row in message_rows:
        messages.setdefault(row["kind"], {})[row["status"]] = row["n"]

    sent_contacts = by_status["sent"] + by_status["replied"] + by_status["bounced"]
    replied = by_status["replied"]
    initial_sent = messages.get("initial", {}).get("sent", 0)
    followup_sent = messages.get("followup", {}).get("sent", 0)
    drafts_waiting = messages.get("initial", {}).get("draft", 0) + \
        messages.get("followup", {}).get("draft", 0)
    approved_waiting = messages.get("initial", {}).get("approved", 0) + \
        messages.get("followup", {}).get("approved", 0)
    with db_lock:
        review_row = db().execute(
            "SELECT COUNT(*) AS n FROM messages WHERE campaign_id=? AND needs_review=1"
            " AND status IN ('draft','approved')",
            (campaign_id,),
        ).fetchone()

    return {
        "contacts": len(all_contacts(campaign_id)),
        "by_status": by_status,
        "messages": messages,
        "sent_contacts": sent_contacts,
        "initial_sent": initial_sent,
        "followup_sent": followup_sent,
        "followups_total": int(totals["followups"] or 0),
        "replied": replied,
        "bounced": by_status["bounced"],
        "opted_out": by_status["opted_out"],
        "handed_off": int(totals["handed"] or 0),
        "drafts_waiting": drafts_waiting,
        "approved_waiting": approved_waiting,
        "needs_review": int(review_row["n"] or 0),
        "due_followups": len(due_followups(campaign_id)),
        "response_rate": round(100 * replied / sent_contacts, 1) if sent_contacts else 0.0,
        "last_sent_at": totals["last_sent"],
    }


def dashboard_stats() -> dict[str, Any]:
    """Everything the top-level dashboard shows, in one query set."""
    with db_lock:
        job_rows = db().execute(
            "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
        ).fetchall()
        researcher_total = db().execute(
            "SELECT COUNT(*) AS n FROM artifacts"
        ).fetchone()["n"]
        campaign_rows = db().execute(
            "SELECT status, COUNT(*) AS n FROM campaigns GROUP BY status"
        ).fetchall()
        contact_rows = db().execute(
            "SELECT status, COUNT(*) AS n FROM contacts GROUP BY status"
        ).fetchall()
        message_rows = db().execute(
            "SELECT kind, status, COUNT(*) AS n FROM messages GROUP BY kind, status"
        ).fetchall()
        handoff_rows = db().execute(
            "SELECT COUNT(*) AS n FROM contacts WHERE handed_off_at IS NOT NULL"
        ).fetchone()
        last_sent = db().execute(
            "SELECT MAX(sent_at) AS t FROM messages WHERE status='sent'"
        ).fetchone()

    jobs = {row["status"]: row["n"] for row in job_rows}
    campaigns = {row["status"]: row["n"] for row in campaign_rows}
    contacts = {row["status"]: row["n"] for row in contact_rows}
    for status in CONTACT_STATUSES:
        contacts.setdefault(status, 0)

    messages: dict[str, dict[str, int]] = {}
    for row in message_rows:
        messages.setdefault(row["kind"], {})[row["status"]] = row["n"]

    sent_contacts = contacts["sent"] + contacts["replied"] + contacts["bounced"]
    drafted = sum(contacts[status] for status in ("drafted", "approved", "sent",
                                                  "replied", "bounced"))
    approved = sum(contacts[status] for status in ("approved", "sent", "replied", "bounced"))

    return {
        "searches": {
            "total": sum(jobs.values()),
            "done": jobs.get("done", 0) + jobs.get("partial", 0),
            "running": jobs.get("running", 0) + jobs.get("queued", 0),
            "failed": jobs.get("failed", 0),
            "runs_with_results": researcher_total,
        },
        "campaigns": {
            "total": sum(campaigns.values()),
            "active": campaigns.get("active", 0),
            "draft": campaigns.get("draft", 0),
            "paused": campaigns.get("paused", 0),
            "done": campaigns.get("done", 0),
        },
        "funnel": {
            "contacts": sum(contacts.values()),
            "drafted": drafted,
            "approved": approved,
            "sent": sent_contacts,
            "replied": contacts["replied"],
        },
        "messages": messages,
        "sent": contacts["sent"],
        "replied": contacts["replied"],
        "bounced": contacts["bounced"],
        "opted_out": contacts["opted_out"],
        "do_not_contact": contacts["do_not_contact"],
        "handed_off": int(handoff_rows["n"] or 0),
        "followups_sent": messages.get("followup", {}).get("sent", 0),
        "drafts_waiting": sum(
            statuses.get("draft", 0) for statuses in messages.values()
        ),
        "approved_waiting": sum(
            statuses.get("approved", 0) for statuses in messages.values()
        ),
        "response_rate": round(100 * contacts["replied"] / sent_contacts, 1)
        if sent_contacts else 0.0,
        "last_sent_at": last_sent["t"],
        "recent": recent_events(30),
    }
