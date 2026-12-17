"""Venue URLs: resolve an evidenced homepage/submission URL and verify it politely.

Resolution is strict priority order (DOAJ > OpenAlex > Crossref > static preprint table >
Wikidata), and only on records that are not ambiguous. Verification is one HEAD with a
GET fallback when HEAD is not implemented, 5s timeout, per-host limiter and a global
concurrency cap of 8. Results are cached for 30 days by URL hash. A dead URL is kept and
flagged ``unreachable``; a bot wall (HTTP 403) is kept and flagged ``blocked`` and is not
retried with GET, because the content is behind an anti-crawler response either way. A
non-2xx/non-3xx status is kept as its raw code and counted ``failed``. Nothing is ever
replaced by a guess and no URL problem fails the job.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import httpx

from ..core import activity
from ..core.http import FetchError, bucket_for, client, get_json
from ..core.venues import VenueClustering, VenueRecord, resolve_homepage, resolve_submission
from ..store import cache_get, cache_put

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"

URL_VERIFY_TTL = 30 * 24 * 3600
VERIFY_TIMEOUT = 5.0
VERIFY_CONCURRENCY = 8
# Big runs can cluster hundreds of venues; verifying the tail costs time for no real
# benefit. Highest-evidence venues (most in-run signals) are verified first.
VERIFY_LIMIT = 150
UNREACHABLE = "unreachable"
BLOCKED = "blocked"

Verifier = Callable[[str], Awaitable[dict[str, Any]]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _cache_key(url: str) -> str:
    return "urlverify:" + hashlib.sha256(url.encode()).hexdigest()


async def _probe(url: str) -> str:
    """One HEAD, falling back to a streamed GET only when HEAD is not implemented.

    A 403 is an anti-bot wall, not a broken link: retrying with GET usually returns the
    same code and doubles the run's request count, so it is reported as ``blocked``.
    """
    host = httpx.URL(url).host or ""
    await bucket_for(host).take()
    started = time.monotonic()
    try:
        response = await client().head(url, timeout=VERIFY_TIMEOUT, follow_redirects=True)
        code = response.status_code
        activity.record(url, method="HEAD", status=code, ms=_elapsed(started))
        if code == 403:
            return BLOCKED
        if code in (405, 501):
            started = time.monotonic()
            async with client().stream(
                "GET", url, timeout=VERIFY_TIMEOUT, follow_redirects=True
            ) as streamed:
                code = streamed.status_code
            activity.record(url, method="GET", status=code, ms=_elapsed(started))
            if code == 403:
                return BLOCKED
    except httpx.HTTPError as exc:
        activity.record(url, method="HEAD", ms=_elapsed(started), error=type(exc).__name__)
        return UNREACHABLE
    return str(code) if code else UNREACHABLE


async def verify_url(url: str) -> dict[str, Any]:
    """Return ``{"status", "verified_at"}``, cached by URL hash for 30 days."""
    key = _cache_key(url)
    cached = cache_get(key, URL_VERIFY_TTL)
    if cached:
        try:
            stored = json.loads(cached)
        except ValueError:
            stored = None
        if isinstance(stored, dict) and "status" in stored:
            return stored
    result = {"status": await _probe(url), "verified_at": _now()}
    cache_put(key, json.dumps(result))
    return result


async def verify_venues(
    clustering: VenueClustering,
    *,
    verifier: Verifier = verify_url,
    concurrency: int = VERIFY_CONCURRENCY,
    limit: int = VERIFY_LIMIT,
) -> dict[str, int]:
    """Resolve and verify one URL per venue. Ambiguous venues are left URL-free."""
    stats = {
        "resolved": 0, "verified": 0, "blocked": 0, "unreachable": 0, "failed": 0,
        "skipped": 0,
    }
    semaphore = asyncio.Semaphore(concurrency)
    targets: list[VenueRecord] = []

    for record in clustering.venues:
        if record.ambiguous:
            continue  # never auto-pick one homepage among possible matches
        homepage, source = resolve_homepage(record)
        if not homepage:
            continue
        record.homepage_url = homepage
        record.url_source = source
        submission, _ = resolve_submission(record)
        if submission:
            record.submission_url = submission
        targets.append(record)
        stats["resolved"] += 1

    # Verify in-run venues first; the tail beyond the cap keeps its URL but no status.
    targets.sort(
        key=lambda record: (-len(record.signals), record.display_name.casefold(), record.venue_id)
    )
    if len(targets) > limit:
        stats["skipped"] = len(targets) - limit
        targets = targets[:limit]

    async def check(record: VenueRecord) -> None:
        async with semaphore:
            try:
                result = await verifier(record.homepage_url)
            except Exception:  # noqa: BLE001 — a verifier failure must not fail the job
                result = {"status": UNREACHABLE, "verified_at": _now()}
        record.url_status = str(result.get("status") or UNREACHABLE)
        record.url_verified_at = str(result.get("verified_at") or _now())

    if targets:
        await asyncio.gather(*(check(record) for record in targets), return_exceptions=True)

    for record in targets:
        if record.url_status == UNREACHABLE:
            stats["unreachable"] += 1
        elif record.url_status == BLOCKED:
            stats["blocked"] += 1
        elif record.url_status.startswith(("2", "3")):
            stats["verified"] += 1
        else:
            stats["failed"] += 1
    return stats


# --------------------------------------------------------------------------- Wikidata

def _wikidata_query(issns: list[str]) -> str:
    values = " ".join(f'"{issn}"' for issn in issns)
    return (
        "SELECT ?issn ?item ?site WHERE { "
        f"VALUES ?issn {{ {values} }} "
        "?item wdt:P236 ?issn . "
        "OPTIONAL { ?item wdt:P856 ?site . } }"
    )


async def load_wikidata_urls(clustering: VenueClustering, *, limit: int = 100) -> int:
    """Attach official websites (P856) and QIDs (P236 -> item) for identified venues.

    Free and keyless. Returns how many venue records gained a website. Failures are
    swallowed: Wikidata is a last-resort URL source, not a dependency.
    """
    by_issn: dict[str, VenueRecord] = {}
    issns: list[str] = []
    for record in clustering.venues:
        if record.ambiguous or record.wikidata_url:
            continue
        for issn in record.issns:
            if issn not in by_issn:
                by_issn[issn] = record
                issns.append(issn)
    issns = issns[:limit]
    if not issns:
        return 0

    found = 0
    for start in range(0, len(issns), 50):
        batch = issns[start : start + 50]
        try:
            payload, _ = await get_json(
                WIKIDATA_SPARQL,
                params={"query": _wikidata_query(batch), "format": "json"},
                headers={"Accept": "application/sparql-results+json"},
            )
        except FetchError:
            continue
        for row in (payload.get("results") or {}).get("bindings") or []:
            issn = (row.get("issn") or {}).get("value") or ""
            record = by_issn.get(issn)
            if record is None:
                continue
            item = (row.get("item") or {}).get("value") or ""
            if item and not record.wikidata_qid:
                record.wikidata_qid = item.rsplit("/", 1)[-1]
            site = (row.get("site") or {}).get("value") or ""
            if site.startswith(("http://", "https://")) and not record.wikidata_url:
                record.wikidata_url = site
                found += 1
    return found
