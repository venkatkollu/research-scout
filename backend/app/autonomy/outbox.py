"""Send outbox: persist the message and its Message-ID before any transport call.

If the process dies mid-send, recovery checks the Sent folder. If delivery cannot be
determined, the row becomes ``needs_review`` and is never resent automatically.
"""

from __future__ import annotations

import inspect
import time
import uuid
from typing import Any, Callable

from . import repo

STATES = ("prepared", "sending", "sent", "failed", "needs_review")


def new_outbox_id() -> str:
    return "ob_" + uuid.uuid4().hex[:12]


def _row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    return dict(row) if row else None


def get(outbox_id: str) -> dict[str, Any] | None:
    return _row(repo.fetchone("SELECT * FROM outbox WHERE id=?", (outbox_id,)))


def by_message_row(message_row_id: str) -> dict[str, Any] | None:
    return _row(
        repo.fetchone(
            "SELECT * FROM outbox WHERE message_row_id=? ORDER BY created_at DESC LIMIT 1",
            (message_row_id,),
        )
    )


def prepare(
    *,
    campaign_id: str,
    contact_id: str,
    message_row_id: str,
    to_email: str,
    subject: str,
    body: str,
    rfc_message_id: str,
    in_reply_to: str = "",
    references: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Insert the outbox row before sending. One row per message row."""
    now = time.time() if now is None else now
    existing = by_message_row(message_row_id)
    if existing:
        return existing
    outbox_id = new_outbox_id()
    repo.execute(
        "INSERT INTO outbox (id, campaign_id, contact_id, message_row_id, to_email,"
        " subject, body, rfc_message_id, in_reply_to, references_hdr, state,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            outbox_id, campaign_id, contact_id, message_row_id, to_email, subject, body,
            rfc_message_id, in_reply_to or "", references or "", "prepared", now, now,
        ),
    )
    return get(outbox_id)  # type: ignore[return-value]


def mark_sending(outbox_id: str, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "UPDATE outbox SET state='sending', attempts=attempts+1, updated_at=? WHERE id=?",
        (now, outbox_id),
    )


def mark_sent(outbox_id: str, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "UPDATE outbox SET state='sent', sent_at=?, last_error=NULL, updated_at=? WHERE id=?",
        (now, now, outbox_id),
    )


def mark_failed(outbox_id: str, error: str, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "UPDATE outbox SET state='failed', last_error=?, updated_at=? WHERE id=?",
        (str(error)[:2000], now, outbox_id),
    )


def mark_needs_review(outbox_id: str, error: str = "", *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "UPDATE outbox SET state='needs_review', last_error=?, updated_at=? WHERE id=?",
        (str(error)[:2000], now, outbox_id),
    )


def ambiguous() -> list[dict[str, Any]]:
    """Rows a crashed process left in prepared/sending."""
    rows = repo.fetchall(
        "SELECT * FROM outbox WHERE state IN ('prepared','sending') ORDER BY created_at"
    )
    return [dict(row) for row in rows]


async def recover(
    check_sent: Callable[[str], Any],
    *,
    now: float | None = None,
) -> dict[str, int]:
    """Resolve crashed sends: found in Sent -> sent; unknown -> needs_review."""
    summary = {"found": 0, "needs_review": 0, "checked": 0, "errors": 0}
    for row in ambiguous():
        summary["checked"] += 1
        try:
            found = check_sent(row["rfc_message_id"])
            if inspect.isawaitable(found):
                found = await found
        except Exception as exc:  # noqa: BLE001 — unknown delivery stays needs_review
            summary["errors"] += 1
            mark_needs_review(
                row["id"], f"restart recovery failed: {type(exc).__name__}: {exc}", now=now
            )
            summary["needs_review"] += 1
            continue
        if found:
            mark_sent(row["id"], now=now)
            summary["found"] += 1
        else:
            mark_needs_review(
                row["id"],
                "process restarted mid-send; delivery could not be determined. Not resent.",
                now=now,
            )
            summary["needs_review"] += 1
    return summary


def list_rows(state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    if state:
        rows = repo.fetchall(
            "SELECT * FROM outbox WHERE state=? ORDER BY created_at DESC LIMIT ?",
            (state, limit),
        )
    else:
        rows = repo.fetchall("SELECT * FROM outbox ORDER BY created_at DESC LIMIT ?", (limit,))
    return [dict(row) for row in rows]
