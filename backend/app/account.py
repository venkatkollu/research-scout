"""Local app account created by "Login with Google".

The account is a small profile stored in ``data/local.json`` (mode 0600):
an id, email, display name, avatar URL and timestamps. It is not a server
session: the app stays local and single-user. Signing in is optional — a user
can skip it and search right away. Connecting Gmail (or Google Drive) through
the Google popup flow signs the user in with that Google account if nobody is
signed in yet, so a single Google consent gives both the account and the
connector.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any

from .core import local

_PROFILE_FIELDS = ("id", "email", "name", "picture", "provider", "created_at")


def _account_id(seed: str) -> str:
    return "usr_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


def _account_section(data: dict[str, Any]) -> dict[str, Any] | None:
    account = data.get("account")
    return account if isinstance(account, dict) and account.get("id") else None


def state() -> dict[str, Any]:
    """What the UI needs: signed-in flag, skipped flag and the public profile."""
    data = local.read_local()
    account = _account_section(data)
    user: dict[str, Any] | None = None
    if account:
        user = {field: account.get(field, "") for field in _PROFILE_FIELDS}
    return {
        "signed_in": bool(user),
        "skipped": bool(data.get("account_skipped")),
        "user": user,
    }


def is_signed_in() -> bool:
    return bool(_account_section(local.read_local()))


def sign_in(tokens: dict[str, Any], *, replace: bool = True) -> dict[str, Any] | None:
    """Create or update the local account from Google tokens/profile.

    A local id is created from the Google subject (or email) so the same
    Google account keeps the same id across sign-ins. With ``replace=False``
    an existing account is never overwritten (used by connector popups).
    """
    profile = tokens.get("profile") if isinstance(tokens.get("profile"), dict) else {}
    email = str(profile.get("email") or tokens.get("email") or tokens.get("account") or "").strip()
    if not email:
        return None
    name = str(profile.get("name") or tokens.get("name") or "").strip()
    picture = str(profile.get("picture") or tokens.get("picture") or "").strip()
    subject = str(profile.get("sub") or "").strip()
    with local.local_lock:
        data = local.read_local()
        existing = _account_section(data)
        if existing and not replace:
            return None
        same = bool(existing and str(existing.get("email") or "").lower() == email.lower())
        account_id = (
            str(existing.get("id"))
            if same
            else _account_id(subject or email.lower())
        )
        data["account"] = {
            "id": account_id,
            "email": email,
            "name": name,
            "picture": picture,
            "provider": "google",
            "created_at": (existing or {}).get("created_at") or time.time(),
            "last_login_at": time.time(),
        }
        data["account_skipped"] = False
        local.write_local(data)
    return state()["user"]


def skip() -> dict[str, Any]:
    """Continue without an account. The choice is remembered locally."""
    with local.local_lock:
        data = local.read_local()
        data["account_skipped"] = True
        local.write_local(data)
    return state()


def sign_out() -> dict[str, Any]:
    """Forget the account and show the login screen again on next start."""
    with local.local_lock:
        data = local.read_local()
        data.pop("account", None)
        data["account_skipped"] = False
        local.write_local(data)
    return state()
