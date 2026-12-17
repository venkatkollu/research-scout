"""Venue URL resolution and verification tests. No real network is touched."""

from __future__ import annotations

from app.agents import venue_urls
from app.agents.venue_enrich import apply_doaj, apply_openalex
from app.agents.venue_urls import verify_venues
from app.core.venues import (
    VenueClustering,
    VenueRecord,
    VenueSignal,
    resolve_homepage,
    resolve_submission,
)


def test_homepage_priority_order():
    record = VenueRecord(
        display_name="Journal of Testing",
        doaj_homepage_url="https://doaj.example/journal",
        openalex_homepage_url="https://openalex.example/journal",
        wikidata_url="https://wikidata.example/journal",
    )
    assert resolve_homepage(record) == ("https://doaj.example/journal", "doaj")

    record.doaj_homepage_url = ""
    assert resolve_homepage(record) == ("https://openalex.example/journal", "openalex")

    record.openalex_homepage_url = ""
    assert resolve_homepage(record) == ("https://wikidata.example/journal", "wikidata")


def test_static_table_outranks_wikidata_for_preprint_servers():
    record = VenueRecord(display_name="bioRxiv", wikidata_url="https://wikidata.example/biorxiv")
    assert resolve_homepage(record) == ("https://www.biorxiv.org", "static_table")
    submission, source = resolve_submission(record)
    assert source == "static_table"
    assert submission.endswith("submit-a-manuscript")

    arxiv = VenueRecord(display_name="arXiv")
    assert resolve_homepage(arxiv) == ("https://arxiv.org", "static_table")
    assert resolve_submission(arxiv) == ("https://arxiv.org/submit", "static_table")


def test_no_evidence_means_no_url():
    record = VenueRecord(display_name="Some Venue")
    assert resolve_homepage(record) == ("", "")
    assert resolve_submission(record) == ("", "")


def test_doaj_ref_supplies_homepage_submission_and_publisher():
    record = VenueRecord(display_name="Journal of Testing")
    apply_doaj(record, {
        "id": "doaj-1",
        "bibjson": {
            "title": "Journal of Testing",
            "publisher": {"name": "Test Press", "country": "US"},
            "ref": {
                "journal": "https://journal.example",
                "author_instructions": "https://journal.example/for-authors",
            },
        },
    })
    assert record.doaj_homepage_url == "https://journal.example"
    assert record.doaj_submission_url == "https://journal.example/for-authors"
    assert record.publisher == "Test Press"
    assert record.publisher_country == "US"
    assert resolve_homepage(record) == ("https://journal.example", "doaj")


def test_openalex_homepage_is_captured_but_not_verified_yet():
    record = VenueRecord(display_name="Joule")
    apply_openalex(record, {
        "id": "https://openalex.org/S1",
        "display_name": "Joule",
        "homepage_url": "https://www.cell.com/joule/home",
    })
    assert record.openalex_homepage_url == "https://www.cell.com/joule/home"
    assert record.homepage_url == ""  # resolution happens in the dedicated stage


async def test_verified_url_records_status_and_timestamp():
    record = VenueRecord(
        display_name="Journal X",
        openalex_homepage_url="https://journal.example",
    )
    clustering = VenueClustering([record])
    seen: list[str] = []

    async def fake_verifier(url: str) -> dict:
        seen.append(url)
        return {"status": "200", "verified_at": "2026-12-07T10:00:00Z"}

    stats = await verify_venues(clustering, verifier=fake_verifier)
    assert seen == ["https://journal.example"]
    assert record.homepage_url == "https://journal.example"
    assert record.url_source == "openalex"
    assert record.url_status == "200"
    assert record.url_verified_at == "2026-12-07T10:00:00Z"
    assert stats == {
        "resolved": 1, "verified": 1, "blocked": 0, "unreachable": 0, "failed": 0,
        "skipped": 0,
    }


