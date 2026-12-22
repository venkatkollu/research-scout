"""Write the invitation and its follow-ups, per researcher.

Two paths, chosen at runtime: an OpenAI-compatible chat model (the key saved in the
UI, falling back to ``.env``) drafts from the researcher's own evidenced fields,
and a deterministic template fills the same placeholders when no key is
configured or the call fails. Both produce the same shape, so a campaign never
stops because a provider is down.

The editor's saved templates (the Templates screen) are the system prompt the
model follows: wording, order and tone come from them, the facts come from the
run, and any ``{placeholder}`` the model echoes back is filled with the same
values the template path uses — so no tag reaches a real inbox.

The rules that keep an invitation honest are enforced on both paths: every fact
comes from the run's metadata, nothing is quoted as if we read the paper, and the
message is an invitation to *consider submitting* — never acceptance, review or
selection.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..core import http
from ..core.local import active_writer
from ..core.mailer import cut_quoted
from ..campaigns import (
    DEFAULT_BODY,
    DEFAULT_FOLLOWUP_BODY,
    DEFAULT_FOLLOWUP_SUBJECT,
    DEFAULT_SUBJECT,
)
from .outreach import INVITE_KINDS, parse_draft

_TIMEOUT = 45.0

SYSTEM_PROMPT = (
    "You draft polished, concise, professional outreach on behalf of a scholarly journal. "
    "Use a respectful, measured editorial-office tone: specific, courteous, and easy to answer; "
    "avoid flattery, sales language, pressure, and generic filler. "
    "Plain text only: no markdown, no placeholders such as [Name], no bullet lists, "
    "no invented facts, no superlatives (innovative, groundbreaking, esteemed, "
    "world-class), no exclamation marks. "
    'Reply with a JSON object with exactly two keys: "subject" and "body".'
)

INITIAL_PROMPT = """Write one invitation email.

Recipient: {name}{affiliation}{area}
Their recent work (metadata context only; do not imply that the paper was read):
{titles}

The invitation: ask whether they would be willing to submit {invite} to {journal}.
{scope}{url}{sender}

Rules:
- Subject: at most 90 characters, specific, no spam words, no "Dear Editor".
- Body: at most 150 words, greeting "Dear {greeting},"; briefly explain the factual
  reason for contacting them using the listed research area or one exact publication
  title, then make the invitation and close politely. If no specific evidence is
  supplied, keep the rationale general rather than inventing personalization.
- Mention a publication title only as a title listed in bibliographic metadata. Do not
  claim to have read it, praise it, or describe its findings.
- Claim that the work fits the journal's scope only when an explicit scope is supplied.
- Never imply their paper was accepted, selected, reviewed or read by us. This is an
  invitation to submit, and the decision to submit is theirs.
- End with one line offering an opt-out: reply "unsubscribe" to stop further messages.
- Sign off with the sender name and email exactly as given.
- The address this goes to is {email}; do not repeat it in the body."""

FOLLOWUP_PROMPT = """Write a short follow-up to an invitation email we already sent.

Recipient: {name}{affiliation}{area}
Their recent work (context only):
{titles}

What they received: our invitation to submit {invite} to {journal}.
This is follow-up number {step}. They have not replied.

Rules:
- Subject: start with "Re: " followed by the original subject: {original_subject}.
- Body: at most 120 words, greeting "Dear {greeting},", acknowledge their inbox is
  busy, restate the invitation in one sentence, offer to send author guidelines or
  answer questions, then a polite close.
