"""Record deduplication and field-level merging.

Order of evidence: DOI -> arXiv id -> normalised title + year -> fuzzy title within the
same year and first-author surname. Merges never discard data: each field falls back to
the next-best source, and every merge is counted so the UI can explain itself.
"""

from __future__ import annotations

import hashlib
from difflib import SequenceMatcher
from typing import Any, Iterable

from .names import arxiv_id_from, name_slug, norm_doi, title_key
from .venues import merge_venue_meta

SOURCE_QUALITY = {
    "openalex": 5,
    "crossref": 4,
    "pubmed": 4,
    "europepmc": 3,
    "semantic_scholar": 2,
    "doaj": 2,
    "hal": 2,
    "arxiv": 1,
}


def _has_institution_country(work: dict[str, Any]) -> bool:
    for author in work.get("authors", []):
        for inst in author.get("institutions", []):
            if inst.get("country_code"):
                return True
    return False


def _merge_author_affiliations(left: dict[str, Any], right: dict[str, Any]) -> tuple[list[dict], list[str]]:
    """Keep every source-reported affiliation for the same byline author."""
    institutions: list[dict] = []
    seen_institutions: set[tuple[str, str, str, str]] = set()
    for item in [*(left.get("institutions") or []), *(right.get("institutions") or [])]:
        if not isinstance(item, dict):
            continue
        key = (
            str(item.get("ror") or ""),
            str(item.get("openalex_id") or ""),
            name_slug(item.get("name") or ""),
            str(item.get("country_code") or "").upper(),
        )
        if key in seen_institutions:
            continue
        seen_institutions.add(key)
        institutions.append(item)

    affiliations: list[str] = []
    for value in [
        left.get("affiliation"), *(left.get("affiliations") or []),
        right.get("affiliation"), *(right.get("affiliations") or []),
    ]:
        text = str(value or "").strip()
        if text and text not in affiliations:
            affiliations.append(text)
    return institutions, affiliations


def _quality(work: dict[str, Any]) -> tuple[int, int]:
    base = max((SOURCE_QUALITY.get(s, 0) for s in work.get("sources", [])), default=0)
    return (base + (2 if _has_institution_country(work) else 0), work.get("citations") or 0)


def _backfill_identity(keep: list[dict], other: list[dict]) -> list[dict]:
    """Keep the winning author list but borrow what the other source published.

    Complementary affiliations/institutions, an address or an ORCID printed by the
    other source belong to the same paper by the same name; dropping them throws away
    evidence and can hide the author's second institution.
    """
    published = {
        name_slug(a.get("name")): a for a in other if name_slug(a.get("name"))
    }
    for author in keep:
        counterpart = published.get(name_slug(author.get("name")))
        if not counterpart:
            continue
        institutions, affiliations = _merge_author_affiliations(author, counterpart)
        author["institutions"] = institutions
        author["affiliations"] = affiliations
        if not author.get("affiliation") and affiliations:
            author["affiliation"] = affiliations[0]
        if not author.get("email") and counterpart.get("email"):
            author["email"] = counterpart["email"]
            author["email_source"] = counterpart.get("email_source") or ""
        if not author.get("orcid") and counterpart.get("orcid"):
            author["orcid"] = counterpart["orcid"]
        if not author.get("openalex_id") and counterpart.get("openalex_id"):
            author["openalex_id"] = counterpart["openalex_id"]
    return keep


def _merge_authors(primary: list[dict], secondary: list[dict]) -> list[dict]:
    """Keep the richer author list and combine matching authors' published metadata."""
    if not primary:
        return secondary
    if not secondary:
        return primary
    primary_rich = _has_institution_country({"authors": primary})
    secondary_rich = _has_institution_country({"authors": secondary})
    if secondary_rich and not primary_rich:
        return _backfill_identity(secondary, primary)
    if len(primary) == len(secondary):
        merged = []
        for left, right in zip(primary, secondary):
            if name_slug(left.get("name")) == name_slug(right.get("name")):
                email = left.get("email") or right.get("email") or ""
                source = (
                    left.get("email_source") if left.get("email")
                    else right.get("email_source")
                ) or ""
                merged.append({
                    **right,
                    **{k: v for k, v in left.items() if v not in (None, "", [])},
                    "institutions": _merge_author_affiliations(left, right)[0],
                    "affiliations": _merge_author_affiliations(left, right)[1],
                    "orcid": left.get("orcid") or right.get("orcid") or "",
                    "email": email,
                    "email_source": source if email else "",
                })
            else:
                merged.append(left)
        return _backfill_identity(merged, secondary)
    return _backfill_identity(primary, secondary)


