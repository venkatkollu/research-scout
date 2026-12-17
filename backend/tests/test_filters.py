"""Search filters: publication type, institution country and run depth."""

from __future__ import annotations

import pytest

from app.agents.plan import build_plan
from app.core.countries import resolve_country_code
from app.core.workfilter import filter_works, scope_rows_to_countries, work_bucket, work_countries
from app.export import LEAD_COLUMNS, lead_rows, to_csv


def make_work(**overrides):
    work = {
        "id": "w1",
        "title": "A title",
        "doi": "10.1000/abc",
        "year": 2023,
        "venue": "Joule",
        "venue_meta": {"name": "Joule", "venue_type": "journal"},
        "type": "article",
        "authors": [],
    }
    work.update(overrides)
    return work


def author(country="", name="Wei Zhang"):
    return {
        "name": name,
        "institutions": [{"name": "Some University", "country_code": country}] if country else [],
    }


def test_work_bucket_uses_venue_type_for_generic_articles():
    assert work_bucket(make_work()) == "article"
    assert work_bucket(make_work(type="journal-article")) == "article"
    assert work_bucket(make_work(type="review")) == "review"
    assert work_bucket(make_work(type="systematic-review")) == "review"
    assert work_bucket(make_work(type="book-chapter")) == "book"
    # OpenAlex types conference papers as "article" with a conference source.
    assert work_bucket(
        make_work(venue="Proceedings of NeurIPS", venue_meta={"name": "NeurIPS", "venue_type": "conference"})
    ) == "conference"
    # arXiv records are preprints even when upstream forgets to say so.
    assert work_bucket(
        make_work(type="article", venue="arXiv", venue_meta={"name": "arXiv", "venue_type": "unknown"})
    ) == "preprint"
    assert work_bucket(make_work(type="preprint")) == "preprint"
    assert work_bucket(make_work(type="something-new")) == "other"


def test_work_countries_only_reads_reported_institutions():
    work = make_work(authors=[author("CN"), author("US"), author()])
    assert work_countries(work) == {"CN", "US"}
    assert work_countries(make_work(authors=[author()])) == set()


def test_filter_by_country_drops_other_and_unknown_countries():
    cn = make_work(id="w1", authors=[author("CN")])
    us = make_work(id="w2", authors=[author("US")])
    unknown = make_work(id="w3", authors=[author()])

    kept, stats = filter_works([cn, us, unknown], countries=["CN"])
    assert [work["id"] for work in kept] == ["w1"]
    assert stats["dropped_country"] == 1
    assert stats["unknown_country"] == 1
    assert stats["works_in"] == 3 and stats["works_out"] == 1
    assert stats["countries"] == ["CN"]


def test_filter_by_type_and_country_together():
    inside = make_work(id="w1", type="preprint", authors=[author("DE")])
    wrong_type = make_work(id="w2", type="article", authors=[author("DE")])
    wrong_country = make_work(id="w3", type="preprint", authors=[author("FR")])

    kept, stats = filter_works([inside, wrong_type, wrong_country], countries=["DE"], work_types=["preprint"])
    assert [work["id"] for work in kept] == ["w1"]
    assert stats["dropped_type"] == 1
    assert stats["dropped_country"] == 1
    assert stats["type_counts"] == {"preprint": 2, "article": 1}


def test_no_filters_keeps_everything_and_reports_type_counts():
    works = [make_work(id="w1"), make_work(id="w2", type="review")]
    kept, stats = filter_works(works)
    assert len(kept) == 2
    assert stats["works_out"] == 2 and stats["dropped_type"] == 0
    assert stats["type_counts"] == {"article": 1, "review": 1}


