"""Connectors: plug the app into the services a campaign already uses.

Like the connectors in a chat assistant, each entry here is one external service
the user connects once (OAuth or a token/webhook) and then uses from anywhere in
the app:

* **Gmail** / **Outlook** — send approved campaign mail and read replies, as an
  alternative to SMTP + IMAP.
* **Google Sheets** — push a search run (researchers, leads, papers, venues) or a
  campaign's contact tracker to a spreadsheet.
* **Google Calendar** — create follow-up and review reminders for a campaign.
* **Slack** / **Webhook** — send campaign summaries and review notices to a chat
  channel or any automation (Zapier, Make, n8n, …).

All credentials live in ``data/local.json`` (mode 0600) beside the mail settings
and the AI writer keys. The API only ever reports whether a secret is stored and
a masked hint — never the value. Nothing here sends mail until a human approved
the message in the UI; connectors only transport it.
"""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import formataddr, parseaddr
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from . import campaigns as campaigns_store
from . import oauth
from .config import settings
from .core import http as core_http
from .core import local, mailer
from .export import (
    LEAD_COLUMNS,
    PAPER_COLUMNS,
    RESEARCHER_COLUMNS,
    VENUE_COLUMNS,
    lead_rows,
)

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/calendar.events",
    "openid",
    "email",
]

MS_AUTH = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
MS_TOKEN = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
MS_SCOPES = ["offline_access", "User.Read", "Mail.Send", "Mail.Read"]

_GOOGLE_FAMILY = {"gmail", "google_drive", "google_sheets", "google_calendar"}
#: Providers whose tokens live encrypted in the database via app/oauth.py.
_OAUTH_DB = {"gmail", "google_drive", "notion"}


class ConnectorError(RuntimeError):
    """A connector failure the API should show verbatim, never a crash."""


#: Registry shown on the Connectors screen. ``kind`` drives the auth flow:
#: ``oauth`` (Google/Microsoft), ``webhook`` (Slack incoming webhook) or
#: ``token`` (a URL/secret pair for a generic automation endpoint).
CONNECTOR_DEFS: list[dict[str, Any]] = [
    {
        "id": "gmail",
        "label": "Gmail",
        "category": "Email",
        "kind": "oauth",
        "provider": "google",
        "description": "Send approved invitations through Gmail and read replies and "
                       "bounces into the campaign, instead of SMTP/IMAP.",
        "actions": ["send_mail", "read_replies"],
        "docs": "https://console.cloud.google.com/apis/credentials",
        "fields": ["client_id", "client_secret"],
    },
    {
        "id": "google_drive",
        "label": "Google Drive",
        "category": "Files",
        "kind": "oauth",
        "provider": "google",
        "description": "Save exports and campaign files to Google Drive with read "
                       "and write access.",
        "actions": ["upload_file"],
        "docs": "https://console.cloud.google.com/apis/credentials",
        "fields": ["client_id", "client_secret"],
    },
    {
        "id": "notion",
        "label": "Notion",
        "category": "Notes",
        "kind": "oauth",
        "provider": "notion",
        "description": "Connect a Notion workspace to keep campaign notes and "
                       "follow-up checklists beside the runs.",
        "actions": ["create_page"],
        "docs": "https://www.notion.so/profile/integrations",
        "fields": ["client_id", "client_secret"],
    },
    {
        "id": "google_sheets",
        "label": "Google Sheets",
        "category": "Tracking",
        "kind": "oauth",
        "provider": "google",
        "description": "Push a search run or a campaign contact tracker to a spreadsheet "
                       "you can filter, share and keep up to date.",
        "actions": ["push_table"],
        "docs": "https://console.cloud.google.com/apis/credentials",
        "fields": ["client_id", "client_secret", "spreadsheet_id", "sheet_name"],
    },
    {
        "id": "google_calendar",
        "label": "Google Calendar",
        "category": "Follow-ups",
        "kind": "oauth",
        "provider": "google",
        "description": "Create all-day follow-up reminders and draft review reminders "
                       "on your calendar for a campaign.",
        "actions": ["create_reminders"],
        "docs": "https://console.cloud.google.com/apis/credentials",
        "fields": ["client_id", "client_secret", "calendar_id"],
    },
    {
        "id": "outlook",
        "label": "Microsoft 365 (Outlook)",
        "category": "Email",
        "kind": "oauth",
        "provider": "microsoft",
        "description": "Send approved invitations through Outlook / Microsoft 365 and "
                       "read replies and bounces into the campaign.",
        "actions": ["send_mail", "read_replies"],
        "docs": "https://portal.azure.com/#blade/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
        "fields": ["client_id", "client_secret"],
    },
    {
        "id": "slack",
        "label": "Slack",
        "category": "Notifications",
        "kind": "webhook",
        "provider": "slack",
        "description": "Post campaign summaries, review requests and reply notices to a "
                       "Slack channel through an incoming webhook.",
        "actions": ["notify"],
        "docs": "https://api.slack.com/messaging/webhooks",
        "fields": ["webhook_url"],
    },
    {
        "id": "webhook",
        "label": "Custom webhook",
        "category": "Automation",
        "kind": "webhook",
        "provider": "webhook",
        "description": "Send campaign events as JSON to any URL — Zapier, Make, n8n, "
                       "Google Apps Script or your own service.",
        "actions": ["notify"],
        "docs": "",
        "fields": ["url", "token"],
    },
]

DEF_BY_ID: dict[str, dict[str, Any]] = {entry["id"]: entry for entry in CONNECTOR_DEFS}

