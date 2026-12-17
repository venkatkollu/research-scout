"""PubMed harvester — MEDLINE/PMC via NCBI E-utilities. Free, no key (3 req/s).

esearch returns PMIDs, efetch returns the records. Two requests per run, which is why
this source is a little slower than the JSON APIs but far richer in author affiliations.
"""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Any

from ..config import settings
from ..core.affiliations import institution_name_from_affiliation
from ..core.countries import parse_country
from ..core.http import FetchError, fetch, get_json
from ..core.names import clean_text, clean_title, norm_doi
from ..core.venues import normalize_issn, normalize_issns
from .base import FetchResult, blank_author, blank_work

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

# PubMed's query language treats these as operators; a stray bracket breaks the search.
_STRIP = str.maketrans({c: " " for c in '()[]{}"^~:*\\'})


def _text(node: ET.Element | None) -> str:
    """Join all text under a node: titles and abstracts contain inline markup."""
    if node is None:
        return ""
    return clean_text("".join(node.itertext()))


def _date(article: ET.Element, citation: ET.Element) -> tuple[int | None, str]:
    pub_date = article.find("./Journal/JournalIssue/PubDate")
    year = month = day = None
    if pub_date is not None:
        raw_year = _text(pub_date.find("Year"))
        year = int(raw_year) if raw_year.isdigit() else None
        raw_month = _text(pub_date.find("Month"))
        month = MONTHS.get(raw_month[:3].lower()) if raw_month else None
        raw_day = _text(pub_date.find("Day"))
        day = int(raw_day) if raw_day.isdigit() else None
        if year is None:
            medline = _text(pub_date.find("MedlineDate"))
            head = medline[:4]
            year = int(head) if head.isdigit() else None
    if year is None:
        raw_year = _text(citation.find("./MedlineJournalInfo/YearOfPublication"))
        if not raw_year:
            raw_year = _text(citation.find("./DateCompleted/Year"))
        year = int(raw_year) if raw_year.isdigit() else None
    date = ""
    if year and month:
        date = f"{year:04d}-{month:02d}" + (f"-{day:02d}" if day else "")
    return year, date


def convert(pubmed_article: ET.Element) -> dict[str, Any] | None:
    citation = pubmed_article.find("MedlineCitation")
    article = citation.find("Article") if citation is not None else None
    if citation is None or article is None:
        return None

    title = clean_title(_text(article.find("ArticleTitle")))
    if not title:
        return None

    work = blank_work("pubmed")
    work["title"] = title
    work["year"], work["date"] = _date(article, citation)
    work["venue"] = clean_text(_text(article.find("./Journal/Title")))
    eissn = ""
    journal_issns: list[str] = []
    for node in article.findall("./Journal/ISSN"):
        normalized = normalize_issn(_text(node))
        if not normalized:
            continue
        journal_issns.append(normalized)
        if (node.get("IssnType") or "").lower() == "electronic":
            eissn = normalized
    work["venue_meta"] = {
        "name": work["venue"],
        "venue_type": "journal",
        "issns": normalize_issns(journal_issns),
        "eissn": eissn,
        "source": "pubmed",
    }
    work["abstract"] = clean_text(
        " ".join(
            filter(None, (
                f"{node.get('Label')}: {_text(node)}" if node.get("Label") else _text(node)
                for node in article.findall("./Abstract/AbstractText")
            ))
        ),
        limit=4000,
    )

    doi = ""
    student = article.find("./ELocationID[@EIdType='doi']")
    if student is not None:
        doi = _text(student)
    if not doi:
        for node in pubmed_article.findall("./PubmedData/ArticleIdList/ArticleId"):
            if (node.get("IdType") or "").lower() == "doi":
                doi = _text(node)
                break
    work["doi"] = norm_doi(doi)
    for node in pubmed_article.findall("./PubmedData/ArticleIdList/ArticleId"):
        if (node.get("IdType") or "").lower() == "pmc":
            work["pmcid"] = _text(node)
            break

    pmid = _text(citation.find("PMID"))
    work["url"] = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (
        f"https://doi.org/{work['doi']}" if work["doi"] else ""
    )

    types = {(_text(node) or "").lower() for node in article.findall("./PublicationTypeList/PublicationType")}
    if "review" in types or "systematic review" in types:
        work["type"] = "review"
    elif "clinical trial" in types:
        work["type"] = "clinical-trial"
    elif "preprint" in types:
        work["type"] = "preprint"

    keywords = [_text(node) for node in citation.findall("./KeywordList/Keyword")]
    keywords += [_text(node) for node in citation.findall("./MeshHeadingList/MeshHeading/DescriptorName")]
    cleaned = [k for k in dict.fromkeys(keywords) if k]
    work["topics"] = cleaned[:6]
    work["primary_topic"] = cleaned[0] if cleaned else ""

    for position, person in enumerate(article.findall("./AuthorList/Author")):
        # CollectiveName covers consortium/group authorship.
        name = clean_text(
            " ".join(filter(None, [_text(person.find("ForeName")), _text(person.find("LastName"))]))
        ) or _text(person.find("CollectiveName"))
        if not name:
            continue
        author = blank_author(name)
        author["position"] = position
        for node in person.findall("Identifier"):
            if (node.get("Source") or "").upper() == "ORCID":
                author["orcid"] = _text(node).replace("https://orcid.org/", "")
        affiliations = [
            _text(node.find("Affiliation")) for node in person.findall("AffiliationInfo")
        ]
        affiliations = [a for a in dict.fromkeys(affiliations) if a]
        if affiliations:
            author["affiliation"] = affiliations[0]
            author["affiliations"] = affiliations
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


def build_term(topic: str, year_from: int, year_to: int) -> str:
    """'perovskite stability' -> 'perovskite stability AND 2019:2026[dp]'."""
    term = re.sub(r"\s+", " ", clean_text(topic).translate(_STRIP)).strip()
    return f"({term}) AND {year_from}:{year_to}[dp]"


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="pubmed")
    params: dict[str, Any] = {
        "db": "pubmed",
        "term": build_term(topic, year_from, year_to),
        "retmax": min(limit, 200) if not deep else min(limit, 400),
        "retmode": "json",
        "sort": "relevance",
    }
    if settings.ncbi_api_key:
        params["api_key"] = settings.ncbi_api_key
    try:
        payload, cached = await get_json(f"{BASE}/esearch.fcgi", params=params)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result
    result.requests = 1
    result.cached = int(cached)

    ids = (payload.get("esearchresult") or {}).get("idlist") or []
    if not ids:
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    fetch_params: dict[str, Any] = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
    if settings.ncbi_api_key:
        fetch_params["api_key"] = settings.ncbi_api_key
    try:
        body, cached = await fetch(f"{BASE}/efetch.fcgi", params=fetch_params, as_text=True)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result
    result.requests += 1

    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        result.error = f"PubMed returned unparseable XML: {exc}"
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    for node in root.findall("PubmedArticle"):
        work = convert(node)
        if work and (work.get("year") is None or year_from <= work["year"] <= year_to):
            result.works.append(work)

    result.ms = int((time.monotonic() - started) * 1000)
    return result
