"""Deterministic relevance score for a contact (0..1) with stored components.

Components: topic similarity (token overlap), recency, authorship position and email
confidence. An LLM is not required; the score is reproducible.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "into", "their", "about",
    "research", "study", "studies", "using", "based", "new", "via", "are", "was",
}

WEIGHTS = {
    "topic_similarity": 0.50,
    "recency": 0.20,
    "authorship_position": 0.20,
    "email_confidence": 0.10,
}

EMAIL_SOURCE_CONFIDENCE = {
    "orcid": 1.0,
    "pmc": 0.95,
    "affiliation": 0.90,
    "arxiv": 0.88,
    "pdf": 0.85,
    "web": 0.55,
}


def _tokens(text: Any) -> set[str]:
    return {
        token for token in _TOKEN_RE.findall(str(text or "").lower())
        if token not in _STOP and not token.isdigit()
    }


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def topic_similarity(topic: str, contact: dict[str, Any]) -> float:
    wanted = _tokens(topic)
    if not wanted:
        return 0.0
    text_parts: list[Any] = [
        contact.get("primary_topic"), contact.get("topics"), contact.get("topic"),
        contact.get("paper_titles"), contact.get("papers"), contact.get("payload", {}).get("topics")
        if isinstance(contact.get("payload"), dict) else None,
    ]
    payload = contact.get("payload") if isinstance(contact.get("payload"), dict) else {}
    text_parts += [payload.get("primary_topic"), payload.get("topics"), payload.get("paper_titles"),
                   payload.get("papers"), payload.get("topic")]
    have: set[str] = set()
    for part in text_parts:
        if isinstance(part, list):
            for item in part:
                have |= _tokens(item)
        else:
            have |= _tokens(part)
    if not have:
        return 0.0
    overlap = wanted & have
    return round(len(overlap) / len(wanted), 4)


def recency_score(contact: dict[str, Any], now_year: int | None = None) -> float:
    now_year = now_year or _dt.datetime.now(_dt.timezone.utc).year
    payload = contact.get("payload") if isinstance(contact.get("payload"), dict) else {}
    year = payload.get("last_year") or contact.get("last_year")
    if not year:
        return 0.5  # unknown is neutral, never inflated
    try:
        age = max(0, now_year - int(year))
    except (TypeError, ValueError):
        return 0.5
    if age <= 2:
        return 1.0
    if age >= 12:
        return 0.0
    return round(1.0 - (age - 2) / 10.0, 4)


def authorship_position_score(contact: dict[str, Any]) -> float:
    payload = contact.get("payload") if isinstance(contact.get("payload"), dict) else {}
    source = payload or contact
    papers = int(source.get("paper_count") or contact.get("paper_count") or 0)
    if papers <= 0:
        return 0.5
    strong = 0
    for key in ("first_author_papers", "last_author_papers", "corresponding_papers"):
        try:
            strong += int(source.get(key) or 0)
        except (TypeError, ValueError):
            pass
    if strong <= 0:
        return 0.5
    return round(min(1.0, strong / papers), 4)


def email_confidence(contact: dict[str, Any], checks: dict[str, Any] | None = None) -> float:
    payload = contact.get("payload") if isinstance(contact.get("payload"), dict) else {}
    source = str(payload.get("email_source") or contact.get("email_source") or "").lower()
    base = EMAIL_SOURCE_CONFIDENCE.get(source, 0.6)
    checks = checks if checks is not None else (contact.get("email_checks") or {})
    if isinstance(checks, dict):
        if checks.get("syntax") is False:
            base = 0.0
        if "mx" in checks:
            mx = checks.get("mx")
            if mx is False:
                base *= 0.25
            elif mx is None:
                base *= 0.9  # unknown MX is a small discount, not a rejection
    return round(base, 4)


def score_contact(
    contact: dict[str, Any], topic: str, *, now_year: int | None = None,
    checks: dict[str, Any] | None = None,
) -> dict[str, Any]:
    components = {
        "topic_similarity": topic_similarity(topic, contact),
        "recency": recency_score(contact, now_year=now_year),
        "authorship_position": authorship_position_score(contact),
        "email_confidence": email_confidence(contact, checks=checks),
    }
    total = sum(WEIGHTS[key] * components[key] for key in WEIGHTS)
    return {"score": round(min(1.0, max(0.0, total)), 4), "components": components}


def passes_threshold(score: float, threshold: float = 0.80) -> bool:
    return float(score) >= float(threshold)
