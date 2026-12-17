"""Email quality checks: syntax, MX record and source age. No SMTP mailbox probing."""

from __future__ import annotations

import datetime as _dt
import re
import time
from functools import lru_cache
from typing import Any, Callable

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


def validate_syntax(email: str) -> bool:
    email = (email or "").strip()
    if not email or len(email) > 254 or ".." in email:
        return False
    return bool(_EMAIL_RE.match(email))


def _default_mx_lookup(domain: str) -> list[str]:
    try:
        import dns.resolver  # optional dependency

        answers = dns.resolver.resolve(domain, "MX", lifetime=4.0)
        return sorted(str(r.exchange).rstrip(".") for r in answers)
    except Exception:  # noqa: BLE001 — DNS failure is unknown, not a hard reject
        return []


@lru_cache(maxsize=2048)
def _mx_cached(domain: str, ts_bucket: int) -> tuple[bool | None, tuple[str, ...]]:
    records = _default_mx_lookup(domain)
    if records:
        return True, tuple(records)
    return None, ()


def check_mx(
    email: str, *, resolver: Callable[[str], list[str]] | None = None,
) -> tuple[bool | None, list[str]]:
    """True when MX records exist, None when DNS could not be checked, False otherwise."""
    if "@" not in (email or ""):
        return False, []
    domain = email.rsplit("@", 1)[1].lower().strip()
    if not domain:
        return False, []
    if resolver is not None:
        try:
            records = resolver(domain)
        except Exception:  # noqa: BLE001
            return None, []
        return (True, list(records)) if records else (False, [])
    ok, records = _mx_cached(domain, int(time.time() // 86400))
    return ok, list(records)


def source_age_days(contact: dict[str, Any], *, now: float | None = None) -> int | None:
    now = time.time() if now is None else now
    payload = contact.get("payload") if isinstance(contact.get("payload"), dict) else {}
    raw = contact.get("email_source_updated_at") or payload.get("email_found_at") or payload.get("last_updated")
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return max(0, int((now - float(raw)) / 86400))
    text = str(raw).strip()
    if not text:
        return None
    try:
        when = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        return max(0, int((now - when.timestamp()) / 86400))
    except ValueError:
        return None


def check_email(
    contact: dict[str, Any],
    *,
    resolver: Callable[[str], list[str]] | None = None,
    now: float | None = None,
    stale_days: int = 5 * 365,
) -> dict[str, Any]:
    """Return component checks. ``ok`` is False only for hard evidence of a bad address."""
    email = str(contact.get("email") or "").strip().lower()
    syntax = validate_syntax(email)
    mx, records = check_mx(email, resolver=resolver) if syntax else (False, [])
    age = source_age_days(contact, now=now)
    reasons: list[str] = []
    if not syntax:
        reasons.append("invalid syntax")
    if mx is False:
        reasons.append("domain has no MX record")
    if age is not None and age > stale_days:
        reasons.append(f"email source is older than {stale_days} days")
    return {
        "ok": syntax and mx is not False,
        "syntax": syntax,
        "mx": mx,
        "mx_records": records[:5],
        "source_age_days": age,
        "checked_at": time.time() if now is None else now,
        "reasons": reasons,
    }
