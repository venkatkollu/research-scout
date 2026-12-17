"""Schema-2 export contract and venue columns on researcher/paper rows."""

from __future__ import annotations

import app.pipeline as pipeline
from app.agents.plan import build_plan
from app.authors import build_author_rows, build_paper_rows
from app.core.venues import VenueRecord
from app.export import PAPER_COLUMNS, RESEARCHER_COLUMNS, SCHEMA_VERSION, VENUE_COLUMNS, to_csv

APPENDED_PAPER_COLUMNS = [
    "venue_id", "venue_name_raw", "venue_type", "is_diamond", "apc_usd",
    "venue_homepage_url", "preprint_server", "published_version_doi",
    "work_group_id", "venue_oa_status", "venue_match_confidence", "venue_provenance",
]
APPENDED_RESEARCHER_COLUMNS = [
    "primary_venue", "top_venues", "n_journal", "n_preprint", "n_diamond_venue",
    "diamond_share", "venues_evidence",
]
APPENDED_POSITION_COLUMNS = [
    "first_author_papers", "last_author_papers", "corresponding_papers",
    "author_position_summary",
]


def make_author(name="Ada Author", openalex_id="A1"):
    return {
        "name": name,
        "orcid": "",
        "openalex_id": openalex_id,
        "s2_id": "",
        "position": 0,
        "corresponding": False,
        "affiliation": "",
        "affiliations": [],
        "email": "",
        "email_source": "",
        "institutions": [],
    }


def make_work(**overrides):
    work = {
        "id": "w1",
        "title": "A paper on perovskite stability",
        "doi": "10.1000/abc",
        "arxiv_id": "",
        "year": 2024,
        "date": "2024-01-01",
        "venue": "Joule",
        "venue_meta": {"name": "Joule", "venue_type": "journal", "issns": ["2542-4351"]},
        "publisher": "Elsevier",
        "type": "article",
        "is_oa": True,
        "citations": 10,
        "abstract": "Abstract.",
        "url": "https://doi.org/10.1000/abc",
        "primary_topic": "Perovskite",
        "topics": ["Perovskite"],
        "sources": ["openalex"],
        "authors": [make_author()],
        "merged_from": 1,
    }
    work.update(overrides)
    return work


def venue_summary(**overrides):
    summary = {
        "venue_id": "v1",
        "display_name": "Joule",
        "venue_type": "journal",
        "is_diamond": True,
        "apc_usd": 0.0,
        "homepage_url": "https://joule.example",
        "oa_status": "diamond",
        "match_confidence": 0.98,
        "provenance": {"is_diamond": {"value": True, "source": "doaj_no_apc"}},
    }
    summary.update(overrides)
    return summary


def test_schema_versions_append_without_reordering():
    assert SCHEMA_VERSION == 3
    assert PAPER_COLUMNS[:24][0] == "paper_id"
    assert PAPER_COLUMNS[:24][-1] == "sources"
    assert PAPER_COLUMNS[24:] == APPENDED_PAPER_COLUMNS
    assert RESEARCHER_COLUMNS[:29][0] == "researcher_id"
    assert RESEARCHER_COLUMNS[:29][-1] == "last_updated"
    assert RESEARCHER_COLUMNS[29:36] == APPENDED_RESEARCHER_COLUMNS
    assert RESEARCHER_COLUMNS[36:] == APPENDED_POSITION_COLUMNS
    assert len(VENUE_COLUMNS) == 35


def test_old_rows_without_venue_fields_still_render():
    body = to_csv([{"paper_id": "p1", "title": "Old paper"}], PAPER_COLUMNS).decode("utf-8-sig")
    header, values = body.splitlines()[0], body.splitlines()[1]
    assert header.split(",")[24] == "venue_id"
    # Missing venue values become blank cells, never a fabricated venue.
    assert values.split(",")[24] == ""


def test_paper_rows_carry_venue_fields_and_a_venue_object():
    rows = build_paper_rows([make_work()], venue_for_work=lambda work: venue_summary())
    row = rows[0]
    assert row["venue_id"] == "v1"
    assert row["venue_name_raw"] == "Joule"
    assert row["venue_type"] == "journal"
    assert row["is_diamond"] is True
    assert row["apc_usd"] == 0.0
    assert row["venue_homepage_url"] == "https://joule.example"
    assert row["venue_oa_status"] == "diamond"
    assert row["venue_match_confidence"] == 0.98
    assert row["work_group_id"].startswith("g")
    assert row["venue_detail"]["display_name"] == "Joule"
    assert '"doaj_no_apc"' in row["venue_provenance"]


