"""ORCID public API — keyless, self-published author emails.

ORCID is the one free source that returns an address tied to a persistent person
identifier. The iD on the paper and the iD on the profile are the same person, so
attribution is exact rather than a surname guess. We still drop role mailboxes and
placeholders, and we skip a profile whose name has nothing in common with the name
printed on the paper (bad metadata does happen).

Public API docs: https://info.orcid.org/documentation/api-reference/
Rate limit: 24 req/s for the public API; we stay at 6/s (see core.http.HOST_RATES).
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from ..config import settings
from .emails import extract_emails
from .http import FetchError, fetch
from .names import clean_text, name_slug

ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
BASE = "https://pub.orcid.org/v3.0"


def normalize_orcid(value: str | None) -> str:
    """'https://orcid.org/0000-0002-1825-0097' -> '0000-0002-1825-0097'."""
    if not value:
        return ""
    text = clean_text(value).strip().rsplit("/", 1)[-1]
    text = text.removeprefix("orcid:").strip().upper()
    return text if ORCID_RE.match(text) else ""


def person_name(person: dict[str, Any]) -> str:
    name = person.get("name") or {}
    given = clean_text((name.get("given-names") or {}).get("value"))
    family = clean_text((name.get("family-name") or {}).get("value"))
    credit = clean_text((name.get("credit-name") or {}).get("value"))
    return credit or " ".join(filter(None, [given, family]))


def name_compatible(author_name: str, profile_name: str) -> bool:
    """A cheap sanity check against mis-attached ORCID iDs.

    ORCID already proves identity; this only rejects the case where the profile is
    clearly a different person. Short names (two-letter surnames) cannot be checked,
    so they pass rather than lose a valid address.
    """
    if not profile_name:
        return True
    author_tokens = {t for t in name_slug(author_name).split() if len(t) >= 3}
    profile_tokens = {t for t in name_slug(profile_name).split() if len(t) >= 3}
    if not author_tokens or not profile_tokens:
        return True
    return bool(author_tokens & profile_tokens)


def pick_email(person: dict[str, Any]) -> str:
    """The best public address on an ORCID record: primary first, then verified."""
    entries = (person.get("emails") or {}).get("email") or []
    if isinstance(entries, dict):
        entries = [entries]
    ranked = sorted(
        (entry for entry in entries if isinstance(entry, dict)),
        key=lambda entry: (bool(entry.get("primary")), bool(entry.get("verified"))),
        reverse=True,
    )
    for entry in ranked:
        email = clean_text(entry.get("email")).lower()
        # extract_emails() also rejects role mailboxes and placeholder domains.
        if email and extract_emails(email):
            return email
    return ""


async def fetch_person(orcid: str) -> dict[str, Any] | None:
    oid = normalize_orcid(orcid)
    if not oid:
        return None
    try:
        data, _ = await fetch(
            f"{BASE}/{oid}/person",
            headers={"Accept": "application/json"},
            ttl=settings.cache_ttl_seconds,
            retries=1,
        )
    except (FetchError, ValueError):
        # 404 = no public record; malformed body = blocked/rate-limited response.
        return None
    return data if isinstance(data, dict) else None


async def lookup(orcid: str) -> tuple[str, str]:
    """Return (public email, profile name); either may be empty."""
    person = await fetch_person(orcid)
    if not person:
        return "", ""
    return pick_email(person), person_name(person)


async def lookup_many(
    orcids: list[str], *, limit: int = 300, concurrency: int = 6
) -> dict[str, dict[str, str]]:
    """Look up up to ``limit`` iDs. Returns {orcid: {email, name}} for those with mail."""
    unique = [oid for oid in dict.fromkeys(normalize_orcid(item) for item in orcids) if oid][:limit]
    if not unique:
        return {}

    semaphore = asyncio.Semaphore(concurrency)
    found: dict[str, dict[str, str]] = {}

    async def one(oid: str) -> None:
        async with semaphore:
            email, profile = await lookup(oid)
            if email:
                found[oid] = {"email": email, "name": profile}

    await asyncio.gather(*(one(oid) for oid in unique), return_exceptions=True)
    return found
