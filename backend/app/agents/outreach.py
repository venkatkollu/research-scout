"""Draft the submission-invitation email for one researcher.

The draft is **never sent** here. This module produces a subject and a body, either
from an OpenAI-compatible chat model (the key the user added in the UI) or, when no
key is configured or the call fails, from a deterministic template. Whether an email
goes out at all stays with the human: the UI only offers copy / open-in-mail-client.

Everything written must be true of the metadata we actually hold — the recipient's
name, affiliation and research area — and the message must read as an invitation to
*consider submitting*, never as acceptance, review or a claim that we read the paper.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..core import http
from ..core.local import active_writer, get_prefs

#: What we can invite them to submit; the UI offers these as a choice.
INVITE_KINDS = ("article", "research paper", "preprint", "review", "conference paper", "book chapter")

_TIMEOUT = 45.0

SYSTEM_PROMPT = (
    "You draft one short, honest invitation email on behalf of a scholarly journal. "
    "Plain text only: no markdown, no placeholders such as [Name], no bullet lists, "
    "no invented facts, no superlatives (innovative, groundbreaking, esteemed, "
    "world-class), no exclamation marks. "
    'Reply with a JSON object with exactly two keys: "subject" and "body".'
)

USER_TEMPLATE = """Write one invitation email.

Recipient: {name}{affiliation}{area}
Their recent work (context only — never quote or characterise a specific finding):
{titles}

The invitation: ask whether they would be willing to submit {invite} to {journal}.
{scope}{url}{sender}

Rules:
- Subject: at most 90 characters, specific, no spam words, no "Dear Editor".
- Body: at most 170 words, greeting "Dear {greeting},", one short paragraph on why we
  are writing (their research area), one short paragraph making the invitation, then
  a polite close.
- Never imply their paper was accepted, selected, reviewed or read by us. This is an
  invitation to submit, and the decision to submit is theirs.
