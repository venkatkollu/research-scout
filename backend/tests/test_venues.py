"""Venue identity tests: normalisation, clustering precedence and the record contract."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from app.core.dedupe import dedupe
from app.core.venues import (
    PREPRINT_SERVERS,
    VENUE_TYPES,
    VenueRecord,
    VenueSignal,
    cluster_signals,
    cluster_venues,
    normalize_issn,
    normalize_venue_name,
    preprint_server_for,
    signal_from_work,
    venue_id_for,
)
from app.export import VENUE_COLUMNS, to_csv
from app.tools import crossref, openalex, pubmed


def sig(name: str, **overrides) -> VenueSignal:
    return VenueSignal(name=name, **overrides)


def work_with_venue(meta: dict, **overrides) -> dict:
    work = {
        "title": "A paper",
        "doi": "10.1000/abc",
        "year": 2023,
        "venue": meta.get("name", ""),
        "publisher": meta.get("publisher", ""),
        "sources": ["openalex"],
        "authors": [],
        "citations": 0,
        "venue_meta": meta,
    }
    work.update(overrides)
    return work


# ------------------------------------------------------------------------- normalisation

def test_venue_names_normalise_for_comparison_only():
    assert normalize_venue_name("  The Journal of Testing.  ") == "journal of testing"
    assert normalize_venue_name("Journal of Materials & Design") == "journal of materials and design"
    assert normalize_venue_name("Vol. 3, no. 2, Journal of Testing") == "journal of testing"
    assert normalize_venue_name("2023 Journal of Testing") == "journal of testing"
    # Digits attached to a word belong to the name, not to a volume token.
    assert normalize_venue_name("3D Printing") == "3d printing"


def test_issns_are_normalised_without_inventing_missing_ones():
    assert normalize_issn("12345678") == "1234-5678"
    assert normalize_issn("1234-567x") == "1234-567X"
    assert normalize_issn("not an issn") == ""
    assert normalize_issn("") == ""


# ---------------------------------------------------------------------------- clustering

def test_issn_l_merges_different_names_and_wins_as_identity():
    venues = cluster_signals([
        sig("Joule", issn_l="2542-4351", issns=("2542-4351",)),
        sig("Joule (Online)", issns=("2542-4351",)),
    ]).venues
    assert len(venues) == 1
    venue = venues[0]
    assert venue.issn_l == "2542-4351"
    assert venue.display_name == "Joule"
    assert venue.aliases == ["Joule (Online)"]
    assert venue.venue_id == venue_id_for(("issn_l", "2542-4351"))
    assert venue.match_confidence == 0.98
    assert venue.ambiguous is False


def test_shared_issn_merges_across_other_ids_and_outranks_openalex():
    venues = cluster_signals([
        sig("Journal of Testing", issns=("1234-5678",), openalex_source_id="S1"),
        sig("J. Testing", issns=("1234-5678",), openalex_source_id="S2"),
    ]).venues
    assert len(venues) == 1
    venue = venues[0]
    assert venue.venue_id == venue_id_for(("issn", "1234-5678"))
    assert venue.openalex_source_id in {"S1", "S2"}
    assert set(venue.aliases + [venue.display_name]) == {"Journal of Testing", "J. Testing"}


def test_name_only_exact_matches_merge_at_low_confidence():
    venues = cluster_signals([
        sig("Journal of Testing"),
        sig("The Journal of Testing"),
    ]).venues
    assert len(venues) == 1
    assert venues[0].match_confidence == 0.55
    assert venues[0].ambiguous is False


def test_name_only_fuzzy_match_stays_ambiguous_and_never_picks_a_url():
    left = sig("Journal of Advanced Materials Science", url="https://left.example")
    right = sig("Journal of Advanced Material Sciences", url="https://right.example")
    clustering = cluster_signals([left, right])
    assert len(clustering.venues) == 2
    assert all(venue.ambiguous for venue in clustering.venues)
    assert all(len(venue.candidates) == 1 for venue in clustering.venues)
    assert all(venue.homepage_url == "" for venue in clustering.venues)
    # The ambiguous record still resolves (so papers can show it) but carries no URL.


def test_five_name_variants_yield_an_ambiguous_venue_without_homepage():
    strong = [sig("SciNexus", issns=(f"1111-000{index}",)) for index in range(1, 6)]
    unknown = sig("Sci Nexus")
    clustering = cluster_signals([*strong, unknown])
    assert len(clustering.venues) == 6
    ambiguous = next(venue for venue in clustering.venues if not venue.issns)
    assert ambiguous.ambiguous is True
    assert len(ambiguous.candidates) == 5
    assert ambiguous.homepage_url == ""
    assert all("url" not in candidate for candidate in ambiguous.candidates)
    # A name shared by several identified venues resolves to none of them.
    assert clustering.venue_for(unknown) is None


def test_contradicting_publishers_keep_same_name_apart():
    venues = cluster_signals([
        sig("Journal of Testing", publisher="Elsevier"),
        sig("Journal of Testing", publisher="Springer"),
    ]).venues
    assert len(venues) == 2
    assert all(venue.ambiguous for venue in venues)
    assert all(len(venue.candidates) == 1 for venue in venues)


def test_preprint_servers_are_modelled_and_typed_from_the_static_table():
    names = {server.name for server in PREPRINT_SERVERS}
    required = {
        "arXiv", "bioRxiv", "medRxiv", "ChemRxiv", "TechRxiv", "SSRN", "Research Square",
        "Authorea", "Preprints.org", "Zenodo", "HAL", "SciELO Preprints", "IndiaRxiv",
        "Jxiv", "Beilstein Archives", "EarthArXiv", "SocArXiv", "PsyArXiv", "SportRxiv",
        "RePEc/EconStor", "OSF Preprints",
    }
    assert required <= names
    assert preprint_server_for("bio Rxiv") is preprint_server_for("bioRxiv")

    venue = cluster_signals([sig("bio Rxiv")]).venues[0]
    assert venue.venue_type == "preprint"
    assert venue.display_name == "bioRxiv"
    assert venue.provenance["venue_type"]["source"] == "static_table"


def test_every_venue_type_is_valid_and_unknown_is_the_default():
    venue = cluster_signals([sig("Some Venue")]).venues[0]
    assert venue.venue_type in VENUE_TYPES
    assert venue.venue_type == "unknown"


# ---------------------------------------------------------------------------- record + CSV

def test_venue_record_row_matches_the_export_contract():
    row = VenueRecord().as_row()
    assert list(row) == VENUE_COLUMNS
    # Diamond is unknown, not a guess, and an unset field stays blank in the CSV.
    assert row["is_diamond"] is None
    body = to_csv([row], VENUE_COLUMNS).decode("utf-8-sig")
    header, values = body.splitlines()[0], body.splitlines()[1]
    assert header.split(",")[0] == "venue_id"
    assert ",," in values


def test_csv_formula_guard_covers_new_venue_columns():
    row = VenueRecord(
        display_name="=cmd|' /c calc'!A0",
        homepage_url="+https://evil.example",
        apc_note="@SUM(1)",
    ).as_row()
    body = to_csv([row], VENUE_COLUMNS).decode("utf-8-sig")
    assert "'=cmd" in body
    assert "'+https" in body
    assert "'@SUM" in body


# -------------------------------------------------------------------------- harvester wiring

def test_works_carry_venue_identity_into_clustering():
    work = work_with_venue({
        "name": "Joule",
        "venue_type": "journal",
        "issns": ["2542-4351"],
        "openalex_source_id": "S137773608",
        "publisher": "Elsevier",
        "source": "openalex",
    })
    clustering = cluster_venues([work])
    venue = clustering.venue_for(signal_from_work(work))
    assert venue is not None
    assert venue.venue_type == "journal"
    assert venue.openalex_source_id == "S137773608"
    assert venue.issn_l == ""  # none was evidenced, so none is invented
    assert venue.match_confidence == 0.95
    assert venue.venue_id == venue_id_for(("issn", "2542-4351"))


def test_openalex_harvest_captures_source_identity():
    raw = {
        "id": "https://openalex.org/W1",
        "doi": "https://doi.org/10.1000/abc",
        "title": "A paper",
        "publication_year": 2023,
        "primary_location": {
            "source": {
                "id": "https://openalex.org/S137773608",
                "display_name": "Joule",
                "issn_l": "2542-4351",
                "issn": ["2542-4351", "2542-4352"],
                "type": "journal",
                "publisher": "Elsevier",
                "homepage_url": "https://www.cell.com/joule/home",
            }
        },
        "authorships": [],
    }
    work = openalex.convert(raw)
    meta = work["venue_meta"]
    assert meta["issn_l"] == "2542-4351"
    assert "2542-4352" in meta["issns"]
    assert meta["openalex_source_id"] == "S137773608"
    assert meta["venue_type"] == "journal"
    assert meta["publisher"] == "Elsevier"


def test_crossref_harvest_captures_issns_and_venue_type():
    work = crossref.convert({
        "DOI": "10.1000/XYZ",
        "title": ["A paper"],
        "type": "journal-article",
        "container-title": ["Journal of Testing"],
        "publisher": "Elsevier",
        "ISSN": ["12345678"],
        "issn-type": [
            {"type": "print", "value": "1234-5678"},
            {"type": "electronic", "value": "8765-4321"},
        ],
    })
    meta = work["venue_meta"]
    assert meta["issns"] == ["1234-5678", "8765-4321"]
    assert meta["eissn"] == "8765-4321"
    assert meta["venue_type"] == "journal"


def test_pubmed_harvest_captures_journal_issns():
    xml = """<PubmedArticle><MedlineCitation><PMID>1</PMID><Article>
      <Journal><ISSN IssnType="Print">1234-5678</ISSN>
        <ISSN IssnType="Electronic">8765-4321</ISSN>
        <JournalIssue><PubDate><Year>2023</Year></PubDate></JournalIssue>
        <Title>Journal of Testing</Title></Journal>
      <ArticleTitle>A paper</ArticleTitle>
    </Article></MedlineCitation></PubmedArticle>"""
    work = pubmed.convert(ET.fromstring(xml))
    meta = work["venue_meta"]
    assert meta["issns"] == ["1234-5678", "8765-4321"]
    assert meta["eissn"] == "8765-4321"
    assert meta["venue_type"] == "journal"


def test_dedupe_merges_venue_identity_from_every_source():
    openalex_work = work_with_venue(
        {"name": "Joule", "issns": ["2542-4351"], "openalex_source_id": "S1", "source": "openalex"},
        doi="10.1000/abc",
        sources=["openalex"],
    )
    crossref_work = work_with_venue(
        {"name": "Joule", "issns": ["8765-4321"], "eissn": "8765-4321", "source": "crossref"},
        doi="10.1000/abc",
        sources=["crossref"],
    )
    works, _ = dedupe([openalex_work, crossref_work])
    meta = works[0]["venue_meta"]
    assert set(meta["issns"]) == {"2542-4351", "8765-4321"}
    assert meta["openalex_source_id"] == "S1"
    assert meta["eissn"] == "8765-4321"
