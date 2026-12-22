"""OpenAlex harvester — the backbone source (CC0, ~324M works, real institution countries)."""

from __future__ import annotations

import asyncio
import time
import urllib.parse
from typing import Any

from ..config import settings
from ..core.countries import parse_country
from ..core.http import FetchError, get_json
from ..core.names import clean_text, clean_title, norm_doi
from ..core.venues import OPENALEX_SOURCE_TYPES, normalize_issn, normalize_issns
from .base import FetchResult, blank_author, blank_work

BASE = "https://api.openalex.org/works"
AUTHORS_BASE = "https://api.openalex.org/authors"
SELECT = (
    "id,doi,ids,title,display_name,publication_year,publication_date,type,cited_by_count,"
    "open_access,authorships,primary_location,locations,best_oa_location,primary_topic,"
    "keywords,abstract_inverted_index"
)


def reconstruct_abstract(index: dict[str, list[int]] | None) -> str:
    if not index:
        return ""
    slots: list[tuple[int, str]] = []
    for word, positions in index.items():
        for pos in positions:
            slots.append((pos, word))
    slots.sort(key=lambda item: item[0])
    return " ".join(word for _, word in slots)


def _pdf_urls(raw: dict[str, Any]) -> list[str]:
    """Every free PDF copy OpenAlex knows for this work, best location first.

    Unpaywall reports one "best" location, and that is frequently a landing page for
    which we can read nothing. OpenAlex's own location list also carries repository
    copies (institutional repositories, PMC mirrors) that are real files.
    """
    urls: list[str] = []
    locations = [raw.get("best_oa_location") or {}, *(raw.get("locations") or [])]
    for location in locations:
        if not isinstance(location, dict):
            continue
        for key in ("pdf_url", "url_for_pdf"):
            url = (location.get(key) or "").strip()
            if url.startswith("http") and url not in urls:
                urls.append(url)
    return urls[:8]


def _institution(raw: dict[str, Any]) -> dict[str, str]:
    name = clean_text(raw.get("display_name"))
    # OpenAlex disambiguates companies as "Google (United States)"; the parenthetical is
    # geography, and we already store country separately.
    if name.endswith(")") and "(" in name:
        head, _, tail = name.rpartition("(")
        if parse_country(tail.rstrip(")")) and head.strip():
            name = head.strip()
    return {
        "name": name,
        "ror": raw.get("ror") or "",
        "openalex_id": (raw.get("id") or "").replace("https://openalex.org/", ""),
        "country_code": (raw.get("country_code") or "").upper(),
    }


