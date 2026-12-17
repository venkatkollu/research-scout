"""Signed one-click unsubscribe tokens and List-Unsubscribe header values."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from ..core import local

INBOX = "unsubscribe"


def secret() -> str:
    env = os.environ.get("UNSUBSCRIBE_SECRET", "").strip()
    if env:
        return env
    with local.local_lock:
        data = local.read_local()
        value = str(data.get("unsubscribe_secret") or "")
        if not value:
            value = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
            data["unsubscribe_secret"] = value
            local.write_local(data)
    return value


def token(email: str) -> str:
    normalized = email.strip().lower()
    digest = hmac.new(secret().encode(), normalized.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def verify(email: str, token_value: str) -> bool:
    if not email or not token_value:
        return False
    return hmac.compare_digest(token(email), token_value.strip())


def base_url() -> str:
    return os.environ.get("UNSUBSCRIBE_BASE_URL", "").strip().rstrip("/")


def header_value(email: str, *, sender_email: str = "") -> str:
    """One-click HTTPS link on web; mailto fallback on desktop."""
    base = base_url()
    if base:
        return f"<{base}/api/unsubscribe?email={email}&token={token(email)}>"
    if sender_email:
        return f"<mailto:{sender_email}?subject={INBOX}&body={token(email)}>"
    return ""