_SECRET_FIELDS = {"client_secret", "webhook_url", "token"}
_FIELD_LABELS: dict[str, str] = {
    "client_id": "OAuth client ID",
    "client_secret": "OAuth client secret",
    "spreadsheet_id": "Spreadsheet ID (blank = create a new sheet)",
    "sheet_name": "Tab name (default: first tab)",
    "calendar_id": "Calendar ID (default: primary)",
    "webhook_url": "Incoming webhook URL",
    "url": "Webhook URL",
    "token": "Bearer token (optional)",
}


# ------------------------------------------------------------------ helpers


def _require(cid: str) -> dict[str, Any]:
    entry = DEF_BY_ID.get(cid)
    if not entry:
        raise ConnectorError(f"unknown connector: {cid}")
    return entry


def _owner(cid: str) -> str:
    """Where the OAuth client + tokens for this connector live."""
    if cid in _GOOGLE_FAMILY:
        return "google"
    return cid


def _all_state() -> dict[str, Any]:
    with local.local_lock:
        data = local.read_local()
    section = data.get("connectors")
    return dict(section) if isinstance(section, dict) else {}


def _section(key: str) -> dict[str, Any]:
    section = _all_state().get(key)
    return dict(section) if isinstance(section, dict) else {}


def _mutate(key: str, changes: dict[str, Any] | None = None,
            remove: tuple[str, ...] = ()) -> None:
    with local.local_lock:
        data = local.read_local()
        connectors = data.get("connectors")
        if not isinstance(connectors, dict):
            connectors = {}
        current = connectors.get(key)
        section = dict(current) if isinstance(current, dict) else {}
        for field in remove:
            section.pop(field, None)
        for field, value in (changes or {}).items():
            section[field] = value
        if section:
            connectors[key] = section
        else:
            connectors.pop(key, None)
        data["connectors"] = connectors
        local.write_local(data)


