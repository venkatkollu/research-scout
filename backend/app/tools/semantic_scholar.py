"""Semantic Scholar harvester. 1 request/second, shared pool without a key."""

from __future__ import annotations

import time
from typing import Any

from ..config import settings
from ..core.http import FetchError, get_json
from ..core.names import arxiv_id_from, clean_text, clean_title, norm_doi
from ..core.venues import normalize_issns
from .base import FetchResult, blank_author, blank_work

BASE = "https://api.semanticscholar.org/graph/v1/paper/search"
FIELDS = (
    "title,year,publicationDate,venue,publicationVenue,externalIds,abstract,"
    "citationCount,authors.name,authors.authorId,authors.affiliations,"
    "openAccessPdf,publicationTypes,fieldsOfStudy,url,tldr"
)


def convert(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = clean_title(raw.get("title"))
    if not title:
        return None
    work = blank_work("semantic_scholar")
    work["title"] = title
    work["year"] = raw.get("year")
    work["date"] = raw.get("publicationDate") or ""
    work["venue"] = clean_text(raw.get("venue"))
    publication_venue = raw.get("publicationVenue") or {}
    publication_issns = publication_venue.get("issn") or []
    if isinstance(publication_issns, str):
        publication_issns = [publication_issns]
    work["venue_meta"] = {
        "name": clean_text(publication_venue.get("name")) or work["venue"],
        "venue_type": {
            "journal": "journal",
            "conference": "conference",
            "repository": "repository",
        }.get((publication_venue.get("type") or "").lower(), "unknown"),
        "issns": normalize_issns(publication_issns),
        "url": publication_venue.get("url") or "",
        "source": "semantic_scholar",
    }
    work["citations"] = raw.get("citationCount") or 0
    work["abstract"] = clean_text(raw.get("abstract"), limit=4000)
    work["url"] = raw.get("url") or ""

    external = raw.get("externalIds") or {}
    work["doi"] = norm_doi(external.get("DOI"))
    work["arxiv_id"] = arxiv_id_from(external.get("ArXiv"))
    work["topics"] = [clean_text(f) for f in (raw.get("fieldsOfStudy") or [])][:5]
    work["primary_topic"] = work["topics"][0] if work["topics"] else ""
    if raw.get("openAccessPdf"):
        work["is_oa"] = True

    for position, person in enumerate(raw.get("authors") or []):
        name = clean_text(person.get("name"))
        if not name:
            continue
        author = blank_author(name)
        author["s2_id"] = person.get("authorId") or ""
        author["position"] = position
        affiliations = [clean_text(a) for a in person.get("affiliations") or [] if a]
        if affiliations:
            author["affiliation"] = affiliations[0]
            author["institutions"] = [
                {"name": aff, "ror": "", "openalex_id": "", "country_code": ""}
                for aff in affiliations[:3]
            ]
        work["authors"].append(author)
    return work


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="semantic_scholar")
    params = {
        "query": topic,
        "limit": min(limit, 100),
        "fields": FIELDS,
        "year": f"{year_from}-{year_to}",
    }
    headers = {"x-api-key": settings.s2_api_key} if settings.s2_api_key else None
    try:
        payload, cached = await get_json(BASE, params=params, headers=headers)
    except FetchError as exc:
        detail = exc.detail if exc.status else str(exc)
        if exc.status == 429:
            detail = "rate limited (add a free S2_API_KEY in .env to raise the limit to 1 req/s)"
        result.error = detail
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    result.requests = 1
    result.cached = int(cached)
    for raw in payload.get("data") or []:
        work = convert(raw)
        if work:
            result.works.append(work)
    result.ms = int((time.monotonic() - started) * 1000)
    return result
