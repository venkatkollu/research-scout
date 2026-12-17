"""Local account: Google login, skip, gmail auto sign-in and account routes."""

from __future__ import annotations

import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet

import app.store as store
from app import account, connectors, oauth
from app.config import settings
from app.core import local


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "account.db"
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


def test_skip_and_sign_in_state(local_file):
    assert account.state() == {"signed_in": False, "skipped": False, "user": None}

    skipped = account.skip()
    assert skipped["skipped"] is True and skipped["signed_in"] is False

    tokens = {
        "email": "reader@example.edu",
        "profile": {"sub": "google-sub-1", "email": "reader@example.edu",
                    "name": "Reader One", "picture": "https://example/pic.png"},
    }
    user = account.sign_in(tokens)
    assert user is not None and user["id"].startswith("usr_")
    assert user["email"] == "reader@example.edu"
    assert user["name"] == "Reader One"
    state = account.state()
    assert state["signed_in"] is True and state["skipped"] is False

    # The same Google subject keeps the same id; replace=False leaves it alone.
    again = account.sign_in({"email": "reader@example.edu",
                             "profile": {"sub": "google-sub-1", "email": "reader@example.edu",
                                         "name": "Reader Renamed"}})
    assert again["id"] == user["id"] and again["name"] == "Reader Renamed"
    blocked = account.sign_in({"email": "other@example.edu",
                               "profile": {"sub": "google-sub-2", "email": "other@example.edu"}},
                              replace=False)
    assert blocked is None
    assert account.state()["user"]["email"] == "reader@example.edu"
    assert account.state()["user"]["id"] == user["id"]

    signed_out = account.sign_out()
    assert signed_out == {"signed_in": False, "skipped": False, "user": None}


async def test_google_login_complete_creates_account(fresh_db, local_file, encryption_key,
                                                     monkeypatch):
    _configure(local_file)
    url = oauth.login_url("google_login", "http://127.0.0.1:8000/api/auth/google_login/callback",
                          "http://localhost:5173")
    state = parse_qs(urlsplit(url).query)["state"][0]

    async def fake_exchange(provider, code, redirect_uri):
        return {
            "access_token": "a", "refresh_token": "r", "expires_at": time.time() + 3600,
            "account": "editor@example.edu",
            "profile": {"sub": "sub-1", "email": "editor@example.edu",
                        "name": "Editor", "picture": ""},
            "scopes": "openid email profile",
        }

    monkeypatch.setattr(oauth, "_exchange_code", fake_exchange)
    result = await oauth.complete("google_login", "code", state)
    assert result["account"] == "editor@example.edu"
    user = account.state()["user"]
    assert user["email"] == "editor@example.edu" and user["name"] == "Editor"


async def test_gmail_connect_signs_in_when_no_account(fresh_db, local_file, encryption_key,
                                                      monkeypatch):
    _configure(local_file)
    url = oauth.login_url("gmail", "http://127.0.0.1:8000/api/auth/gmail/callback",
                          "http://localhost:5173")
    state = parse_qs(urlsplit(url).query)["state"][0]

    async def fake_exchange(provider, code, redirect_uri):
        return {
            "access_token": "a", "refresh_token": "r", "expires_at": time.time() + 3600,
            "account": "sender@example.edu",
            "profile": {"sub": "sub-9", "email": "sender@example.edu", "name": "Sender"},
            "scopes": "gmail.send",
        }

    monkeypatch.setattr(oauth, "_exchange_code", fake_exchange)
    await oauth.complete("gmail", "code", state)
    assert account.is_signed_in() is True
    assert account.state()["user"]["email"] == "sender@example.edu"


async def test_account_routes(fresh_db, local_file, encryption_key):
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        start = await client.get("/api/account")
        assert start.status_code == 200
        assert start.json() == {"signed_in": False, "skipped": False, "user": None}

        skip = await client.post("/api/account/skip")
        assert skip.status_code == 200 and skip.json()["skipped"] is True

        account.sign_in({"email": "a@example.edu",
                         "profile": {"sub": "s", "email": "a@example.edu", "name": "A"}})
        assert (await client.get("/api/account")).json()["signed_in"] is True

        logout = await client.post("/api/account/logout")
        assert logout.status_code == 200
        assert logout.json() == {"signed_in": False, "skipped": False, "user": None}