def _merge_into(base: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    if _quality(other) > _quality(base):
        base, other = other, base

    merged = dict(base)
    merged["doi"] = base.get("doi") or other.get("doi") or ""
    merged["arxiv_id"] = base.get("arxiv_id") or other.get("arxiv_id") or ""
    if not merged["arxiv_id"] and merged["doi"].startswith("10.48550/arxiv."):
        merged["arxiv_id"] = arxiv_id_from(merged["doi"])
    merged["pmcid"] = base.get("pmcid") or other.get("pmcid") or ""
    merged["year"] = base.get("year") or other.get("year")
    merged["date"] = base.get("date") or other.get("date") or ""
    merged["venue"] = base.get("venue") or other.get("venue") or ""
    merged["venue_meta"] = merge_venue_meta(base.get("venue_meta"), other.get("venue_meta"))
    merged["publisher"] = base.get("publisher") or other.get("publisher") or ""
    merged["type"] = base.get("type") or other.get("type") or "article"
    merged["is_oa"] = base.get("is_oa") if base.get("is_oa") is not None else other.get("is_oa")
    merged["citations"] = max(base.get("citations") or 0, other.get("citations") or 0)
    base_abs, other_abs = base.get("abstract") or "", other.get("abstract") or ""
    merged["abstract"] = base_abs if len(base_abs) >= len(other_abs) else other_abs
    merged["url"] = base.get("url") or other.get("url") or ""
    # Every free PDF copy any source knew about: the email pass tries them in order.
    merged["pdf_urls"] = list(dict.fromkeys([
        *(base.get("pdf_urls") or []), *(other.get("pdf_urls") or []),
    ]))
    merged["primary_topic"] = base.get("primary_topic") or other.get("primary_topic") or ""
    merged["topics"] = list(dict.fromkeys([*(base.get("topics") or []), *(other.get("topics") or [])]))
    merged["sources"] = sorted(set([*(base.get("sources") or []), *(other.get("sources") or [])]))
    merged["authors"] = _merge_authors(base.get("authors") or [], other.get("authors") or [])
    merged["merged_from"] = (base.get("merged_from") or 1) + (other.get("merged_from") or 1)
    return merged


def _first_surname(work: dict[str, Any]) -> str:
    authors = work.get("authors") or []
    return name_slug(authors[0].get("name", "")).split(" ")[-1] if authors else ""


def _assign_id(work: dict[str, Any]) -> None:
    seed = work.get("doi") or work.get("arxiv_id") or f"{title_key(work.get('title'))}|{work.get('year')}"
    work["id"] = hashlib.sha1(seed.encode()).hexdigest()[:12]


def dedupe(works: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    stats = {"input": 0, "by_doi": 0, "by_arxiv": 0, "by_title": 0, "by_fuzzy": 0}
    records: list[dict[str, Any]] = []
    by_doi: dict[str, int] = {}
    by_arxiv: dict[str, int] = {}
    by_title: dict[str, int] = {}
    fuzzy_title_keys: list[str] = []
    # The fuzzy fallback only compares records with the same year and first-author
    # surname. Indexing that narrow candidate set avoids a full scan of every prior
    # work for each new record (which made large searches approach O(n²)).
    fuzzy_candidates: dict[tuple[Any, str], list[int]] = {}
    fuzzy_members: dict[tuple[Any, str], set[int]] = {}

    for raw in works:
        stats["input"] += 1
        work = dict(raw)
        work["doi"] = norm_doi(work.get("doi"))
        if not work.get("arxiv_id") and work["doi"].startswith("10.48550/arxiv."):
            # The arXiv DOI *is* the preprint iD; without this the arXiv PDF pass
            # (the best free source of author addresses) never sees the work.
            work["arxiv_id"] = arxiv_id_from(work["doi"])
        work.setdefault("sources", [work.get("source")] if work.get("source") else [])
        if not work.get("title"):
            continue

        doi = work["doi"]
        arxiv = work.get("arxiv_id") or ""
        tkey = f"{title_key(work['title'])}|{work.get('year') or ''}"

        index = None
        if doi and doi in by_doi:
            index, stats["by_doi"] = by_doi[doi], stats["by_doi"] + 1
        elif arxiv and arxiv in by_arxiv:
            index, stats["by_arxiv"] = by_arxiv[arxiv], stats["by_arxiv"] + 1
        elif tkey in by_title:
            index, stats["by_title"] = by_title[tkey], stats["by_title"] + 1

        if index is None and work.get("year"):
            # Narrow fuzzy pass: same year, same first-author surname, near-identical title.
            needle = title_key(work["title"])
            family = _first_surname(work)
            if family:
                for pos in fuzzy_candidates.get((work.get("year"), family), []):
                    candidate = records[pos]
                    # A merge can replace the primary author list. Ignore stale index
                    # entries rather than letting a former surname create a false match.
                    if candidate.get("year") != work.get("year") or _first_surname(candidate) != family:
                        continue
                    matcher = SequenceMatcher(None, needle, fuzzy_title_keys[pos])
                    if matcher.real_quick_ratio() < 0.94 or matcher.quick_ratio() < 0.94:
                        continue
                    ratio = matcher.ratio()
                    if ratio >= 0.94:
                        index, stats["by_fuzzy"] = pos, stats["by_fuzzy"] + 1
                        break

        if index is None:
            records.append(work)
            index = len(records) - 1
            fuzzy_title_keys.append(title_key(work.get("title")))
        else:
            records[index] = _merge_into(records[index], work)
            fuzzy_title_keys[index] = title_key(records[index].get("title"))

        current = records[index]
        if current.get("doi"):
            by_doi.setdefault(current["doi"], index)
        if current.get("arxiv_id"):
            by_arxiv.setdefault(current["arxiv_id"], index)
        by_title.setdefault(f"{title_key(current['title'])}|{current.get('year') or ''}", index)
        if current.get("year"):
            family = _first_surname(current)
            if family:
                key = (current.get("year"), family)
                bucket = fuzzy_candidates.setdefault(key, [])
                members = fuzzy_members.setdefault(key, set())
                if index not in members:
                    bucket.append(index)
                    members.add(index)

    for work in records:
        work["merged_from"] = work.get("merged_from", 1)
        _assign_id(work)

    stats["unique"] = len(records)
    stats["duplicates_removed"] = stats["input"] - len(records)
    return records, stats
