"""Venue enrichment: OpenAlex source metadata, DOAJ journal records and the diamond rule.

Free/keyless only. Every upstream call degrades: a failed batch costs that batch's
metadata, never the run. A field is written only when an upstream record evidences it,
so a missing publisher, APC or metric stays blank rather than being inferred.
"""

from __future__ import annotations

import asyncio
import urllib.parse
from collections import Counter, defaultdict
from typing import Any, Iterable

from ..config import settings
from ..core.http import FetchError, get_json
from ..core.names import clean_text, name_slug
from ..core.venues import (
    VenueClustering,
    VenueRecord,
    finalize_oa,
    normalize_issn,
    normalize_issns,
    refresh_venue_id,
    signal_from_work,
)

OPENALEX_SOURCES = "https://api.openalex.org/sources"
DOAJ_JOURNALS = "https://doaj.org/api/search/journals"
DOAJ_JOURNALS_V3 = "https://doaj.org/api/v3/search/journals"

OPENALEX_BATCH = 50
DOAJ_BATCH = 10
DOAJ_LIMIT = 60  # ISSNs per run, at 2 req/s shared with the article harvester


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value] if value else []


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


# ------------------------------------------------------------------ applying a record

def apply_openalex(record: VenueRecord, source: dict[str, Any]) -> bool:
    """Merge one OpenAlex source record into a venue. Never invents a missing value."""
    source_id = (source.get("id") or "").replace("https://openalex.org/", "")
    if not source_id:
        return False
    record.openalex_source_id = source_id

    name = clean_text(source.get("display_name"))
    if name and name != record.display_name:
        if record.display_name and record.display_name not in record.aliases:
            record.aliases.append(record.display_name)
        record.display_name = name

    issn_l = normalize_issn(source.get("issn_l"))
    if issn_l:
        record.issn_l = issn_l
    record.issns = normalize_issns([*record.issns, *_as_list(source.get("issn")), issn_l])

    publisher = clean_text(source.get("host_organization_name"))
    if publisher:
        record.publisher = publisher
    country = clean_text(source.get("country_code")).upper()
    if country:
        record.publisher_country = country
    homepage = clean_text(source.get("homepage_url"))
    if homepage.startswith(("http://", "https://")):
        record.openalex_homepage_url = homepage
    societies = [
        clean_text(node.get("name"))
        for node in _as_list(source.get("societies"))
        if isinstance(node, dict)
    ]
    society = "; ".join(dict.fromkeys(name for name in societies if name))
    if society:
        record.society = society

    if isinstance(source.get("is_oa"), bool):
        record.openalex_is_oa = source["is_oa"]
    if isinstance(source.get("is_in_doaj"), bool):
        record.openalex_is_in_doaj = source["is_in_doaj"]
    apc = _number(source.get("apc_usd"))
    if apc is not None:
        record.openalex_apc_usd = apc

    works_count = _number(source.get("works_count"))
    if works_count is not None:
        record.works_count = int(works_count)
    cited_by_count = _number(source.get("cited_by_count"))
    if cited_by_count is not None:
        record.cited_by_count = int(cited_by_count)
    summary = source.get("summary_stats") or {}
    h_index = _number(summary.get("h_index"))
    if h_index is not None:
        record.h_index = int(h_index)
    mean_citedness = _number(summary.get("2yr_mean_citedness"))
    if mean_citedness is not None:
        record.two_yr_mean_citedness = mean_citedness
    return True