def _mask(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "…" + value[-1:]
    return f"{value[:3]}…{value[-4:]}"


def _oauth_creds(cid: str) -> tuple[str, str]:
    entry = _require(cid)
    owner = _owner(cid)
    section = _section(owner)
    if owner == "google":
        client_id = str(section.get("client_id") or settings.google_client_id or "").strip()
        client_secret = str(section.get("client_secret") or settings.google_client_secret or "").strip()
    else:
        client_id = str(section.get("client_id") or settings.microsoft_client_id or "").strip()
        client_secret = str(section.get("client_secret") or settings.microsoft_client_secret or "").strip()
    if not client_id or not client_secret:
        raise ConnectorError(
            f"Add the {entry['provider'].title()} OAuth client ID and secret first."
        )
    return client_id, client_secret


def _tokens(cid: str) -> dict[str, Any]:
    if cid in _OAUTH_DB:
        stored = oauth.tokens_for(cid)
        if stored:
            return stored
    owner = _owner(cid)
    tokens = _section(owner).get("tokens")
    if isinstance(tokens, dict) and tokens:
        return dict(tokens)
    if owner == "google" and cid not in _OAUTH_DB:
        # Google Sheets and Calendar can reuse an account connected through the
        # Gmail or Google Drive popup flow.
        for fallback in ("gmail", "google_drive"):
            shared = oauth.tokens_for(fallback)
            if shared:
                return shared
    return {}


def _save_tokens(cid: str, tokens: dict[str, Any]) -> None:
    """Persist refreshed tokens to the encrypted DB row when one exists."""
    if cid in _OAUTH_DB and oauth.is_connected(cid):
        oauth.save_tokens(cid, {
            "access_token": tokens.get("access_token"),
            "refresh_token": tokens.get("refresh_token"),
            "expires_at": tokens.get("expires_at"),
            "account": tokens.get("email") or tokens.get("account") or "",
            "scopes": tokens.get("scopes") or "",
        })
    else:
        _mutate(_owner(cid), {"tokens": tokens})


def _is_connected(cid: str) -> bool:
    entry = _require(cid)
    if entry["kind"] == "oauth":
        return bool(_tokens(cid).get("refresh_token") or _tokens(cid).get("access_token"))
    if cid == "slack":
        return bool(_section("slack").get("webhook_url"))
    if cid == "webhook":
        return bool(_section("webhook").get("url"))
    return False


def _account_label(cid: str) -> str:
    entry = _require(cid)
    if entry["kind"] == "oauth":
        return str(_tokens(cid).get("email") or "")
    if cid == "slack":
        return "Incoming webhook"
    if cid == "webhook":
        return str(_section("webhook").get("url") or "")
    return ""


# ------------------------------------------------------------------ public state


def _callback_path(cid: str) -> str:
    if cid in _OAUTH_DB:
        return f"/api/auth/{cid}/callback"
    return f"/api/connectors/{cid}/callback"


def connector_rows(base_url: str = "") -> list[dict[str, Any]]:
    """Everything the Connectors screen may see — masked secrets only."""
    base = base_url.rstrip("/")
    rows: list[dict[str, Any]] = []
    for entry in CONNECTOR_DEFS:
        cid = entry["id"]
        owner = _owner(cid)
        owner_section = _section(owner)
        own_section = _section(cid) if cid != owner else owner_section
        fields: dict[str, Any] = {}
        secrets_state: dict[str, Any] = {}
        for field in entry["fields"]:
            source = owner_section if field.startswith("client_") else own_section
            value = str(source.get(field) or "")
            if not value and field.startswith("client_"):
                value = str(getattr(settings, f"{'google' if owner == 'google' else 'microsoft'}_{field}", "") or "")
            if field in _SECRET_FIELDS:
                secrets_state[field] = {
                    "set": bool(value),
                    "hint": _mask(value),
                    "label": _FIELD_LABELS.get(field, field),
                }
            else:
                fields[field] = value
        rows.append({
            "id": cid,
            "label": entry["label"],
            "category": entry["category"],
            "kind": entry["kind"],
            "provider": entry["provider"],
            "description": entry["description"],
            "actions": entry["actions"],
            "docs": entry["docs"],
            "connected": _is_connected(cid),
            "account": _account_label(cid),
            "fields": fields,
            "secrets": secrets_state,
            "redirect_uri": (
                f"{base}{_callback_path(cid)}"
                if entry["kind"] == "oauth" and base else ""
            ),
            "auth_flow": "popup" if cid in _OAUTH_DB else "legacy",
            "shared_with": (
                sorted({"google_sheets", "google_calendar"} - {cid})
                if cid in {"google_sheets", "google_calendar"} else []
            ),
        })
    return rows


def transport_state() -> dict[str, Any]:
    """Which transport sending and reading currently resolve to."""
    prefs = local.get_prefs()
    pref = prefs.get("mail_transport") or "auto"
    gmail = _is_connected("gmail")
    outlook = _is_connected("outlook")
    smtp = bool(mailer.smtp_config())
    imap = bool(mailer.imap_config())

    def resolve(options: list[tuple[str, bool]], fallback: str) -> str:
        if pref == "smtp":
            return fallback if dict(options)[fallback] else ""
        if pref in dict(options):
            return pref if dict(options)[pref] else ""
        for name, ok in options:
            if ok:
                return name
        return ""

    send = resolve([("gmail", gmail), ("outlook", outlook), ("smtp", smtp)], "smtp")
    read = resolve([("gmail", gmail), ("outlook", outlook), ("smtp", imap)], "smtp")
    return {
        "pref": pref,
        "send": send,
        "read": read,
        "gmail": gmail,
        "outlook": outlook,
        "smtp": smtp,
        "imap": imap,
    }


def mail_send_ready() -> dict[str, Any]:
    state = transport_state()
    return {"ready": bool(state["send"]), "via": state["send"] or ""}


def mail_read_ready() -> dict[str, Any]:
    state = transport_state()
    return {"ready": bool(state["read"]), "via": state["read"] or ""}


# ------------------------------------------------------------------ config saving


def save_config(cid: str, incoming: dict[str, Any]) -> None:
    entry = _require(cid)
    allowed = set(entry["fields"])
    clean: dict[str, Any] = {}
    for field in allowed:
        if field not in incoming:
            continue
        value = incoming[field]
        text = str(value if value is not None else "").strip()
        if field in _SECRET_FIELDS:
            # Blank means "keep what is stored", never "clear it".
            if not text:
                continue
        clean[field] = text
    owner = _owner(cid)
    own = {k: v for k, v in clean.items() if not k.startswith("client_")}
    creds = {k: v for k, v in clean.items() if k.startswith("client_")}
    if creds:
        _mutate(owner, creds)
    if own:
        _mutate(cid, own)


def disconnect(cid: str) -> None:
    entry = _require(cid)
    if cid in _OAUTH_DB:
        oauth.delete_tokens(cid)
    if cid == "gmail" or cid in ("google_sheets", "google_calendar"):
        # Legacy Google tokens live in one shared local.json section; drop them
        # but keep the client id/secret for an easy reconnect.
        _mutate("google", remove=("tokens",))
        if cid == "gmail":
            _mutate("gmail", remove=("cursor",))
    elif cid == "google_drive":
        _mutate("google_drive", remove=("cursor",))
    elif entry["kind"] == "oauth":
        _mutate(cid, remove=("tokens", "cursor"))
    elif cid == "slack":
        _mutate("slack", remove=("webhook_url",))
    elif cid == "webhook":
        _mutate("webhook", remove=("url", "token"))


# ------------------------------------------------------------------ OAuth


def reset_oauth_config(cid: str) -> None:
    """Clear OAuth app credentials and tokens so the connector can be reconfigured."""
    entry = _require(cid)
    if entry["kind"] != "oauth":
        raise ConnectorError("Reset is only available for OAuth connectors")
    if cid in _OAUTH_DB:
        oauth.delete_tokens(cid)
    if cid in _GOOGLE_FAMILY:
        _mutate("google", remove=("client_id", "client_secret", "tokens"))
        if cid == "gmail":
            _mutate("gmail", remove=("cursor",))
    else:
        _mutate(cid, remove=("client_id", "client_secret", "tokens", "cursor"))


_OAUTH_STATES: dict[str, dict[str, Any]] = {}


def _prune_states() -> None:
    cutoff = time.time() - 900
    for key, value in list(_OAUTH_STATES.items()):
        if value.get("ts", 0) < cutoff:
            _OAUTH_STATES.pop(key, None)


def auth_url(cid: str, redirect_uri: str) -> dict[str, Any]:
    entry = _require(cid)
    if entry["kind"] != "oauth":
        raise ConnectorError(f"{entry['label']} does not use OAuth — save its settings instead.")
    client_id, _ = _oauth_creds(cid)
    _prune_states()
    state = secrets.token_hex(16)
    _OAUTH_STATES[state] = {"cid": cid, "redirect_uri": redirect_uri, "ts": time.time()}
    if entry["provider"] == "google":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        url = f"{GOOGLE_AUTH}?{urlencode(params)}"
    else:
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "response_mode": "query",
            "scope": " ".join(MS_SCOPES),
            "state": state,
        }
        url = f"{MS_AUTH}?{urlencode(params)}"
    return {"url": url, "state": state, "redirect_uri": redirect_uri}


