"""DOAJ harvester — Directory of Open Access Journals. Free, no key, no registration.

Everything here is open access by definition, and the index is strong on journals from
regions the big indexes under-cover, which is exactly where affiliation-only country
resolution tends to fail.
"""

from __future__ import annotations

import time
import urllib.parse
from typing import Any

from ..core.affiliations import institution_name_from_affiliation
from ..core.countries import parse_country
from ..core.http import FetchError, get_json
from ..core.names import clean_text, clean_title, norm_doi
from ..core.venues import normalize_issn, normalize_issns
from .base import FetchResult, blank_author, blank_work

BASE = "https://doaj.org/api/search/articles"


def build_query(topic: str, year_from: int, year_to: int) -> str:
    """DOAJ takes an Elasticsearch-style query in the URL path, not params."""
    words = [w for w in clean_text(topic).replace('"', " ").split() if len(w) > 2][:6]
    head = " AND ".join(words) if len(words) > 1 else (words[0] if words else topic)
    return f"{head} AND bibjson.year:[{year_from} TO {year_to}]"


def _doi(bib: dict[str, Any]) -> str:
    for node in bib.get("identifier") or []:
        if (node.get("type") or "").lower() == "doi":
            return norm_doi(node.get("id"))
    return norm_doi(bib.get("doi"))


def convert(raw: dict[str, Any]) -> dict[str, Any] | None:
    bib = raw.get("bibjson") or {}
    title = clean_title(bib.get("title"))
    if not title:
        return None

    work = blank_work("doaj")
    work["title"] = title
    work["doi"] = _doi(bib)
    work["is_oa"] = True
    work["abstract"] = clean_text(bib.get("abstract"), limit=4000)

    year = str(bib.get("year") or "")
    work["year"] = int(year) if year.isdigit() else None
    month = str(bib.get("month") or "")
    if work["year"] and month.isdigit():
        work["date"] = f"{work['year']:04d}-{int(month):02d}"

    journal = bib.get("journal") or {}
    work["venue"] = clean_text(journal.get("title"))
    work["publisher"] = clean_text(journal.get("publisher"))
    journal_issns: list[str] = []
    eissn = ""
    for item in journal.get("issns") or []:
        if isinstance(item, dict):
            normalized = normalize_issn(item.get("value"))
            if str(item.get("type") or "").lower() in ("eissn", "electronic"):
                eissn = normalized
        else:
            normalized = normalize_issn(item)
        if normalized:
            journal_issns.append(normalized)
    work["venue_meta"] = {
        "name": work["venue"],
        "venue_type": "journal",
        "issns": normalize_issns([*journal_issns, journal.get("issn"), eissn]),
        "eissn": eissn,
        "publisher": work["publisher"],
        "source": "doaj",
    }
    work["url"] = f"https://doi.org/{work['doi']}" if work["doi"] else clean_text(raw.get("id"))

    keywords = [clean_text(k) for k in bib.get("keywords") or []]
    subjects = [clean_text((s or {}).get("term")) for s in bib.get("subject") or []]
    topics = [t for t in dict.fromkeys([*keywords, *subjects]) if t]
    work["topics"] = topics[:6]
    work["primary_topic"] = topics[0] if topics else ""

    for position, person in enumerate(bib.get("author") or []):
        name = clean_text(person.get("name"))
        if not name:
            continue
        author = blank_author(name)
        author["position"] = position
        author["orcid"] = (person.get("orcid_id") or "").replace("https://orcid.org/", "")
        affiliation = clean_text(person.get("affiliation"))
        if affiliation:
            author["affiliation"] = affiliation
            author["institutions"] = [{
                "name": institution_name_from_affiliation(affiliation),
                "ror": "",
                "openalex_id": "",
                "country_code": parse_country(affiliation) or "",
            }]
        work["authors"].append(author)

    return work


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="doaj")
    query = urllib.parse.quote(build_query(topic, year_from, year_to), safe="")
    params = {"pageSize": min(limit, 100)}
    try:
        payload, cached = await get_json(f"{BASE}/{query}", params=params)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    result.requests = 1
    result.cached = int(cached)
    for raw in payload.get("results") or []:
        work = convert(raw)
        if work and (work.get("year") is None or year_from <= work["year"] <= year_to):
            result.works.append(work)
    result.ms = int((time.monotonic() - started) * 1000)
    return result
