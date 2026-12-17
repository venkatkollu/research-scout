"""Venue enrichment and diamond-rule tests. No network is touched."""

from __future__ import annotations

from app.agents.venue_enrich import (
    apply_doaj,
    apply_openalex,
    attach_run_usage,
)
from app.core.venues import (
    VenueClustering,
    VenueRecord,
    VenueSignal,
    cluster_signals,
    diamond_status,
    finalize_oa,
    refresh_venue_id,
    venue_id_for,
)


def source_payload(**overrides) -> dict:
    payload = {
        "id": "https://openalex.org/S137773608",
        "display_name": "Joule",
        "issn_l": "2542-4351",
        "issn": ["2542-4351", "2542-4352"],
        "host_organization_name": "Elsevier",
        "country_code": "GB",
        "is_oa": True,
        "is_in_doaj": True,
        "apc_usd": 0,
        "works_count": 1200,
        "cited_by_count": 90000,
        "summary_stats": {"h_index": 88, "2yr_mean_citedness": 4.2},
        "societies": [{"name": "Test Society"}],
    }
    payload.update(overrides)
    return payload


def doaj_payload(has_apc=None, prices=None, **overrides) -> dict:
    journal = {
        "title": "Joule",
        "pissn": "2542-4351",
        "eissn": "2542-4352",
        "publisher": "Elsevier",
        "country": "United Kingdom",
        "apc": {"has_apc": has_apc, "max": prices or []},
        "license": [{"type": "CC BY"}],
    }
    payload = {"id": "doaj-123", "bibjson": journal}
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------- diamond truth table

def test_diamond_truth_table_branches_are_auditable():
    assert diamond_status(doaj_has_apc=False) == (True, "doaj_no_apc")
    assert diamond_status(
        openalex_is_in_doaj=True, openalex_is_oa=True, openalex_apc_usd=0
    ) == (True, "openalex_in_doaj_zero_apc")
    assert diamond_status(doaj_has_apc=True, doaj_apc_price=1200) == (False, "doaj_positive_apc")
    assert diamond_status(openalex_apc_usd=1500) == (False, "openalex_positive_apc")
    assert diamond_status() == (None, "unknown")


def test_diamond_unknown_is_never_downgraded_to_false():
    # Every one of these lacks one required piece of evidence.
    assert diamond_status(openalex_is_in_doaj=False, openalex_is_oa=True, openalex_apc_usd=0)[0] is None
    assert diamond_status(openalex_is_in_doaj=True, openalex_is_oa=False, openalex_apc_usd=0)[0] is None
    assert diamond_status(openalex_is_in_doaj=True, openalex_is_oa=True, openalex_apc_usd=None)[0] is None
    assert diamond_status(doaj_has_apc=True, doaj_apc_price=None)[0] is None
    record = VenueRecord(display_name="Mystery Journal")
    finalize_oa(record)
    assert record.is_diamond is None
    assert record.oa_status == "unknown"
    assert record.apc_usd is None
    assert record.provenance["is_diamond"]["source"] == "unknown"


def test_doaj_no_apc_rule_sets_diamond_zero_apc_and_license():
    record = VenueRecord(display_name="Joule")
    assert apply_doaj(record, doaj_payload(has_apc=False)) is True
    finalize_oa(record)
    assert record.doaj_id == "doaj-123"
    assert record.doaj_has_apc is False
    assert record.is_diamond is True
    assert record.oa_status == "diamond"
    assert record.apc_usd == 0.0
    assert record.apc_currency == "USD"
    assert record.doaj_license == "CC BY"
    assert record.provenance["is_diamond"] == {
        "value": True, "source": "doaj_no_apc", "confidence": 0.95
    }


def test_doaj_positive_apc_in_foreign_currency_is_not_converted_to_usd():
    record = VenueRecord(display_name="Joule")
    apply_doaj(record, doaj_payload(has_apc=True, prices=[{"price": 1200, "currency": "EUR"}]))
    finalize_oa(record)
    assert record.is_diamond is False
    assert record.oa_status == "gold"
    assert record.apc_usd is None  # no FX rate was evidenced, so none is invented
    assert record.apc_currency == "EUR"
    assert "1200 EUR" in record.apc_note
    assert record.provenance["is_diamond"]["source"] == "doaj_positive_apc"