def test_preprint_published_version_and_group_link():
    preprint = make_work(
        id="w2",
        title="Stable perovskite devices",
        doi="10.1234/journal-version",
        arxiv_id="2401.00001",
        venue="Joule 2024",
        venue_meta={"name": "arXiv", "venue_type": "preprint", "journal_ref": "Joule 2024"},
    )
    venue = venue_summary(venue_id="v2", display_name="arXiv", venue_type="preprint", is_diamond=None)
    row = build_paper_rows([preprint], venue_for_work=lambda work: venue)[0]
    assert row["preprint_server"] == "arXiv"
    assert row["published_version_doi"] == "10.1234/journal-version"
    assert row["work_group_id"].startswith("g")

    arxiv_doi = make_work(
        id="w3",
        title="Stable perovskite devices",
        doi="10.48550/arxiv.2401.00001",
        arxiv_id="2401.00001",
        venue_meta={"name": "arXiv", "venue_type": "preprint", "journal_ref": ""},
    )
    arxiv_row = build_paper_rows([arxiv_doi], venue_for_work=lambda work: venue)[0]
    assert arxiv_row["published_version_doi"] == ""
    # Same title+year => same group, even across the two records.
    assert arxiv_row["work_group_id"] == row["work_group_id"]


def test_researcher_venue_columns_are_derived_from_their_papers():
    journal = venue_summary()
    preprint = venue_summary(
        venue_id="v2", display_name="arXiv", venue_type="preprint",
        is_diamond=None, homepage_url="https://arxiv.org",
    )
    works = [
        make_work(id="w1", doi="10.1/a", venue_meta={"name": "Joule", "venue_type": "journal"}),
        make_work(id="w2", doi="10.1/b", venue="Stable devices",
                  venue_meta={"name": "arXiv", "venue_type": "preprint"}),
        make_work(id="w3", doi="10.1/c", venue="Unknown",
                  venue_meta={"name": "Unknown", "venue_type": "unknown"}),
    ]
    lookup = {"w1": journal, "w2": preprint, "w3": None}
    row = build_author_rows(works, venue_for_work=lambda work: lookup.get(work["id"]))[0]
    assert row["paper_count"] == 3
    assert row["primary_venue"] == "Joule"
    assert row["top_venues"] == "Joule (journal) | arXiv (preprint)"
    assert row["n_journal"] == 1
    assert row["n_preprint"] == 1
    assert row["n_diamond_venue"] == 1
    assert row["diamond_share"] == 0.33
    assert "diamond" in row["venues_evidence"]
    assert row["venue_detail"]["venue_id"] == "v1"


def test_venue_columns_are_blank_when_no_venue_is_resolved():
    row = build_author_rows([make_work()])[0]
    assert row["primary_venue"] == ""
    assert row["n_journal"] == 0
    assert row["diamond_share"] == 0.0
    assert row["venue_detail"] is None
    assert row["_venue_ids"] == ""


def test_researcher_rows_list_every_venue_they_published_in():
    """The Venues tab opens a journal's researchers through this join key."""
    journal = venue_summary()
    preprint = venue_summary(
        venue_id="v2", display_name="arXiv", venue_type="preprint",
        is_diamond=None, homepage_url="https://arxiv.org",
    )
    works = [
        make_work(id="w1", doi="10.1/a"),
        make_work(id="w2", doi="10.1/b", venue_meta={"name": "arXiv", "venue_type": "preprint"}),
        make_work(id="w3", doi="10.1/c"),  # same venue as w1, listed once
    ]
    lookup = {"w1": journal, "w2": preprint, "w3": journal}
    row = build_author_rows(works, venue_for_work=lambda work: lookup.get(work["id"]))[0]
    assert row["_venue_ids"] == "v1;v2"
    # API-only: the CSV contract is unchanged.
    assert "_venue_ids" not in RESEARCHER_COLUMNS
    header = to_csv([row], RESEARCHER_COLUMNS).decode("utf-8-sig").splitlines()[0]
    assert "v1" not in header


def test_export_regenerates_venues_csv(monkeypatch):
    venue_row = VenueRecord(display_name="Joule", venue_type="journal").as_row()
    monkeypatch.setattr(
        pipeline,
        "get_artifact",
        lambda job_id: {"authors": [], "papers": [], "venues": [venue_row]},
    )
    body = pipeline.regenerate_csv("job1", "venues")
    assert body is not None
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert "Joule" in text
    assert text.splitlines()[0].startswith("venue_id,display_name")


def test_plan_records_the_venue_toggle():
    plan = build_plan({"topic": "perovskite stability", "venue_enrich": False})
    assert plan.venue_enrich is False
    assert plan.as_dict()["venue_enrich"] is False
