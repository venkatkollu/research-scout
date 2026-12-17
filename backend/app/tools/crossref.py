"""Crossref harvester — authoritative DOI, venue and publisher metadata."""

from __future__ import annotations

import time
from typing import Any

from ..config import settings
from ..core.affiliations import institution_name_from_affiliation
from ..core.countries import parse_country
from ..core.http import FetchError, get_json
from ..core.names import clean_text, clean_title, norm_doi
from ..core.venues import CROSSREF_VENUE_TYPES, normalize_issn, normalize_issns
from .base import FetchResult, blank_author, blank_work, split_name

BASE = "https://api.crossref.org/works"
SELECT = (
    "DOI,title,author,issued,container-title,short-container-title,publisher,type,"
    "ISSN,issn-type,is-referenced-by-count,abstract,URL,subject,link"
)


def convert(raw: dict[str, Any]) -> dict[str, Any] | None:
    titles = raw.get("title") or []
    title = clean_title(titles[0] if titles else "")
    if not title:
        return None
    work = blank_work("crossref")
    work["title"] = title
    work["doi"] = norm_doi(raw.get("DOI"))
    work["type"] = raw.get("type") or "article"
    work["citations"] = raw.get("is-referenced-by-count") or 0
    work["publisher"] = clean_text(raw.get("publisher"))
    containers = raw.get("container-title") or []
    work["venue"] = clean_text(containers[0] if containers else "")
    work["abstract"] = clean_text(raw.get("abstract"), limit=4000)
    work["url"] = raw.get("URL") or (f"https://doi.org/{work['doi']}" if work["doi"] else "")
    work["topics"] = [clean_text(s) for s in (raw.get("subject") or [])][:5]
    eissn = ""
    for item in raw.get("issn-type") or []:
        if (item.get("type") or "").lower() == "electronic":
            eissn = normalize_issn(item.get("value"))
            break
    work["venue_meta"] = {
        "name": work["venue"],
        "venue_type": CROSSREF_VENUE_TYPES.get((work["type"] or "").lower(), "unknown"),
        "issns": normalize_issns([*(raw.get("ISSN") or []), eissn]),
        "eissn": eissn,
        "publisher": work["publisher"],
        "source": "crossref",
    }

    issued = (raw.get("issued") or {}).get("date-parts") or [[]]
    if issued and issued[0]:
        parts = issued[0]
        work["year"] = parts[0] if parts else None
        if len(parts) >= 3:
            work["date"] = f"{parts[0]:04d}-{parts[1]:02d}-{parts[2]:02d}"

    for record in raw.get("link") or []:
        if record.get("content-type") == "application/pdf":
            work["is_oa"] = True
            break

    for position, person in enumerate(raw.get("author") or []):
        name = clean_text(" ".join(filter(None, [person.get("given"), person.get("family")])))
        if not name:
            name = clean_text(person.get("name"))
        if not name:
            continue
        author = blank_author(split_name(name))
        author["orcid"] = (person.get("ORCID") or "").replace("https://orcid.org/", "")
        author["position"] = position
        author["corresponding"] = bool(person.get("sequence") == "first")
        affiliations = [clean_text(a.get("name")) for a in person.get("affiliation") or [] if a.get("name")]
        if affiliations:
            author["affiliation"] = affiliations[0]
            author["institutions"] = [
                {
                    "name": institution_name_from_affiliation(aff),
                    "ror": "",
                    "openalex_id": "",
                    "country_code": parse_country(aff) or "",
                }
                for aff in affiliations[:3]
            ]
        work["authors"].append(author)
    return work


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="crossref")
    params = {
        "query.bibliographic": topic,
        "rows": min(limit, 100) if not deep else min(limit, 200),
        "filter": f"from-pub-date:{year_from}-01-01,until-pub-date:{year_to}-12-31",
        "select": SELECT,
        "sort": "relevance",
        "mailto": settings.contact_email,
    }
    try:
        payload, cached = await get_json(BASE, params=params)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    result.requests = 1
    result.cached = int(cached)
    for raw in (payload.get("message") or {}).get("items") or []:
        work = convert(raw)
        if work:
            result.works.append(work)
    result.ms = int((time.monotonic() - started) * 1000)
    return result
