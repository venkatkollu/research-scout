"""Author identity clustering, country resolution and row building.

Country policy: we report the country of the author's *institution*, never nationality.
Every country value carries the evidence that produced it and a confidence score, and a
blank beats a guess.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from .core.countries import code_to_name, parse_country
from .core.affiliations import institution_name_from_affiliation
from .core.emails import EMAIL_SOURCE_RANK, pick_email  # noqa: F401 — re-exported for callers
from .core.names import clean_name, clean_text, name_slug

IDENTITY_CONFIDENCE = {"orcid": 0.98, "openalex": 0.95, "name_inst": 0.80, "name_only": 0.45}


def _better_email_source(current: str, candidate: str) -> str:
    return candidate if EMAIL_SOURCE_RANK.get(candidate, 0) > EMAIL_SOURCE_RANK.get(current, 0) else current


def _best_institution(author: dict[str, Any]) -> dict[str, str] | None:
    institutions = [i for i in author.get("institutions") or [] if i.get("name") or i.get("country_code")]
    if not institutions:
        return None
    with_country = [i for i in institutions if i.get("country_code")]
    pool = with_country or institutions
    return sorted(
        pool,
        key=lambda i: (bool(i.get("ror")), bool(i.get("openalex_id"))),
        reverse=True,
    )[0]


def _inst_key(inst: dict[str, str]) -> str:
    return inst.get("ror") or name_slug(inst.get("name"))


def identity_key(author: dict[str, Any]) -> tuple[str | None, str]:
    if author.get("openalex_id"):
        return f"oa:{author['openalex_id']}", "openalex"
    if author.get("orcid"):
        return f"orcid:{author['orcid']}", "orcid"
    inst = _best_institution(author)
    if inst and _inst_key(inst):
        return f"nm:{name_slug(author['name'])}|{_inst_key(inst)}", "name_inst"
    return None, "name_only"


def _new_cluster(author: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "names": Counter(),
        "papers": {},
        "coauthors": set(),
        "institutions": Counter(),
        "institution_country": {},
        "institution_country_years": {},
        "institution_years": {},
        "country_votes": Counter(),
        "country_years": {},
        "country_sources": defaultdict(set),
        "affiliation": "",
        "affiliation_year": -1,
        "emails": Counter(),
        "email_years": {},
        "email_sources": {},
        "orcid": "",
        "openalex_id": "",
        "s2_id": "",
        # Authorship: where this person sat on each paper (0-based index) and how
        # many authors that paper had, so first/last/corresponding can be evidenced.
        "positions": {},
        "author_totals": {},
        "corresponding": set(),
    }


def _add(
    cluster: dict[str, Any],
    work: dict[str, Any],
    author: dict[str, Any],
    coauthors: set[str],
    index: int,
) -> None:
    cluster["names"][clean_name(author["name"])] += 1
    cluster["papers"][work["id"]] = work
    own = name_slug(author["name"])
    cluster["coauthors"] |= {c for c in coauthors if c and c != own}
    cluster["positions"][work["id"]] = index
    cluster["author_totals"][work["id"]] = len(work.get("authors") or [])
    if author.get("corresponding"):
        cluster["corresponding"].add(work["id"])

    year = work.get("year") or 0
    institutions = [
        item for item in author.get("institutions") or []
        if item.get("name") or item.get("country_code")
    ]
    if not institutions and author.get("affiliation"):
        raw_affiliation = author["affiliation"]
        institution = institution_name_from_affiliation(raw_affiliation)
        if institution:
            institutions = [{
                "name": institution,
                "ror": "",
                "openalex_id": "",
                "country_code": parse_country(raw_affiliation) or "",
            }]
    # A paper can list more than one institution for an author. Retain each evidenced
    # affiliation so the country summary and detail view do not silently drop one.
    unique_institutions: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in institutions:
        signature = (
            str(item.get("name") or ""),
            str(item.get("ror") or ""),
            str(item.get("openalex_id") or ""),
        )
        unique_institutions.setdefault(signature, item)
    paper_country_sources: dict[str, set[str]] = defaultdict(set)
    for inst in unique_institutions.values():
        key = (inst.get("name") or "", inst.get("ror") or "", inst.get("openalex_id") or "")
        cluster["institutions"][key] += 1
        cluster["institution_years"][key] = max(
            cluster["institution_years"].get(key, 0), year
        )
        code = inst.get("country_code") or ""
        if code:
            known_year = cluster["institution_country_years"].get(key, -1)
            if key not in cluster["institution_country"] or year > known_year:
                cluster["institution_country"][key] = code
                cluster["institution_country_years"][key] = year
            paper_country_sources[code].add(
                "openalex_institution" if (inst.get("ror") or inst.get("openalex_id"))
                else "paper_affiliation"
            )
    # A multi-affiliated paper is one piece of publication evidence per country, even
    # if it names several campuses in that country.
    for code, evidence_sources in paper_country_sources.items():
        cluster["country_votes"][code] += 1
        cluster["country_years"][code] = max(cluster["country_years"].get(code, 0), year)
        cluster["country_sources"][code].update(evidence_sources)

    if author.get("affiliation") and year >= cluster["affiliation_year"]:
        cluster["affiliation"] = author["affiliation"]
        cluster["affiliation_year"] = year
    if author.get("email"):
        cluster["emails"][author["email"]] += 1
        cluster["email_years"][author["email"]] = max(cluster["email_years"].get(author["email"], 0), year)
        cluster["email_sources"][author["email"]] = _better_email_source(
            cluster["email_sources"].get(author["email"], ""),
            author.get("email_source") or "affiliation",
        )
    cluster["orcid"] = cluster["orcid"] or author.get("orcid", "")
    cluster["openalex_id"] = cluster["openalex_id"] or author.get("openalex_id", "")
    cluster["s2_id"] = cluster["s2_id"] or author.get("s2_id", "")


KIND_RANK = {"orcid": 4, "openalex": 3, "name_inst": 2, "name_only": 1}


def _absorb(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Fold a duplicate cluster into another (only when an ORCID proves identity)."""
    target["names"].update(source["names"])
    target["papers"].update(source["papers"])
    target["coauthors"] |= source["coauthors"]
    target["institutions"].update(source["institutions"])
    for key, year in source["institution_years"].items():
        target["institution_years"][key] = max(target["institution_years"].get(key, 0), year)
    target["emails"].update(source["emails"])
    for email, year in source["email_years"].items():
        target["email_years"][email] = max(target["email_years"].get(email, 0), year)
    for email, source_name in source["email_sources"].items():
        target["email_sources"][email] = _better_email_source(
            target["email_sources"].get(email, ""), source_name
        )
    for key, code in source["institution_country"].items():
        source_year = source["institution_country_years"].get(key, 0)
        target_year = target["institution_country_years"].get(key, -1)
        if key not in target["institution_country"] or source_year > target_year:
            target["institution_country"][key] = code
            target["institution_country_years"][key] = source_year
    target["country_votes"].update(source["country_votes"])
    for code, year in source["country_years"].items():
        target["country_years"][code] = max(target["country_years"].get(code, 0), year)
    for code, sources in source["country_sources"].items():
        target["country_sources"][code] |= sources
    if source["affiliation_year"] > target["affiliation_year"]:
        target["affiliation"] = source["affiliation"]
        target["affiliation_year"] = source["affiliation_year"]
    for work_id, position in source["positions"].items():
        target["positions"].setdefault(work_id, position)
    for work_id, total in source["author_totals"].items():
        target["author_totals"].setdefault(work_id, total)
    target["corresponding"] |= source["corresponding"]
    target["orcid"] = target["orcid"] or source["orcid"]
    target["openalex_id"] = target["openalex_id"] or source["openalex_id"]
    target["s2_id"] = target["s2_id"] or source["s2_id"]
    if KIND_RANK.get(source["kind"], 0) > KIND_RANK.get(target["kind"], 0):
        target["kind"] = source["kind"]


