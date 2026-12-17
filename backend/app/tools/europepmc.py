"""Europe PMC harvester — life sciences, MeSH terms and (usually) author affiliations."""

from __future__ import annotations

import time
from typing import Any

from ..config import settings
from ..core.affiliations import institution_name_from_affiliation
from ..core.countries import parse_country
from ..core.http import FetchError, get_json
from ..core.names import clean_text, clean_title, norm_doi
from ..core.venues import normalize_issn, normalize_issns
from .base import FetchResult, blank_author, blank_work

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def convert(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = clean_title(raw.get("title"))
    if not title:
        return None
    work = blank_work("europepmc")
    work["title"] = title
    work["doi"] = norm_doi(raw.get("doi"))
    work["pmcid"] = clean_text(raw.get("pmcid"))
    work["year"] = int(raw["pubYear"]) if str(raw.get("pubYear") or "").isdigit() else None
    work["date"] = raw.get("firstPublicationDate") or ""
    journal = (raw.get("journalInfo") or {}).get("journal") or {}
    work["venue"] = clean_text(journal.get("title"))
    work["publisher"] = clean_text((raw.get("bookOrReportDetails") or {}).get("publisher"))
    eissn = normalize_issn(journal.get("ESSN") or journal.get("eissn"))
    work["venue_meta"] = {
        "name": work["venue"],
        "venue_type": "journal",
        "issns": normalize_issns([journal.get("ISSN"), journal.get("issn"), eissn]),
        "eissn": eissn,
        "publisher": work["publisher"],
        "source": "europepmc",
    }
    work["citations"] = raw.get("citedByCount") or 0
    work["abstract"] = clean_text(raw.get("abstractText"), limit=4000)
    work["type"] = "review" if raw.get("pubType", "").lower().startswith("review") else "article"
    if work["doi"]:
        work["url"] = f"https://doi.org/{work['doi']}"
    elif raw.get("id"):
        work["url"] = f"https://europepmc.org/article/{raw.get('source', 'MED')}/{raw['id']}"
    work["is_oa"] = raw.get("isOpenAccess") == "Y"

    keywords = [clean_text(k) for k in (raw.get("keywordList") or {}).get("keyword") or []]
    work["topics"] = keywords[:6]
    work["primary_topic"] = keywords[0] if keywords else ""

    for position, person in enumerate((raw.get("authorList") or {}).get("author") or []):
        # Prefer the expanded name: fullName is often abbreviated ("Sargent EH").
        expanded = clean_text(
            " ".join(filter(None, [person.get("firstName"), person.get("lastName")]))
        )
        name = expanded if len(expanded) > len(clean_text(person.get("fullName"))) else clean_text(person.get("fullName"))
        if not name:
            continue
        author = blank_author(name)
        author["position"] = position
        orcid = person.get("authorId")
        if isinstance(orcid, dict) and orcid.get("type") == "ORCID":
            author["orcid"] = orcid.get("value") or ""
        affiliation = clean_text(person.get("affiliation"))
        if not affiliation:
            details = (person.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []
            affiliation = clean_text(details[0].get("affiliation")) if details else ""
        if affiliation:
            author["affiliation"] = affiliation
            code = parse_country(affiliation)
            author["institutions"] = [{
                "name": institution_name_from_affiliation(affiliation),
                "ror": "",
                "openalex_id": "",
                "country_code": code or "",
            }]
        work["authors"].append(author)
    return work


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="europepmc")
    query = f'({topic}) AND (FIRST_PDATE:[{year_from}-01-01 TO {year_to}-12-31])'
    params: dict[str, Any] = {
        "query": query,
        "format": "json",
        "pageSize": min(limit, 100),
        "resultType": "core",
        "sort": "CITED desc",
    }
    if settings.ncbi_api_key:
        params["api_key"] = settings.ncbi_api_key
    try:
        payload, cached = await get_json(BASE, params=params)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    result.requests = 1
    result.cached = int(cached)
    for raw in (payload.get("resultList") or {}).get("result") or []:
        work = convert(raw)
        if work:
            result.works.append(work)
    result.ms = int((time.monotonic() - started) * 1000)
    return result