- Sign off with the sender name and email exactly as given.
- The address this goes to is {email}; do not repeat it in the body."""


def _split(value: str, separator: str, limit: int) -> list[str]:
    return [part.strip() for part in (value or "").split(separator) if part.strip()][:limit]


def context(payload: dict[str, Any], prefs: dict[str, str]) -> dict[str, Any]:
    """The facts the draft may use. Missing fields stay missing — never invented."""
    name = str(payload.get("full_name") or "").strip()
    institution = str(payload.get("institution") or "").strip()
    country = str(payload.get("country") or "").strip()
    topics = [str(payload.get("primary_topic") or "").strip()]
    topics += _split(str(payload.get("topics") or ""), ";", 4)
    topics = [topic for topic in dict.fromkeys(topics) if topic]

    journal = str(payload.get("journal_name") or prefs.get("journal_name") or "").strip()
    sender = str(payload.get("sender_name") or prefs.get("sender_name") or "").strip()
    return {
        "name": name,
        "institution": institution,
        "country": country,
        "area": ", ".join(topics[:3]),
        "titles": _split(str(payload.get("paper_titles") or ""), "|", 3),
        "venue": str(payload.get("venue") or "").strip(),
        "email": str(payload.get("email") or "").strip(),
        "invite": (str(payload.get("invite") or "").strip().lower() in INVITE_KINDS
                   and str(payload.get("invite") or "").strip().lower()
                   or "article, research paper or preprint"),
        "journal": journal or "our journal",
        "scope": str(payload.get("journal_scope") or prefs.get("journal_scope") or "").strip(),
        "url": str(payload.get("journal_url") or prefs.get("journal_url") or "").strip(),
        "sender_name": sender,
        "sender_email": str(payload.get("sender_email") or prefs.get("sender_email") or "").strip(),
    }


def template_draft(ctx: dict[str, Any]) -> dict[str, str]:
    """Keyless fallback: a decent, true, editable draft built from the same facts."""
    name = ctx["name"] or "you"
    area = ctx["area"]
    journal = ctx["journal"]
    lines: list[str] = [f"Dear {name},"]
    opening = "Thank you for your work" + (f" on {area}" if area else "")
    opening += f" at {ctx['institution']}." if ctx["institution"] else "."
    lines.append(opening)
    if ctx["titles"]:
        lines.append(
            "We noticed your recent contribution"
            + (f" such as “{ctx['titles'][0]}”" if len(ctx["titles"]) == 1 else "")
            + (" and related work in the same area." if len(ctx["titles"]) > 1 else ".")
        )
    lines.append(
        f"Would you be willing to submit {ctx['invite']} to {journal}"
        + (f" ({ctx['scope']})" if ctx["scope"] else "")
        + "?"
    )
    if ctx["url"]:
        lines.append(f"Submission information: {ctx['url']}")
    lines.append("The decision to submit is entirely yours; we would simply be glad to consider it.")
    lines.append("Kind regards,")
    lines.append(", ".join(part for part in (ctx["sender_name"], ctx["sender_email"]) if part) or "The editorial team")

    subject_source = area.split(",")[0] if area else journal
    subject = f"Invitation to submit to {journal}: {subject_source}"
    return {"subject": subject[:90].rstrip(), "body": "\n\n".join(lines)}


def parse_draft(text: str) -> dict[str, str]:
    """Pull {subject, body} out of a model reply, tolerating fences and chatter."""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    candidate = cleaned
    if not candidate.startswith("{"):
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            candidate = match.group(0)
    try:
        data = json.loads(candidate)
        subject = str(data.get("subject") or "").strip()
        body = str(data.get("body") or "").strip()
        if subject and body:
            return {"subject": subject, "body": body}
    except (ValueError, AttributeError, TypeError):
        pass
    raise ValueError("the model reply did not contain a subject and body")


def _messages(ctx: dict[str, Any]) -> list[dict[str, str]]:
    user = USER_TEMPLATE.format(
        name=ctx["name"] or "the researcher",
        affiliation=(f", {ctx['institution']}" if ctx["institution"] else "")
        + (f", {ctx['country']}" if ctx["country"] else ""),
        area=f"\nResearch area: {ctx['area']}." if ctx["area"] else "",
        titles="\n".join(f"- {title}" for title in ctx["titles"]) or "(none supplied)",
        invite=ctx["invite"],
        journal=ctx["journal"],
        scope=f"\nScope: {ctx['scope']}." if ctx["scope"] else "",
        url=f"\nSubmission page: {ctx['url']}" if ctx["url"] else "",
        sender=(f"\nSign off as {ctx['sender_name']}"
                + (f" ({ctx['sender_email']})" if ctx["sender_email"] else ".")
                if ctx["sender_name"] or ctx["sender_email"] else ""),
        greeting=ctx["name"] or "Colleague",
        email=ctx["email"] or "their address",
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


async def _llm_draft(writer: dict[str, str], ctx: dict[str, Any]) -> dict[str, str]:
    url = f"{writer['base_url']}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if writer["api_key"]:
        headers["Authorization"] = f"Bearer {writer['api_key']}"

    messages = _messages(ctx)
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


async def draft_invite(payload: dict[str, Any]) -> dict[str, Any]:
    """Subject + body for one researcher. Never sends anything, never guesses a fact."""
    prefs = get_prefs()
    ctx = context(payload, prefs)
    if not ctx["name"]:
        raise ValueError("a recipient name is required")

    writer = active_writer()
    result: dict[str, Any]
    if writer:
        try:
            result = {**await _llm_draft(writer, ctx), "via": "llm", "error": None}
            result["provider"] = writer["label"]
            result["model"] = writer["model"]
            return {**result, **_shape(ctx)}
        except Exception as exc:  # noqa: BLE001 — a dead provider must still yield a draft
            fallback = {**template_draft(ctx), "via": "template"}
            fallback["error"] = f"{writer['label']}: {str(exc)[:200]}"
            return {**fallback, **_shape(ctx)}

    fallback = {**template_draft(ctx), "via": "template"}
    fallback["error"] = None
    return {**fallback, **_shape(ctx)}


def _shape(ctx: dict[str, Any]) -> dict[str, Any]:
    """What the UI needs to build the mailto link and show who this is for."""
    return {
        "to": ctx["email"],
        "recipient": ctx["name"],
        "journal": ctx["journal"],
        "invite": ctx["invite"],
    }