- Never chase more than once in the body, never sound impatient or guilt them.
- Never imply their paper was accepted, selected, reviewed or read by us.
- End with one line offering an opt-out: reply "unsubscribe" to stop further messages.
- Sign off with the sender name and email exactly as given.
- Do not repeat their email address."""


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # noqa: D105 — a template typo must not crash
        return ""


def render(template: str, values: dict[str, str]) -> str:
    """Fill ``{placeholders}``; an unknown placeholder renders empty, never raises."""
    return template.format_map(_SafeDict(values)).strip() + "\n"


def _split(value: str, separator: str, limit: int) -> list[str]:
    return [part.strip() for part in (value or "").split(separator) if part.strip()][:limit]


def _first_name(full_name: str) -> str:
    parts = (full_name or "").split()
    return parts[0] if parts else ""


def values_for(row: dict[str, Any], config: dict[str, Any], topic: str) -> dict[str, str]:
    """Every placeholder a template may use. Missing fields render empty, not invented."""
    name = str(row.get("full_name") or "").strip()
    titles = _split(str(row.get("paper_titles") or ""), "|", 3)
    journal = str(config.get("journal_name") or "").strip() or "our journal"
    sender_name = str(config.get("sender_name") or "").strip()
    sender_title = str(config.get("sender_title") or "").strip()
    sender_email = str(config.get("sender_email") or "").strip()
    primary_venue = str(row.get("primary_venue") or "").strip()
    topic_value = str(row.get("primary_topic") or "").strip() or topic or "your research area"
    publication_line = (
        f'Our bibliographic records list “{titles[0][:180]}” among your recent publications. '
        f"Your listed research area is {topic_value}."
        if titles else
        f"Your published work in {topic_value} prompted this invitation."
    )
    signature = "\n".join(part for part in (sender_name, sender_title, journal, sender_email) if part)
    return {
        "name": name or "Researcher",
        "first_name": _first_name(name) or "Colleague",
        "institution": str(row.get("institution") or ""),
        "department": str(row.get("department") or ""),
        "country": str(row.get("country") or ""),
        "country_code": str(row.get("country_code") or ""),
        "topic": topic_value,
        "personalization_line": publication_line,
        "journal": journal,
        "top_paper": (titles[0] if titles else "")[:180],
        "last_paper": (titles[-1] if titles else "")[:180],
        "paper_count": str(row.get("paper_count") or 0),
        "citation_count": str(row.get("citation_count") or 0),
        "orcid": str(row.get("orcid") or ""),
        "primary_venue": primary_venue,
        "position": str(row.get("position") or ""),
        "email": str(row.get("email_public") or row.get("email") or ""),
        "researcher_id": str(row.get("researcher_id") or ""),
        "sender_name": sender_name,
        "sender_title": sender_title,
        "sender_email": sender_email,
        "signature": signature or "The editorial team",
        "invite": str(config.get("invite_kind") or "article"),
        "scope": (f"The journal’s scope includes {config['journal_scope'].strip()}."
                  if str(config.get("journal_scope") or "").strip() else ""),
        "url": (f"Submission information: {config['journal_url'].strip()}"
                if str(config.get("journal_url") or "").strip() else ""),
    }


def _context(row: dict[str, Any], config: dict[str, Any], topic: str) -> dict[str, Any]:
    """The facts an LLM draft may use. Absent fields stay absent — never invented."""
    values = values_for(row, config, topic)
    return {
        "name": values["name"],
        "institution": values["institution"],
        "country": values["country"],
        "area": ", ".join(filter(None, [values["topic"], values["primary_venue"]]))[:200],
        "titles": _split(str(row.get("paper_titles") or ""), "|", 3),
        "email": values["email"],
        "invite": values["invite"] if values["invite"] in INVITE_KINDS
        else "article, research paper or preprint",
        "journal": values["journal"],
        "scope": values["scope"],
        "url": values["url"],
        "sender_name": values["sender_name"],
        "sender_title": values["sender_title"],
        "sender_email": values["sender_email"],
        "greeting": values["first_name"],
    }


def _format_affiliation(ctx: dict[str, Any]) -> str:
    place = ", ".join(part for part in (ctx["institution"], ctx["country"]) if part)
    return f", {place}" if place else ""


def _template_for(config: dict[str, Any] | None, *, followup: bool) -> str:
    """The editor's saved copy for this message. Empty when nothing usable is saved."""
    if not config:
        return ""
    subject = str(config.get("followup_subject" if followup else "subject_template") or "").strip()
    body = str(config.get("followup_body" if followup else "body_template") or "").strip()
    if not subject or not body:
        return ""
    return f"Subject: {subject}\n\n{body}"