async def test_dead_url_is_kept_and_flagged_never_replaced():
    record = VenueRecord(
        display_name="Journal X",
        doaj_homepage_url="https://dead.example/journal",
    )
    clustering = VenueClustering([record])

    async def fake_verifier(url: str) -> dict:
        return {"status": "unreachable", "verified_at": "2026-12-07T10:00:00Z"}

    stats = await verify_venues(clustering, verifier=fake_verifier)
    assert record.homepage_url == "https://dead.example/journal"
    assert record.url_source == "doaj"
    assert record.url_status == "unreachable"
    assert record.url_verified_at == "2026-12-07T10:00:00Z"
    assert stats["unreachable"] == 1


async def test_ambiguous_venue_is_never_given_a_single_homepage():
    record = VenueRecord(
        display_name="SciNexus",
        openalex_homepage_url="https://maybe.example/scinexus",
        ambiguous=True,
        candidates=[{"venue_id": "v1", "display_name": "SciNexus Letters", "evidence": "issn:1"}],
    )
    clustering = VenueClustering([record])

    async def fake_verifier(url: str) -> dict:
        raise AssertionError("an ambiguous venue must not be verified or picked")

    stats = await verify_venues(clustering, verifier=fake_verifier)
    assert record.homepage_url == ""
    assert record.url_source == ""
    assert stats["resolved"] == 0


async def test_verifier_exception_degrades_to_unreachable():
    record = VenueRecord(
        display_name="Journal X",
        openalex_homepage_url="https://journal.example",
    )
    clustering = VenueClustering([record])

    async def broken(url: str) -> dict:
        raise RuntimeError("network down")

    stats = await verify_venues(clustering, verifier=broken)
    assert record.homepage_url == "https://journal.example"
    assert record.url_status == "unreachable"
    assert stats["unreachable"] == 1


async def test_blocked_url_is_counted_separately():
    record = VenueRecord(display_name="Journal X", doaj_homepage_url="https://publisher.example/x")
    clustering = VenueClustering([record])

    async def fake_verifier(url: str) -> dict:
        return {"status": "blocked", "verified_at": "2026-12-07T10:00:00Z"}

    stats = await verify_venues(clustering, verifier=fake_verifier)
    assert record.homepage_url == "https://publisher.example/x"
    assert record.url_status == "blocked"
    assert stats["blocked"] == 1
    assert stats["verified"] == 0
    assert stats["failed"] == 0


class _Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _Bucket:
    async def take(self) -> None:
        return None


class _HeadOnlyClient:
    """A client whose HEAD returns ``code``; any GET is a test failure."""

    def __init__(self, code: int) -> None:
        self.code = code
        self.heads: list[str] = []

    async def head(self, url: str, **_: object) -> _Response:
        self.heads.append(url)
        return _Response(self.code)

    def stream(self, *args: object, **kwargs: object):
        raise AssertionError("403 must not be retried with GET")


async def test_probe_treats_403_as_blocked_without_get_retry(monkeypatch):
    fake = _HeadOnlyClient(403)
    monkeypatch.setattr(venue_urls, "client", lambda: fake)
    monkeypatch.setattr(venue_urls, "bucket_for", lambda host: _Bucket())

    assert await venue_urls._probe("https://publisher.example/x") == "blocked"
    assert fake.heads == ["https://publisher.example/x"]


async def test_verify_limit_keeps_highest_evidence_venues(monkeypatch):
    def record(name: str, signals: int) -> VenueRecord:
        rec = VenueRecord(
            display_name=name,
            openalex_homepage_url=f"https://{name.lower().replace(' ', '-')}.example",
        )
        rec.signals = [VenueSignal(name=name) for _ in range(signals)]
        return rec

    quiet, busy = record("Quiet Journal", 1), record("Busy Journal", 5)
    clustering = VenueClustering([quiet, busy])
    seen: list[str] = []

    async def fake_verifier(url: str) -> dict:
        seen.append(url)
        return {"status": "200", "verified_at": "2026-12-07T10:00:00Z"}

    stats = await verify_venues(clustering, verifier=fake_verifier, limit=1)
    assert seen == ["https://busy-journal.example"]
    assert busy.url_status == "200"
    assert quiet.url_status == ""  # URL kept, but deliberately unverified
    assert stats["skipped"] == 1
    assert stats["resolved"] == 2
