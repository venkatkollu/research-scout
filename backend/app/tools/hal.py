"""HAL harvester — the French national open archive (hal.science). Free, no key.

HAL indexes preprints, theses, conference papers and articles, much of it not in the
Anglo-American indexes. The search API exposes record-level laboratories rather than
per-author affiliations, so author institutions stay blank here on purpose: guessing
would put a co-author in the wrong country.
"""

from __future__ import annotations

import time
from typing import Any

from ..core.http import FetchError, get_json
from ..core.names import clean_text, clean_title, norm_doi
from .base import FetchResult, blank_author, blank_work

BASE = "https://api.archives-ouvertes.fr/search/"
FIELDS = (
    "title_s,en_title_s,abstract_s,en_abstract_s,authFullName_s,authLastName_s,authFirstName_s,"
    "doiId_s,producedDateY_i,publicationDate_s,journalTitle_s,conferenceTitle_s,proceedings_s,"
    "uri_s,halId_s,docType_s,keyword_s,en_keyword_s,openAccess_bool,language_s,domain_s"
)
HAL_VENUE_TYPES = {
    "ART": "journal",
    "COMM": "conference",
    "POSTER": "conference",
    "THESE": "repository",
    "HDR": "repository",
    "OUV": "book_series",
    "COUV": "book_series",
}

DOC_TYPES = {
    "ART": "article",
    "COMM": "conference-paper",
    "POSTER": "poster",
    "THESE": "dissertation",
    "HDR": "dissertation",
    "OUV": "book",
    "COUV": "book-chapter",
    "REPORT": "report",
    "UNDEFINED": "article",
}


def _first(values: Any) -> str:
    return clean_text(values[0]) if isinstance(values, list) and values else ""


def convert(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = clean_title(_first(raw.get("title_s")) or _first(raw.get("en_title_s")))
    if not title:
        return None

    work = blank_work("hal")
    work["title"] = title
    work["doi"] = norm_doi(raw.get("doiId_s"))
    work["abstract"] = clean_text(
        _first(raw.get("en_abstract_s")) or _first(raw.get("abstract_s")), limit=4000
    )
    work["year"] = raw.get("producedDateY_i")
    work["date"] = clean_text(raw.get("publicationDate_s"))
    work["venue"] = clean_text(raw.get("journalTitle_s")) or clean_text(raw.get("conferenceTitle_s"))
    work["publisher"] = clean_text(raw.get("proceedings_s"))
    doc_type = clean_text(raw.get("docType_s")).upper()
    work["venue_meta"] = {
        "name": work["venue"],
        "venue_type": HAL_VENUE_TYPES.get(doc_type, "unknown"),
        "publisher": work["publisher"],
        "source": "hal",
    }
    work["type"] = DOC_TYPES.get(clean_text(raw.get("docType_s")).upper(), "article")
    work["is_oa"] = bool(raw.get("openAccess_bool"))
    work["url"] = clean_text(raw.get("uri_s")) or (
        f"https://hal.science/{raw['halId_s']}" if raw.get("halId_s") else ""
    )

    keywords = [_first([k]) for k in raw.get("keyword_s") or []]
    keywords += [_first([k]) for k in raw.get("en_keyword_s") or []]
    topics = [k for k in dict.fromkeys(keywords) if k]
    work["topics"] = topics[:6]
    work["primary_topic"] = topics[0] if topics else ""

    names = raw.get("authFullName_s") or []
    last_names = raw.get("authLastName_s") or []
    first_names = raw.get("authFirstName_s") or []
    for position in range(max(len(names), len(last_names))):
        name = clean_text(names[position]) if position < len(names) else ""
        if not name and position < len(last_names):
            given = first_names[position] if position < len(first_names) else ""
            name = clean_text(f"{given} {last_names[position]}")
        if not name:
            continue
        author = blank_author(name)
        author["position"] = position
        work["authors"].append(author)

    return work


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="hal")
    params: dict[str, Any] = {
        "q": clean_text(topic),
        "fq": f"publicationDateY_i:[{year_from} TO {year_to}]",
        "rows": min(limit, 100) if not deep else min(limit, 200),
        "fl": FIELDS,
        "wt": "json",
        "sort": "score desc",
    }
    try:
        payload, cached = await get_json(BASE, params=params)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    result.requests = 1
    result.cached = int(cached)
    for raw in (payload.get("response") or {}).get("docs") or []:
        work = convert(raw)
        if work and (work.get("year") is None or year_from <= int(work["year"]) <= year_to):
            result.works.append(work)
    result.ms = int((time.monotonic() - started) * 1000)
    return result