def _system(config: dict[str, Any] | None, *, followup: bool) -> str:
    """The system prompt: the honesty rules, plus the editor's own template to follow.

    The Templates screen exists to edit this — without a saved template the model
    falls back to the built-in wording, with one it writes in the editor's voice.
    """
    block = _template_for(config, followup=followup)
    if not block:
        return SYSTEM_PROMPT
    return (
        f"{SYSTEM_PROMPT} "
        "The editor has written the copy below. Follow its wording, order and tone; "
        "fill every {placeholder} only with the facts given in the message, and when a "
        "fact is missing drop that sentence rather than inventing it. "
        "The rules above still apply to the finished email.\n\n"
        f"TEMPLATE TO FOLLOW\n{block}"
    )


def fill_placeholders(text: str, values: dict[str, str]) -> str:
    """Fill any {tag} the model echoed literally, using the template path's values.

    The model is handed a template full of tags, so a leftover one would otherwise
    reach a real inbox as text. A brace the model wrote that is not a tag at all
    leaves the draft untouched rather than raising.
    """
    if not text or "{" not in text:
        return text
    try:
        return render(text, values).strip()
    except (ValueError, IndexError, KeyError):
        return text


def _messages(ctx: dict[str, Any], *, followup: bool = False,
              config: dict[str, Any] | None = None,
              original_subject: str = "", step: int = 1) -> list[dict[str, str]]:
    system = _system(config, followup=followup)
    if followup:
        user = FOLLOWUP_PROMPT.format(
            name=ctx["name"] or "the researcher",
            affiliation=_format_affiliation(ctx),
            area=f"\nResearch area: {ctx['area']}." if ctx["area"] else "",
            titles="\n".join(f"- {title}" for title in ctx["titles"]) or "(none supplied)",
            invite=ctx["invite"],
            journal=ctx["journal"],
            step=step,
            original_subject=original_subject or "(the original subject)",
            greeting=ctx["greeting"],
        )
    else:
        user = INITIAL_PROMPT.format(
            name=ctx["name"] or "the researcher",
            affiliation=_format_affiliation(ctx),
            area=f"\nResearch area: {ctx['area']}." if ctx["area"] else "",
            titles="\n".join(f"- {title}" for title in ctx["titles"]) or "(none supplied)",
            invite=ctx["invite"],
            journal=ctx["journal"],
            scope=f"\nScope: {ctx['scope']}." if ctx["scope"] else "",
            url=f"\nSubmission page: {ctx['url']}" if ctx["url"] else "",
            sender=(f"\nSign off as {ctx['sender_name']}"
                    + (f" ({ctx['sender_email']})" if ctx["sender_email"] else ".")
                    if ctx["sender_name"] or ctx["sender_email"] else ""),
            greeting=ctx["greeting"],
            email=ctx["email"] or "their address",
        )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


async def _llm_draft(writer: dict[str, str], messages: list[dict[str, str]]) -> dict[str, str]:
    url = f"{writer['base_url']}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if writer["api_key"]:
        headers["Authorization"] = f"Bearer {writer['api_key']}"

    body: dict[str, Any] = {"model": writer["model"], "messages": messages, "temperature": 0.4}
    try:
        reply = await http.post_json(url, body=body, headers=headers, timeout=_TIMEOUT, retries=1)
    except http.FetchError as exc:
        if exc.status != 400:  # a bad field is worth one plain retry; a bad key is not
            raise
        reply = await http.post_json(
            url, body={"model": writer["model"], "messages": messages},
            headers=headers, timeout=_TIMEOUT, retries=0,
        )

    choices = reply.get("choices") or []
    content = ""
    if choices and isinstance(choices[0], dict):
        message = choices[0].get("message") or {}
        content = str(message.get("content") or "")
    if not content:
        error = str(reply.get("error") or {}).replace("\n", " ")
        raise RuntimeError(error[:200] or "empty reply from the model")
    return parse_draft(content)


def template_initial(row: dict[str, Any], config: dict[str, Any], topic: str) -> dict[str, str]:
    values = values_for(row, config, topic)
    subject = render(str(config.get("subject_template") or DEFAULT_SUBJECT), values).strip()
    body = render(str(config.get("body_template") or DEFAULT_BODY), values)
    return {"subject": subject[:200], "body": body}


