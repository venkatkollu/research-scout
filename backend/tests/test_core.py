"""Unit tests for the parts where a bug silently produces wrong data."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from app.authors import build_author_rows, build_paper_rows
from app.core.affiliations import institution_name_from_affiliation
from app.core.countries import parse_country
from app.core.dedupe import dedupe
from app.core.emails import email_for_author, extract_emails
from app.core.names import arxiv_id_from, norm_doi, title_key
from app.export import RESEARCHER_COLUMNS, to_csv
from app.tools import doaj, hal, pubmed


def make_work(**overrides):
    work = {
        "id": "w1",
        "title": "Stability of perovskite solar cells",
        "doi": "10.1000/abc",
        "arxiv_id": "",
        "year": 2023,
        "date": "2023-04-01",
        "venue": "Joule",
        "publisher": "Elsevier",
        "type": "article",
        "is_oa": True,
        "citations": 10,
        "abstract": "An abstract.",
        "url": "https://doi.org/10.1000/abc",
        "primary_topic": "Perovskite Solar Cells",
        "topics": ["Perovskite Solar Cells"],
        "sources": ["openalex"],
        "authors": [],
        "merged_from": 1,
    }
    work.update(overrides)
    return work


def make_author(name, country="", institution="", openalex_id="", orcid="", ror=""):
    return {
        "name": name,
        "orcid": orcid,
        "openalex_id": openalex_id,
        "s2_id": "",
        "position": 0,
        "corresponding": False,
        "affiliation": institution,
        "institutions": [
            {
                "name": institution,
                "ror": ror,
                "openalex_id": "",
                "country_code": country,
            }
        ]
        if institution
        else [],
    }


def test_normalisation_helpers():
    assert norm_doi("https://doi.org/10.1000/ABC.") == "10.1000/abc"
    assert norm_doi("doi:10.48550/arXiv.2401.00001") == "10.48550/arxiv.2401.00001"
    assert arxiv_id_from("http://arxiv.org/abs/2401.00001v2") == "2401.00001"
    assert arxiv_id_from("10.48550/arXiv.2401.00001") == "2401.00001"
    assert title_key("Stability of Perovskite Solar Cells!") == title_key("stability of perovskite solar cells")


def test_country_parsing_handles_affiliation_tails():
    assert parse_country("Department of Chemistry, Northwestern University, Evanston, IL 60208, USA.") == "US"
    assert parse_country("Institute of Physics, Chinese Academy of Sciences, Beijing 100190, China") == "CN"
    assert parse_country("ETH Zürich, Zürich, Switzerland") == "CH"
    assert parse_country("Somewhere with no country") is None
    # A US state code must never be mistaken for a country.
    assert parse_country("Cambridge, MA") is None


def test_institution_extraction_strips_departments():
    assert (
        institution_name_from_affiliation(
            "Department of Chemistry, Northwestern University, Evanston, IL 60208, USA."
        )
        == "Northwestern University"
    )
    assert "University of Oxford" in institution_name_from_affiliation(
        "Clarendon Laboratory, Department of Physics, University of Oxford, Oxford OX1 3PU, UK"
    )


def test_dedupe_merges_by_doi_and_keeps_richest_fields():
    openalex = make_work(citations=12, abstract="short")
    crossref = make_work(
        sources=["crossref"],
        citations=8,
        abstract="a much longer abstract that describes the same work in more detail",
        venue="Joule (online)",
        type="journal-article",
    )
    works, stats = dedupe([openalex, crossref])
    assert len(works) == 1
    assert stats["by_doi"] == 1
    merged = works[0]
    assert merged["citations"] == 12
    assert merged["abstract"].startswith("a much longer")
    assert merged["sources"] == ["crossref", "openalex"]


def test_dedupe_matches_arxiv_preprint_to_published_doi_by_title():
    preprint = make_work(doi="", arxiv_id="2401.00001", sources=["arxiv"], year=2024, title="Stable perovskite devices")
    published = make_work(doi="10.1000/xyz", sources=["crossref"], year=2024, title="Stable perovskite devices.")
    works, stats = dedupe([preprint, published])
    assert len(works) == 1
    assert stats["by_title"] == 1
    assert works[0]["doi"] == "10.1000/xyz"
    assert works[0]["arxiv_id"] == "2401.00001"


def test_dedupe_does_not_merge_different_papers():
    first = make_work(doi="10.1000/one", title="Perovskite stability under heat", year=2023)
    second = make_work(doi="10.1000/two", title="Perovskite stability under humidity", year=2023)
    works, _ = dedupe([first, second])
    assert len(works) == 2


def test_author_clustering_uses_openalex_ids_and_does_not_cross_institutions():
    work_a = make_work(
        id="w1",
        doi="10.1000/a",
        authors=[
            make_author("Wei Zhang", "CN", "Tsinghua University", openalex_id="A1"),
            make_author("Ana Silva", "BR", "University of São Paulo", openalex_id="A2"),
        ],
    )
    work_b = make_work(
        id="w2",
        doi="10.1000/b",
        title="Another paper on perovskite stability",
        authors=[
            make_author("Wei Zhang", "US", "MIT", openalex_id="A9"),
            make_author("Ana Silva", "BR", "University of São Paulo", openalex_id="A2"),
        ],
    )
    rows = build_author_rows([work_a, work_b])
    zhang = [row for row in rows if row["full_name"] == "Wei Zhang"]
    assert len(zhang) == 2, "same name at different institutions must stay separate"
    assert {row["country_code"] for row in zhang} == {"CN", "US"}
    silva = next(row for row in rows if row["full_name"] == "Ana Silva")
    assert silva["paper_count"] == 2
    assert silva["country_code"] == "BR"
    assert silva["country_source"] == "paper_affiliation"


def test_country_prefers_most_recent_affiliation():
    older = make_work(id="w1", doi="10.1/x", year=2019, authors=[make_author("Solo Author", "GB", "University of Leeds", openalex_id="A5", ror="https://ror.org/024mrxd33")])
    newer = make_work(id="w2", doi="10.1/y", year=2024, authors=[make_author("Solo Author", "US", "Stanford University", openalex_id="A5", ror="https://ror.org/00f54p054")])
    rows = build_author_rows([older, newer])
    assert len(rows) == 1
    assert rows[0]["country_code"] == "US"
    assert rows[0]["country_source"] == "openalex_institution"
    assert rows[0]["country_confidence"] >= 0.8
    assert rows[0]["institution"] == "Stanford University"


def test_unresolved_country_stays_blank():
    work = make_work(authors=[make_author("Nobody Known")])
    rows = build_author_rows([work])
    assert rows[0]["country_code"] == ""
    assert rows[0]["country"] == ""
    assert rows[0]["country_confidence"] == 0.0


def test_pubmed_converts_affiliations_orcid_and_doi():
    xml = """<PubmedArticleSet><PubmedArticle><MedlineCitation>
      <PMID>36927962</PMID>
      <Article><Journal><JournalIssue><PubDate><Year>2023</Year><Month>Mar</Month><Day>16</Day></PubDate></JournalIssue><Title>Scientific reports</Title></Journal>
        <ArticleTitle>Perovskite photovoltaics: stability and scalability.</ArticleTitle>
        <ELocationID EIdType="doi">10.1038/S41598-023-31512-Z</ELocationID>
        <Abstract><AbstractText Label="BACKGROUND">Cells must be stable.</AbstractText></Abstract>
        <AuthorList><Author><LastName>Tao</LastName><ForeName>Shuxia</ForeName>
          <Identifier Source="ORCID">0000-0002-3658-8497</Identifier>
          <AffiliationInfo><Affiliation>Applied Physics, Eindhoven University of Technology, 5600 MB, The Netherlands.</Affiliation></AffiliationInfo>
        </Author></AuthorList>
        <PublicationTypeList><PublicationType>Review</PublicationType></PublicationTypeList>
      </Article>
      <MeshHeadingList><MeshHeading><DescriptorName>Perovskite</DescriptorName></MeshHeading></MeshHeadingList>
    </MedlineCitation></PubmedArticle></PubmedArticleSet>"""
    work = pubmed.convert(ET.fromstring(xml).find("PubmedArticle"))
    assert work is not None
    assert work["title"] == "Perovskite photovoltaics: stability and scalability"
    assert work["doi"] == "10.1038/s41598-023-31512-z"
    assert work["year"] == 2023 and work["date"] == "2023-03-16"
    assert work["type"] == "review"
    assert work["abstract"] == "BACKGROUND: Cells must be stable."
    author = work["authors"][0]
    assert author["name"] == "Shuxia Tao"
    assert author["orcid"] == "0000-0002-3658-8497"
    assert author["institutions"][0]["country_code"] == "NL"


AFFILIATION_WITH_EMAIL = (
    "Key Laboratory of Optoelectronic Technology and Systems, Chongqing University, "
    "Chongqing 400044, China. shyzhao@cqu.edu.cn."
)


def test_emails_come_from_affiliations_and_ignore_role_mailboxes():
    assert extract_emails(AFFILIATION_WITH_EMAIL) == ["shyzhao@cqu.edu.cn"]
    assert extract_emails("editor@wiley.com info@example.com npark@skku.edu") == ["npark@skku.edu"]
    assert extract_emails("Department of Physics, University of Oslo, Norway.") == []

    # A group affiliation is copied onto every author, so only the owner gets the address.
    assert email_for_author({"name": "Shuyan Zhao", "affiliations": [AFFILIATION_WITH_EMAIL]}) == "shyzhao@cqu.edu.cn"
    assert email_for_author({"name": "Wei Li", "affiliations": [AFFILIATION_WITH_EMAIL]}) == ""
    assert email_for_author(
        {"name": "Wei Li", "corresponding": True, "affiliations": [AFFILIATION_WITH_EMAIL]}
    ) == "shyzhao@cqu.edu.cn"
    assert email_for_author(
        {"name": "Kari Hansen", "affiliations": ["Dept of X, University of Oslo. Electronic address: kari.hansen@medisin.uio.no."]}
    ) == "kari.hansen@medisin.uio.no"


def test_author_and_paper_rows_carry_the_public_email():
    owner = make_author("Shuyan Zhao", country="CN", institution="Chongqing University", openalex_id="A1")
    owner["affiliations"] = [AFFILIATION_WITH_EMAIL]
    owner["email"] = "shyzhao@cqu.edu.cn"
    colleague = make_author("Wei Li", country="CN", institution="Chongqing University", openalex_id="A2")

    works = [make_work(authors=[owner, colleague])]
    authors = {row["full_name"]: row for row in build_author_rows(works)}
    assert authors["Shuyan Zhao"]["email_public"] == "shyzhao@cqu.edu.cn"
    assert authors["Wei Li"]["email_public"] == ""

    papers = {row["author_name"]: row for row in build_paper_rows(works)}
    assert papers["Shuyan Zhao"]["author_email"] == "shyzhao@cqu.edu.cn"
    assert papers["Wei Li"]["author_email"] == ""


def test_dedupe_keeps_an_email_the_winning_author_list_lacks():
    rich = make_author("Shuyan Zhao", country="CN", institution="Chongqing University", openalex_id="A1")
    lean = make_author("Shuyan Zhao", institution="Chongqing University")
    lean["email"] = "shyzhao@cqu.edu.cn"

    works, _ = dedupe([make_work(authors=[rich], sources=["openalex"]), make_work(authors=[lean], sources=["pubmed"])])
    assert works[0]["authors"][0]["email"] == "shyzhao@cqu.edu.cn"


def test_pubmed_query_strips_operator_characters():
    assert pubmed.build_term('perovskite (stability)', 2019, 2026) == "(perovskite stability) AND 2019:2026[dp]"


def test_doaj_converts_author_affiliations():
    raw = {"bibjson": {
        "title": "Perovskite stability in humid air",
        "year": "2024", "month": "07",
        "abstract": "Abstract text.",
        "identifier": [{"id": "10.1016/J.MATRE.2021.100021", "type": "doi"}],
        "journal": {"title": "Materials Reports: Energy", "publisher": "KeAi"},
        "keywords": ["Perovskite"],
        "author": [{"name": "Sangwook Joo", "affiliation": "UNIST, Ulsan, Republic of Korea"}],
    }}
    work = doaj.convert(raw)
    assert work["doi"] == "10.1016/j.matre.2021.100021"
    assert work["date"] == "2024-07"
    assert work["is_oa"] is True
    assert work["venue"] == "Materials Reports: Energy"
    assert work["authors"][0]["institutions"][0]["country_code"] == "KR"


def test_doaj_query_filters_by_year():
    query = doaj.build_query("federated learning medical imaging", 2019, 2026)
    assert "bibjson.year:[2019 TO 2026]" in query
    assert "federated AND learning AND medical" in query


def test_hal_converts_document_without_inventing_affiliations():
    raw = {
        "title_s": ["Investigations towards hybrid perovskite solar cells"],
        "abstract_s": ["These results show stability."],
        "authFullName_s": ["Zhelu Hu", "Wei Zhang"],
        "doiId_s": "10.70675/C0AF4113",
        "producedDateY_i": 2020,
        "publicationDate_s": "2020-09-09",
        "journalTitle_s": "Nature Energy",
        "docType_s": "THESE",
        "uri_s": "https://theses.hal.science/tel-03412815v1",
        "keyword_s": ["Perovskite", "Stability"],
        "openAccess_bool": True,
    }
    work = hal.convert(raw)
    assert work["doi"] == "10.70675/c0af4113"
    assert work["type"] == "dissertation"
    assert work["year"] == 2020 and work["date"] == "2020-09-09"
    assert [a["name"] for a in work["authors"]] == ["Zhelu Hu", "Wei Zhang"]
    # HAL exposes laboratories per record, not per author: no country may be guessed here.
    assert work["authors"][0]["institutions"] == []


def test_csv_has_bom_and_guards_formulas():
    body = to_csv([{"full_name": "=cmd|' /c calc'!A0", "papers": "Title | Other"}], RESEARCHER_COLUMNS)
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    assert "'=cmd" in text
    assert text.splitlines()[0].startswith("researcher_id,full_name")


from app.agents.email_search import available, extract_email_from_search


def test_email_search_extracts_surname_address():
    text = "Contact: Shuyan Zhao shyzhao@cqu.edu.cn"
    assert extract_email_from_search("Shuyan Zhao", "Chongqing University", text) == "shyzhao@cqu.edu.cn"


def test_email_search_rejects_role_mailbox():
    text = "Editor: editor@journal.com"
    assert extract_email_from_search("Shuyan Zhao", "Chongqing University", text) == ""


def test_email_search_unavailable_without_keys(monkeypatch):
    from app import config

    monkeypatch.setattr(config.settings, "tavily_api_key", "")
    monkeypatch.setattr(config.settings, "serper_api_key", "")
    assert available() is False


def test_openalex_pages_without_a_key(monkeypatch):
    """Cursor paging now needs a key; a keyless deep run must still turn pages."""
    import asyncio

    from app.core.http import FetchError
    from app.tools import openalex

    calls: list[dict] = []

    async def fake_get_json(url, params=None, **_):
        calls.append(dict(params or {}))
        if "cursor" in (params or {}):
            raise FetchError(url, 403, '{"error":"API key required for cursor paging"}')
        page = int((params or {}).get("page", 1))
        return {
            "results": [
                {"id": f"https://openalex.org/W{page}{i}", "title": f"Paper {page}-{i}"}
                for i in range(2)
            ],
            "meta": {"count": 4},
        }, False

    monkeypatch.setattr(openalex, "get_json", fake_get_json)
    monkeypatch.setattr(openalex.settings, "openalex_key", "")

    result = asyncio.run(
        openalex.harvest("perovskite stability", year_from=2020, year_to=2024, limit=4, pages=2)
    )
    assert len(result.works) == 4, "both numbered pages were collected"
    assert result.error is None
    assert any("page" in call for call in calls), "keyless runs page with page="
