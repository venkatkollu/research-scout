"""OAuth 2.0 popup flow for Gmail, Google Drive and Notion.

The popup opens ``/api/auth/{provider}/login``. That route creates a one-time
CSRF ``state`` token and redirects to the provider. The provider redirects back
to ``/api/auth/{provider}/callback``, which:

1. validates and consumes ``state`` (single use, 10 minute TTL, bound to the
   provider, redirect URI and opener origin),
2. exchanges the authorization code for an access token and a refresh token,
3. encrypts both tokens with ``cryptography.fernet`` and stores the ciphertext
   in the ``connector_tokens`` table,
4. returns a tiny HTML page that posts ``{type: "OAUTH_SUCCESS", provider}`` to
   the opener window and closes itself.

``get_access_token`` refreshes an expired access token automatically with the
stored refresh token. ``disconnect`` revokes the token at the provider when it
offers a revocation endpoint (Google does, Notion does not) and deletes the
stored row.

The encryption key comes from ``TOKEN_ENCRYPTION_KEY`` in ``.env``. When it is
not set (for example in a packaged desktop build), a key is generated once and
kept in ``data/local.json`` (mode 0600).
"""

from __future__ import annotations

import base64
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken

from . import account, store
from .config import settings
from .core import http as core_http
from .core import local

DEFAULT_USER = "local"
STATE_TTL_SECONDS = 600

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

NOTION_AUTH_URL = "https://api.notion.com/v1/oauth/authorize"
NOTION_TOKEN_URL = "https://api.notion.com/v1/oauth/token"
NOTION_VERSION = "2022-06-28"

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
    "openid",
    "email",
]
DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "openid",
    "email",
]
LOGIN_SCOPES = ["openid", "email", "profile"]

#: Providers with the popup OAuth flow. ``provider`` picks the protocol.
PROVIDERS: dict[str, dict[str, Any]] = {
    "google_login": {
        "label": "Google",
        "provider": "google",
        "scopes": LOGIN_SCOPES,
        "auth_url": GOOGLE_AUTH_URL,
    },
    "gmail": {
        "label": "Gmail",
        "provider": "google",
        "scopes": GMAIL_SCOPES,
        "auth_url": GOOGLE_AUTH_URL,
    },
    "google_drive": {
        "label": "Google Drive",
        "provider": "google",
        "scopes": DRIVE_SCOPES,
        "auth_url": GOOGLE_AUTH_URL,
    },
    "notion": {
        "label": "Notion",
        "provider": "notion",
        "scopes": [],
        "auth_url": NOTION_AUTH_URL,
    },
}


class OAuthError(RuntimeError):
    """An OAuth failure the API or popup can show verbatim."""


def provider_def(provider: str) -> dict[str, Any]:
    entry = PROVIDERS.get(provider)
    if not entry:
        raise OAuthError(f"Unknown OAuth provider: {provider}")
    return entry


# --------------------------------------------------------------- credentials


def credentials(provider: str) -> tuple[str, str]:
    """OAuth client id/secret from Settings → Connectors, else from .env."""
    entry = provider_def(provider)
    with local.local_lock:
        data = local.read_local()
    connectors = data.get("connectors") if isinstance(data.get("connectors"), dict) else {}
    owner = "google" if entry["provider"] == "google" else provider
    section = connectors.get(owner) if isinstance(connectors.get(owner), dict) else {}
    if entry["provider"] == "google":
        client_id = str(section.get("client_id") or settings.google_client_id or "").strip()
        client_secret = str(section.get("client_secret") or settings.google_client_secret or "").strip()
    else:
        client_id = str(section.get("client_id") or settings.notion_client_id or "").strip()
        client_secret = str(section.get("client_secret") or settings.notion_client_secret or "").strip()
    if not client_id or not client_secret:
        raise OAuthError(
            f"Add the {entry['label']} OAuth client ID and secret first "
            "(Settings → Connectors → Setup, or .env)."
        )
    return client_id, client_secret