async def complete_oauth(cid: str, code: str, redirect_uri: str = "",
                         state: str = "") -> dict[str, Any]:
    entry = _require(cid)
    if entry["kind"] != "oauth":
        raise ConnectorError(f"{entry['label']} does not use OAuth.")
    info = _OAUTH_STATES.pop(state, None) if state else None
    if info and info.get("cid") == cid and info.get("redirect_uri"):
        redirect_uri = info["redirect_uri"]
    if not redirect_uri:
        raise ConnectorError("Missing redirect URI for the OAuth callback.")
    client_id, client_secret = _oauth_creds(cid)
    if entry["provider"] == "google":
        token_url = GOOGLE_TOKEN
    else:
        token_url = MS_TOKEN
    data = {
        "code": code.strip(),
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    reply = await _post_form(token_url, data)
    refresh = str(reply.get("refresh_token") or "")
    access = str(reply.get("access_token") or "")
    if not access:
        raise ConnectorError("The OAuth provider returned no access token.")
    expires = time.time() + int(reply.get("expires_in") or 3600)
    tokens = {"access_token": access, "refresh_token": refresh, "expires_at": expires}

    if entry["provider"] == "google":
        try:
            info = await _get_json(GOOGLE_USERINFO, access)
            tokens["email"] = str(info.get("email") or "")
        except ConnectorError:
            tokens["email"] = ""
        with local.local_lock:
            data_now = local.read_local()
            connectors = data_now.get("connectors") if isinstance(data_now.get("connectors"), dict) else {}
            section = connectors.get("google") if isinstance(connectors.get("google"), dict) else {}
            section["tokens"] = tokens
            connectors["google"] = section
            data_now["connectors"] = connectors
            local.write_local(data_now)
        _mutate("gmail", remove=("cursor",))
    else:
        try:
            me = await _get_json("https://graph.microsoft.com/v1.0/me?$select=mail,userPrincipalName", access)
            tokens["email"] = str(me.get("mail") or me.get("userPrincipalName") or "")
        except ConnectorError:
            tokens["email"] = ""
        _mutate(cid, {"tokens": tokens})
        _mutate(cid, remove=("cursor",))
    return connector_state(cid)


async def _post_form(url: str, data: dict[str, Any]) -> dict[str, Any]:
    client = core_http.client()
    try:
        response = await client.post(url, data=data, timeout=25.0)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"{type(exc).__name__}: {exc}") from exc
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code >= 400:
        detail = payload.get("error_description") or payload.get("error") or response.text
        raise ConnectorError(f"OAuth failed ({response.status_code}): {str(detail)[:240]}")
    if not isinstance(payload, dict):
        raise ConnectorError("OAuth returned an unexpected reply.")
    return payload


async def _get_json(url: str, token: str, params: dict[str, Any] | None = None,
                    headers: dict[str, str] | None = None) -> dict[str, Any]:
    client = core_http.client()
    merged = {"Authorization": f"Bearer {token}"}
    merged.update(headers or {})
    headers = merged
    try:
        response = await client.get(url, params=params, headers=headers, timeout=25.0)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"{type(exc).__name__}: {exc}") from exc
    return _parse_response(response, "GET", url)


async def _send_json(method: str, url: str, token: str, body: dict[str, Any] | None = None,
                     params: dict[str, Any] | None = None,
                     headers: dict[str, str] | None = None,
                     timeout: float = 25.0) -> dict[str, Any]:
    client = core_http.client()
    merged = {"Authorization": f"Bearer {token}"}
    merged.update(headers or {})
    try:
        response = await client.request(method, url, json=body, params=params,
                                        headers=merged, timeout=timeout)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"{type(exc).__name__}: {exc}") from exc
    return _parse_response(response, method, url)


def _parse_response(response: httpx.Response, method: str, url: str) -> dict[str, Any]:
    if response.status_code >= 400:
        detail = response.text[:300].replace("\n", " ")
        try:
            payload = response.json()
            if isinstance(payload, dict):
                err = payload.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or detail)
                elif err:
                    detail = f"{err}: {payload.get('error_description') or detail}"
        except ValueError:
            pass
        raise ConnectorError(f"{method} {url.split('/')[2]} failed ({response.status_code}): {detail}")
    if not response.content:
        return {}
    try:
        payload = response.json()
    except ValueError:
        return {"raw": response.text}
    return payload if isinstance(payload, dict) else {"items": payload}


async def _access_token(cid: str) -> str:
    tokens = _tokens(cid)
    access = str(tokens.get("access_token") or "")
    expires = float(tokens.get("expires_at") or 0)
    # expires_at == 0 means the provider token does not expire (Notion).
    if access and (expires == 0 or expires > time.time() + 60):
        return access
    if cid in _OAUTH_DB and oauth.is_connected(cid):
        try:
            return await oauth.get_access_token(cid)
        except oauth.OAuthError as exc:
            raise ConnectorError(str(exc)) from exc
    refresh = str(tokens.get("refresh_token") or "")
    if not refresh:
        raise ConnectorError(f"{_require(cid)['label']} is not connected yet.")
    client_id, client_secret = _oauth_creds(cid)
    token_url = GOOGLE_TOKEN if _require(cid)["provider"] == "google" else MS_TOKEN
    reply = await _post_form(token_url, {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    })
    new_access = str(reply.get("access_token") or "")
    if not new_access:
        raise ConnectorError("The OAuth provider returned no access token on refresh.")
    tokens.update({
        "access_token": new_access,
        "expires_at": time.time() + int(reply.get("expires_in") or 3600),
    })
    if reply.get("refresh_token"):
        tokens["refresh_token"] = str(reply["refresh_token"])
    _save_tokens(cid, tokens)
    return new_access


def connector_state(cid: str) -> dict[str, Any]:
    row = next((item for item in connector_rows() if item["id"] == cid), None)
    if not row:
        raise ConnectorError(f"unknown connector: {cid}")
    return row