def template_followup(
    row: dict[str, Any], config: dict[str, Any], topic: str,
    original_subject: str, step: int,
) -> dict[str, str]:
    values = values_for(row, config, topic)
    values["subject"] = original_subject
    values["step"] = str(step)
    values["original_subject"] = original_subject
    subject = render(
        str(config.get("followup_subject") or DEFAULT_FOLLOWUP_SUBJECT), values
    ).strip()
    body = render(str(config.get("followup_body") or DEFAULT_FOLLOWUP_BODY), values)
    if not subject:
        subject = f"Re: {original_subject}"
    return {"subject": subject[:200], "body": body}


async def draft_initial(
    row: dict[str, Any], config: dict[str, Any], topic: str
) -> dict[str, Any]:
    """Subject + body for one researcher. Never sends, never guesses a fact."""
    values = values_for(row, config, topic)
    if not values["name"]:
        raise ValueError("a recipient name is required")
    if not values["sender_name"] or not values["sender_email"]:
        raise ValueError("sender name and email are required — set them in Settings")

    if config.get("use_llm"):
        writer = active_writer()
        if writer:
            try:
                draft = await _llm_draft(
                    writer, _messages(_context(row, config, topic), config=config)
                )
                draft = {
                    "subject": fill_placeholders(draft["subject"], values)[:200],
                    "body": fill_placeholders(draft["body"], values),
                }
                return {**draft, "via": "llm", "provider": writer["label"],
                        "model": writer["model"], "error": None}
            except Exception as exc:  # noqa: BLE001 — a dead provider must still yield a draft
                fallback = template_initial(row, config, topic)
                return {**fallback, "via": "template",
                        "error": f"{writer['label']}: {str(exc)[:200]}"}

    return {**template_initial(row, config, topic), "via": "template", "error": None}


async def draft_followup(
    row: dict[str, Any], config: dict[str, Any], topic: str,
    original_subject: str, step: int,
) -> dict[str, Any]:
    values = values_for(row, config, topic)
    if not values["name"]:
        raise ValueError("a recipient name is required")
    if not values["sender_name"] or not values["sender_email"]:
        raise ValueError("sender name and email are required — set them in Settings")

    if config.get("use_llm"):
        writer = active_writer()
        if writer:
            try:
                values["subject"] = original_subject
                values["step"] = str(step)
                ctx = _context(row, config, topic)
                draft = await _llm_draft(
                    writer,
                    _messages(ctx, followup=True, config=config,
                              original_subject=original_subject, step=step),
                )
                draft = {
                    "subject": fill_placeholders(draft["subject"], values)[:200],
                    "body": fill_placeholders(draft["body"], values),
                }
                return {**draft, "via": "llm", "provider": writer["label"],
                        "model": writer["model"], "error": None}
            except Exception as exc:  # noqa: BLE001
                fallback = template_followup(row, config, topic, original_subject, step)
                return {**fallback, "via": "template",
                        "error": f"{writer['label']}: {str(exc)[:200]}"}

    return {
        **template_followup(row, config, topic, original_subject, step),
        "via": "template", "error": None,
    }


REPLY_SYSTEM_PROMPT = """\
You write a short, warm email reply for a journal editor answering a researcher
who replied to an invitation to submit. Follow these rules:
- Thank them for their reply in one sentence.
- Offer the concrete next step: author guidelines, the submission link, or an
  answer about scope/timelines. Never invent a deadline, fee, or decision.
- Keep it under 120 words. Plain text, no markdown.
- Never imply acceptance or a review outcome.
- Sign off exactly as given.
- Return only the subject and body in the same format as other drafts."""


