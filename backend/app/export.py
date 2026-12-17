"""CSV export. Fixed column contract, UTF-8 BOM for Excel, formula-injection guard.

Schema history:
  1 - researchers + papers (no venue dimension)
  2 - venue columns on papers/researchers, venues.csv
  3 - author-position fields on researchers (first/last/corresponding + summary)
"""

from __future__ import annotations

import csv
import io
from typing import Any, Iterable

SCHEMA_VERSION = 3

RESEARCHER_COLUMNS = [
    "researcher_id", "full_name", "name_variants", "orcid", "institution", "department",
    "city", "country", "country_code", "position", "email_public", "email_source",
    "homepage_url", "profile_url", "scholar_profile_url", "paper_count", "first_year",
    "last_year", "citation_count", "primary_topic", "topics", "papers", "paper_titles",
    "co_author_count", "country_source", "country_confidence", "identity_confidence",
    "sources", "last_updated",
    # Schema 2: venue dimension (appended in place, never reordered).
    "primary_venue", "top_venues", "n_journal", "n_preprint", "n_diamond_venue",
    "diamond_share", "venues_evidence",
    # Schema 3: authorship (appended in place, never reordered).
    "first_author_papers", "last_author_papers", "corresponding_papers",
    "author_position_summary",
]

PAPER_COLUMNS = [
    "paper_id", "doi", "arxiv_id", "title", "year", "publication_date", "venue",
    "publisher", "type", "is_open_access", "citation_count", "primary_topic", "topics",
    "author_position", "is_corresponding", "author_name", "author_orcid", "author_email",
    "author_email_source", "author_institution", "author_country_code", "abstract_short",
    "url", "sources",
    # Schema 2: venue dimension (appended in place, never reordered).
    "venue_id", "venue_name_raw", "venue_type", "is_diamond", "apc_usd",
    "venue_homepage_url", "preprint_server", "published_version_doi", "work_group_id",
    "venue_oa_status", "venue_match_confidence", "venue_provenance",
]

#: Outreach leads: one row per researcher who published an email address.
LEAD_COLUMNS = [
    "full_name", "email_public", "email_source", "institution", "department", "country",
    "country_code", "orcid", "citation_count", "paper_count", "primary_topic", "topics",
    "paper_titles", "papers", "profile_url", "researcher_id",
    # Schema 3: authorship, so a lead knows which invitations to personalise.
    "first_author_papers", "last_author_papers", "corresponding_papers",
    "author_position_summary",
]

VENUE_COLUMNS = [
    "venue_id", "display_name", "aliases", "venue_type", "issn_l", "issns", "eissn",
    "publisher", "society", "publisher_country", "oa_status", "is_diamond", "apc_usd",
    "apc_currency", "apc_note", "license", "homepage_url", "submission_url", "doaj_url",
    "url_source", "url_status", "url_verified_at", "openalex_source_id", "wikidata_qid",
    "doaj_id", "works_count", "cited_by_count", "h_index", "two_yr_mean_citedness",
    "papers_in_run", "researchers_in_run", "topics", "ambiguous", "candidates",
    "provenance",
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def lead_rows(authors: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Researchers with a public email, most cited first — the outreach list."""
    rows = [row for row in authors if str(row.get("email_public") or "").strip()]
    return sorted(rows, key=lambda row: row.get("citation_count") or 0, reverse=True)


def to_csv(rows: Iterable[dict[str, Any]], columns: list[str]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=columns, extrasaction="ignore", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n"
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _safe(row.get(column)) for column in columns})
    # UTF-8 BOM so Excel opens accents and CJK correctly
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")
