"""Draft verification: every factual claim must map to stored evidence.

Rules:
* an opt-out line must be present;
* never state or imply that a paper was accepted or reviewed;
* quoted titles and numeric claims must match evidence values;
* years must appear in the evidence (or be the current year).

Unsupported claims block the draft (``ok=False``) for human review.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

_OPT_OUT_MARKERS = (
    "unsubscribe", "opt out", "opt-out", "prefer not to receive",
    "do not receive further", "stop receiving", "no further messages",
)
_BANNED = (
    re.compile(r"\b(?:was|has been|is|are)\s+(?:accepted|peer[- ]reviewed|reviewed and accepted)\b", re.I),
    re.compile(r"\b(?:we|i)\s+(?:have\s+)?(?:accepted|reviewed|approved)\s+your\b", re.I),
    re.compile(r"\bguarantee(?:d|s)?\s+(?:acceptance|publication|review)\b", re.I),
    re.compile(r"\bwill\s+be\s+(?:published|accepted)\b", re.I),
)
_QUOTED = re.compile(r"[\"“”]([^\"“”]{3,200})[\"“”]")
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_CITATION_CLAIM = re.compile(r"\b(\d[\d,]*)\s+(?:citations?|times cited)\b", re.I)
_CITED_TIMES = re.compile(r"\bcited\s+(\d[\d,]*)\s+times\b", re.I)


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _evidence_strings(evidence: Any) -> list[str]:
    out: list[str] = []

    def walk(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                walk(item)
        elif isinstance(value, (str, int, float)):
            text = _norm(value)
            if text:
                out.append(text)

    walk(evidence)
    return out


def _numbers(evidence: Any) -> set[int]:
    found: set[int] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("citation_count", "citations", "paper_count", "first_year", "last_year", "year"):
                    try:
                        found.add(int(item))
                    except (TypeError, ValueError):
                        pass
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            found.add(int(value))

    walk(evidence)
    return found


def verify_draft(
    subject: str, body: str, evidence: dict[str, Any], *,
    now_year: int | None = None,
) -> dict[str, Any]:
    """Check one draft against the stored evidence. Never raises."""
    text = f"{subject or ''}\n{body or ''}"
    lowered = text.lower()
    issues: list[str] = []
    claims: list[dict[str, Any]] = []

    if not any(marker in lowered for marker in _OPT_OUT_MARKERS):
        issues.append("missing_opt_out_line")

    for pattern in _BANNED:
        match = pattern.search(text)
        if match:
            issues.append(f"banned_claim: {match.group(0)!r}")

    evidence_text = " \n ".join(_evidence_strings(evidence))
    for quoted in _QUOTED.findall(text):
        candidate = _norm(quoted)
        if candidate and candidate not in evidence_text:
            # Allow common template wording (e.g. quoted "unsubscribe" instructions).
            if candidate in ("unsubscribe", "opt out", "opt-out"):
                continue
            issues.append(f"unsupported_quote: {quoted[:80]!r}")
            claims.append({"claim": quoted[:120], "supported": False})
        else:
            claims.append({"claim": quoted[:120], "supported": True})

    now_year = now_year or _dt.datetime.now(_dt.timezone.utc).year
    numbers = _numbers(evidence)
    for year_text in _YEAR.findall(text):
        year = int(year_text)
        if year != now_year and year not in numbers and str(year) not in evidence_text:
            issues.append(f"unsupported_year: {year}")
            claims.append({"claim": f"year {year}", "supported": False})

    for match in (*_CITATION_CLAIM.finditer(text), *_CITED_TIMES.finditer(text)):
        try:
            count = int(match.group(1).replace(",", ""))
        except ValueError:
            continue
        if count not in numbers and str(count) not in evidence_text:
            issues.append(f"unsupported_citation_count: {count}")
            claims.append({"claim": match.group(0), "supported": False})

    return {"ok": not issues, "issues": issues, "claims": claims}


def evidence_for(contact: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Collect all stored evidence available for this contact and campaign."""
    payload = contact.get("payload") if isinstance(contact.get("payload"), dict) else {}
    config = config or {}
    evidence = dict(payload)
    for key in ("name", "institution", "country", "topic", "orcid", "email", "citation_count", "paper_count"):
        if contact.get(key) is not None:
            evidence.setdefault(key, contact.get(key))
    evidence["full_name"] = contact.get("name") or payload.get("full_name") or ""
    evidence["journal_name"] = config.get("journal_name") or ""
    evidence["sender_name"] = config.get("sender_name") or ""
    evidence["sender_title"] = config.get("sender_title") or ""
    evidence["sender_email"] = config.get("sender_email") or ""
    evidence["journal_scope"] = config.get("journal_scope") or ""
    evidence["journal_url"] = config.get("journal_url") or ""
    return evidence


def verify_message_for_contact(
    message: dict[str, Any], contact: dict[str, Any], config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return verify_draft(
        str(message.get("subject") or ""), str(message.get("body") or ""),
        evidence_for(contact, config),
    )