def template_reply(
    row: dict[str, Any], config: dict[str, Any], topic: str, original_subject: str = ""
) -> dict[str, str]:
    values = values_for(row, config, topic)
    journal = values["journal"]
    signature = "\n".join(
        part for part in (
            values["sender_name"],
            ", ".join(p for p in (values["sender_title"], journal) if p),
            values["sender_email"],
        ) if part
    )
    subject = original_subject.strip()
    if subject.lower().startswith("re:"):
        pass
    elif subject:
        subject = f"Re: {subject}"
    else:
        subject = f"Re: Your message to {journal}"
    body = (
        f"Dear {values['name']},\n\n"
        f"Thank you for getting back to me about {journal}.\n\n"
        "I would be glad to send the author guidelines and the submission link, or "
        "answer any question about scope, timelines, or the process. Just tell me "
        "what would help most, and I will follow up right away.\n\n"
        "Kind regards,\n"
        f"{signature}\n"
    )
    return {"subject": subject[:200], "body": body}


async def reply_draft(
    row: dict[str, Any], config: dict[str, Any], topic: str,
    reply_text: str, original_subject: str = "",
) -> dict[str, Any]:
    """Suggested subject + body for answering a reply. Never sends."""
    fallback = template_reply(row, config, topic, original_subject)
    if not config.get("use_llm"):
        return {**fallback, "via": "template", "error": None}
    writer = active_writer()
    if not writer:
        return {**fallback, "via": "template", "error": None}
    ctx = _context(row, config, topic)
    sender_line = ctx["sender_name"]
    if ctx["sender_title"]:
        sender_line += f", {ctx['sender_title']}"
    if ctx["sender_email"]:
        sender_line += f" ({ctx['sender_email']})"
    user = (
        f"Research topic: {ctx['topic']}\n"
        f"Journal: {ctx['journal']}\n"
        f"Sender: {sender_line}\n"
        f"Their reply:\n{(reply_text or '(no text captured)')[:1200]}\n\n"
        f"Original subject: {original_subject or '(none)'}\n\n"
        "Write the reply. First line `Subject: ...`, then a blank line, then the body."
    )
    try:
        draft = await _llm_draft(
            writer,
            [
                {"role": "system", "content": REPLY_SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
        )
        subject = str(draft.get("subject") or fallback["subject"]).strip() or fallback["subject"]
        body = str(draft.get("body") or "").strip()
        if not body:
            raise RuntimeError("empty body from the model")
        return {
            "subject": subject[:200], "body": body + "\n",
            "via": "llm", "provider": writer["label"],
            "model": writer["model"], "error": None,
        }
    except Exception as exc:  # noqa: BLE001 — a dead provider still yields a template reply
        return {**fallback, "via": "template",
                "error": f"{writer['label']}: {str(exc)[:200]}"}


def handoff_note(
    contact: dict[str, Any], reply: dict[str, Any], thread: list[dict[str, Any]]
) -> str:
    """Plain-text summary emailed to the human who takes the conversation over."""
    payload = contact.get("payload") or {}
    lines = [
        f"{contact['name']} replied — this one is yours now.",
        "",
        f"Address:    {contact['email']}",
        f"Institution: {contact.get('institution') or '—'}",
        f"Country:    {contact.get('country') or '—'}",
        f"Topics:     {payload.get('primary_topic') or '—'}",
        f"Papers:     {contact.get('paper_count') or 0}  "
        f"Citations: {contact.get('citation_count') or 0}",
        f"ORCID:      {contact.get('orcid') or '—'}",
        "",
        "Their reply:",
        "-----------",
        (reply.get("body") or reply.get("subject") or "").strip() or "(no body captured)",
        "-----------",
        "",
        "Thread so far:",
    ]
    for message in thread:
        when = message.get("sent_at") or 0
        stamp = time_str(when)
        lines.append(f"  [{stamp}] {message.get('kind', 'message')}: {message.get('subject', '')}")
    lines += [
        "",
        "Open the campaign in Research Scout for the full thread and their record.",
    ]
    return "\n".join(lines)


def time_str(ts: float) -> str:
    import time as _time

    return _time.strftime("%Y-%m-%d %H:%M", _time.localtime(ts or _time.time()))


def strip_quotes(body: str, limit: int = 1200) -> str:
    """Trim the reply to what matters: drop the original we sent, keep theirs."""
    # The same cut the opt-out check uses: it finds "On ... wrote:" even when a
    # client glues the whole reply onto one line (Gmail's API does).
    return cut_quoted(body).strip()[:limit]


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)
