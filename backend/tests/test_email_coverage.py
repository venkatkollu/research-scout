"""Email coverage: PDF locations, Europe PMC IDs, the cross-run memory, auto caps."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from app.agents import email_enrich
from app.core import pdf, pmc
from app.core.dedupe import dedupe
from app.core.http import FetchError
from app.store import known_author_emails, remember_author_email
from app.tools import openalex


def make_author(name: str, **kwargs: Any) -> dict[str, Any]:
    author: dict[str, Any] = {
        "name": name, "orcid": "", "openalex_id": "", "position": 0,
        "corresponding": False, "affiliation": "", "affiliations": [],
        "email": "", "email_source": "", "institutions": [],
    }
    author.update(kwargs)
    return author


def make_work(**kwargs: Any) -> dict[str, Any]:
    work: dict[str, Any] = {
        "id": kwargs.get("id") or kwargs.get("doi") or "w1",
        "doi": kwargs.get("doi", "10.1000/abc"),
        "arxiv_id": kwargs.get("arxiv_id", ""),
        "pmcid": kwargs.get("pmcid", ""),
        "title": kwargs.get("title", "A paper"),
        "year": kwargs.get("year", 2020),
        "citations": kwargs.get("citations", 0),
        "sources": kwargs.get("sources", ["openalex"]),
        "authors": kwargs.get("authors", []),
        "pdf_urls": kwargs.get("pdf_urls", []),
        "venue_meta": {},
    }
    return work


# ---------------------------------------------------------------- OA PDF copies

def test_openalex_records_every_free_pdf_copy():
    raw = {
        "id": "https://openalex.org/W1",
        "title": "A paper",
        "best_oa_location": {"pdf_url": "https://repo.edu/1.pdf", "landing_page_url": "https://repo.edu/1"},
        "locations": [
            {"pdf_url": "https://repo.edu/1.pdf"},
            {"pdf_url": "https://pmc.ncbi.nlm.nih.gov/2.pdf"},
            {"landing_page_url": "https://publisher.com/page"},
        ],
    }
    work = openalex.convert(raw)
    assert work is not None
    assert work["pdf_urls"] == [
        "https://repo.edu/1.pdf", "https://pmc.ncbi.nlm.nih.gov/2.pdf",
    ]


def test_dedupe_unions_pdf_urls():
    base = make_work(id="w1", doi="10.1/x", pdf_urls=["https://a.edu/1.pdf"], sources=["openalex"])
    other = make_work(id="w2", doi="10.1/x", pdf_urls=["https://b.edu/2.pdf"], sources=["crossref"])
    works, _ = dedupe([base, other])
    assert works[0]["pdf_urls"] == ["https://a.edu/1.pdf", "https://b.edu/2.pdf"]


def test_unpaywall_lists_every_pdf_location():
    payload = {
        "best_oa_location": {"url_for_pdf": "https://one.edu/1.pdf", "url": "https://one.edu/1"},
        "oa_locations": [
            {"url": "https://two.edu/2.pdf"},
            {"url": "https://three.edu/landing"},
            {"url_for_pdf": "https://four.edu/4.pdf"},
        ],
    }
    assert pdf.unpaywall_pdf_urls(payload) == [
        "https://one.edu/1.pdf", "https://two.edu/2.pdf", "https://four.edu/4.pdf",
    ]
    assert pdf.unpaywall_pdf_urls(payload, limit=1) == ["https://one.edu/1.pdf"]


async def test_pdf_pass_falls_through_to_a_readable_copy(monkeypatch):
    async def fake_bytes(url, **_):
        if "dead" in url:
            raise FetchError(url, 403, "forbidden")
        return b"%PDF-good"

    monkeypatch.setattr(pdf, "fetch_bytes", fake_bytes)
    monkeypatch.setattr(pdf, "extract_emails_from_pdf", lambda data, max_pages=3: ["a@b.edu"])

    emails = await pdf.emails_for_urls(
        ["https://dead.edu/x.pdf", "https://ok.edu/x.pdf", "https://page.edu/landing"]
    )
    assert emails == ["a@b.edu"]


async def test_pdf_pass_prefers_locations_before_unpaywall(monkeypatch):
    seen: list[str] = []

    async def fake_unpaywall(doi):
        seen.append("unpaywall")
        return ["https://unpaywall.edu/x.pdf"]

    async def fake_bytes(url, **_):
        seen.append(url)
        return b"%PDF-good"

    monkeypatch.setattr(pdf, "unpaywall_locations", fake_unpaywall)
    monkeypatch.setattr(pdf, "fetch_bytes", fake_bytes)
    monkeypatch.setattr(pdf, "extract_emails_from_pdf", lambda data, max_pages=3: ["a@b.edu"])
    monkeypatch.setattr(pdf, "_cached_list", lambda key: None)
    monkeypatch.setattr(pdf, "_remember", lambda key, values: None)

    emails = await pdf.emails_for_work(
        f"10.9999/{uuid.uuid4().hex}", ["https://openalex.edu/x.pdf"]
    )
    assert emails == ["a@b.edu"]
    assert seen == ["https://openalex.edu/x.pdf"], "Unpaywall is only asked when the known copies fail"


def test_layout_extraction_rescues_textless_pdfs(monkeypatch):
    def fake_text(data, max_pages, mode):
        return "" if mode is None else "Corresponding: zhao@cqu.edu.cn"

    monkeypatch.setattr(pdf, "_extract_text", fake_text)
    assert pdf.extract_emails_from_pdf(b"%PDF", max_pages=2) == ["zhao@cqu.edu.cn"]


# ---------------------------------------------------------------- Europe PMC ids

async def test_europepmc_resolves_pmcid_and_pdf_links(monkeypatch):
    payload = {
        "resultList": {"result": [{
            "pmcid": "PMC7156144",
            "fullTextUrlList": {"fullTextUrl": [
                {"url": "https://europepmc.org/articles/PMC7156144?pdf=render"},
                {"url": "https://europepmc.org/articles/PMC7156144.pdf"},
            ]},
        }]}
    }

    async def fake_json(url, **kwargs):
        assert url == pmc.EPMC_SEARCH
        return payload, False

    monkeypatch.setattr(pmc, "get_json", fake_json)
    pmcid_value, urls = await pmc.lookup_doi("10.1016/j.cell.2019.01.001")
    assert pmcid_value == "PMC7156144"
    assert urls == ["https://europepmc.org/articles/PMC7156144.pdf"]


async def test_resolve_pmcids_fills_ids_only_where_missing(monkeypatch):
    async def fake_lookup(doi):
        return "PMC1234567", ["https://host/1.pdf"]

    monkeypatch.setattr(pmc, "lookup_doi", fake_lookup)
    known = make_work(doi="10.1/known", pmcid="PMC999", authors=[make_author("Ada Byron")])
    missing = make_work(doi="10.1/missing", authors=[make_author("Ada Byron")])
    done = make_work(doi="10.1/done", authors=[make_author("Ada Byron", email="a@b.edu")])

    gained = await email_enrich.resolve_pmcids([known, missing, done])
    assert gained == 1
    assert missing["pmcid"] == "PMC1234567"
    assert missing["pdf_urls"] == ["https://host/1.pdf"]
    assert known["pmcid"] == "PMC999"
    assert done["pmcid"] == "", "an author who already has an address needs no new lookup"


# ---------------------------------------------------------------- email memory

def test_email_memory_never_downgrades_provenance():
    key = f"orcid:memory-{uuid.uuid4().hex}"
    assert remember_author_email(key, "strong@uni.edu", "orcid") is True
    assert remember_author_email(key, "weak@uni.edu", "web") is False
    assert known_author_emails([key])[key] == {"email": "strong@uni.edu", "source": "orcid"}
    # Equal provenance keeps the address seen first: the memory stays stable.
    assert remember_author_email(key, "other@uni.edu", "pmc") is False
    # A stronger source does replace a weaker one.
    weak = f"doi:10.5555/{uuid.uuid4().hex}|name:ada byron"
    assert remember_author_email(weak, "guess@web.edu", "web") is True
    assert remember_author_email(weak, "exact@uni.edu", "pmc") is True
    assert known_author_emails([weak])[weak]["email"] == "exact@uni.edu"


def test_apply_email_memory_uses_orcid_and_paper_keys():
    author = make_author("Ada Byron", orcid="0000-0002-1825-0097")
    work = make_work(doi="10.5555/memory", authors=[author])
    remember_author_email("orcid:0000-0002-1825-0097", "ada@calc.edu", "orcid")
    remember_author_email("doi:10.5555/memory|name:ada byron", "ada@calc.edu", "orcid")

    assert email_enrich.apply_email_memory([work]) == 1
    assert author["email"] == "ada@calc.edu"
    assert author["email_source"] == "orcid"


def test_remember_found_emails_files_new_addresses():
    tag = uuid.uuid4().hex
    author = make_author("Grace Hopper", orcid=f"memory-{tag}", email="grace@navy.mil")
    author["email_source"] = "pdf"
    work = make_work(doi=f"10.5555/{tag}", authors=[author])
    paper_key = f"doi:10.5555/{tag}|name:grace hopper"

    assert email_enrich.remember_found_emails([work]) >= 1
    known = known_author_emails([f"orcid:memory-{tag}", paper_key])
    assert known[paper_key]["email"] == "grace@navy.mil"
    assert known[paper_key]["source"] == "pdf"


def test_memory_ignores_ambiguous_keys():
    assert email_enrich._author_keys({"doi": "", "arxiv_id": ""}, make_author("Nobody")) == []


# ---------------------------------------------------------------- caps and budget

def test_caps_scale_up_to_the_run_and_rank_by_missing_authors():
    thin = make_work(id="a", citations=9000, authors=[make_author("A", email="a@x.edu")])
    wide = make_work(id="b", citations=10, authors=[make_author("B1"), make_author("B2")])
    single = make_work(id="c", citations=50, authors=[make_author("C")])

    ranked = email_enrich._ranked([(thin, "1"), (wide, "2"), (single, "3")], cap=1)
    assert [work["id"] for work, _ in ranked] == ["b", "c", "a"]
    assert len(ranked) == 3, "the cap is a floor, not a truncation"


def test_budget_expires(monkeypatch):
    budget = email_enrich.Budget(seconds=0.01)
    asyncio.run(asyncio.sleep(0.02))
    assert budget.expired() is True
    assert email_enrich.Budget(seconds=0).expired() is False