def test_doaj_no_apc_takes_priority_over_contradictory_openalex_price():
    record = VenueRecord(display_name="Joule", openalex_apc_usd=500.0)
    apply_doaj(record, doaj_payload(has_apc=False))
    finalize_oa(record)
    assert record.is_diamond is True
    assert record.provenance["is_diamond"]["source"] == "doaj_no_apc"


# ----------------------------------------------------------------------- metadata apply

def test_openalex_enrichment_sets_metadata_and_refreshes_identity():
    record = cluster_signals([VenueSignal("Joule", openalex_source_id="S137773608")]).venues[0]
    assert apply_openalex(record, source_payload()) is True
    assert record.issn_l == "2542-4351"
    assert record.issns == ["2542-4351", "2542-4352"]
    assert record.publisher == "Elsevier"
    assert record.publisher_country == "GB"
    assert record.society == "Test Society"
    assert record.works_count == 1200
    assert record.cited_by_count == 90000
    assert record.h_index == 88
    assert record.two_yr_mean_citedness == 4.2
    assert record.openalex_is_in_doaj is True

    finalize_oa(record)
    refresh_venue_id(record)
    assert record.is_diamond is True
    assert record.provenance["is_diamond"]["source"] == "openalex_in_doaj_zero_apc"
    # Enrichment learned an ISSN-L, so the stable id upgrades from the OpenAlex id.
    assert record.venue_id == venue_id_for(("issn_l", "2542-4351"))


def test_openalex_enrichment_unions_issns_and_does_not_blank_evidence():
    record = VenueRecord(display_name="Journal of Testing", publisher="Existing Press")
    record.issns = ["1234-5678"]
    apply_openalex(record, source_payload(
        display_name="Journal of Testing",
        issn_l="1234-5678",
        issn=["8765-4321"],
        host_organization_name="",
        country_code="",
        societies=[],
    ))
    assert record.issns == ["1234-5678", "8765-4321"]
    assert record.publisher == "Existing Press"  # blank upstream field does not clobber
    assert record.publisher_country == ""
    assert record.society == ""


def test_openalex_negative_apc_rule_sets_gold_and_usd():
    record = VenueRecord(display_name="Paid Journal")
    apply_openalex(record, source_payload(
        display_name="Paid Journal", is_in_doaj=False, is_oa=True, apc_usd=2500
    ))
    finalize_oa(record)
    assert record.is_diamond is False
    assert record.oa_status == "gold"
    assert record.apc_usd == 2500.0
    assert record.apc_currency == "USD"
    assert record.provenance["is_diamond"]["source"] == "openalex_positive_apc"


def test_doaj_edit_does_not_invent_a_title_or_publisher():
    record = VenueRecord(display_name="Joule")
    apply_doaj(record, {"id": "doaj-1", "bibjson": {"apc": {"has_apc": False}}})
    assert record.display_name == "Joule"
    assert record.publisher == ""
    assert record.is_diamond is None  # finalize has not run yet
    finalize_oa(record)
    assert record.is_diamond is True


# ------------------------------------------------------------------------- run usage

def test_attach_run_usage_counts_papers_researchers_and_topics():
    record = cluster_signals([VenueSignal("Joule", issns=("2542-4351",))]).venues[0]
    clustering = VenueClustering([record])
    works = [
        {
            "venue": "Joule",
            "venue_meta": {"name": "Joule", "issns": ["2542-4351"]},
            "topics": ["Perovskite", "Energy"],
            "authors": [
                {"name": "Ada Author", "openalex_id": "A1"},
                {"name": "Bo Builder"},
            ],
        },
        {
            "venue": "Joule",
            "venue_meta": {"name": "Joule", "issns": ["2542-4351"]},
            "topics": ["Perovskite"],
            "authors": [{"name": "Ada Author", "openalex_id": "A1"}],
        },
        {
            "venue": "Somewhere Else",
            "venue_meta": {"name": "Somewhere Else"},
            "topics": ["Unrelated"],
            "authors": [{"name": "Cy Other"}],
        },
    ]
    attach_run_usage(clustering, works)
    assert record.papers_in_run == 2
    assert record.researchers_in_run == 2
    assert record.topics == ["Perovskite", "Energy"]
    assert record.researchers_in_run == 2
