"""OAuth popup flow: state, Fernet storage, refresh, disconnect and routes."""

from __future__ import annotations

import base64
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet

import app.store as store
from app import connectors, oauth
from app.config import settings
from app.core import local


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "oauth.db"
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
    oauth._STATES.clear()
    yield path
    oauth._STATES.clear()


@pytest.fixture()
def encryption_key(monkeypatch):
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setattr(settings, "token_encryption_key", key)
    return key


def _configure(local_file):
    connectors.save_config("gmail", {"client_id": "google-id", "client_secret": "google-secret"})
    connectors.save_config("notion", {"client_id": "notion-id", "client_secret": "notion-secret"})


def _state_from_url(url: str) -> str:
    return parse_qs(urlsplit(url).query)["state"][0]


# ------------------------------------------------------------------ login URL


def test_login_urls_for_gmail_drive_and_notion(fresh_db, local_file, encryption_key):
    _configure(local_file)

    gmail = oauth.login_url("gmail", "http://127.0.0.1:8000/api/auth/gmail/callback",
                            "http://localhost:5173")
    query = parse_qs(urlsplit(gmail).query)
    assert gmail.startswith(oauth.GOOGLE_AUTH_URL)
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert "gmail.send" in query["scope"][0]
    assert "gmail.readonly" in query["scope"][0]
    assert query["redirect_uri"] == ["http://127.0.0.1:8000/api/auth/gmail/callback"]

    drive = oauth.login_url(
        "google_drive", "http://127.0.0.1:8000/api/auth/google_drive/callback",
        "http://localhost:5173",
    )
    drive_query = parse_qs(urlsplit(drive).query)
    assert "https://www.googleapis.com/auth/drive" in drive_query["scope"][0]
    assert drive_query["access_type"] == ["offline"]
    assert drive_query["prompt"] == ["consent"]

    notion = oauth.login_url("notion", "http://127.0.0.1:8000/api/auth/notion/callback",
                             "http://localhost:5173")
    notion_query = parse_qs(urlsplit(notion).query)
    assert notion.startswith(oauth.NOTION_AUTH_URL)
    assert notion_query["owner"] == ["user"]
    assert notion_query["response_type"] == ["code"]
    assert notion_query["client_id"] == ["notion-id"]


def test_login_requires_client_credentials(fresh_db, local_file, encryption_key):
    with pytest.raises(oauth.OAuthError):
        oauth.login_url("gmail", "http://127.0.0.1:8000/api/auth/gmail/callback")


# ----------------------------------------------------------- state validation


async def test_state_is_single_use_bound_and_expires(fresh_db, local_file, encryption_key,
                                                     monkeypatch):
    _configure(local_file)
    url = oauth.login_url("gmail", "http://127.0.0.1:8000/api/auth/gmail/callback",
                          "http://localhost:5173")
    state = _state_from_url(url)

    async def fake_exchange(provider, code, redirect_uri):
        return {"access_token": "a", "refresh_token": "r", "expires_at": time.time() + 3600,
                "account": "editor@example.edu", "scopes": ""}

    monkeypatch.setattr(oauth, "_exchange_code", fake_exchange)

    with pytest.raises(oauth.OAuthError):
        await oauth.complete("notion", "code", state)
    # The mismatched attempt consumed the state; it cannot be reused.
    with pytest.raises(oauth.OAuthError):
        await oauth.complete("gmail", "code", state)
    with pytest.raises(oauth.OAuthError):
        await oauth.complete("gmail", "code", "not-a-state")

    url = oauth.login_url("gmail", "http://127.0.0.1:8000/api/auth/gmail/callback",
                          "http://localhost:5173")
    stale = _state_from_url(url)
    oauth._STATES[stale]["ts"] = time.time() - oauth.STATE_TTL_SECONDS - 5
    with pytest.raises(oauth.OAuthError):
        await oauth.complete("gmail", "code", stale)


# ------------------------------------------------------- storage and encryption


async def test_complete_encrypts_tokens_at_rest(fresh_db, local_file, encryption_key,
                                                monkeypatch):
    _configure(local_file)
    url = oauth.login_url("gmail", "http://127.0.0.1:8000/api/auth/gmail/callback",
                          "http://localhost:5173")

    async def fake_exchange(provider, code, redirect_uri):
        return {"access_token": "plain-access-token", "refresh_token": "plain-refresh-token",
                "expires_at": time.time() + 3600, "account": "editor@example.edu",
                "scopes": "gmail.send"}

    monkeypatch.setattr(oauth, "_exchange_code", fake_exchange)
    result = await oauth.complete("gmail", "auth-code", _state_from_url(url))
    assert result["provider"] == "gmail"
    assert result["account"] == "editor@example.edu"
    assert result["origin"] == "http://localhost:5173"

    row = store.get_connector_token("gmail")
    assert row is not None
    assert "plain-access-token" not in str(row)
    assert "plain-refresh-token" not in str(row)
    assert oauth.decrypt(row["access_token"]) == "plain-access-token"
    assert oauth.decrypt(row["refresh_token"]) == "plain-refresh-token"
    assert oauth.tokens_for("gmail")["access_token"] == "plain-access-token"

    # Connectors see the DB-backed Gmail connection.
    rows = {item["id"]: item for item in connectors.connector_rows("http://127.0.0.1:8000")}
    assert rows["gmail"]["connected"] is True
    assert rows["gmail"]["account"] == "editor@example.edu"