# ----------------------------------------------------------------- encryption


def _fernet() -> Fernet:
    key = (settings.token_encryption_key or "").strip()
    if not key:
        with local.local_lock:
            data = local.read_local()
            key = str(data.get("oauth_encryption_key") or "").strip()
            if not key:
                key = Fernet.generate_key().decode("ascii")
                data["oauth_encryption_key"] = key
                local.write_local(data)
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise OAuthError(
            "TOKEN_ENCRYPTION_KEY is not a valid Fernet key. "
            "Generate one with cryptography.fernet.Fernet.generate_key()."
        ) from exc


def encrypt(value: str) -> str:
    if not value:
        return ""
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(value: str) -> str:
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise OAuthError(
            "Stored connector token cannot be decrypted. Check TOKEN_ENCRYPTION_KEY."
        ) from exc


# ---------------------------------------------------------------- state tokens

_STATES: dict[str, dict[str, Any]] = {}
_states_lock = threading.Lock()


def _prune_states() -> None:
    cutoff = time.time() - STATE_TTL_SECONDS
    with _states_lock:
        for key in [k for k, value in _STATES.items() if value.get("ts", 0) < cutoff]:
            _STATES.pop(key, None)


def create_state(provider: str, redirect_uri: str, origin: str,
                 user_key: str = DEFAULT_USER) -> str:
    provider_def(provider)
    _prune_states()
    state = secrets.token_urlsafe(32)
    with _states_lock:
        _STATES[state] = {
            "provider": provider,
            "redirect_uri": redirect_uri,
            "origin": origin,
            "user_key": user_key,
            "ts": time.time(),
        }
    return state


def consume_state(state: str, provider: str) -> dict[str, Any]:
    """Validate and consume a state token. Each token works exactly once."""
    _prune_states()
    with _states_lock:
        info = _STATES.pop(state, None) if state else None
    if not info:
        raise OAuthError("Invalid or expired sign-in request. Close the popup and try again.")
    if info.get("provider") != provider:
        raise OAuthError("Sign-in state does not match this provider.")
    return info


def peek_origin(state: str, provider: str) -> str:
    """Origin saved with a pending state, without consuming it (for error pages)."""
    with _states_lock:
        info = _STATES.get(state) if state else None
    if info and info.get("provider") == provider:
        return str(info.get("origin") or "")
    return ""


# ---------------------------------------------------------------- login URL


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def login_url(provider: str, redirect_uri: str, origin: str = "",
              user_key: str = DEFAULT_USER) -> str:
    entry = provider_def(provider)
    client_id, _ = credentials(provider)
    state = create_state(provider, redirect_uri, origin or _origin_of(redirect_uri), user_key)
    if entry["provider"] == "google":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(entry["scopes"]),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    else:
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "owner": "user",
            "state": state,
        }
        if entry["scopes"]:
            params["scope"] = " ".join(entry["scopes"])
    return f"{entry['auth_url']}?{urlencode(params)}"


# ------------------------------------------------------------- token exchange


async def _post_form(url: str, data: dict[str, str]) -> dict[str, Any]:
    client = core_http.client()
    try:
        response = await client.post(url, data=data, timeout=25.0)
    except httpx.HTTPError as exc:
        raise OAuthError(f"{type(exc).__name__}: {exc}") from exc
    return _json_or_error(response, "OAuth token request")


