"""Tests for the free email sources: ORCID profiles and PMC full text."""

from __future__ import annotations

from app.agents import email_enrich
from app.authors import build_author_rows, build_paper_rows
from app.core import orcid, pdf, pmc
from app.core.dedupe import dedupe
from app.export import PAPER_COLUMNS, RESEARCHER_COLUMNS
from scripts import find_emails


def make_work(**overrides):
    work = {
        "id": "w1",
        "title": "Stability of perovskite solar cells",
        "doi": "10.1000/abc",
        "arxiv_id": "",
        "pmcid": "",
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


def make_author(name, **overrides):
    author = {
        "name": name,
        "orcid": "",
        "openalex_id": "",
        "s2_id": "",
        "position": 0,
        "corresponding": False,
        "affiliation": "",
        "affiliations": [],
        "email": "",
        "email_source": "",
        "institutions": [],
    }
    author.update(overrides)
    return author


PMC_XML = """<?xml version="1.0"?>
<pmc-articleset><article>
  <front><article-meta>
    <contrib-group>
      <contrib contrib-type="author">
        <name><given-names>Dana D.</given-names><surname>Medina</surname></name>
        <xref rid="cor1" ref-type="other">*</xref>
        <xref rid="aff1" ref-type="aff">1</xref>
      </contrib>
      <contrib contrib-type="author">
        <name><given-names>Thomas</given-names><surname>Bein</surname></name>
        <xref rid="cor2" ref-type="other">*</xref>
        <xref rid="aff1" ref-type="aff">1</xref>
      </contrib>
      <contrib contrib-type="author">
        <name><given-names>Wei</given-names><surname>Li</surname></name>
        <xref rid="aff1" ref-type="aff">1</xref>
      </contrib>
    </contrib-group>
    <aff id="aff1"><institution>University of Munich</institution></aff>
    <author-notes>
      <corresp id="cor1">E-mail: <email>dana.medina@cup.uni-muenchen.de</email>.</corresp>
      <corresp id="cor2">E-mail: <email>bein@lmu.de</email>.</corresp>
      <corresp id="cor3">Editor: <email>editor@journal.com</email>.</corresp>
    </author-notes>
  </article-meta></front>
</article></pmc-articleset>"""


def test_orcid_normalisation_and_name_sanity():
    assert orcid.normalize_orcid("https://orcid.org/0000-0002-1825-0097") == "0000-0002-1825-0097"
    assert orcid.normalize_orcid("orcid:0000-0002-1694-233x") == "0000-0002-1694-233X"
    assert orcid.normalize_orcid("not-an-orcid") == ""
    assert orcid.name_compatible("Yabing Qi", "Qi Yabing") is True
    assert orcid.name_compatible("J. Hieulle", "Jeremy Hieulle") is True
    assert orcid.name_compatible("Wei Zhang", "Ana Silva") is False


def test_orcid_picks_primary_verified_and_filters_role_mailboxes():
    person = {"emails": {"email": [
        {"email": "info@university.edu", "primary": True, "verified": True},
        {"email": "old@university.edu", "primary": False, "verified": False},
        {"email": "wei.zhang@university.edu", "primary": True, "verified": True},
    ]}}
    assert orcid.pick_email(person) == "wei.zhang@university.edu"
    assert orcid.pick_email({"emails": {"email": []}}) == ""


def test_pmc_maps_corresponding_emails_to_the_right_author():
    entries = pmc.extract_author_emails(PMC_XML)
    by_name = {entry["name"]: entry["email"] for entry in entries}
    assert by_name["Dana D. Medina"] == "dana.medina@cup.uni-muenchen.de"
    assert by_name["Thomas Bein"] == "bein@lmu.de"
    assert "Wei Li" not in by_name, "a group affiliation must not hand every author an address"
    assert "editor@journal.com" not in by_name.values()


def test_pmc_handles_a_direct_contrib_email():
    xml = """<article><contrib-group><contrib contrib-type="author">
      <name><given-names>Shuyan</given-names><surname>Zhao</surname></name>
      <email>shyzhao@cqu.edu.cn</email>
    </contrib></contrib-group></article>"""
    assert pmc.extract_author_emails(xml) == [
        {"name": "Shuyan Zhao", "email": "shyzhao@cqu.edu.cn", "source": "pmc"}
    ]


def test_pmcid_normalisation():
    assert pmc.normalize_pmcid("PMC7156144") == "PMC7156144"
    assert pmc.normalize_pmcid("7156144") == "PMC7156144"
    assert pmc.normalize_pmcid("https://pmc.ncbi.nlm.nih.gov/articles/PMC7156144/") == "PMC7156144"
    assert pmc.normalize_pmcid("") == ""


def test_arxiv_pdf_attribution_uses_surname_or_unique_given_name():
    authors = [
        make_author("Lukasz Kaiser"),
        make_author("Aidan Gomez"),
        make_author("Wei Li"),
        make_author("Wei Zhang"),
    ]
    emails = ["lukaszkaiser@google.com", "aidan@cs.toronto.edu", "wei@example.edu"]
    assigned = {author["name"]: email for author, email in pdf.attribute_emails(authors, emails)}
    assert assigned["Lukasz Kaiser"] == "lukaszkaiser@google.com"
    assert assigned["Aidan Gomez"] == "aidan@cs.toronto.edu"
    assert "Wei Li" not in assigned, "an ambiguous given name must not pick a person"
    assert "Wei Zhang" not in assigned
    assert pdf.pdf_url("1706.03762") == "https://arxiv.org/pdf/1706.03762"


def test_arxiv_pdf_attribution_never_reuses_one_address():
    authors = [make_author("Wei Zhang"), make_author("Wei Zhang")]
    pairs = pdf.attribute_emails(authors, ["wei.zhang@example.edu"])
    assert len(pairs) == 1


async def test_arxiv_enrichment_assigns_the_pdf_address(monkeypatch):
    async def fake_emails(arxiv_id):
        return ["lukaszkaiser@google.com"]

    monkeypatch.setattr(pdf, "emails_for_arxiv", fake_emails)
    author = make_author("Lukasz Kaiser")
    work = make_work(arxiv_id="1706.03762", authors=[author])

    gained = await email_enrich.enrich_from_arxiv([work], limit=5)
    assert gained == 1
    assert author["email"] == "lukaszkaiser@google.com"
    assert author["email_source"] == "arxiv"


def test_arxiv_provenance_survives_author_rows():
    work = make_work(
        authors=[
            make_author(
                "Lukasz Kaiser",
                email="lukaszkaiser@google.com",
                email_source="arxiv",
            )
        ]
    )
    rows = build_author_rows([work])
    assert rows[0]["email_public"] == "lukaszkaiser@google.com"
    assert rows[0]["email_source"] == "arxiv"


def test_same_person_matches_name_variants_without_guessing():
    assert email_enrich.same_person("Dana D. Medina", "Dana Medina") is True
    assert email_enrich.same_person("Yabing Qi", "Qi Yabing") is True
    assert email_enrich.same_person("Wei Zhang", "Wei Li") is False


async def test_orcid_enrichment_fills_only_the_matching_id(monkeypatch):
    async def fake_lookup_many(orcids, *, limit=300, concurrency=6):
        return {orcid.normalize_orcid(orcids[0]): {"email": "wei@tsinghua.edu.cn", "name": "Wei Zhang"}}

    monkeypatch.setattr(orcid, "lookup_many", fake_lookup_many)
    owner = make_author("Wei Zhang", orcid="0000-0002-1825-0097")
    namesake = make_author("Wei Zhang", orcid="0000-0001-5109-3700")
    work = make_work(authors=[owner, namesake])

    gained = await email_enrich.enrich_from_orcid([work], limit=10)
    assert gained == 1
    assert owner["email"] == "wei@tsinghua.edu.cn"
    assert owner["email_source"] == "orcid"
    assert namesake["email"] == ""


async def test_pmc_enrichment_uses_the_corresponding_author_link(monkeypatch):
    async def fake_fetch_xml(pmcid_value):
        return PMC_XML

    monkeypatch.setattr(pmc, "fetch_xml", fake_fetch_xml)
    dana = make_author("Dana D. Medina")
    wei = make_author("Wei Li")
    work = make_work(pmcid="PMC7156144", authors=[dana, wei])

    gained = await email_enrich.enrich_from_pmc([work], limit=10)
    assert gained == 1
    assert dana["email"] == "dana.medina@cup.uni-muenchen.de"
    assert dana["email_source"] == "pmc"
    assert wei["email"] == ""


def test_dedupe_keeps_pmcid_and_email_source():
    first = make_work(pmcid="PMC7156144", authors=[make_author("Dana Medina")])
    second = make_work(
        doi="10.1000/abc",
        authors=[make_author("Dana Medina", email="dana@lmu.de", email_source="orcid")],
    )
    works, _ = dedupe([first, second])
    assert works[0]["pmcid"] == "PMC7156144"
    assert works[0]["authors"][0]["email_source"] == "orcid"


async def test_openalex_author_record_supplies_a_missing_orcid(monkeypatch):
    async def fake_author_orcids(author_ids):
        return {author_ids[0]: "0000-0002-1825-0097"}

    monkeypatch.setattr(email_enrich.openalex, "author_orcids", fake_author_orcids)
    author = make_author("Wei Zhang", openalex_id="A5023882977")
    work = make_work(authors=[author])

    gained = await email_enrich.fill_orcids([work], limit=10)
    assert gained == 1
    assert author["orcid"] == "0000-0002-1825-0097"


def test_dedupe_borrows_an_orcid_from_the_losing_author_list():
    openalex_side = make_work(authors=[
        make_author(
            "Dana Medina",
            openalex_id="A123",
            institutions=[{"name": "LMU", "ror": "r1", "openalex_id": "I1", "country_code": "DE"}],
        )
    ])
    pubmed_side = make_work(
        doi="10.1000/abc",
        authors=[make_author("Dana Medina", orcid="0000-0002-1825-0097")],
    )
    works, _ = dedupe([openalex_side, pubmed_side])
    authors = works[0]["authors"]
    assert authors[0]["openalex_id"] == "A123"
    assert authors[0]["orcid"] == "0000-0002-1825-0097", "published ORCID must survive the merge"


def test_unpaywall_prefers_a_real_pdf_over_a_landing_page():
    payload = {
        "best_oa_location": {"url_for_pdf": None, "url": "https://repo.example.edu/record/9"},
        "oa_locations": [
            {"url_for_pdf": "https://repo.example.edu/record/9.pdf", "url": "https://repo.example.edu/record/9"},
        ],
    }
    assert pdf.unpaywall_pdf_url(payload) == "https://repo.example.edu/record/9.pdf"
    assert pdf.unpaywall_pdf_url({}) == ""
    assert pdf.unpaywall_pdf_url({"best_oa_location": {"url": "https://example.org/page"}}) == ""


async def test_oa_pdf_enrichment_assigns_the_paper_address(monkeypatch):
    calls: list[str] = []

    async def fake_emails(doi, extra_urls=(), **_):
        calls.append(doi)
        return ["lukaszkaiser@google.com"]

    monkeypatch.setattr(pdf, "emails_for_work", fake_emails)
    author = make_author("Lukasz Kaiser")
    work = make_work(authors=[author])
    arxiv_work = make_work(doi="10.48550/arxiv.1706.03762", authors=[make_author("Aidan Gomez")])

    gained = await email_enrich.enrich_from_oa_pdf([work, arxiv_work], limit=5)
    assert gained == 1
    assert author["email"] == "lukaszkaiser@google.com"
    assert author["email_source"] == "pdf"
    assert calls == ["10.1000/abc"], "arXiv DOIs are handled by the arXiv PDF pass"


async def test_pdf_provenance_reaches_the_rows():
    work = make_work(
        authors=[make_author("Lukasz Kaiser", email="lukaszkaiser@google.com", email_source="pdf")]
    )
    rows = build_author_rows([work])
    assert rows[0]["email_source"] == "pdf"


def test_finder_writes_an_address_back_onto_the_stored_rows():
    papers = [
        {
            "paper_id": "w1",
            "doi": "10.1000/abc",
            "arxiv_id": "",
            "title": "Stability of perovskite solar cells",
            "year": 2023,
            "citation_count": 10,
            "author_name": "Lukasz Kaiser",
            "author_orcid": "",
            "author_position": 1,
            "is_corresponding": False,
            "author_institution": "Google Brain",
            "author_email": "",
            "author_email_source": "",
        }
    ]
    authors = [
        {
            "researcher_id": "A1",
            "full_name": "Lukasz Kaiser",
            "name_variants": "Lukasz Kaiser; L. Kaiser",
            "orcid": "",
            "institution": "Google Brain",
            "country_code": "US",
            "email_public": "",
            "email_source": "",
        }
    ]

    works, refs = find_emails.build_works(papers)
    work = works["w1"]
    work["authors"][0]["email"] = "lukaszkaiser@google.com"
    work["authors"][0]["email_source"] = "pdf"

    gains = find_emails.apply_gains(authors, [work], refs)
    assert gains["researchers"] == 1
    assert gains["papers"] == 1
    assert papers[0]["author_email"] == "lukaszkaiser@google.com"
    assert papers[0]["author_email_source"] == "pdf"
    assert authors[0]["email_public"] == "lukaszkaiser@google.com"
    assert authors[0]["email_source"] == "pdf"


def test_finder_keeps_stronger_provenance_and_skips_ambiguous_namesakes():
    papers = [
        {"paper_id": "w1", "author_name": "Wei Zhang", "author_orcid": "", "author_institution": "Tsinghua"},
    ]
    authors = [
        {"researcher_id": "A1", "full_name": "Wei Zhang", "name_variants": "", "institution": "Tsinghua", "email_public": "wei@tsinghua.edu.cn", "email_source": "orcid"},
        {"researcher_id": "A2", "full_name": "Wei Zhang", "name_variants": "", "institution": "Peking", "email_public": "", "email_source": ""},
    ]
    works, refs = find_emails.build_works(papers)
    works["w1"]["authors"][0]["email"] = "wei@tsinghua.edu.cn"
    works["w1"]["authors"][0]["email_source"] = "web"

    gains = find_emails.apply_gains(authors, list(works.values()), refs)
    assert gains["researchers"] == 0, "a weaker source must not replace an ORCID address"
    assert authors[1]["email_public"] == ""


async def test_arxiv_doi_alone_still_reaches_the_arxiv_pdf_pass(monkeypatch):
    """Most ML papers are harvested with only the 10.48550/arxiv DOI.

    Without deriving the iD from that DOI the arXiv PDF pass — the best free source of
    author addresses — never saw those works at all.
    """

    async def fake_emails(arxiv_id):
        assert arxiv_id == "2401.00001"
        return ["lukaszkaiser@google.com"]

    monkeypatch.setattr(pdf, "emails_for_arxiv", fake_emails)
    author = make_author("Lukasz Kaiser")
    work = make_work(doi="10.48550/arxiv.2401.00001", arxiv_id="", authors=[author])
    works, _ = dedupe([work])
    assert works[0]["arxiv_id"] == "2401.00001"

    gained = await email_enrich.enrich_from_arxiv(works, limit=5)
    assert gained == 1
    assert works[0]["authors"][0]["email"] == "lukaszkaiser@google.com"
    assert works[0]["authors"][0]["email_source"] == "arxiv"


def test_finder_rebuilds_the_arxiv_id_from_the_stored_doi():
    papers = [
        {
            "paper_id": "w1",
            "doi": "10.48550/arxiv.2401.00001",
            "arxiv_id": "",
            "title": "LoRA without tears",
            "author_name": "Lukasz Kaiser",
        }
    ]
    works, _ = find_emails.build_works(papers)
    assert works["w1"]["arxiv_id"] == "2401.00001"


def test_rows_and_exports_carry_email_provenance():
    author = make_author("Dana Medina", email="dana@lmu.de", email_source="orcid")
    work = make_work(authors=[author])
    researcher = build_author_rows([work])[0]
    paper = build_paper_rows([work])[0]
    assert researcher["email_source"] == "orcid"
    assert paper["author_email_source"] == "orcid"
    assert "email_source" in RESEARCHER_COLUMNS
    assert "author_email_source" in PAPER_COLUMNS