def convert(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = clean_title(raw.get("title") or raw.get("display_name"))
    if not title:
        return None
    work = blank_work("openalex")
    work["title"] = title
    work["doi"] = norm_doi(raw.get("doi"))
    ids = raw.get("ids") or {}
    work["pmcid"] = clean_text(ids.get("pmcid"))
    work["year"] = raw.get("publication_year")
    work["date"] = raw.get("publication_date") or ""
    work["type"] = raw.get("type") or "article"
    work["citations"] = raw.get("cited_by_count") or 0
    work["is_oa"] = (raw.get("open_access") or {}).get("is_oa")

    location = raw.get("primary_location") or {}
    source_info = location.get("source") or {}
    work["venue"] = clean_text(source_info.get("display_name"))
    work["publisher"] = clean_text(source_info.get("publisher"))
    work["venue_meta"] = {
        "name": work["venue"],
        "venue_type": OPENALEX_SOURCE_TYPES.get((source_info.get("type") or "").lower(), "unknown"),
        "issn_l": normalize_issn(source_info.get("issn_l")),
        "issns": normalize_issns([*(source_info.get("issn") or []), source_info.get("issn_l")]),
        "openalex_source_id": (source_info.get("id") or "").replace("https://openalex.org/", ""),
        "publisher": work["publisher"] or clean_text(source_info.get("host_organization_name")),
        "url": source_info.get("homepage_url") or "",
        "source": "openalex",
    }
    work["url"] = location.get("landing_page_url") or (raw.get("id") or "")
    work["pdf_urls"] = _pdf_urls(raw)
    if not work["doi"]:
        work["doi"] = norm_doi(ids.get("doi"))

    work["abstract"] = reconstruct_abstract(raw.get("abstract_inverted_index"))

    topic = raw.get("primary_topic") or {}
    work["primary_topic"] = clean_text(topic.get("display_name"))
    topics = [work["primary_topic"]] if work["primary_topic"] else []
    subfield = (topic.get("subfield") or {}).get("display_name")
    field = (topic.get("field") or {}).get("display_name")
    if subfield and subfield not in topics:
        topics.append(clean_text(subfield))
    if field and field not in topics:
        topics.append(clean_text(field))
    for keyword in (raw.get("keywords") or [])[:6]:
        name = clean_text(keyword.get("display_name"))
        if name and name not in topics:
            topics.append(name)
    work["topics"] = [t for t in topics if t]

    for position, authorship in enumerate(raw.get("authorships") or []):
        person = authorship.get("author") or {}
        name = clean_text(person.get("display_name"))
        if not name:
            continue
        author = blank_author(name)
        author["openalex_id"] = (person.get("id") or "").replace("https://openalex.org/", "")
        author["orcid"] = (person.get("orcid") or "").replace("https://orcid.org/", "")
        author["position"] = position
        author["corresponding"] = bool(authorship.get("is_corresponding"))
        raw_affiliations = [clean_text(a) for a in authorship.get("raw_affiliation_strings") or [] if a]
        author["affiliations"] = raw_affiliations
        author["affiliation"] = raw_affiliations[0] if raw_affiliations else ""
        author["institutions"] = [
            inst for inst in (_institution(i) for i in authorship.get("institutions") or [])
            if inst["name"] or inst["country_code"]
        ]
        work["authors"].append(author)

    return work


def _filter_value(topic: str) -> str:
    """OpenAlex uses ',' and ':' as filter separators, so they cannot appear in a value."""
    return topic.replace(",", " ").replace(":", " ").strip()


async def _page(
    topic: str,
    year_from: int,
    year_to: int,
    limit: int,
    max_pages: int,
    strict: bool,
    countries: list[str] | None = None,
) -> tuple[list[dict[str, Any]], int, int, str | None]:
    works: list[dict[str, Any]] = []
    requests = cached_total = 0
    error: str | None = None
    # Cursor paging needs a free OpenAlex key (it wanders past 10,000 results); without
    # one, numbered pages still work up to the 10,000th result, which is more than a
    # maximum-depth run asks for. Using the wrong one silently truncates to page 1.
    cursor: str | None = "*" if settings.openalex_key else None
    page_number = 1
    pages = 0

    filters = [f"from_publication_date:{year_from}-01-01", f"to_publication_date:{year_to}-12-31"]
    if countries:
        # Pushed down so the country filter does not thin out the page we asked for.
        filters.append("authorships.institutions.country_code:" + "|".join(countries[:25]))
    params: dict[str, Any] = {}
    if strict:
        # Title+abstract only: keeps papers that merely mention the topic out of the result set.
        filters.append(f"title_and_abstract.search:{_filter_value(topic)}")
    else:
        params["search"] = topic

    while len(works) < limit and pages < max_pages:
        if cursor is None and max_pages > 1 and page_number > 50:
            break  # numbered paging stops at the 10,000th result
        query = {
            **params,
            "filter": ",".join(filters),
            "per-page": min(200, max(25, limit - len(works))),
            "select": SELECT,
            "mailto": settings.contact_email,
        }
        if cursor is not None:
            query["cursor"] = cursor
        else:
            query["page"] = page_number
        if settings.openalex_key:
            query["api_key"] = settings.openalex_key
        try:
            payload, cached = await get_json(BASE, params=query)
        except FetchError as exc:
            # A keyless cursor request is refused mid-run: switch to numbered pages
            # instead of returning one page and calling the run complete.
            if cursor is not None and exc.status in (401, 403):
                cursor = None
                continue
            error = exc.detail if exc.status else str(exc)
            break
        requests += 1
        cached_total += int(cached)
        pages += 1
        results = payload.get("results") or []
        for raw in results:
            work = convert(raw)
            if work:
                works.append(work)
        if cursor is not None:
            cursor = (payload.get("meta") or {}).get("next_cursor")
            if not cursor:
                pages = max_pages  # no further pages exist
        else:
            page_number += 1
            if not results:
                pages = max_pages

    return works, requests, cached_total, error


async def harvest(
    topic: str,
    *,
    year_from: int,
    year_to: int,
    limit: int,
    deep: bool = False,
    countries: list[str] | None = None,
    pages: int | None = None,
) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="openalex")
    max_pages = pages or (4 if deep else 2)

    works, requests, cached, error = await _page(
        topic, year_from, year_to, limit, max_pages, strict=True, countries=countries
    )
    result.works, result.requests, result.cached, result.error = works, requests, cached, error

    # Very narrow topics can legitimately return almost nothing under a strict search;
    # broadening is better than handing back an empty table.
    if len(works) < 20 and error is None:
        broad, b_requests, b_cached, b_error = await _page(
            topic, year_from, year_to, limit, 1, strict=False, countries=countries
        )
        result.requests += b_requests
        result.cached += b_cached
        seen = {work["doi"] or work["title"] for work in result.works}
        for work in broad:
            key = work["doi"] or work["title"]
            if key not in seen:
                seen.add(key)
                result.works.append(work)
        if b_error and not result.error:
            result.error = b_error

    result.ms = int((time.monotonic() - started) * 1000)
    return result


