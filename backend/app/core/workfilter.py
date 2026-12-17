"""Pre-search filters: publication type and institution country.

Both dimensions are pushed down where a source supports it, but they are always applied
here as well, so every source obeys the same rule. Nothing is inferred:

* the type bucket comes from the work's own ``type`` and, for a generic "article", from
  the venue type the source reported (conference proceedings are routinely typed
  "article" upstream, and arXiv holds preprints);
* the country comes from the institution records attached to the work's authors. A work
  with no institution is counted as *unknown* and dropped by a country filter — it is
  never credited to a country because the query asked for one.
"""

from __future__ import annotations

from typing import Any, Iterable

from .venues import preprint_server_for

#: Buckets offered in the UI. Order is the display order.
TYPE_BUCKETS = ("article", "preprint", "conference", "review", "book")

_RAW_TYPES: dict[str, str] = {
    "article": "article",
    "journal-article": "article",
    "letter": "article",
    "editorial": "article",
    "erratum": "article",
    "clinical-trial": "article",
    "preprint": "preprint",
    "posted-content": "preprint",
    "conference": "conference",
    "conference-paper": "conference",
    "proceedings": "conference",
    "proceedings-article": "conference",
    "review": "review",
    "systematic-review": "review",
    "meta-analysis": "review",
    "book": "book",
    "book-chapter": "book",
    "book-section": "book",
    "book-part": "book",
    "book-series": "book",
    "monograph": "book",
    "edited-book": "book",
    "reference-book": "book",
}


def work_bucket(work: dict[str, Any]) -> str:
    """The publication-type bucket of one work: article, preprint, conference, review, book."""
    raw = str(work.get("type") or "").strip().lower()
    bucket = _RAW_TYPES.get(raw, "")
    venue_meta = work.get("venue_meta") or {}
    venue_type = str(venue_meta.get("venue_type") or "").strip().lower()

    # A generic "article" label is refined by the venue, which is the stronger evidence.
    if bucket in ("", "article"):
        if venue_type == "conference":
            return "conference"
        if venue_type == "preprint":
            return "preprint"
        if venue_type == "book_series":
            return "book"
        # A known preprint server is the last word, even when the source typed the record
        # "article" (arXiv, SSRN and friends do this upstream).
        for name in (work.get("venue"), venue_meta.get("name")):
            if name and preprint_server_for(str(name)):
                return "preprint"
    return bucket or "other"


def work_countries(work: dict[str, Any]) -> set[str]:
    """ISO-3166 codes of the institutions on the work, as the sources reported them."""
    codes: set[str] = set()
    for author in work.get("authors") or []:
        for institution in author.get("institutions") or []:
            code = str(institution.get("country_code") or "").strip().upper()
            if len(code) == 2 and code.isalpha():
                codes.add(code)
    return codes


def normalize_work_types(values: Iterable[Any] | None) -> list[str]:
    wanted = {str(value).strip().lower() for value in (values or []) if str(value).strip()}
    return [bucket for bucket in TYPE_BUCKETS if bucket in wanted]


def scope_rows_to_countries(
    authors: Iterable[dict[str, Any]],
    papers: Iterable[dict[str, Any]],
    countries: Iterable[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Keep only researcher and paper rows whose own institution is in the selection.

    A country filter on the works is not enough: one work can have authors in several
    countries, so a run for India would otherwise hand back the whole international
    author list. Rows with no resolved country are dropped and counted, never guessed.
    """
    author_rows = list(authors)
    paper_rows = list(papers)
    wanted = {str(code).strip().upper() for code in (countries or []) if str(code).strip()}
    if not wanted:
        return author_rows, paper_rows, {
            "authors_in": len(author_rows),
            "authors_out": len(author_rows),
            "papers_in": len(paper_rows),
            "papers_out": len(paper_rows),
            "authors_no_country": 0,
        }

    scoped_authors = [
        row for row in author_rows
        if str(row.get("country_code") or "").strip().upper() in wanted
    ]
    scoped_papers = [
        row for row in paper_rows
        if str(row.get("author_country_code") or "").strip().upper() in wanted
    ]
    stats = {
        "authors_in": len(author_rows),
        "authors_out": len(scoped_authors),
        "papers_in": len(paper_rows),
        "papers_out": len(scoped_papers),
        "authors_no_country": sum(1 for row in author_rows if not row.get("country_code")),
    }
    return scoped_authors, scoped_papers, stats


def filter_works(
    works: Iterable[dict[str, Any]],
    *,
    countries: Iterable[str] | None = None,
    work_types: Iterable[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Keep the works matching the selected countries and types; return (kept, stats).

    ``unknown_country`` counts works that matched the type filter but carried no
    institution at all — dropped, and reported separately from a country mismatch.
    """
    country_set = {str(code).strip().upper() for code in (countries or []) if str(code).strip()}
    type_set = normalize_work_types(work_types)

    kept: list[dict[str, Any]] = []
    dropped_type = dropped_country = unknown_country = 0
    type_counts: dict[str, int] = {}

    for work in works:
        bucket = work_bucket(work)
        type_counts[bucket] = type_counts.get(bucket, 0) + 1
        if type_set and bucket not in type_set:
            dropped_type += 1
            continue
        if country_set:
            found = work_countries(work)
            if not found:
                unknown_country += 1
                continue
            if not found & country_set:
                dropped_country += 1
                continue
        kept.append(work)

    stats = {
        "works_in": len(kept) + dropped_type + dropped_country + unknown_country,
        "works_out": len(kept),
        "dropped_type": dropped_type,
        "dropped_country": dropped_country,
        "unknown_country": unknown_country,
        "countries": sorted(country_set),
        "work_types": type_set,
        "type_counts": type_counts,
    }
    return kept, stats