def _cluster_authors(works: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    clusters: dict[str, dict[str, Any]] = {}
    orphans: list[tuple[dict[str, Any], dict[str, Any], set[str], int]] = []

    for work in works:
        coauthors = {name_slug(a["name"]) for a in work.get("authors") or []}
        for index, author in enumerate(work.get("authors") or []):
            key, kind = identity_key(author)
            if key is None:
                orphans.append((work, author, coauthors, index))
                continue
            cluster = clusters.get(key)
            if cluster is None:
                cluster = clusters[key] = _new_cluster(author, kind)
            _add(cluster, work, author, coauthors, index)

    by_name: dict[str, list[str]] = defaultdict(list)
    for key, cluster in clusters.items():
        for name in cluster["names"]:
            slug = name_slug(name)
            if slug and key not in by_name[slug]:
                by_name[slug].append(key)

    for work, author, coauthors, index in orphans:
        slug = name_slug(author["name"])
        target: str | None = None
        candidates = by_name.get(slug, [])
        if len(candidates) == 1:
            target = candidates[0]
        else:
            # Only merge an affiliation-less author into a namesake when they share a
            # co-author; otherwise identical names at different labs would collide.
            for key in candidates:
                if clusters[key]["coauthors"] & (coauthors - {slug}):
                    target = key
                    break
        if target is None:
            target = f"nm:{slug}|"
            if target not in clusters:
                clusters[target] = _new_cluster(author, "name_only")
                by_name[slug].append(target)
        _add(clusters[target], work, author, coauthors, index)

    # Same ORCID on two clusters means one person, whatever the other evidence says.
    by_orcid: dict[str, str] = {}
    for key, cluster in list(clusters.items()):
        orcid = cluster["orcid"]
        if not orcid:
            continue
        holder = by_orcid.get(orcid)
        if holder is None or holder not in clusters:
            by_orcid[orcid] = key
            continue
        _absorb(clusters[holder], cluster)
        clusters.pop(key, None)

    return clusters


def _pick_country(cluster: dict[str, Any]) -> tuple[str, str, str, float]:
    votes: Counter = cluster["country_votes"]
    if not votes:
        return "", "", "", 0.0
    code = max(votes, key=lambda c: (cluster["country_years"].get(c, 0), votes[c]))
    sources = cluster["country_sources"].get(code) or set()
    source = "openalex_institution" if "openalex_institution" in sources else "paper_affiliation"
    confidence = 0.93 if source == "openalex_institution" else 0.72
    if len(votes) > 1:
        confidence -= 0.12
    if not any(cluster["country_years"].values()):
        confidence -= 0.05
    return code, code_to_name(code), source, round(max(confidence, 0.3), 2)


def _pick_institution(cluster: dict[str, Any], country: str) -> tuple[str, str]:
    """Return (institution name, city). Prefers the institution that produced the country."""
    options: Counter = cluster["institutions"]
    if not options:
        affiliation = cluster["affiliation"]
        head = clean_text(affiliation.split(",")[0]) if affiliation else ""
        return head, ""
    countries = cluster["institution_country"]
    in_country = [key for key in options if country and countries.get(key) == country]
    best = max(in_country or list(options), key=lambda k: (options[k], bool(k[1])))
    return best[0], ""


def _pick_name(cluster: dict[str, Any]) -> str:
    names = cluster["names"]
    if not names:
        return ""
    return max(names, key=lambda n: (names[n], len(n)))


VenueLookup = Callable[[dict[str, Any]], dict[str, Any] | None]


def _work_group_id(work: dict[str, Any]) -> str:
    """Same title+year means the preprint and its published version share a group."""
    from .core.names import title_key

    seed = f"{title_key(work.get('title'))}|{work.get('year') or ''}"
    return "g" + hashlib.sha1(seed.encode()).hexdigest()[:12]


VENUE_TYPE_RANK = {
    "journal": 0, "conference": 1, "book_series": 2,
    "repository": 3, "preprint": 4, "unknown": 5,
}


def _primary_venue(venues: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not venues:
        return None
    counts = Counter(venue.get("display_name", "") for venue in venues)
    by_name = {venue.get("display_name", ""): venue for venue in venues}
    name = min(
        counts,
        key=lambda value: (
            -counts[value],
            VENUE_TYPE_RANK.get(by_name[value].get("venue_type") or "unknown", 5),
            value,
        ),
    )
    return by_name.get(name)


def _researcher_venue_columns(papers: list[dict[str, Any]], venue_for_work: VenueLookup | None) -> dict[str, Any]:
    venues = [lookup for lookup in (
        venue_for_work(paper) if venue_for_work else None for paper in papers
    ) if lookup]
    if not venues:
        return {
            "primary_venue": "", "top_venues": "", "n_journal": 0, "n_preprint": 0,
            "n_diamond_venue": 0, "diamond_share": 0.0, "venues_evidence": "",
            "venue_detail": None, "_venue_ids": "",
        }

    counts = Counter(venue.get("display_name", "") for venue in venues)
    by_name = {venue.get("display_name", ""): venue for venue in venues}
    ranked = sorted(
        counts.items(),
        key=lambda item: (
            -item[1],
            VENUE_TYPE_RANK.get(by_name[item[0]].get("venue_type") or "unknown", 5),
            item[0],
        ),
    )[:3]
    primary = _primary_venue(venues)
    n_journal = sum(1 for venue in venues if venue.get("venue_type") == "journal")
    n_preprint = sum(1 for venue in venues if venue.get("venue_type") == "preprint")
    n_diamond = sum(1 for venue in venues if venue.get("is_diamond") is True)
    # Every venue this researcher published in (not just the top three), so the UI can
    # list a journal's researchers. API-only field: never a CSV column.
    venue_ids: list[str] = []
    for venue in venues:
        venue_id = venue.get("venue_id") or ""
        if venue_id and venue_id not in venue_ids:
            venue_ids.append(venue_id)
    evidence = []
    for name, _ in ranked:
        venue = by_name[name]
        if not name:
            continue
        label = f"{name} [{venue.get('venue_id', '')}, {venue.get('venue_type') or 'unknown'}"
        if venue.get("is_diamond") is True:
            label += ", diamond"
        confidence = venue.get("match_confidence")
        if isinstance(confidence, (int, float)):
            label += f", {confidence:.2f}"
        evidence.append(label + "]")

    return {
        "primary_venue": primary.get("display_name", "") if primary else "",
        "top_venues": " | ".join(
            f"{name} ({by_name[name].get('venue_type') or 'unknown'})" for name, _ in ranked if name
        ),
        "n_journal": n_journal,
        "n_preprint": n_preprint,
        "n_diamond_venue": n_diamond,
        "diamond_share": round(n_diamond / len(papers), 2) if papers else 0.0,
        "venues_evidence": " | ".join(evidence),
        "venue_detail": primary,
        "_venue_ids": ";".join(venue_ids),
    }


#: Distribution order for the author-position summary string.
POSITION_ORDER = ("1st", "2nd", "3rd", "middle", "last")


def _position_label(position: int, total: int) -> str:
    """Bucket a 0-based author index for the compact summary string.

    First author wins, then last author (the senior slot on a multi-author
    paper), then the ordinal for 2nd/3rd; everything else is middle.
    """
    if position == 0:
        return "1st"
    if total > 1 and position == total - 1:
        return "last"
    if position == 1:
        return "2nd"
    if position == 2:
        return "3rd"
    return "middle"


def build_author_rows(
    works: list[dict[str, Any]],
    *,
    min_papers: int = 1,
    venue_for_work: VenueLookup | None = None,
) -> list[dict[str, Any]]:
    clusters = _cluster_authors(works)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    rows: list[dict[str, Any]] = []

    for key, cluster in clusters.items():
        papers = list(cluster["papers"].values())
        if len(papers) < min_papers:
            continue

        country_code, country, country_source, country_conf = _pick_country(cluster)
        institution, city = _pick_institution(cluster, country_code)
        name = _pick_name(cluster)
        years = [p["year"] for p in papers if p.get("year")]
        citations = sum(p.get("citations") or 0 for p in papers)
        sources = sorted({s for p in papers for s in p.get("sources") or []})

        topic_votes: Counter = Counter()
        for paper in papers:
            if paper.get("primary_topic"):
                topic_votes[paper["primary_topic"]] += 2
            for topic in paper.get("topics") or []:
                topic_votes[topic] += 1
        topics = [t for t, _ in topic_votes.most_common(6)]

        ranked = sorted(papers, key=lambda p: (p.get("citations") or 0, p.get("year") or 0), reverse=True)
        paper_labels = []
        for paper in ranked[:8]:
            label = f"{clean_text(paper['title'], 110)} ({paper.get('year') or 'n.d.'})"
            if paper.get("doi"):
                label += f" [{paper['doi']}]"
            paper_labels.append(label)

        email = pick_email(
            [(address, count, cluster["email_years"].get(address, 0)) for address, count in cluster["emails"].items()]
        )
        email_source = cluster["email_sources"].get(email, "") if email else ""

        identity_conf = IDENTITY_CONFIDENCE.get(cluster["kind"], 0.5)
        if cluster["kind"] == "name_only" and len(papers) > 1:
            identity_conf = 0.4

        venue_columns = _researcher_venue_columns(papers, venue_for_work)
        affiliation_history = [
            {
                "name": key[0],
                "ror": key[1],
                "openalex_id": key[2],
                "country_code": cluster["institution_country"].get(key, ""),
                "works_count": count,
                "last_year": cluster["institution_years"].get(key, 0) or "",
                "source": "OpenAlex institution" if key[1] or key[2] else "Paper affiliation metadata",
            }
            for key, count in sorted(
                cluster["institutions"].items(),
                key=lambda item: (
                    -cluster["institution_years"].get(item[0], 0),
                    -item[1],
                    item[0][0].casefold(),
                ),
            )[:12]
        ]

        # Authorship: evidenced position on each paper (0-based in the work's
        # author list — the same index build_paper_rows writes to paper rows).
        positions = cluster["positions"]
        totals = cluster["author_totals"]
        first_author = sum(1 for pos in positions.values() if pos == 0)
        last_author = sum(
            1 for work_id, pos in positions.items()
            if totals.get(work_id, 1) > 1 and pos == totals.get(work_id, 1) - 1
        )
        corresponding = len(cluster["corresponding"] & set(positions))
        pos_counts: Counter = Counter(
            _position_label(pos, totals.get(work_id, pos + 1))
            for work_id, pos in positions.items()
        )
        position_summary = " · ".join(
            f"{label}×{pos_counts[label]}" for label in POSITION_ORDER if pos_counts[label]
        )

        paper_positions: list[dict[str, Any]] = []
        for paper in ranked:
            work_id = paper["id"]
            if work_id not in positions:
                continue
            position = positions[work_id]
            total = totals.get(work_id, position + 1)
            venue = venue_for_work(paper) if venue_for_work else None
            paper_positions.append({
                "title": clean_text(paper.get("title"), 160),
                "year": paper.get("year") or "",
                "doi": paper.get("doi") or "",
                "venue": clean_text(paper.get("venue")),
                "venue_type": (venue or {}).get("venue_type") or "",
                "citations": paper.get("citations") or 0,
                "position": position + 1,
                "total_authors": total,
                "corresponding": work_id in cluster["corresponding"],
            })
        paper_positions = paper_positions[:20]

        rows.append({
            "researcher_id": cluster["openalex_id"] or (key.split(":", 1)[1] if key.startswith("orcid:") else key),
            "full_name": name,
            "name_variants": "; ".join(sorted(cluster["names"], key=lambda n: -cluster["names"][n])[:4]),
            "orcid": cluster["orcid"],
            "institution": institution,
            "department": "",
            "city": city,
            "country": country,
            "country_code": country_code,
            "position": "",
            "email_public": email,
            "email_source": email_source,
            "homepage_url": "",
            "profile_url": f"https://openalex.org/{cluster['openalex_id']}" if cluster["openalex_id"] else "",
            "scholar_profile_url": "",
            "paper_count": len(papers),
            "first_year": min(years) if years else "",
            "last_year": max(years) if years else "",
            "citation_count": citations,
            "primary_topic": topics[0] if topics else "",
            "topics": "; ".join(topics[:5]),
            "papers": " | ".join(paper_labels),
            "paper_titles": " | ".join(clean_text(p["title"], 120) for p in ranked[:8]),
            "co_author_count": len(cluster["coauthors"]),
            "first_author_papers": first_author,
            "last_author_papers": last_author,
            "corresponding_papers": corresponding,
            "author_position_summary": position_summary,
            "country_source": country_source,
            "country_confidence": country_conf,
            "identity_confidence": round(identity_conf, 2),
            "sources": ";".join(sources),
            "last_updated": now,
            **venue_columns,
            "_affiliation_raw": cluster["affiliation"],
            "_affiliations": affiliation_history,
            # API-only (never a CSV column): per-paper authorship for the
            # outreach brief — position, corresponding flag, venue, citations.
            "_paper_positions": paper_positions,
        })

    rows.sort(key=lambda r: (r["paper_count"], r["citation_count"]), reverse=True)
    return rows


def _paper_venue_columns(work: dict[str, Any], venue: dict[str, Any] | None) -> dict[str, Any]:
    """Venue fields for one paper row. ``venue`` is a summary produced by the pipeline."""
    meta = work.get("venue_meta") or {}
    doi = work.get("doi") or ""
    journal_ref = meta.get("journal_ref") or ""
    venue_type = (venue or {}).get("venue_type") or ""

    published_version_doi = ""
    # An arXiv DOI identifies the preprint; a non-arXiv DOI on a preprint record is the
    # published version. Without a DOI, a journal_ref is kept out of the DOI column.
    if venue_type == "preprint" and doi and not doi.startswith("10.48550/arxiv"):
        published_version_doi = doi
    elif journal_ref and doi and not doi.startswith("10.48550/arxiv"):
        published_version_doi = doi

    values: dict[str, Any] = {
        "venue_id": "",
        "venue_name_raw": clean_text(work.get("venue")),
        "venue_type": venue_type,
        "is_diamond": (venue or {}).get("is_diamond"),
        "apc_usd": (venue or {}).get("apc_usd"),
        "venue_homepage_url": (venue or {}).get("homepage_url", ""),
        "preprint_server": (venue or {}).get("display_name", "") if venue_type == "preprint" else "",
        "published_version_doi": published_version_doi,
        "work_group_id": _work_group_id(work),
        "venue_oa_status": (venue or {}).get("oa_status", ""),
        "venue_match_confidence": (venue or {}).get("match_confidence", 0.0),
        "venue_provenance": json.dumps(venue.get("provenance") or {}, sort_keys=True) if venue else "",
    }
    if venue:
        values["venue_id"] = venue.get("venue_id", "")
    values["venue_detail"] = venue
    return values


def build_paper_rows(
    works: list[dict[str, Any]],
    *,
    venue_for_work: VenueLookup | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for work in works:
        venue = venue_for_work(work) if venue_for_work else None
        venue_columns = _paper_venue_columns(work, venue)
        for position, author in enumerate(work.get("authors") or []):
            inst = _best_institution(author)
            rows.append({
                "paper_id": work["id"],
                "doi": work.get("doi", ""),
                "arxiv_id": work.get("arxiv_id", ""),
                "title": work["title"],
                "year": work.get("year") or "",
                "publication_date": work.get("date", ""),
                "venue": work.get("venue", ""),
                "publisher": work.get("publisher", ""),
                "type": work.get("type", ""),
                "is_open_access": work.get("is_oa"),
                "citation_count": work.get("citations") or 0,
                "primary_topic": work.get("primary_topic", ""),
                "topics": "; ".join((work.get("topics") or [])[:5]),
                "author_position": position + 1,
                "is_corresponding": bool(author.get("corresponding")),
                "author_name": author.get("name", ""),
                "author_orcid": author.get("orcid", ""),
                "author_email": author.get("email", ""),
                "author_email_source": author.get("email_source", ""),
                "author_institution": (inst or {}).get("name", ""),
                "author_country_code": (inst or {}).get("country_code", ""),
                "abstract_short": clean_text(work.get("abstract"), 400),
                "url": work.get("url", ""),
                "sources": ";".join(work.get("sources") or []),
                **venue_columns,
            })
    rows.sort(key=lambda r: (r["year"] or 0, r["citation_count"]), reverse=True)
    return rows