async def _post_json(url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    client = core_http.client()
    try:
        response = await client.post(url, json=body, headers=headers, timeout=25.0)
    except httpx.HTTPError as exc:
        raise OAuthError(f"{type(exc).__name__}: {exc}") from exc
    return _json_or_error(response, "OAuth token request")


def _json_or_error(response: httpx.Response, label: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code >= 400:
        detail = ""
        if isinstance(payload, dict):
            detail = str(
                payload.get("error_description")
                or payload.get("error")
                or payload.get("message")
                or ""
            )
        raise OAuthError(
            f"{label} failed ({response.status_code}): "
            f"{(detail or response.text)[:240]}"
        )
    if not isinstance(payload, dict):
        raise OAuthError(f"{label} returned an unexpected reply.")
    return payload


async def _google_profile(access_token: str) -> dict[str, Any]:
    client = core_http.client()
    try:
        response = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )
        if response.status_code >= 400:
            return {}
        payload = response.json()
        return payload if isinstance(payload, dict) else {}
    except (httpx.HTTPError, ValueError):
        return {}


async def _google_account(access_token: str) -> str:
    return str((await _google_profile(access_token)).get("email") or "")


async def _exchange_code(provider: str, code: str, redirect_uri: str) -> dict[str, Any]:
    entry = provider_def(provider)
    client_id, client_secret = credentials(provider)
    if entry["provider"] == "google":
        reply = await _post_form(GOOGLE_TOKEN_URL, {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        })
        access = str(reply.get("access_token") or "")
        if not access:
            raise OAuthError("Google returned no access token.")
        profile = await _google_profile(access)
        return {
            "access_token": access,
            "refresh_token": str(reply.get("refresh_token") or ""),
            "expires_at": time.time() + int(reply.get("expires_in") or 3600),
            "account": str(profile.get("email") or ""),
            "profile": profile,
            "scopes": str(reply.get("scope") or " ".join(entry["scopes"])),
        }
    # Notion: HTTP Basic auth, JSON body. No refresh token and no expiry.
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
    reply = await _post_json(
        NOTION_TOKEN_URL,
        {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri},
        {
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/json",
            "Notion-Version": NOTION_VERSION,
        },
    )
    access = str(reply.get("access_token") or "")
    if not access:
        raise OAuthError("Notion returned no access token.")
    workspace = str(reply.get("workspace_name") or "")
    return {
        "access_token": access,
        "refresh_token": str(reply.get("refresh_token") or ""),
        "expires_at": 0.0,
        "account": workspace,
        "scopes": "",
    }


# --------------------------------------------------------------- token store


def save_tokens(provider: str, tokens: dict[str, Any],
                user_key: str = DEFAULT_USER) -> None:
    """Encrypt and store tokens. A blank refresh token keeps the stored one."""
    provider_def(provider)
    refresh = str(tokens.get("refresh_token") or "")
    if not refresh:
        existing = store.get_connector_token(provider, user_key)
        if existing:
            refresh = decrypt(str(existing.get("refresh_token") or ""))
    account = str(tokens.get("account") or tokens.get("email") or "")
    store.save_connector_token(
        provider=provider,
        user_key=user_key,
        access_token=encrypt(str(tokens.get("access_token") or "")),
        refresh_token=encrypt(refresh),
        expires_at=float(tokens.get("expires_at") or 0),
        account=account,
        scopes=str(tokens.get("scopes") or ""),
    )


def tokens_for(provider: str, user_key: str = DEFAULT_USER) -> dict[str, Any]:
    """Decrypted tokens for the connectors module. Empty when not connected."""
    row = store.get_connector_token(provider, user_key)
    if not row:
        return {}
    return {
        "access_token": decrypt(str(row.get("access_token") or "")),
        "refresh_token": decrypt(str(row.get("refresh_token") or "")),
        "expires_at": float(row.get("expires_at") or 0),
        "email": str(row.get("account") or ""),
        "account": str(row.get("account") or ""),
        "scopes": str(row.get("scopes") or ""),
    }


def is_connected(provider: str, user_key: str = DEFAULT_USER) -> bool:
    row = store.get_connector_token(provider, user_key)
    return bool(row and (row.get("access_token") or row.get("refresh_token")))


def delete_tokens(provider: str, user_key: str = DEFAULT_USER) -> bool:
    return store.delete_connector_token(provider, user_key)


async def complete(provider: str, code: str, state: str) -> dict[str, Any]:
    """Finish the callback: validate state, exchange code, store encrypted tokens."""
    info = consume_state(state, provider)
    if not (code or "").strip():
        raise OAuthError("Missing authorization code.")
    tokens = await _exchange_code(provider, code.strip(), str(info["redirect_uri"]))
    user_key = str(info.get("user_key") or DEFAULT_USER)
    save_tokens(provider, tokens, user_key=user_key)
    # Google sign-in creates the local account. Connecting a Google connector
    # (Gmail, Drive) also signs the user in when nobody is signed in yet.
    if provider == "google_login":
        account.sign_in(tokens, replace=True)
    elif provider in ("gmail", "google_drive"):
        account.sign_in(tokens, replace=False)
    return {
        "provider": provider,
        "account": tokens.get("account", ""),
        "origin": str(info.get("origin") or ""),
        "user": account.state()["user"],
    }


async def refresh_tokens(provider: str, user_key: str = DEFAULT_USER) -> dict[str, Any]:
    """Refresh an expired access token with the stored refresh token."""
    entry = provider_def(provider)
    row = store.get_connector_token(provider, user_key)
    if not row:
        raise OAuthError(f"{entry['label']} is not connected.")
    refresh = decrypt(str(row.get("refresh_token") or ""))
    if not refresh:
        raise OAuthError(f"{entry['label']} has no refresh token. Reconnect it.")
    if entry["provider"] != "google":
        raise OAuthError(f"{entry['label']} tokens do not expire and cannot be refreshed.")
    client_id, client_secret = credentials(provider)
    reply = await _post_form(GOOGLE_TOKEN_URL, {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    })
    access = str(reply.get("access_token") or "")
    if not access:
        raise OAuthError("Google returned no access token on refresh.")
    tokens = {
        "access_token": access,
        "refresh_token": str(reply.get("refresh_token") or refresh),
        "expires_at": time.time() + int(reply.get("expires_in") or 3600),
        "account": str(row.get("account") or ""),
        "scopes": str(row.get("scopes") or ""),
    }
    save_tokens(provider, tokens, user_key=user_key)
    return tokens_for(provider, user_key)


async def get_access_token(provider: str, user_key: str = DEFAULT_USER) -> str:
    """Return a valid access token, refreshing it automatically when expired."""
    entry = provider_def(provider)
    row = store.get_connector_token(provider, user_key)
    if not row:
        raise OAuthError(f"{entry['label']} is not connected.")
    access = decrypt(str(row.get("access_token") or ""))
    expires = float(row.get("expires_at") or 0)
    if access and (expires == 0 or expires > time.time() + 60):
        return access
    tokens = await refresh_tokens(provider, user_key)
    fresh = str(tokens.get("access_token") or "")
    if not fresh:
        raise OAuthError(f"{entry['label']} has no valid access token.")
    return fresh


async def disconnect(provider: str, user_key: str = DEFAULT_USER) -> dict[str, Any]:
    """Revoke the provider token when supported, then delete stored tokens."""
    entry = provider_def(provider)
    row = store.get_connector_token(provider, user_key)
    revoked = False
    if row and entry["provider"] == "google":
        token = decrypt(str(row.get("refresh_token") or "")) or decrypt(
            str(row.get("access_token") or "")
        )
        if token:
            try:
                client = core_http.client()
                response = await client.post(
                    GOOGLE_REVOKE_URL, data={"token": token}, timeout=20.0
                )
                revoked = response.status_code < 400
            except httpx.HTTPError:
                revoked = False
    # Notion has no public token revocation endpoint. Deleting the stored token
    # disconnects the workspace; the user can remove the integration in Notion.
    deleted = delete_tokens(provider, user_key)
    return {
        "ok": True,
        "provider": provider,
        "revoked": revoked,
        "deleted": bool(deleted),
        "connected": False,
    }