def apply_doaj(record: VenueRecord, raw: dict[str, Any]) -> bool:
    """Merge one DOAJ journal record into a venue. APC evidence drives the diamond rule."""
    journal = raw.get("bibjson") or {}
    if not isinstance(journal, dict) or not journal:
        return False

    doaj_id = clean_text(raw.get("id"))
    if doaj_id:
        record.doaj_id = doaj_id

    name = clean_text(journal.get("title"))
    if name and name != record.display_name:
        if record.display_name and record.display_name not in record.aliases:
            record.aliases.append(record.display_name)
        record.display_name = name

    eissn = normalize_issn(journal.get("eissn"))
    if eissn:
        record.eissn = eissn
    journal_issns: list[Any] = [journal.get("pissn"), journal.get("eissn")]
    for item in _as_list(journal.get("issns")):
        journal_issns.append(item.get("value") if isinstance(item, dict) else item)
    record.issns = normalize_issns([*record.issns, *journal_issns])

    publisher_node = journal.get("publisher")
    if isinstance(publisher_node, dict):
        publisher = clean_text(publisher_node.get("name"))
        country = clean_text(publisher_node.get("country"))
    else:
        publisher = clean_text(publisher_node)
        country = clean_text(journal.get("country"))
    if publisher:
        record.publisher = publisher
    if country and not record.publisher_country:
        record.publisher_country = country.upper() if len(country) == 2 else country

    ref = journal.get("ref") if isinstance(journal.get("ref"), dict) else {}
    homepage = clean_text(ref.get("journal"))
    if homepage.startswith(("http://", "https://")):
        record.doaj_homepage_url = homepage
    instructions = clean_text(ref.get("author_instructions"))
    if instructions.startswith(("http://", "https://")):
        record.doaj_submission_url = instructions

    apc = journal.get("apc") if isinstance(journal.get("apc"), dict) else {}
    if isinstance(apc.get("has_apc"), bool):
        record.doaj_has_apc = apc["has_apc"]
    prices = [item for item in _as_list(apc.get("max")) if isinstance(item, dict)]
    if not prices and apc.get("max_price"):
        prices = [{"price": apc.get("max_price"), "currency": apc.get("currency")}]
    best = _best_price(prices)
    if best is not None:
        record.doaj_apc_price, record.doaj_apc_currency = best

    licenses = []
    for item in _as_list(journal.get("license")):
        licenses.append(clean_text(item.get("type") if isinstance(item, dict) else item))
    license_text = "; ".join(dict.fromkeys(value for value in licenses if value))
    if license_text:
        record.doaj_license = license_text
    return True


def _best_price(prices: list[dict[str, Any]]) -> tuple[float, str] | None:
    """Pick the highest evidenced APC. Currencies are not converted; none is invented."""
    best: tuple[float, str] | None = None
    for item in prices:
        price = _number(item.get("price"))
        if price is None or price < 0:
            continue
        currency = clean_text(item.get("currency")).upper()
        if best is None or price > best[0]:
            best = (price, currency)
    return best


# --------------------------------------------------------------------------- matching

def _issn_index(records: Iterable[VenueRecord]) -> dict[str, VenueRecord]:
    index: dict[str, VenueRecord] = {}
    for record in records:
        for issn in record.issns:
            index.setdefault(issn, record)
    return index


def _match_source(
    source: dict[str, Any],
    by_source: dict[str, VenueRecord],
    by_issn: dict[str, VenueRecord],
) -> VenueRecord | None:
    source_id = (source.get("id") or "").replace("https://openalex.org/", "")
    if source_id and source_id in by_source:
        return by_source[source_id]
    issns = normalize_issns([*_as_list(source.get("issn")), source.get("issn_l")])
    for issn in issns:
        if issn in by_issn:
            return by_issn[issn]
    return None


def _match_doaj(raw: dict[str, Any], by_issn: dict[str, VenueRecord]) -> VenueRecord | None:
    journal = raw.get("bibjson") or {}
    if not isinstance(journal, dict):
        return None
    journal_issns: list[Any] = [journal.get("pissn"), journal.get("eissn")]
    for item in _as_list(journal.get("issns")):
        journal_issns.append(item.get("value") if isinstance(item, dict) else item)
    for issn in normalize_issns(journal_issns):
        record = by_issn.get(issn)
        if record is not None:
            return record
    return None


# ---------------------------------------------------------------------------- network

async def _load_openalex(records: list[VenueRecord], stats: dict[str, Any]) -> list[dict[str, Any]]:
    ids = sorted({record.openalex_source_id for record in records if record.openalex_source_id})
    issns = sorted({
        issn
        for record in records
        if not record.openalex_source_id
        for issn in record.issns
    })
    tasks = []
    for batch in _chunks(ids, OPENALEX_BATCH):
        tasks.append(_openalex_sources({"filter": "ids.openalex:" + "|".join(batch), "per-page": len(batch)}))
    for batch in _chunks(issns, OPENALEX_BATCH):
        tasks.append(_openalex_sources({"filter": "issn:" + "|".join(batch), "per-page": len(batch)}))

    results: list[dict[str, Any]] = []
    for outcome in await asyncio.gather(*tasks, return_exceptions=True):
        if isinstance(outcome, BaseException):
            stats["errors"].append(f"openalex: {outcome}")
        else:
            results.extend(outcome)
    return results


async def _openalex_sources(params: dict[str, Any]) -> list[dict[str, Any]]:
    query = {**params, "mailto": settings.contact_email}
    if settings.openalex_key:
        query["api_key"] = settings.openalex_key
    payload, _ = await get_json(OPENALEX_SOURCES, params=query)
    return payload.get("results") or []