async def test_notion_complete_and_no_expiry(fresh_db, local_file, encryption_key,
                                             monkeypatch):
    _configure(local_file)
    captured: dict[str, object] = {}

    async def fake_post_json(url, body, headers):
        captured.update(url=url, body=body, headers=headers)
        return {"access_token": "notion-secret-token", "workspace_name": "Lab Workspace"}

    monkeypatch.setattr(oauth, "_post_json", fake_post_json)
    url = oauth.login_url("notion", "http://127.0.0.1:8000/api/auth/notion/callback",
                          "http://localhost:5173")
    result = await oauth.complete("notion", "notion-code", _state_from_url(url))
    assert result["account"] == "Lab Workspace"
    assert captured["url"] == oauth.NOTION_TOKEN_URL
    expected = "Basic " + base64.b64encode(b"notion-id:notion-secret").decode()
    assert captured["headers"]["Authorization"] == expected
    assert captured["body"]["code"] == "notion-code"

    row = store.get_connector_token("notion")
    assert "notion-secret-token" not in str(row)
    assert oauth.tokens_for("notion")["email"] == "Lab Workspace"
    # Non-expiring token needs no refresh.
    assert await oauth.get_access_token("notion") == "notion-secret-token"


# ------------------------------------------------------------------- refresh


async def test_get_access_token_refreshes_expired_token(fresh_db, local_file,
                                                        encryption_key, monkeypatch):
    _configure(local_file)
    oauth.save_tokens("gmail", {
        "access_token": "old-access", "refresh_token": "keep-refresh",
        "expires_at": time.time() - 10, "account": "editor@example.edu",
    })
    calls: list[dict] = []

    async def fake_post_form(url, data):
        calls.append(data)
        assert url == oauth.GOOGLE_TOKEN_URL
        return {"access_token": "new-access", "expires_in": 3600}

    monkeypatch.setattr(oauth, "_post_form", fake_post_form)
    token = await oauth.get_access_token("gmail")
    assert token == "new-access"
    assert calls and calls[0]["grant_type"] == "refresh_token"
    assert calls[0]["refresh_token"] == "keep-refresh"
    row = store.get_connector_token("gmail")
    assert "new-access" not in str(row)
    assert oauth.decrypt(row["access_token"]) == "new-access"
    assert oauth.tokens_for("gmail")["refresh_token"] == "keep-refresh"


# ----------------------------------------------------------------- disconnect


class _FakeResponse:
    def __init__(self, status_code: int = 200):
        self.status_code = status_code
        self.text = ""


class _FakeClient:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def post(self, url, data=None, **kwargs):
        self.calls.append((url, data or {}))
        return _FakeResponse(200)


async def test_disconnect_revokes_google_and_deletes_tokens(fresh_db, local_file,
                                                            encryption_key, monkeypatch):
    _configure(local_file)
    oauth.save_tokens("gmail", {
        "access_token": "a", "refresh_token": "r", "expires_at": time.time() + 3600,
        "account": "editor@example.edu",
    })
    fake = _FakeClient()
    monkeypatch.setattr(oauth.core_http, "client", lambda: fake)

    result = await oauth.disconnect("gmail")
    assert result["ok"] is True
    assert result["revoked"] is True
    assert fake.calls[0][0] == oauth.GOOGLE_REVOKE_URL
    assert fake.calls[0][1]["token"] == "r"
    assert store.get_connector_token("gmail") is None
    assert connectors._is_connected("gmail") is False

    # Notion has no revoke endpoint: disconnect still deletes the stored token.
    oauth.save_tokens("notion", {
        "access_token": "n", "refresh_token": "", "expires_at": 0,
        "account": "Lab Workspace",
    })
    result = await oauth.disconnect("notion")
    assert result["deleted"] is True and result["revoked"] is False
    assert store.get_connector_token("notion") is None


# --------------------------------------------------------------------- routes


async def test_routes_login_callback_coop_and_disconnect(fresh_db, local_file,
                                                         encryption_key, monkeypatch):
    from app.main import app

    _configure(local_file)
    fake = _FakeClient()

    async def fake_exchange(provider, code, redirect_uri):
        return {"access_token": "route-access", "refresh_token": "route-refresh",
                "expires_at": time.time() + 3600, "account": "editor@example.edu",
                "scopes": ""}

    monkeypatch.setattr(oauth.core_http, "client", lambda: fake)
    monkeypatch.setattr(oauth, "_exchange_code", fake_exchange)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        login = await client.get(
            "/api/auth/gmail/login",
            params={"origin": "http://localhost:5173"},
            follow_redirects=False,
        )
        assert login.status_code == 302
        assert login.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
        location = login.headers["location"]
        assert location.startswith(oauth.GOOGLE_AUTH_URL)

        callback = await client.get(
            "/api/auth/gmail/callback",
            params={"code": "auth-code", "state": _state_from_url(location)},
        )
        assert callback.status_code == 200
        assert callback.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
        assert '"type": "OAUTH_SUCCESS"' in callback.text
        assert '"provider": "gmail"' in callback.text
        assert '"http://localhost:5173"' in callback.text
        assert "window.opener.postMessage" in callback.text
        assert "window.close()" in callback.text
        assert store.get_connector_token("gmail") is not None

        # Replaying the same state fails.
        replay = await client.get(
            "/api/auth/gmail/callback",
            params={"code": "auth-code", "state": _state_from_url(location)},
        )
        assert replay.status_code == 400
        assert '"type": "OAUTH_ERROR"' in replay.text

        disconnect = await client.post("/api/auth/gmail/disconnect")
        assert disconnect.status_code == 200
        body = disconnect.json()
        assert body["ok"] is True and body["revoked"] is True
        assert store.get_connector_token("gmail") is None
        assert any(row["id"] == "gmail" and row["connected"] is False
                   for row in body["connectors"])
