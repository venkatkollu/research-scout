"""The workers that move a campaign: draft, send, follow up, read replies.

Three loops, all started from ``main.py``'s lifespan and all safe to restart:

* ``run_ticker``      — every minute, drafts follow-ups that are due and, on its own
                        interval, polls the mailbox for replies and bounces.
* ``start_send``      — drains a campaign's approved messages, rate limited and
                        capped per day, one API call at a time.
* ``start_drafting``  — writes drafts for a chosen set of contacts, in parallel
                        bounded batches so a 300-person campaign is not 300 serial
                        LLM calls.

Nothing here decides *whether* a person should be contacted. Approval is a human
action in the UI; this module only acts on messages a human already approved.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Iterable

from . import campaigns, connectors
from .agents import campaign_copy
from .autonomy import classify as reply_classify, outbox, policy, unsubscribe
from .core import mailer
from .core.local import get_prefs

#: Concurrent LLM calls while drafting. Enough to be quick, low enough to stay
#: inside a free provider's rate limit.
DRAFT_CONCURRENCY = 6
#: Background follow-up drafting per ticker pass, so one campaign cannot hog it.
FOLLOWUP_BATCH = 12
#: Seconds between automatic mailbox polls.
IMAP_POLL_SECONDS = 300
#: Seconds between ticker passes.
TICK_SECONDS = 60

_TASKS: set[asyncio.Task] = set()
_DRAFT_STATES: dict[str, dict[str, Any]] = {}
_SEND_STATES: dict[str, dict[str, Any]] = {}
_POLL_STATE: dict[str, Any] = {"running": False, "at": 0.0, "last": None, "error": None}
_SEND_LOCKS: dict[str, asyncio.Lock] = {}
_POLL_LOCK = asyncio.Lock()
_TICKER: asyncio.Task | None = None
_STOP: asyncio.Event | None = None


def _spawn(coro: Any) -> asyncio.Task | None:
    try:
        task = asyncio.create_task(coro)
    except RuntimeError:  # no running loop (sync script / unit test) — let the coro go
        coro.close()
        return None
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


def _send_lock(campaign_id: str) -> asyncio.Lock:
    if campaign_id not in _SEND_LOCKS:
        _SEND_LOCKS[campaign_id] = asyncio.Lock()
    return _SEND_LOCKS[campaign_id]


def state(kind: str, campaign_id: str = "") -> dict[str, Any]:
    if kind == "send":
        return dict(_SEND_STATES.get(campaign_id) or {"running": False})
    if kind == "draft":
        return dict(_DRAFT_STATES.get(campaign_id) or {"running": False})
    return dict(_POLL_STATE)


# ------------------------------------------------------------------ drafting


def _resolved_config(campaign: dict[str, Any]) -> dict[str, Any]:
    """Fill sender/journal blanks from the saved identity so a campaign just works."""
    prefs = get_prefs()
    config = dict(campaign["config"])
    for field in ("sender_name", "sender_email", "journal_name", "journal_scope",
                  "journal_url"):
        if not str(config.get(field) or "").strip():
            config[field] = str(prefs.get(field) or "").strip()
    if not str(config.get("sender_title") or "").strip():
        config["sender_title"] = "Editorial Office"
    if not str(config.get("reply_to") or "").strip():
        config["reply_to"] = str(prefs.get("sender_email") or "")
    return config


def draft_targets(
    campaign_id: str, kind: str, contact_ids: Iterable[str] | None = None,
    limit: int = 0,
) -> list[dict[str, Any]]:
    """Who still needs a draft of this kind, most contactable first."""
    campaign = campaigns.get_campaign(campaign_id)
    if not campaign:
        return []
    if contact_ids is not None:
        wanted = set(contact_ids)
        pool = [c for c in campaigns.all_contacts(campaign_id) if c["id"] in wanted]
    elif kind == "followup":
        pool = campaigns.due_followups(campaign_id)
    else:
        pool = [
            contact for contact in campaigns.all_contacts(campaign_id)
            if contact["status"] in ("pending", "drafted")
            and not campaigns.contact_has_draft(campaign_id, contact["id"], "initial", 1)
        ]
    pool = [
        contact for contact in pool
        if contact["status"] not in ("replied", "bounced", "opted_out", "do_not_contact")
        and not campaigns.is_suppressed(contact.get("email") or "")
    ]
    # Cited first: the people worth the extra care go out at the top of the queue.
    pool.sort(key=lambda contact: contact.get("citation_count") or 0, reverse=True)
    return pool[:limit] if limit else pool


def start_drafting(
    campaign_id: str,
    *,
    kind: str = "initial",
    contact_ids: Iterable[str] | None = None,
    limit: int = 0,
) -> dict[str, Any]:
    """Kick off draft generation. Idempotent: a second call reports live state."""
    existing = _DRAFT_STATES.get(campaign_id)
    if existing and existing.get("running"):
        return dict(existing)

    targets = draft_targets(campaign_id, kind, contact_ids, limit)
    state_dict: dict[str, Any] = {
        "running": True, "kind": kind, "total": len(targets), "done": 0,
        "failed": 0, "llm": 0, "template": 0, "started": time.time(),
        "error": None, "log": [],
    }
    _DRAFT_STATES[campaign_id] = state_dict
    _spawn(_draft_loop(campaign_id, kind, targets, state_dict))
    return dict(state_dict)


async def _draft_loop(
    campaign_id: str, kind: str, targets: list[dict[str, Any]], state_dict: dict[str, Any]
) -> None:
    campaign = campaigns.get_campaign(campaign_id)
    if not campaign:
        state_dict.update(running=False, error="campaign not found")
        return
    config = _resolved_config(campaign)
    topic = _job_topic(campaign["job_id"]) or str(campaign["name"])

    semaphore = asyncio.Semaphore(DRAFT_CONCURRENCY)

    async def one(contact: dict[str, Any]) -> None:
        async with semaphore:
            try:
                if kind == "followup":
                    previous = _last_sent_subject(campaign_id, contact["id"])
                    step = int(contact.get("followups_sent") or 0) + 1
                    draft = await campaign_copy.draft_followup(
                        contact["payload"] or contact, config, topic, previous, step
                    )
                    step_number = step
                else:
                    draft = await campaign_copy.draft_initial(
                        contact["payload"] or contact, config, topic
                    )
                    step_number = 1
                campaigns.save_message(
                    campaign_id, contact["id"],
                    subject=draft["subject"], body=draft["body"],
                    kind=kind, step=step_number,
                    generated_by=draft.get("via") or "template",
                    status="draft",
                )
                if contact["status"] in ("pending", "drafted"):
                    campaigns.update_contact(contact["id"], status="drafted")
                state_dict["done"] += 1
                state_dict[draft.get("via") or "template"] = \
                    state_dict.get(draft.get("via") or "template", 0) + 1
                if draft.get("error"):
                    state_dict["log"].append(f"{contact['name']}: {draft['error']}")
            except Exception as exc:  # noqa: BLE001 — one bad contact must not stop the batch
                state_dict["failed"] += 1
                state_dict["log"].append(f"{contact['name']}: {str(exc)[:180]}")
            finally:
                if len(state_dict["log"]) > 60:
                    del state_dict["log"][:30]

    try:
        await asyncio.gather(*(one(contact) for contact in targets))
        campaigns.add_campaign_event(
            campaign_id, "drafted",
            f"{state_dict['done']} {kind} draft(s) written"
            + (f", {state_dict['failed']} failed" if state_dict["failed"] else ""),
            data={"kind": kind, "via": {"llm": state_dict["llm"],
                                        "template": state_dict["template"]}},
        )
    finally:
        state_dict["running"] = False
        state_dict["finished"] = time.time()


def _job_topic(job_id: str) -> str:
    from .store import get_job

    job = get_job(job_id)
    return str(job["topic"]) if job else ""


def _last_sent_subject(campaign_id: str, contact_id: str) -> str:
    sent = campaigns.list_messages(
        campaign_id, contact_id=contact_id, statuses=["sent"], limit=1
    )
    return sent[0]["subject"] if sent else ""


# ------------------------------------------------------------------ sending


def start_sending(campaign_id: str, *, limit: int = 0) -> dict[str, Any]:
    """Drain the approved queue for one campaign. Idempotent while running."""
    existing = _SEND_STATES.get(campaign_id)
    if existing and existing.get("running"):
        return dict(existing)

    approved = campaigns.list_messages(campaign_id, statuses=["approved"], limit=limit or 5000)
    approved.sort(key=lambda message: message["created_at"])
    state_dict: dict[str, Any] = {
        "running": True, "total": len(approved), "done": 0, "sent": 0, "failed": 0,
        "skipped": 0, "needs_review": 0, "dry_run": 0, "started": time.time(),
        "error": None, "log": [], "stopped_at": None,
    }
    _SEND_STATES[campaign_id] = state_dict
    _spawn(_send_loop(campaign_id, approved, state_dict))
    return dict(state_dict)


async def _send_loop(
    campaign_id: str, approved: list[dict[str, Any]], state_dict: dict[str, Any]
) -> None:
    campaign = campaigns.get_campaign(campaign_id)
    if not campaign:
        state_dict.update(running=False, error="campaign not found")
        return
    config = _resolved_config(campaign)
    transport = connectors.mail_send_ready()

    async with _send_lock(campaign_id):
        try:
            for index, message in enumerate(approved, start=1):
                if not transport["ready"]:
                    state_dict["error"] = (
                        "No mail transport is configured — connect Gmail or Outlook in "
                        "Connectors, or add SMTP in Settings."
                    )
                    break

                contact = campaigns.get_contact(campaign_id, message["contact_id"])
                if not contact:
                    state_dict["skipped"] += 1
                    continue

                # Safety gate: kill switch, dry-run, caps, warm-up, cooldown,
                # country policy, suppression, opt-out line. Everything is audited.
                decision = policy.policy_check(
                    campaign=campaign, contact=contact, message=message, config=config,
                )
                if not decision["allow"]:
                    reason = str(decision.get("reason") or "policy")
                    if decision.get("decision") == "dry_run":
                        state_dict["dry_run"] += 1
                        state_dict["log"].append(
                            f"[dry-run] would send {message['kind']} to {contact['email']}"
                        )
                        continue
                    state_dict["skipped"] += 1
                    state_dict["log"].append(f"{contact['name']}: skipped ({reason})")
                    if reason in ("kill_switch", "daily_cap", "domain_cap") or reason.startswith("auto_paused"):
                        state_dict["stopped_at"] = reason
                        break
                    if contact["status"] in (
                        "replied", "bounced", "opted_out", "do_not_contact"
                    ) or campaigns.is_suppressed(contact["email"]):
                        campaigns.cancel_pending_drafts(
                            campaign_id, message["contact_id"], "contact no longer contactable"
                        )
                    continue

                if not campaigns.mark_sending(message["id"]):
                    state_dict["skipped"] += 1  # someone else got there first
                    continue

                in_reply_to, references = _threading(campaign_id, contact["id"], message)
                sender_from = config.get("sender_email") or ""
                rfc_id = mailer.new_message_id(sender_from or "research-scout@localhost")
                # Persist message + Message-ID before touching the transport.
                entry = outbox.prepare(
                    campaign_id=campaign_id, contact_id=contact["id"],
                    message_row_id=message["id"], to_email=contact["email"],
                    subject=message["subject"], body=message["body"],
                    rfc_message_id=rfc_id, in_reply_to=in_reply_to, references=references,
                )
                outbox.mark_sending(entry["id"])
                list_unsubscribe = unsubscribe.header_value(
                    contact["email"], sender_email=sender_from
                )
                try:
                    rfc_id = await connectors.send_mail(
                        to_email=contact["email"],
                        to_name=contact["name"],
                        subject=message["subject"],
                        body=message["body"],
                        sender_name=config.get("sender_name") or "",
                        sender_email=sender_from,
                        reply_to=config.get("reply_to") or "",
                        in_reply_to=in_reply_to,
                        references=references,
                        message_id=rfc_id,
                        list_unsubscribe=list_unsubscribe,
                    )
                except mailer.MailError as exc:
                    error = str(exc)
                    if policy.looks_like_auth_failure(error):
                        outbox.mark_failed(entry["id"], error)
                        campaigns.mark_failed(message["id"], error)
                        state_dict["failed"] += 1
                        state_dict["stopped_at"] = "auth_failure"
                        state_dict["log"].append(f"{contact['name']}: {error}")
                        policy.pause_for_auth_failure(campaign_id, error)
                        break
                    if _ambiguous_send(error):
                        # The server may have accepted the message before the
                        # connection dropped. Never resend automatically.
                        outbox.mark_needs_review(entry["id"], error)
                        campaigns.mark_failed(message["id"], error)
                        campaigns.set_message_review(
                            message["id"], True,
                            "Delivery could not be determined. Check the Sent folder before resending.",
                        )
                        state_dict["needs_review"] += 1
                        state_dict["log"].append(
                            f"{contact['name']}: delivery unknown — marked needs review, not resent"
                        )
                        campaigns.add_campaign_event(
                            campaign_id, "send_unknown",
                            f"Delivery to {contact['email']} could not be determined: {error}",
                            contact_id=contact["id"],
                        )
                        continue
                    outbox.mark_failed(entry["id"], error)
                    campaigns.mark_failed(message["id"], error)
                    state_dict["failed"] += 1
                    state_dict["log"].append(f"{contact['name']}: {error}")
                    campaigns.add_campaign_event(
                        campaign_id, "send_failed",
                        f"Could not reach {contact['email']}: {error}",
                        contact_id=contact["id"],
                    )
                    if _looks_permanent(error):
                        campaigns.update_contact(contact["id"], status="bounced",
                                                 bounced_at=time.time())
                        campaigns.cancel_pending_drafts(
                            campaign_id, contact["id"], "hard bounce"
                        )
                        state_dict["log"].append(f"{contact['name']}: marked bounced")
                        policy.evaluate_health(campaign_id)
                    continue

                outbox.mark_sent(entry["id"])
                campaigns.mark_sent(message["id"], rfc_id)
                _record_send(campaign_id, contact, message)
                state_dict["sent"] += 1
                state_dict["done"] += 1
                state_dict["log"].append(
                    f"[{index}/{len(approved)}] {message['kind']} → {contact['email']}"
                )
                if len(state_dict["log"]) > 60:
                    del state_dict["log"][:30]

                delay = float(config.get("delay_seconds") or 0)
                if delay and index < len(approved):
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            state_dict["log"].append("interrupted")
            raise
        finally:
            state_dict["running"] = False
            state_dict["finished"] = time.time()
            campaigns.add_campaign_event(
                campaign_id, "sent",
                f"Send pass finished: {state_dict['sent']} sent, "
                f"{state_dict['failed']} failed, {state_dict['skipped']} skipped"
                + (f", {state_dict['needs_review']} need review" if state_dict.get("needs_review") else "")
                + (f", {state_dict['dry_run']} dry-run" if state_dict.get("dry_run") else ""),
                data={"sent": state_dict["sent"], "failed": state_dict["failed"]},
            )


def _record_send(campaign_id: str, contact: dict[str, Any], message: dict[str, Any]) -> None:
    now = time.time()
    fields: dict[str, Any] = {"last_sent_at": now}
    if contact["status"] in ("pending", "drafted", "approved"):
        fields["status"] = "sent"
    if message["kind"] == "followup":
        fields["followups_sent"] = int(contact.get("followups_sent") or 0) + 1
    campaigns.update_contact(contact["id"], **fields)
    campaigns.add_campaign_event(
        campaign_id, "sent",
        f"{message['kind']} email sent to {contact['name']} <{contact['email']}>",
        contact_id=contact["id"],
        data={"kind": message["kind"], "subject": message["subject"]},
    )


def _threading(campaign_id: str, contact_id: str, message: dict[str, Any]) -> tuple[str, str]:
    """Reply headers so a follow-up lands inside the same thread in their client."""
    if message["kind"] == "initial":
        return "", ""
    sent = campaigns.list_messages(
        campaign_id, contact_id=contact_id, statuses=["sent"], limit=5
    )
    ids = [item["rfc_message_id"] for item in sent if item.get("rfc_message_id")]
    if not ids:
        return "", ""
    return ids[0], " ".join(ids)


def _ambiguous_send(error: str) -> bool:
    """Errors after which the server may already have accepted the message."""
    lowered = (error or "").lower()
    return any(marker in lowered for marker in (
        "timed out", "timeout", "connection reset", "connection aborted",
        "server disconnected", "broken pipe", "remote end closed",
        "temporarily unavailable", "try again", "unexpected eof", "ssl",
    ))


def _looks_permanent(error: str) -> bool:
    lowered = error.lower()
    return any(marker in lowered for marker in (
        "550 5.1.1", "550 5.1.2", "552 5.2.2", "553 5.1.1",
        "user unknown", "does not exist", "mailbox unavailable",
        "address rejected", "recipient rejected", "account has been disabled",
        "invalid recipient", "no such user",
    ))


# ------------------------------------------------------------------ replies


async def poll_replies(force: bool = True) -> dict[str, Any]:
    """Read the mailbox and mark replies / bounces. Safe to call from the UI."""
    if _POLL_STATE.get("running") and not force:
        return dict(_POLL_STATE)
    if _POLL_LOCK.locked():
        return dict(_POLL_STATE)

    async with _POLL_LOCK:
        _POLL_STATE.update(running=True, error=None)
        try:
            incoming = await connectors.poll_mailbox()
        except mailer.MailError as exc:
            _POLL_STATE.update(running=False, error=str(exc), at=time.time())
            return dict(_POLL_STATE)
        except Exception as exc:  # noqa: BLE001 — a poll failure is data, not a crash
            _POLL_STATE.update(running=False, error=f"{type(exc).__name__}: {exc}",
                               at=time.time())
            return dict(_POLL_STATE)

        result = _apply_incoming(incoming)
        _POLL_STATE.update(
            running=False, at=time.time(), last=result,
            error=None,
        )
        return dict(_POLL_STATE)


def _contact_from_body(body: str) -> dict[str, Any] | None:
    """Find the failed recipient inside a delivery-status notification."""
    for address in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", body or ""):
        contact = campaigns.find_contact_by_email(address)
        if contact:
            return contact
    return None


def _apply_incoming(incoming: list[dict[str, Any]]) -> dict[str, Any]:
    """Match inbound messages to contacts and record what they mean."""
    summary = {"read": len(incoming), "replies": 0, "bounces": 0, "auto": 0, "unmatched": 0}
    for message in incoming:
        kind = mailer.classify(message)

        # 1. Threading headers are the strongest evidence: our Message-ID echoed back.
        candidates = [message.get("message_id"), message.get("in_reply_to"),
                      *(message.get("references") or [])]
        matched = campaigns.messages_by_rfc_ids([c for c in candidates if c])
        contact = None
        campaign_id = ""
        if matched:
            contact_id = matched[0]["contact_id"]
            campaign_id = matched[0]["campaign_id"]
            contact = campaigns.get_contact(campaign_id, contact_id)
        else:
            # 2. The sender's address belongs to somebody we already wrote to.
            contact = campaigns.find_contact_by_email(message.get("from_addr") or "")
            if contact:
                campaign_id = contact["campaign_id"]
            else:
                # 3. Gmail rewrites Message-ID on API sends (the echoed headers
                #    name ids we never stored) and the reply comes from the bare
                #    address while the contact holds a subaddressed one. The
                #    subject we wrote is then the only evidence — and only when
                #    a single sent message carries it.
                owners = {
                    (m["campaign_id"], m["contact_id"])
                    for m in campaigns.messages_by_subject(message.get("subject") or "")
                }
                if len(owners) == 1:
                    campaign_id, contact_id = owners.pop()
                    contact = campaigns.get_contact(campaign_id, contact_id)

        if not contact and kind == "bounce":
            # A bounce's From is the mailer-daemon, never the person we wrote to.
            # The failed recipient is named in the DSN body instead.
            contact = _contact_from_body(message.get("body") or "")
            if contact:
                campaign_id = contact["campaign_id"]

        if not contact:
            summary["unmatched"] += 1
            continue

        cls = reply_classify.classify_reply(
            message.get("body") or "", subject=message.get("subject") or ""
        )
        policy.audit(
            action="reply.classify", entity="contact", entity_id=contact["id"],
            decision=cls["label"], reason=cls.get("reason") or "",
            inputs={"confidence": cls["confidence"], "low_confidence": cls["low_confidence"],
                    "campaign_id": campaign_id, "subject": message.get("subject")},
        )

        if kind == "auto":
            summary["auto"] += 1
            campaigns.update_contact(
                contact["id"], reply_class="out_of_office",
                reply_confidence=cls["confidence"],
            )
            campaigns.add_campaign_event(
                campaign_id, "auto_reply",
                f"Automated reply from {contact['name']} <{contact['email']}> — "
                "not counted as a response",
                contact_id=contact["id"],
            )
            continue

        if kind == "bounce":
            summary["bounces"] += 1
            if contact["status"] != "bounced":
                campaigns.update_contact(
                    contact["id"], status="bounced", bounced_at=time.time(),
                    reply_class="bounce", reply_confidence=cls["confidence"],
                )
                campaigns.cancel_pending_drafts(campaign_id, contact["id"], "hard bounce")
                campaigns.add_campaign_event(
                campaign_id, "bounced",
                f"Delivery failed for {contact['name']} <{contact['email']}>",
                contact_id=contact["id"],
                data={"subject": message.get("subject"), "from": message.get("from_addr")},
            )
            policy.evaluate_health(campaign_id)
            continue

        summary["replies"] += 1
        # An opt-out is permanent: their message confirms it, it does not undo it.
        if contact["status"] in ("opted_out", "do_not_contact"):
            campaigns.add_campaign_event(
                campaign_id, "replied",
                f"{contact['name']} replied but is marked {contact['status']} — "
                "no further mail",
                contact_id=contact["id"],
                data={"snippet": (message.get("body") or "")[:300]},
            )
            continue
        # A reply that asks us to stop is an opt-out, not a conversation opener.
        if mailer.detect_opt_out(message.get("body") or ""):
            snippet = campaign_copy.strip_quotes(message.get("body") or "")
            campaigns.update_contact(
                contact["id"], status="opted_out", reply_at=message.get("date") or time.time(),
                reply_snippet=snippet, reply_from=message.get("from_addr") or "",
                reply_class="unsubscribe", reply_confidence=cls["confidence"],
            )
            campaigns.cancel_pending_drafts(
                campaign_id, contact["id"], "they asked us to stop"
            )
            campaigns.suppress_email(
                contact["email"], name=contact["name"],
                reason="asked to unsubscribe in a reply", campaign_id=campaign_id,
            )
            campaigns.add_campaign_event(
                campaign_id, "opted_out",
                f"{contact['name']} <{contact['email']}> asked to unsubscribe — "
                "added to the do-not-contact list",
                contact_id=contact["id"],
                data={"subject": message.get("subject"), "snippet": snippet[:300]},
            )
            continue
        if contact["status"] != "replied":
            snippet = campaign_copy.strip_quotes(message.get("body") or "")
            campaigns.update_contact(
                contact["id"], status="replied", reply_at=message.get("date") or time.time(),
                reply_snippet=snippet, reply_from=message.get("from_addr") or "",
                reply_class=cls["label"], reply_confidence=cls["confidence"],
            )
            campaigns.cancel_pending_drafts(
                campaign_id, contact["id"], "they replied — no more automatic mail"
            )
            campaigns.add_campaign_event(
                campaign_id, "replied",
                f"{contact['name']} replied to the invitation ({cls['label']})"
                + (" — needs a human" if cls.get("escalate_to_human") else ""),
                contact_id=contact["id"],
                data={"subject": message.get("subject"), "snippet": snippet[:400],
                      "reply_class": cls["label"], "confidence": cls["confidence"],
                      "low_confidence": cls["low_confidence"]},
            )
            if cls["label"] in ("interested", "question") and cls.get("escalate_to_human"):
                summary["escalated"] = summary.get("escalated", 0) + 1
            campaign = campaigns.get_campaign(campaign_id)
            if campaign and campaign["config"].get("auto_handoff"):
                target = (campaign["config"].get("handoff_email")
                          or get_prefs().get("handoff_email") or "")
                if target:
                    _spawn(handoff_replies(campaign_id, target, only=[contact["id"]]))

    return summary


# ------------------------------------------------------------------ handoff


async def handoff_replies(
    campaign_id: str, target: str | None = None, only: list[str] | None = None
) -> dict[str, Any]:
    """Email the human who takes over: who replied, what they said, the thread."""
    campaign = campaigns.get_campaign(campaign_id)
    if not campaign:
        raise ValueError("campaign not found")
    config = _resolved_config(campaign)
    recipient = (target or config.get("handoff_email")
                 or get_prefs().get("handoff_email") or "").strip()
    if not recipient:
        raise ValueError("no handoff address set — add one in Settings or campaign settings")

    pending = campaigns.contacts_needing_handoff(campaign_id)
    if only:
        wanted = set(only)
        pending = [contact for contact in pending if contact["id"] in wanted]
    if not pending:
        return {"handed_off": 0, "already": 0, "failed": 0}

    result = {"handed_off": 0, "already": 0, "failed": 0, "errors": []}
    for contact in pending:
        reply = {
            "body": contact.get("reply_snippet") or "",
            "subject": "their reply",
        }
        thread = campaigns.list_messages(
            campaign_id, contact_id=contact["id"], statuses=["sent"], limit=10
        )
        note = campaign_copy.handoff_note(contact, reply, thread)
        try:
            await connectors.send_mail(
                to_email=recipient,
                to_name="",
                subject=f"[Research Scout] {contact['name']} replied — {campaign['name']}",
                body=note,
                sender_name=config.get("sender_name") or "Research Scout",
                sender_email=config.get("sender_email") or "",
                reply_to=config.get("reply_to") or "",
            )
        except mailer.MailError as exc:
            result["failed"] += 1
            result["errors"].append(f"{contact['name']}: {exc}")
            continue
        now = time.time()
        campaigns.update_contact(
            contact["id"], handed_off_at=now, handed_off_to=recipient
        )
        campaigns.add_campaign_event(
            campaign_id, "handed_off",
            f"{contact['name']} handed over to {recipient}",
            contact_id=contact["id"],
            data={"to": recipient},
        )
        result["handed_off"] += 1
    return result


# ------------------------------------------------------------------ ticker


async def run_ticker(stop: asyncio.Event) -> None:
    """Long-lived loop: follow-up drafting and mailbox polling, on their own clocks."""
    last_poll = 0.0
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
            break
        except asyncio.TimeoutError:
            pass
        try:
            await _tick(last_poll)
            last_poll = time.time()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the ticker must outlive any single failure
            continue

async def _tick(last_poll: float) -> None:
    now = time.time()

    for campaign in campaigns.list_campaigns(200):
        if campaign["status"] != "active":
            continue
        config = campaign["config"]
        if config.get("auto_draft_followups") and config.get("followup_enabled"):
            state_dict = _DRAFT_STATES.get(campaign["id"])
            if not (state_dict and state_dict.get("running")):
                due = campaigns.due_followups(campaign["id"])
                if due:
                    start_drafting(campaign["id"], kind="followup",
                                   limit=FOLLOWUP_BATCH)

    if connectors.mail_read_ready()["ready"] and now - last_poll >= IMAP_POLL_SECONDS:
        if not _POLL_STATE.get("running"):
            await poll_replies(force=True)


def start_workers() -> asyncio.Task:
    """Start the ticker. Called once from the app's lifespan."""
    global _TICKER, _STOP
    if _TICKER and not _TICKER.done():
        return _TICKER
    _STOP = asyncio.Event()
    _TICKER = asyncio.create_task(run_ticker(_STOP))
    return _TICKER


async def stop_workers() -> None:
    global _TICKER, _STOP
    task, stop = _TICKER, _STOP
    _TICKER, _STOP = None, None
    if stop is not None:
        stop.set()
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    for pending in list(_TASKS):
        pending.cancel()
    if _TASKS:
        await asyncio.gather(*_TASKS, return_exceptions=True)
    _TASKS.clear()
