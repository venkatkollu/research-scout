"""Author-position fields: first/last/corresponding evidence on researcher rows."""

from __future__ import annotations

from app.authors import build_author_rows, build_paper_rows
from app.export import LEAD_COLUMNS, RESEARCHER_COLUMNS, to_csv


def author(name, *, openalex_id="", corresponding=False):
    return {
        "name": name,
        "orcid": "",
        "openalex_id": openalex_id,
        "s2_id": "",
        "position": 0,
        "corresponding": corresponding,
        "affiliation": "",
        "affiliations": [],
        "email": "",
        "email_source": "",
        "institutions": [],
    }


def work(work_id, authors, *, year=2024, citations=0, title=None):
    return {
        "id": work_id,
        "title": title or f"Paper {work_id}",
        "doi": f"10.1/{work_id}",
        "arxiv_id": "",
        "year": year,
        "date": f"{year}-01-01",
        "venue": "Joule",
        "venue_meta": {"name": "Joule", "venue_type": "journal"},
        "publisher": "Elsevier",
        "type": "article",
        "is_oa": True,
        "citations": citations,
        "abstract": "",
        "url": "",
        "primary_topic": "Perovskite",
        "topics": ["Perovskite"],
        "sources": ["openalex"],
        "authors": authors,
    }


def ada_rows():
    works = [
        # three authors: Ada first and corresponding
        work("w1", [
            author("Ada Author", openalex_id="A1", corresponding=True),
            author("Bob Builder", openalex_id="B1"),
            author("Cara Cook", openalex_id="C1"),
        ], citations=50),
        # two authors: Ada last (the senior slot)
        work("w2", [
            author("Bob Builder", openalex_id="B1"),
            author("Ada Author", openalex_id="A1"),
        ], year=2023),
        # four authors: Ada third — middle of the byline
        work("w3", [
            author("Bob Builder", openalex_id="B1"),
            author("Cara Cook", openalex_id="C1"),
            author("Ada Author", openalex_id="A1"),
            author("Dan Doe", openalex_id="D1"),
        ], year=2022),
    ]
    rows = build_author_rows(
        works,
        venue_for_work=lambda w: {"venue_type": "journal", "display_name": "Joule"},
    )
    return next(row for row in rows if row["full_name"] == "Ada Author"), rows


def test_first_last_corresponding_counts_and_summary():
    row, _ = ada_rows()
    assert row["first_author_papers"] == 1
    assert row["last_author_papers"] == 1
    assert row["corresponding_papers"] == 1
    assert row["author_position_summary"] == "1st×1 · 3rd×1 · last×1"


def test_paper_positions_carry_the_byline_slot():
    row, _ = ada_rows()
    positions = {item["doi"]: item for item in row["_paper_positions"]}
    assert positions["10.1/w1"]["position"] == 1
    assert positions["10.1/w1"]["total_authors"] == 3
    assert positions["10.1/w1"]["corresponding"] is True
    assert positions["10.1/w2"]["position"] == 2
    assert positions["10.1/w2"]["corresponding"] is False
    assert positions["10.1/w3"]["position"] == 3
    assert positions["10.1/w3"]["venue_type"] == "journal"
    # Most-cited first, so the brief leads with the strongest paper.
    assert [item["doi"] for item in row["_paper_positions"]] == ["10.1/w1", "10.1/w2", "10.1/w3"]


def test_paper_positions_are_capped_and_match_paper_rows():
    authors = [author(f"P{i} Person", openalex_id=f"P{i}") for i in range(3)]
    works = [work(f"w{i}", authors, year=2020 + i, citations=i) for i in range(25)]
    row = next(r for r in build_author_rows(works) if r["full_name"] == "P0 Person")
    assert len(row["_paper_positions"]) == 20
    paper_row = next(
        item for item in build_paper_rows(works) if item["author_name"] == "P0 Person"
    )
    assert paper_row["author_position"] == 1
    assert row["_paper_positions"][0]["position"] == paper_row["author_position"]


def test_sole_author_counts_as_first_not_last():
    solo = build_author_rows([work("w1", [author("Solo Author", openalex_id="S1")])])[0]
    assert solo["first_author_papers"] == 1
    assert solo["last_author_papers"] == 0
    assert solo["author_position_summary"] == "1st×1"


def test_position_columns_are_in_the_csv_contract_and_lead_list():
    row, _ = ada_rows()
    for column in (
        "first_author_papers",
        "last_author_papers",
        "corresponding_papers",
        "author_position_summary",
    ):
        assert column in RESEARCHER_COLUMNS
        assert column in LEAD_COLUMNS
        assert column in row
    # API-only details never leak into the CSV.
    assert "_paper_positions" not in RESEARCHER_COLUMNS
    header = to_csv([row], RESEARCHER_COLUMNS).decode("utf-8-sig").splitlines()[0]
    assert "author_position_summary" in header.split(",")


def test_old_rows_without_position_fields_still_export():
    body = to_csv([{"full_name": "Old Row"}], RESEARCHER_COLUMNS).decode("utf-8-sig")
    header, values = body.splitlines()[0], body.splitlines()[1]
    assert header.split(",")[-1] == "author_position_summary"
    assert values.split(",")[-1] == ""