# ------------------------------------------------------------------ Gmail


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _decode_b64url(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


async def gmail_send(*, to_email: str, to_name: str = "", subject: str, body: str,
                     sender_name: str = "", sender_email: str = "",
                     reply_to: str = "", in_reply_to: str = "",
                     references: str = "", message_id: str = "",
                     list_unsubscribe: str = "") -> str:
    token = await _access_token("gmail")
    account = _tokens("gmail").get("email") or sender_email or ""
    # Gmail only accepts the connected account (or a configured alias) as From.
    from_addr = account or sender_email or "me@localhost"
    message, message_id = mailer._build_message(
        sender_name=sender_name, sender_email=from_addr,
        to_email=to_email, to_name=to_name,
        subject=subject, body=body,
        reply_to=reply_to,
        in_reply_to=in_reply_to, references=references,
        message_id=message_id, list_unsubscribe=list_unsubscribe,
    )
    raw = _b64url(message.as_bytes())
    await _send_json(
        "POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        token, {"raw": raw},
    )
    return message_id


def _gmail_headers(payload: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for header in payload.get("headers") or []:
        name = str(header.get("name") or "").lower()
        if name:
            out[name] = str(header.get("value") or "")
    return out


def _gmail_body(payload: dict[str, Any]) -> str:
    """Plain-text body from a Gmail message payload (walks MIME parts)."""
    plain = ""
    html = ""

    def walk(part: dict[str, Any]) -> None:
        nonlocal plain, html
        mime = str(part.get("mimeType") or "")
        data = (part.get("body") or {}).get("data")
        if data and mime == "text/plain" and not plain:
            try:
                plain = _decode_b64url(str(data)).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001 — a malformed part costs only that part
                pass
        elif data and mime == "text/html" and not html:
            try:
                html = _decode_b64url(str(data)).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
        for child in part.get("parts") or []:
            walk(child)

    walk(payload)
    text = plain or html
    if not plain and html:
        import re

        text = re.sub(r"<[^>]+>", " ", text)
    text = " ".join(text.replace("\r", "").split())
    return text[:1500]


async def gmail_poll(max_new: int = 200) -> list[dict[str, Any]]:
    token = await _access_token("gmail")
    cursor = _section("gmail").get("cursor") or {}
    last_ms = int(cursor.get("last_ms") or 0) if isinstance(cursor, dict) else 0
    query = f"in:inbox after:{last_ms // 1000}" if last_ms else "in:inbox newer_than:2d"
    listing = await _get_json(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages",
        token, params={"q": query, "maxResults": min(max_new, 200)},
    )
    ids = [str(item.get("id")) for item in listing.get("messages") or [] if item.get("id")]
    if not ids:
        return []
    incoming: list[tuple[int, dict[str, Any]]] = []
    newest = last_ms
    for message_id in ids:
        detail = await _get_json(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}",
            token, params={"format": "full"},
        )
        internal = int(detail.get("internalDate") or 0)
        if internal <= last_ms:
            continue
        payload = detail.get("payload") or {}
        headers = _gmail_headers(payload)
        from_name, from_addr = parseaddr(headers.get("from", ""))
        references = headers.get("references", "")
        incoming.append((internal, {
            "uid": internal,
            "message_id": headers.get("message-id", "").strip("<> "),
            "in_reply_to": headers.get("in-reply-to", "").strip("<> "),
            "references": [ref.strip("<>") for ref in references.split() if ref.strip()],
            "from_addr": from_addr.strip().lower(),
            "from_name": from_name.strip(),
            "subject": headers.get("subject", ""),
            "date": internal / 1000.0 if internal else None,
            "auto_submitted": headers.get("auto-submitted", "").lower(),
            "body": _gmail_body(payload),
        }))
        newest = max(newest, internal)
    incoming.sort(key=lambda item: item[0])
    if newest > last_ms:
        _mutate("gmail", {"cursor": {"last_ms": newest}})
    return [item[1] for item in incoming][-max_new:]


# ------------------------------------------------------------------ Outlook


async def outlook_send(*, to_email: str, to_name: str = "", subject: str, body: str,
                       sender_name: str = "", sender_email: str = "",
                       reply_to: str = "", in_reply_to: str = "",
                       references: str = "", message_id: str = "",
                       list_unsubscribe: str = "") -> str:
    token = await _access_token("outlook")
    account = _tokens("outlook").get("email") or ""
    message: dict[str, Any] = {
        "subject": subject,
        "body": {"contentType": "Text", "content": body},
        "toRecipients": [
            {"emailAddress": {"address": to_email, **({"name": to_name} if to_name else {})}}
        ],
    }
    if reply_to:
        message["replyTo"] = [{"emailAddress": {"address": reply_to}}]
    headers = []
    if message_id:
        headers.append({"name": "Message-ID", "value": message_id})
    if list_unsubscribe:
        headers.append({"name": "List-Unsubscribe", "value": list_unsubscribe})
    if headers:
        message["internetMessageHeaders"] = headers
    await _send_json(
        "POST", "https://graph.microsoft.com/v1.0/me/sendMail", token, {"message": message},
    )
    return message_id or mailer.new_message_id(sender_email or account or "research-scout@localhost")


async def gmail_sent_contains(message_id: str) -> bool:
    token = await _access_token("gmail")
    query = f"in:sent rfc822msgid:{message_id.strip('<>')}"
    listing = await _get_json(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages",
        token, params={"q": query, "maxResults": "5"},
    )
    return bool(listing.get("messages"))


async def outlook_sent_contains(message_id: str) -> bool:
    token = await _access_token("outlook")
    encoded = message_id.replace("'", "''")
    payload = await _get_json(
        "https://graph.microsoft.com/v1.0/me/mailFolders/sentitems/messages",
        token,
        params={"$filter": f"internetMessageId eq '{encoded}'", "$select": "id", "$top": "1"},
    )
    return bool(payload.get("value"))


async def check_sent_message(message_id: str) -> bool:
    """Sent-folder lookup used by outbox recovery after a crash."""
    if not message_id:
        return False
    transport = mail_send_ready()
    via = transport.get("via")
    if via == "gmail":
        try:
            return await gmail_sent_contains(message_id)
        except Exception:  # noqa: BLE001 — unknown delivery is handled by the caller
            raise
    if via == "outlook":
        return await outlook_sent_contains(message_id)
    if via == "smtp":
        import asyncio

        return await asyncio.to_thread(mailer.imap_sent_contains, message_id)
    return False


async def outlook_poll(max_new: int = 200) -> list[dict[str, Any]]:
    token = await _access_token("outlook")
    cursor = _section("outlook").get("cursor") or {}
    since = str(cursor.get("since") or "") if isinstance(cursor, dict) else ""
    if not since:
        since = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages"
    params = {
        "$top": str(min(max_new, 200)),
        "$select": "internetMessageId,subject,from,receivedDateTime,body,internetMessageHeaders",
        "$filter": f"receivedDateTime gt {since}",
        "$orderby": "receivedDateTime asc",
    }
    payload = await _get_json(url, token, params=params)
    incoming: list[dict[str, Any]] = []
    newest = since
    for item in payload.get("value") or []:
        received = str(item.get("receivedDateTime") or "")
        if received and received > newest:
            newest = received
        sender = ((item.get("from") or {}).get("emailAddress") or {})
        headers: dict[str, str] = {}
        for header in item.get("internetMessageHeaders") or []:
            headers[str(header.get("name") or "").lower()] = str(header.get("value") or "")
        body = str((item.get("body") or {}).get("content") or "")
        if (item.get("body") or {}).get("contentType") == "html":
            import re

            body = re.sub(r"<[^>]+>", " ", body)
        body = " ".join(body.split())[:1500]
        when: float | None = None
        if received:
            try:
                when = datetime.fromisoformat(received.replace("Z", "+00:00")).timestamp()
            except ValueError:
                when = None
        references = headers.get("references", "")
        incoming.append({
            "uid": int(when or 0),
            "message_id": str(item.get("internetMessageId") or "").strip("<> "),
            "in_reply_to": headers.get("in-reply-to", "").strip("<> "),
            "references": [ref.strip("<>") for ref in references.split() if ref.strip()],
            "from_addr": str(sender.get("address") or "").strip().lower(),
            "from_name": str(sender.get("name") or "").strip(),
            "subject": str(item.get("subject") or ""),
            "date": when,
            "auto_submitted": headers.get("auto-submitted", "").lower(),
            "body": body,
        })
    incoming.sort(key=lambda item: item.get("date") or 0)
    if newest and newest != since:
        _mutate("outlook", {"cursor": {"since": newest}})
    return incoming[-max_new:]


# ------------------------------------------------------------------ mail transport


async def send_mail(**kwargs: Any) -> str:
    """Send through the resolved transport (Gmail, Outlook or SMTP)."""
    kwargs.pop("cfg", None)
    via = mail_send_ready()["via"]
    if via == "gmail":
        try:
            return await gmail_send(**kwargs)
        except ConnectorError as exc:
            raise mailer.MailError(str(exc)) from exc
    if via == "outlook":
        try:
            return await outlook_send(**kwargs)
        except ConnectorError as exc:
            raise mailer.MailError(str(exc)) from exc
    if via == "smtp":
        return await mailer.send_mail(cfg=mailer.smtp_config(), **kwargs)
    raise mailer.MailError(
        "No mail transport is configured — connect Gmail/Outlook in Connectors or add SMTP in Settings."
    )


async def poll_mailbox(max_new: int = 400) -> list[dict[str, Any]]:
    """Read new inbound messages through the resolved transport."""
    via = mail_read_ready()["via"]
    if via == "gmail":
        try:
            return await gmail_poll(max_new)
        except ConnectorError as exc:
            raise mailer.MailError(str(exc)) from exc
    if via == "outlook":
        try:
            return await outlook_poll(max_new)
        except ConnectorError as exc:
            raise mailer.MailError(str(exc)) from exc
    if via == "smtp":
        return await mailer.poll_imap(max_new)
    raise mailer.MailError(
        "No reply reader is configured — connect Gmail/Outlook in Connectors or add IMAP in Settings."
    )


# ------------------------------------------------------------------ Google Sheets


async def _sheets_client(cid: str = "google_sheets") -> tuple[str, str, str]:
    """Return (token, spreadsheet_id, sheet_name) using saved settings."""
    token = await _access_token(cid)
    section = _section("google_sheets")
    return (
        token,
        str(section.get("spreadsheet_id") or "").strip(),
        str(section.get("sheet_name") or "").strip(),
    )


def _sheets_range(sheet_name: str, cell: str = "A1") -> str:
    safe = sheet_name.replace("'", "''")
    return f"'{safe}'!{cell}"


async def sheets_push(title: str, columns: list[str], rows: list[dict[str, Any]],
                      spreadsheet_id: str = "", sheet_name: str = "") -> dict[str, Any]:
    token, saved_id, saved_tab = await _sheets_client()
    spreadsheet_id = (spreadsheet_id or saved_id).strip()
    sheet_name = (sheet_name or saved_tab).strip()
    created = False
    if not spreadsheet_id:
        reply = await _send_json(
            "POST", "https://sheets.googleapis.com/v4/spreadsheets", token,
            {"properties": {"title": title}},
        )
        spreadsheet_id = str(reply.get("spreadsheetId") or "")
        if not spreadsheet_id:
            raise ConnectorError("Google Sheets did not return a spreadsheet id.")
        sheets = reply.get("sheets") or []
        if sheets:
            sheet_name = str((sheets[0].get("properties") or {}).get("title") or "Sheet1")
        else:
            sheet_name = "Sheet1"
        created = True
    else:
        meta = await _get_json(
            f"https://sheets.googleapis.com/v4/spreadsheets/{quote(spreadsheet_id)}",
            token, params={"fields": "properties.title,sheets.properties.title"},
        )
        sheets = meta.get("sheets") or []
        names = [str((sheet.get("properties") or {}).get("title") or "") for sheet in sheets]
        if not sheet_name:
            sheet_name = names[0] if names else "Sheet1"
        elif sheet_name not in names:
            await _send_json(
                "POST", f"https://sheets.googleapis.com/v4/spreadsheets/{quote(spreadsheet_id)}:batchUpdate",
                token, {"requests": [{"addSheet": {"properties": {"title": sheet_name}}}]},
            )

    values = [list(columns)]
    for row in rows:
        values.append([
            "" if row.get(column) is None else (
                "true" if row.get(column) is True else "false" if row.get(column) is False
                else str(row.get(column))
            )
            for column in columns
        ])
    range_ref = quote(_sheets_range(sheet_name, "A1"), safe="")
    await _send_json(
        "POST",
        f"https://sheets.googleapis.com/v4/spreadsheets/{quote(spreadsheet_id)}/values/{range_ref}:clear",
        token, {},
    )
    await _send_json(
        "PUT",
        f"https://sheets.googleapis.com/v4/spreadsheets/{quote(spreadsheet_id)}/values/{range_ref}",
        token,
        {"range": _sheets_range(sheet_name, "A1"), "majorDimension": "ROWS", "values": values},
        params={"valueInputOption": "RAW"},
    )
    return {
        "ok": True,
        "spreadsheet_id": spreadsheet_id,
        "sheet": sheet_name,
        "rows": len(rows),
        "columns": len(columns),
        "created": created,
        "url": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


async def push_job_to_sheets(job_id: str, view: str = "researchers",
                             spreadsheet_id: str = "", sheet_name: str = "",
                             title: str = "") -> dict[str, Any]:
    from .store import get_artifact, get_job

    job = get_job(job_id)
    if not job:
        raise ConnectorError("Search not found")
    artifact = get_artifact(job_id)
    if not artifact:
        raise ConnectorError("That search has no results yet")
    views: dict[str, tuple[list[dict[str, Any]], list[str]]] = {
        "researchers": (artifact["authors"], RESEARCHER_COLUMNS),
        "leads": (lead_rows(artifact["authors"]), LEAD_COLUMNS),
        "papers": (artifact["papers"], PAPER_COLUMNS),
        "venues": (artifact.get("venues") or [], VENUE_COLUMNS),
    }
    rows, columns = views.get(view, views["researchers"])
    sheet_title = title or f"{job['topic']} — {view}"
    result = await sheets_push(sheet_title, columns, rows, spreadsheet_id, sheet_name)
    result["view"] = view
    result["job_id"] = job_id
    return result


async def push_campaign_to_sheets(campaign_id: str, spreadsheet_id: str = "",
                                  sheet_name: str = "") -> dict[str, Any]:
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise ConnectorError("Campaign not found")
    contacts = campaigns_store.all_contacts(campaign_id)
    flags = campaigns_store.review_summary(campaign_id)
    columns = [
        "name", "email", "status", "institution", "country", "country_code", "topic",
        "orcid", "citation_count", "paper_count", "email_source", "followups_sent",
        "last_sent_at", "reply_at", "reply_snippet", "handed_off_to",
        "needs_review", "review_note",
    ]
    rows: list[dict[str, Any]] = []
    for contact in contacts:
        payload = contact.get("payload") or {}
        flag = flags.get(contact["id"]) or {}
        row = {column: contact.get(column, "") for column in columns}
        row["email_source"] = payload.get("email_source", "")
        row["needs_review"] = "yes" if flag.get("needs_review") else "no"
        row["review_note"] = flag.get("note", "")
        rows.append(row)
    result = await sheets_push(
        f"Research Scout — {campaign['name']}", columns, rows, spreadsheet_id, sheet_name
    )
    result["campaign_id"] = campaign_id
    return result


# ------------------------------------------------------------------ Google Calendar


async def calendar_reminders(campaign_id: str) -> dict[str, Any]:
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise ConnectorError("Campaign not found")
    token = await _access_token("google_calendar")
    calendar_id = str(_section("google_calendar").get("calendar_id") or "primary").strip()
    today = date.today()
    items: list[dict[str, Any]] = []

    config = campaign["config"]
    days = [int(day) for day in (config.get("followup_days") or []) if int(day) > 0]
    for contact in campaigns_store.all_contacts(campaign_id):
        if contact["status"] != "sent" or not contact.get("last_sent_at"):
            continue
        step = int(contact["followups_sent"] or 0)
        if step >= len(days):
            continue
        due = datetime.fromtimestamp(
            float(contact["last_sent_at"]) + days[step] * 86400, tz=timezone.utc
        ).date()
        items.append({
            "date": max(due, today).isoformat(),
            "summary": f"Follow-up due: {contact['name']}",
            "description": f"{contact['email']} · {contact.get('institution') or ''}\n"
                           f"Campaign: {campaign['name']} · follow-up #{step + 1}",
        })
    flags = campaigns_store.review_summary(campaign_id)
    for contact in campaigns_store.all_contacts(campaign_id):
        flag = flags.get(contact["id"])
        if not flag or not flag.get("needs_review"):
            continue
        items.append({
            "date": today.isoformat(),
            "summary": f"Review draft: {contact['name']}",
            "description": f"{contact['email']} · {flag.get('note') or 'Needs verification'}\n"
                           f"Campaign: {campaign['name']}",
        })
    items = items[:150]
    created: list[dict[str, Any]] = []
    for item in items:
        reply = await _send_json(
            "POST",
            f"https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id)}/events",
            token,
            {
                "summary": item["summary"][:200],
                "description": item["description"][:2000],
                "start": {"date": item["date"]},
                "end": {"date": (date.fromisoformat(item["date"]) + timedelta(days=1)).isoformat()},
            },
        )
        created.append({"id": reply.get("id"), "link": reply.get("htmlLink"),
                        "summary": item["summary"], "date": item["date"]})
    return {"ok": True, "created": len(created), "calendar_id": calendar_id,
            "items": created, "skipped": 0}


# ------------------------------------------------------------------ Slack / webhook


async def notify(cid: str, text: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    entry = _require(cid)
    if cid == "slack":
        url = str(_section("slack").get("webhook_url") or "")
        if not url:
            raise ConnectorError("Slack is not connected — save the incoming webhook URL first.")
        await _post_raw(url, {"text": text}, {})
        return {"ok": True, "connector": "slack"}
    if cid == "webhook":
        section = _section("webhook")
        url = str(section.get("url") or "")
        if not url:
            raise ConnectorError("The webhook is not configured — save its URL first.")
        token = str(section.get("token") or "")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        body = {"text": text, "event": "research_scout.notify", **(payload or {})}
        await _post_raw(url, body, headers)
        return {"ok": True, "connector": "webhook"}
    raise ConnectorError(f"{entry['label']} does not support notifications.")


async def _post_raw(url: str, body: dict[str, Any], headers: dict[str, str]) -> None:
    client = core_http.client()
    try:
        response = await client.post(url, json=body, headers=headers, timeout=20.0)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"{type(exc).__name__}: {exc}") from exc
    if response.status_code >= 400:
        raise ConnectorError(
            f"Webhook failed ({response.status_code}): {response.text[:240]}"
        )


async def notify_campaign(campaign_id: str, cid: str) -> dict[str, Any]:
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise ConnectorError("Campaign not found")
    stats = campaigns_store.campaign_stats(campaign_id)
    flags = campaigns_store.review_summary(campaign_id)
    review_count = sum(1 for item in flags.values() if item.get("needs_review"))
    text = (
        f"*{campaign['name']}* — {stats['contacts']} contacts · "
        f"{stats['initial_sent']} sent · {stats['replied']} replied · "
        f"{stats['drafts_waiting']} drafts waiting · {stats['approved_waiting']} approved · "
        f"{review_count} marked for review · {stats['due_followups']} follow-ups due"
    )
    result = await notify(cid, text, {
        "event": "campaign.summary",
        "campaign_id": campaign_id,
        "campaign": campaign["name"],
        "stats": {
            "contacts": stats["contacts"],
            "sent": stats["initial_sent"],
            "replied": stats["replied"],
            "drafts_waiting": stats["drafts_waiting"],
            "approved_waiting": stats["approved_waiting"],
            "needs_review": review_count,
            "due_followups": stats["due_followups"],
        },
        "review_items": [
            {"contact_id": contact_id, "note": item.get("note", "")}
            for contact_id, item in flags.items() if item.get("needs_review")
        ],
    })
    campaigns_store.add_campaign_event(
        campaign_id, "connector",
        f"Campaign summary sent to {_require(cid)['label']}",
        data={"connector": cid},
    )
    return result


# ------------------------------------------------------------------ test / health


async def test_connector(cid: str) -> dict[str, Any]:
    entry = _require(cid)
    started = time.monotonic()
    if not _is_connected(cid):
        raise ConnectorError(f"{entry['label']} is not connected yet.")
    if cid == "gmail":
        token = await _access_token("gmail")
        profile = await _get_json(
            "https://gmail.googleapis.com/gmail/v1/users/me/profile", token
        )
        note = f"{profile.get('emailAddress') or 'Gmail'} · {profile.get('messagesTotal', 0)} messages"
    elif cid == "outlook":
        token = await _access_token("outlook")
        me = await _get_json("https://graph.microsoft.com/v1.0/me?$select=mail,userPrincipalName", token)
        note = str(me.get("mail") or me.get("userPrincipalName") or "Outlook")
    elif cid == "google_drive":
        token = await _access_token("google_drive")
        about = await _get_json(
            "https://www.googleapis.com/drive/v3/about", token, params={"fields": "user"}
        )
        email = str((about.get("user") or {}).get("emailAddress") or "Google Drive")
        note = f"{email} · Drive reachable"
    elif cid == "notion":
        token = await _access_token("notion")
        me = await _get_json(
            "https://api.notion.com/v1/users/me", token,
            headers={"Notion-Version": oauth.NOTION_VERSION},
        )
        note = f"{me.get('name') or 'Notion bot'} · workspace reachable"
    elif cid == "google_sheets":
        token = await _access_token("google_sheets")
        await _get_json(
            "https://sheets.googleapis.com/v4/spreadsheets", token, params={"pageSize": "1"}
        )
        note = "Sheets API reachable"
    elif cid == "google_calendar":
        token = await _access_token("google_calendar")
        calendar_id = str(_section("google_calendar").get("calendar_id") or "primary").strip()
        info = await _get_json(
            f"https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id)}", token
        )
        note = str(info.get("summary") or calendar_id)
    elif cid == "slack":
        await notify("slack", "Research Scout connector test — Slack is connected.")
        note = "Test message posted"
    else:
        await notify("webhook", "Research Scout connector test — webhook is connected.",
                     {"event": "test"})
        note = "Test event delivered"
    return {"ok": True, "label": entry["label"], "note": note,
            "ms": int((time.monotonic() - started) * 1000)}