async def _load_doaj(
    records: list[VenueRecord],
    stats: dict[str, Any],
) -> list[dict[str, Any]]:
    candidates = [
        record
        for record in records
        # An explicit OpenAlex "not in DOAJ" is evidence that a lookup would add nothing.
        if record.issns and record.openalex_is_in_doaj is not False
    ]
    candidates.sort(key=lambda record: (record.openalex_is_in_doaj is not True, record.display_name.casefold()))
    issns: list[str] = []
    seen: set[str] = set()
    for record in candidates:
        for issn in record.issns:
            if issn not in seen:
                seen.add(issn)
                issns.append(issn)
    issns = issns[:DOAJ_LIMIT]
    if not issns:
        return []

    results: list[dict[str, Any]] = []
    for outcome in await asyncio.gather(
        *(_doaj_search(batch) for batch in _chunks(issns, DOAJ_BATCH)), return_exceptions=True
    ):
        if isinstance(outcome, BaseException):
            stats["errors"].append(f"doaj: {outcome}")
        else:
            results.extend(outcome)
    return results


async def _doaj_search(issns: list[str]) -> list[dict[str, Any]]:
    query = " OR ".join(f"issn:{issn}" for issn in issns)
    encoded = urllib.parse.quote(query, safe="")
    try:
        payload, _ = await get_json(f"{DOAJ_JOURNALS}/{encoded}", params={"pageSize": 50})
    except FetchError as exc:
        if exc.status != 404:
            raise
        # DOAJ moved its docs to v4; keep the shipped v3 path as a fallback.
        payload, _ = await get_json(f"{DOAJ_JOURNALS_V3}/{encoded}", params={"pageSize": 50})
    return payload.get("results") or []


# ------------------------------------------------------------------------------ usage

def _author_key(author: dict[str, Any]) -> str:
    if author.get("openalex_id"):
        return f"oa:{author['openalex_id']}"
    if author.get("orcid"):
        return f"orcid:{author['orcid']}"
    slug = name_slug(author.get("name"))
    return f"nm:{slug}" if slug else ""


def attach_run_usage(clustering: VenueClustering, works: Iterable[dict[str, Any]]) -> None:
    """Fill papers_in_run, researchers_in_run and topics from this run only."""
    paper_counts: Counter = Counter()
    researcher_ids: dict[str, set[str]] = defaultdict(set)
    topic_counts: dict[str, Counter] = defaultdict(Counter)

    for work in works:
        record = clustering.venue_for(signal_from_work(work))
        if record is None:
            continue
        paper_counts[record.venue_id] += 1
        topic_counts[record.venue_id].update(topic for topic in work.get("topics") or [] if topic)
        for author in work.get("authors") or []:
            key = _author_key(author)
            if key:
                researcher_ids[record.venue_id].add(key)

    for record in clustering.venues:
        record.papers_in_run = paper_counts.get(record.venue_id, 0)
        record.researchers_in_run = len(researcher_ids.get(record.venue_id, ()))
        record.topics = [
            topic for topic, _ in topic_counts[record.venue_id].most_common(3)
        ]


# --------------------------------------------------------------------------- orchestration

async def enrich_venues(
    clustering: VenueClustering,
    *,
    works: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Enrich every clustered venue in place and recompute its identity hash.

    Returns counters suitable for a coverage report or SSE event:
    ``{"records", "openalex", "doaj", "diamond", "unknown_diamond", "errors"}``.
    """
    records = clustering.venues
    stats: dict[str, Any] = {
        "records": len(records),
        "openalex": 0,
        "doaj": 0,
        "diamond": 0,
        "unknown_diamond": 0,
        "errors": [],
    }
    if not records:
        return stats

    by_source = {record.openalex_source_id: record for record in records if record.openalex_source_id}
    by_issn = _issn_index(records)

    for source in await _load_openalex(records, stats):
        record = _match_source(source, by_source, by_issn)
        if record is None or not apply_openalex(record, source):
            continue
        stats["openalex"] += 1
        by_source.setdefault(record.openalex_source_id, record)
        for issn in record.issns:
            by_issn.setdefault(issn, record)

    for raw in await _load_doaj(records, stats):
        record = _match_doaj(raw, by_issn)
        if record is not None and apply_doaj(record, raw):
            stats["doaj"] += 1

    for record in records:
        finalize_oa(record)
        refresh_venue_id(record)
    clustering.reindex()

    stats["diamond"] = sum(1 for record in records if record.is_diamond is True)
    stats["unknown_diamond"] = sum(1 for record in records if record.is_diamond is None)
    if works is not None:
        attach_run_usage(clustering, works)
    return stats