async def author_orcids(author_ids: list[str]) -> dict[str, str]:
    """OpenAlex author record -> ORCID, in bulk (50 ids per request).

    A paper's authorship often omits the ORCID that the author's OpenAlex record holds;
    that iD is the one piece of evidence that unlocks the self-published ORCID email.
    """
    unique = [a for a in dict.fromkeys(author_ids) if a][:800]
    batches = [unique[start : start + 50] for start in range(0, len(unique), 50)]
    batches = [batch for batch in batches if batch]
    if not batches:
        return {}

    async def load(batch: list[str]) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "filter": "ids.openalex:" + "|".join(batch),
            "select": "id,orcid",
            "per-page": 200,
            "mailto": settings.contact_email,
        }
        if settings.openalex_key:
            params["api_key"] = settings.openalex_key
        try:
            payload, _ = await get_json(AUTHORS_BASE, params=params)
        except FetchError:
            return []
        return payload.get("results") or []

    found: dict[str, str] = {}
    for group in await asyncio.gather(*[load(batch) for batch in batches]):
        for item in group:
            oid = (item.get("id") or "").replace("https://openalex.org/", "")
            value = (item.get("orcid") or "").replace("https://orcid.org/", "")
            if oid and value:
                found[oid] = value
    return found


async def author_profile(author_id: str = "", orcid: str = "") -> dict[str, Any] | None:
    """Read public OpenAlex author metrics and current profile metadata.

    Called only when a person opens the details drawer. The response is normalized so
    the UI can clearly label these cross-run profile values as OpenAlex data.
    """
    params: dict[str, Any] = {"mailto": settings.contact_email}
    if settings.openalex_key:
        params["api_key"] = settings.openalex_key
    if author_id:
        url = f"{AUTHORS_BASE}/{urllib.parse.quote(author_id, safe='')}"
        raw, _ = await get_json(url, params=params)
    elif orcid:
        normalized = orcid.replace("https://orcid.org/", "").strip()
        lookup = {**params, "filter": f"orcid:https://orcid.org/{normalized}", "per-page": 1}
        payload, _ = await get_json(AUTHORS_BASE, params=lookup)
        raw = next(iter(payload.get("results") or []), None)
        if not raw:
            return None
    else:
        return None

    summary = raw.get("summary_stats") or {}
    institutions = []
    for item in raw.get("last_known_institutions") or []:
        if not isinstance(item, dict):
            continue
        name = clean_text(item.get("display_name"))
        country_code = clean_text(item.get("country_code")).upper()
        if name or country_code:
            institutions.append({
                "name": name,
                "country_code": country_code,
                "ror": item.get("ror") or "",
                "id": (item.get("id") or "").replace("https://openalex.org/", ""),
            })
    topics = []
    for item in raw.get("topics") or []:
        if isinstance(item, dict) and item.get("display_name"):
            topics.append(clean_text(item["display_name"]))
    return {
        "id": (raw.get("id") or "").replace("https://openalex.org/", ""),
        "display_name": clean_text(raw.get("display_name")),
        "orcid": (raw.get("orcid") or "").replace("https://orcid.org/", ""),
        "works_count": raw.get("works_count"),
        "cited_by_count": raw.get("cited_by_count"),
        "h_index": summary.get("h_index"),
        "i10_index": summary.get("i10_index"),
        "last_known_institutions": institutions,
        "topics": list(dict.fromkeys(topics))[:8],
        "updated_date": raw.get("updated_date") or "",
        "profile_url": raw.get("id") or "",
    }


async def works_by_dois(dois: list[str]) -> dict[str, dict[str, Any]]:
    """Bulk DOI lookup (50 per request, parallel batches) to attach OpenAlex identities."""
    batches = [
        [d for d in dois[start : start + 50] if d]
        for start in range(0, len(dois), 50)
    ]
    batches = [batch for batch in batches if batch]

    async def load(batch: list[str]) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "filter": "doi:" + "|".join(batch),
            "per-page": len(batch),
            "select": SELECT,
            "mailto": settings.contact_email,
        }
        if settings.openalex_key:
            params["api_key"] = settings.openalex_key
        try:
            payload, _ = await get_json(BASE, params=params)
        except FetchError:
            return []
        return [w for w in (convert(raw) for raw in payload.get("results") or []) if w and w["doi"]]

    out: dict[str, dict[str, Any]] = {}
    for group in await asyncio.gather(*[load(batch) for batch in batches], return_exceptions=False):
        for work in group:
            out[work["doi"]] = work
    return out