def test_scope_rows_keeps_only_the_selected_country():
    authors = [
        {"full_name": "Asha Rao", "country_code": "IN"},
        {"full_name": "John Smith", "country_code": "US"},
        {"full_name": "No Country", "country_code": ""},
    ]
    papers = [
        {"author_name": "Asha Rao", "author_country_code": "IN"},
        {"author_name": "John Smith", "author_country_code": "US"},
        {"author_name": "No Country", "author_country_code": ""},
    ]

    scoped_authors, scoped_papers, stats = scope_rows_to_countries(authors, papers, ["in"])
    assert [row["full_name"] for row in scoped_authors] == ["Asha Rao"]
    assert [row["author_name"] for row in scoped_papers] == ["Asha Rao"]
    assert stats == {
        "authors_in": 3, "authors_out": 1, "papers_in": 3, "papers_out": 1,
        "authors_no_country": 1,
    }

    # No selection is the worldwide behaviour: everything passes through.
    kept_authors, kept_papers, _ = scope_rows_to_countries(authors, papers, [])
    assert len(kept_authors) == 3 and len(kept_papers) == 3


def test_lead_rows_require_a_published_email_and_sort_by_citations():
    authors = [
        {"full_name": "No Mail", "email_public": "", "citation_count": 999},
        {"full_name": "Low", "email_public": "low@uni.edu", "citation_count": 3},
        {"full_name": "High", "email_public": "high@uni.edu", "citation_count": 40},
    ]
    leads = lead_rows(authors)
    assert [row["full_name"] for row in leads] == ["High", "Low"]
    csv_text = to_csv(leads, LEAD_COLUMNS).decode("utf-8-sig")
    assert csv_text.splitlines()[0].startswith("full_name,email_public,email_source")
    assert "high@uni.edu" in csv_text


def test_resolve_country_code_trusts_an_explicit_code():
    assert resolve_country_code("CA") == "CA"  # a US state in an address, Canada when asked for
    assert resolve_country_code("Canada") == "CA"
    assert resolve_country_code("de") == "DE"
    assert resolve_country_code("united kingdom") == "GB"
    assert resolve_country_code("Atlantis") == ""


def test_plan_carries_countries_types_and_depth():
    plan = build_plan(
        {"topic": "perovskite stability", "countries": ["Canada", "CN"], "work_types": ["Preprint"], "depth": 3}
    )
    assert plan.countries == ["CA", "CN"]
    assert plan.work_types == ["preprint"]
    assert plan.depth == 3
    assert plan.deep is True
    assert plan.per_source_limit == 200
    assert plan.openalex_pages == 6
    plan_dict = plan.as_dict()
    assert plan_dict["countries"] == ["CA", "CN"]
    assert plan_dict["work_types"] == ["preprint"]
    assert plan_dict["depth"] == 3


def test_plan_defaults_keep_the_previous_behaviour():
    plan = build_plan({"topic": "perovskite stability"})
    assert plan.depth == 2 and plan.deep is False
    assert plan.countries == [] and plan.work_types == []
    assert plan.per_source_limit == 100 and plan.openalex_pages == 2


def test_plan_legacy_deep_flag_still_maps_to_exhaustive():
    plan = build_plan({"topic": "perovskite stability", "deep": True})
    assert plan.depth == 3 and plan.deep is True


def test_plan_rejects_unknown_country_and_type():
    with pytest.raises(ValueError, match="Unknown country"):
        build_plan({"topic": "perovskite stability", "countries": ["Atlantis"]})
    with pytest.raises(ValueError, match="Unknown publication type"):
        build_plan({"topic": "perovskite stability", "work_types": ["blog-post"]})


def test_plan_clamps_depth():
    assert build_plan({"topic": "perovskite stability", "depth": 9}).depth == 4
    assert build_plan({"topic": "perovskite stability", "depth": 0}).depth == 2


def test_maximum_depth_reaches_for_the_whole_pool():
    from app.config import settings as runtime_settings

    plan = build_plan({"topic": "perovskite stability", "depth": 4})
    assert plan.depth == 4
    assert plan.per_source_limit == 600
    assert plan.openalex_pages == 30
    # No explicit size means "as many works as the cap allows", not the standard 200.
    assert plan.max_works == runtime_settings.max_works_cap
    assert plan.deep is True

    kept = build_plan({"topic": "perovskite stability", "depth": 4, "max_works": 250})
    assert kept.max_works == 250, "an explicit size is still the user's choice"

    assert build_plan({"topic": "perovskite stability", "deep": True}).depth == 3
