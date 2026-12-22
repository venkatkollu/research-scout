"""Job orchestrator: harvest -> dedupe -> enrich -> resolve -> export.

Every stage writes a progress event and degrades instead of crashing: a failing source
costs that source's results, not the run.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from typing import Any, Awaitable, Callable

from .agents.plan import SearchPlan, build_plan
from .agents.email_enrich import enrich_emails
from .agents.venue_enrich import attach_run_usage, enrich_venues
from .agents.venue_urls import load_wikidata_urls, verify_venues
from .authors import build_author_rows, build_paper_rows
from .config import EXPORT_DIR, settings
from .core import activity
from .core.dedupe import dedupe
from .core.emails import attach_author_emails
from .core.names import name_slug
from .core.venues import VenueRecord, cluster_venues, signal_from_work
from .core.workfilter import filter_works, scope_rows_to_countries
from .export import (
    LEAD_COLUMNS,
    PAPER_COLUMNS,
    RESEARCHER_COLUMNS,
    SCHEMA_VERSION,
    VENUE_COLUMNS,
    lead_rows,
    to_csv,
)
from .store import add_event, get_artifact, save_artifact, update_job
from .tools import arxiv, crossref, doaj, europepmc, hal, openalex, pubmed, semantic_scholar
from .tools.base import FetchResult
from .autonomy import checkpoint as checkpoints

HARVESTERS: dict[str, Callable[..., Awaitable[FetchResult]]] = {
    "openalex": openalex.harvest,
    "semantic_scholar": semantic_scholar.harvest,
    "arxiv": arxiv.harvest,
    "crossref": crossref.harvest,
    "europepmc": europepmc.harvest,
    "pubmed": pubmed.harvest,
    "doaj": doaj.harvest,
    "hal": hal.harvest,
}

SOURCE_LABELS = {
    "openalex": "OpenAlex",
    "semantic_scholar": "Semantic Scholar",
    "arxiv": "arXiv",
    "crossref": "Crossref",
    "europepmc": "Europe PMC",
    "pubmed": "PubMed",
    "doaj": "DOAJ",
    "hal": "HAL",
}


#: Wall-clock budget per email pass, by search depth. A maximum-depth run has many
#: more papers to read, so it gets proportionally longer rather than silently skipping
#: half of them. ``find_emails.py --deep/--all`` scale these through settings instead.
EMAIL_BUDGET_BY_DEPTH: dict[int, float] = {
    1: 120.0,
    2: 240.0,
    3: 480.0,
    4: 1200.0,
}


def _progress(job_id: str, stage: str, message: str, progress: float, **data: Any) -> None:
    activity.set_stage(stage)
    update_job(job_id, stage=stage, progress=progress)
    add_event(job_id, stage, message, data or None)


async def _harvest_all(plan: SearchPlan) -> list[FetchResult]:
    tasks: dict[str, asyncio.Task] = {}
    for name in plan.sources:
        extra: dict[str, Any] = {}
        if name == "openalex":
            # Depth raises the ceiling, never the floor: max_works stays the user's choice.
            per_source = plan.max_works * 2 if plan.depth >= 3 else plan.max_works
            extra = {"countries": plan.countries, "pages": plan.openalex_pages}
        else:
            per_source = min(plan.max_works, plan.per_source_limit)
        tasks[name] = asyncio.create_task(
            HARVESTERS[name](
                plan.topic,
                year_from=plan.year_from,
                year_to=plan.year_to,
                limit=per_source,
                deep=plan.deep,
                **extra,
            )
        )

    raw = await asyncio.gather(*tasks.values(), return_exceptions=True)
    results: list[FetchResult] = []
    for name, item in zip(tasks.keys(), raw):
        if isinstance(item, BaseException):
            results.append(FetchResult(source=name, error=f"{type(item).__name__}: {item}"))
        else:
            results.append(item)
    return results


def _pair_authors(local: list[dict[str, Any]], remote: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Match the same paper's author lists across sources, which spell names differently."""
    if not local or not remote:
        return []
    if len(local) == len(remote) and all(
        name_slug(left.get("name", "")) == name_slug(right.get("name", ""))
        or set(name_slug(left.get("name", "")).split()) == set(name_slug(right.get("name", "")).split())
        for left, right in zip(local, remote)
    ):
        return list(zip(local, remote))

    by_family: dict[str, list[dict[str, Any]]] = {}
    for record in remote:
        slug = name_slug(record.get("name", ""))
        if slug:
            by_family.setdefault(slug.split()[-1], []).append(record)

    used: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for author in local:
        slug = name_slug(author.get("name", ""))
        if not slug:
            continue
        options = [r for r in by_family.get(slug.split()[-1], []) if id(r) not in used]
        if not options:
            continue
        exact = [r for r in options if name_slug(r.get("name", "")) == slug]
        initial = slug.split()[0][:1]
        by_initial = [
            r for r in options
            if name_slug(r.get("name", "")).split()[0][:1] == initial
        ]
        candidates = exact or by_initial or options
        if len(candidates) != 1:
            # Same-family namesakes with no unique full-name/initial match must not
            # borrow each other's OpenAlex IDs, ORCIDs, institutions, or email.
            continue
        match = candidates[0]
        used.add(id(match))
        pairs.append((author, match))
    return pairs


def _attach_emails(works: list[dict[str, Any]]) -> int:
    """Recover published author addresses from the affiliation strings we already hold."""
    found = 0
    for work in works:
        for author in work.get("authors") or []:
            if author.get("email"):
                continue
            attach_author_emails(author)
            found += int(bool(author.get("email")))
    return found


async def _enrich_with_openalex(works: list[dict[str, Any]]) -> int:
    """Attach OpenAlex author IDs, institutions, topics and venues to every DOI we hold.

    This is what makes author identity durable: without a shared identifier the same
    person arrives under several spellings and splits into several rows.
    """
    candidates = [work for work in works if work.get("doi")][: settings.enrich_openalex_works_limit]
    if not candidates:
        return 0

    lookup = await openalex.works_by_dois([work["doi"] for work in candidates])
    enriched = 0
    for work in candidates:
        match = lookup.get(work["doi"])
        if not match:
            continue
        gained = False
        for author, counterpart in _pair_authors(work.get("authors") or [], match.get("authors") or []):
            if counterpart.get("openalex_id"):
                author["openalex_id"] = counterpart["openalex_id"]
                gained = True
            if counterpart.get("orcid") and not author.get("orcid"):
                author["orcid"] = counterpart["orcid"]
            if counterpart.get("institutions"):
                author["institutions"] = counterpart["institutions"]
            if counterpart.get("affiliation") and not author.get("affiliation"):
                author["affiliation"] = counterpart["affiliation"]
            if counterpart.get("affiliations") and not author.get("affiliations"):
                author["affiliations"] = counterpart["affiliations"]
            if counterpart.get("email") and not author.get("email"):
                author["email"] = counterpart["email"]

        if not work.get("primary_topic") and match.get("primary_topic"):
            work["primary_topic"] = match["primary_topic"]
            gained = True
        if match.get("topics"):
            work["topics"] = list(dict.fromkeys([*(work.get("topics") or []), *match["topics"]]))[:8]
        if not work.get("venue") and match.get("venue"):
            work["venue"] = match["venue"]
        if not work.get("publisher") and match.get("publisher"):
            work["publisher"] = match["publisher"]
        if not work.get("pmcid") and match.get("pmcid"):
            work["pmcid"] = match["pmcid"]
        work["citations"] = max(work.get("citations") or 0, match.get("citations") or 0)
        work["abstract"] = work.get("abstract") or match.get("abstract") or ""
        work["sources"] = sorted(set(work.get("sources") or []) | {"openalex"})
        enriched += int(gained)
    return enriched


def _venue_summary(record: VenueRecord | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "venue_id": record.venue_id,
        "display_name": record.display_name,
        "venue_type": record.venue_type,
        "is_diamond": record.is_diamond,
        "apc_usd": record.apc_usd,
        "homepage_url": record.homepage_url,
        "oa_status": record.oa_status,
        "url_source": record.url_source,
        "url_status": record.url_status,
        "ambiguous": record.ambiguous,
        "candidates": record.candidates,
        "match_confidence": record.match_confidence,
        "provenance": record.provenance,
    }


async def _resolve_venues(
    job_id: str,
    works: list[dict[str, Any]],
    plan: SearchPlan,
) -> tuple[Any, dict[str, Any], dict[str, int]]:
    """Cluster venues, enrich their metadata and verify one evidenced URL each.

    No stage here can fail the job: a dead API or URL costs that field, never the run.
    """
    clustering = cluster_venues(works)
    records = clustering.venues
    _progress(
        job_id, "venues:resolve",
        f"Resolved {len(records)} venues from {len(works)} works",
        74, venues=len(records),
    )

    enrichment: dict[str, Any] = {
        "records": len(records), "openalex": 0, "doaj": 0, "diamond": 0,
        "unknown_diamond": 0, "errors": [],
    }
    url_stats: dict[str, int] = {
        "resolved": 0, "verified": 0, "blocked": 0, "unreachable": 0, "failed": 0,
        "skipped": 0,
    }

    if plan.venue_enrich and records:
        activity.set_stage("venues:enrich")
        try:
            enrichment = await enrich_venues(clustering)
            _progress(
                job_id, "venues:enrich",
                f"Enriched {enrichment['openalex']} venues from OpenAlex, "
                f"{enrichment['doaj']} from DOAJ; {enrichment['diamond']} diamond",
                77, **enrichment,
            )
        except Exception as exc:  # noqa: BLE001 — enrichment degrades, it never fails
            add_event(job_id, "venues:enrich", f"venue enrichment skipped: {exc}")
        try:
            wikidata = await load_wikidata_urls(clustering)
            if wikidata:
                add_event(job_id, "venues:enrich", f"Wikidata supplied {wikidata} official websites")
        except Exception as exc:  # noqa: BLE001
            add_event(job_id, "venues:enrich", f"Wikidata lookup skipped: {exc}")
        activity.set_stage("venues:verify")
        try:
            url_stats = await verify_venues(clustering)
            _progress(
                job_id, "venues:verify",
                f"Verified {url_stats['verified']} venue sites "
                f"({url_stats['blocked']} blocked, {url_stats['unreachable']} unreachable; kept and flagged)",
                80, **url_stats,
            )
        except Exception as exc:  # noqa: BLE001
            add_event(job_id, "venues:verify", f"URL verification skipped: {exc}")
    elif records:
        add_event(job_id, "venues:enrich", "Venue metadata enrichment disabled for this run")

    attach_run_usage(clustering, works)
    return clustering, enrichment, url_stats


async def run_job(job_id: str, payload: dict[str, Any]) -> None:
    started = time.monotonic()
    try:
        plan = build_plan(payload)
    except ValueError as exc:
        update_job(job_id, status="failed", stage="failed", error=str(exc), finished_at=time.time())
        add_event(job_id, "failed", str(exc))
        return

    update_job(job_id, status="running")
    activity.bind(job_id)
    try:
        _progress(job_id, "planning", f"Planned {len(plan.keywords)} keywords across {len(plan.sources)} sources", 4,
                  topic=plan.topic, keywords=plan.keywords)
        _cp_save(job_id, "plan", {"topic": plan.topic, "sources": plan.sources})

        source_coverage: list[dict[str, Any]] = []
        harvest_cp = checkpoints.load(job_id, "harvest")
        if harvest_cp:
            add_event(job_id, "harvesting", "Resuming from saved harvest checkpoint")
            all_works = harvest_cp.get("works") or []
            source_coverage = harvest_cp.get("sources") or []
            results = [
                FetchResult(
                    source=item.get("source", ""), works=[], error=item.get("error"),
                    requests=item.get("requests", 0), cached=item.get("cached", 0),
                    ms=item.get("ms", 0),
                )
                for item in source_coverage
            ]
            ok_sources = [r.source for r in results if not r.error]
            if not all_works:
                raise RuntimeError("Saved harvest checkpoint contains no works")
        else:
            _progress(job_id, "harvesting", "Querying scholarly sources in parallel", 8)
            results = await _harvest_all(plan)
            all_works = [work for result in results for work in result.works]
            ok_sources = [r.source for r in results if not r.error]
            source_coverage = [r.as_coverage() for r in results]
            _progress(
                job_id, "harvesting",
                f"Collected {len(all_works)} records from {len(ok_sources)} of {len(results)} sources",
                30, sources=source_coverage,
            )
            if not all_works:
                errors = "; ".join(f"{r.source}: {r.error}" for r in results if r.error) or "no results"
                raise RuntimeError(f"No works returned. {errors}")
            _cp_save(job_id, "harvest", {"works": all_works, "sources": source_coverage})

        emails_found = _attach_emails(all_works)

        merge_cp = checkpoints.load(job_id, "merge")
        if merge_cp:
            add_event(job_id, "deduping", "Resuming from saved merge checkpoint")
            works = merge_cp["works"]
            dedupe_stats = merge_cp["dedupe_stats"]
        else:
            _progress(job_id, "deduping", f"Comparing {len(all_works)} records for duplicates", 40)
            works, dedupe_stats = dedupe(all_works)
            _progress(
                job_id, "deduping",
                f"{len(works)} unique works ({dedupe_stats['duplicates_removed']} duplicates merged)",
                55, dedupe=dedupe_stats,
            )
            _cp_save(job_id, "merge", {"works": works, "dedupe_stats": dedupe_stats})

        enrich_cp = checkpoints.load(job_id, "enrich")
        if enrich_cp:
            add_event(job_id, "enriching", "Resuming from saved enrichment checkpoint")
            works = enrich_cp["works"]
            enriched = enrich_cp.get("enriched", 0)
            emails_found += enrich_cp.get("emails_found", 0)
            email_stats = enrich_cp.get("email_stats") or {}
        else:
            _progress(job_id, "enriching", "Attaching OpenAlex author IDs and institutions", 62)
            enriched = await _enrich_with_openalex(works)
            emails_found += _attach_emails(works)  # enrichment brings the richer affiliation strings
            _progress(job_id, "enriching", "Looking up ORCID profiles and PMC full text for public emails", 67)
            try:
                email_stats = await enrich_emails(
                    works, budget_seconds=EMAIL_BUDGET_BY_DEPTH.get(plan.depth, settings.email_pass_budget_seconds)
                )
                # ``memory`` and ``pmcid`` are bookkeeping, not addresses found now.
                emails_found += sum(
                    count for name, count in email_stats.items()
                    if name not in ("memory", "pmcid")
                )
                if any(email_stats.values()):
                    detail = "Free email sources: " + ", ".join(
                        f"{name} {count}" for name, count in email_stats.items() if count
                    )
                else:
                    detail = "No additional public emails found"
                add_event(job_id, "enriching", detail, email_stats)
            except Exception as exc:  # noqa: BLE001 — enrichment must not fail the job
                add_event(job_id, "enriching", f"email enrichment skipped: {exc}")
            _progress(job_id, "enriching", f"Enriched {enriched} works with OpenAlex identities", 72)
            _cp_save(job_id, "enrich", {
                "works": works, "enriched": enriched,
                "emails_found": emails_found, "email_stats": email_stats or {},
            })

        # Applied after enrichment, which is what fills the author institution records the
        # country filter reads, and after dedupe, so the counts are per real work.
        filter_cp = checkpoints.load(job_id, "filter")
        if filter_cp:
            add_event(job_id, "filtering", "Resuming from saved filter checkpoint")
            works = filter_cp["works"]
            filter_stats = filter_cp["filter_stats"]
        else:
            works, filter_stats = filter_works(
                works, countries=plan.countries, work_types=plan.work_types
            )
            if plan.countries or plan.work_types:
                scope = [
                    label for label, active in (
                        ("countries " + "/".join(plan.countries), bool(plan.countries)),
                        ("types " + "/".join(plan.work_types), bool(plan.work_types)),
                    ) if active
                ]
                _progress(
                    job_id, "filtering",
                    f"Kept {len(works)} of {filter_stats['works_in']} works ({'; '.join(scope)})",
                    73, **filter_stats,
                )
            if not works:
                raise RuntimeError(
                    "No works matched your country and publication-type filters. "
                    "Try a wider year range, more sources, a deeper run, or fewer filters."
                )
            _cp_save(job_id, "filter", {"works": works, "filter_stats": filter_stats})

        venues_cp = checkpoints.load(job_id, "venues")
        if venues_cp:
            add_event(job_id, "venues:resolve", "Resuming from saved venues checkpoint")
            venue_stats = venues_cp.get("venue_stats") or {}
            url_stats = venues_cp.get("url_stats") or {
                "resolved": 0, "verified": 0, "blocked": 0, "unreachable": 0,
                "failed": 0, "skipped": 0,
            }
            venue_rows = venues_cp.get("venue_rows") or []
            venue_by_work = venues_cp.get("venue_by_work") or {}
            clustering = type("VenueCheckpoint", (), {"venues": [], "venue_for": lambda self, *_: None})()
            venues_diamond = sum(1 for row in venue_rows if row.get("is_diamond") is True)
        else:
            clustering, venue_stats, url_stats = await _resolve_venues(job_id, works, plan)
            venue_rows = [record.as_row() for record in clustering.venues]
            venue_by_work = {
                work["id"]: _venue_summary(clustering.venue_for(signal_from_work(work)))
                for work in works
            }
            venues_diamond = sum(1 for record in clustering.venues if record.is_diamond is True)
            _cp_save(job_id, "venues", {
                "venue_rows": venue_rows, "venue_by_work": venue_by_work,
                "venue_stats": venue_stats, "url_stats": url_stats,
            })
        def venue_lookup(work: dict[str, Any]) -> dict[str, Any] | None:
            return venue_by_work.get(work["id"])

        people_cp = checkpoints.load(job_id, "people")
        if people_cp:
            add_event(job_id, "resolving_authors", "Resuming from saved people checkpoint")
            authors = people_cp["authors"]
            papers = people_cp["papers"]
            filter_stats = people_cp["filter_stats"]
        else:
            _progress(job_id, "resolving_authors", "Clustering authors and resolving countries", 84)
            authors = build_author_rows(
                works, min_papers=plan.min_papers, venue_for_work=venue_lookup
            )
            papers = build_paper_rows(works, venue_for_work=venue_lookup)

            # A selected country must scope the people, not just the works: one work can
            # carry authors from many countries, and those co-authors are not leads here.
            authors, papers, scope_stats = scope_rows_to_countries(authors, papers, plan.countries)
            filter_stats.update(scope_stats)
            if plan.countries:
                add_event(
                    job_id, "filtering",
                    f"Kept {scope_stats['authors_out']} of {scope_stats['authors_in']} researchers "
                    f"with an institution in {'/'.join(plan.countries)}",
                    scope_stats,
                )
            if plan.email_only:
                authors = [author for author in authors if author["email_public"]]
                papers = [paper for paper in papers if paper["author_email"]]
                filter_stats["email_only"] = True
                add_event(job_id, "filtering", f"Kept {len(authors)} researchers with a published email")
            _cp_save(job_id, "people", {
                "authors": authors, "papers": papers, "filter_stats": filter_stats,
            })
        if not authors:
            reason = (
                "No researchers with a published email matched this run. Turn off "
                "\u201conly researchers with a published email\u201d or widen the search."
                if plan.email_only
                else "No researchers with an institution in the selected country were found. "
                "Try more sources, a deeper run, or a wider year range."
            )
            raise RuntimeError(reason)

        with_country = sum(1 for a in authors if a["country_code"])
        with_email = sum(1 for a in authors if a["email_public"])
        email_sources = Counter(
            a["email_source"] or "unknown" for a in authors if a["email_public"]
        )

        _progress(job_id, "exporting", "Building CSV exports", 92)
        _cp_save(job_id, "export", {"authors": len(authors), "papers": len(papers)})
        author_csv = to_csv(authors, RESEARCHER_COLUMNS)
        paper_csv = to_csv(papers, PAPER_COLUMNS)
        venue_csv = to_csv(venue_rows, VENUE_COLUMNS)
        author_path = EXPORT_DIR / f"{job_id}_researchers.csv"
        paper_path = EXPORT_DIR / f"{job_id}_papers.csv"
        venue_path = EXPORT_DIR / f"{job_id}_venues.csv"
        author_path.write_bytes(author_csv)
        paper_path.write_bytes(paper_csv)
        venue_path.write_bytes(venue_csv)

        country_sources: dict[str, int] = {}
        for author in authors:
            source = author["country_source"] or "unresolved"
            country_sources[source] = country_sources.get(source, 0) + 1

        warnings: list[str] = []
        for result in results:
            if result.error:
                warnings.append(f"{SOURCE_LABELS.get(result.source, result.source)}: {result.error}")
        coverage_pct = round(100 * with_country / len(authors), 1) if authors else 0.0
        if authors and coverage_pct < 60:
            warnings.append(
                "Country coverage is low for this topic — affiliation metadata is missing upstream, "
                "not guessed. Blank means unknown."
            )
        if dedupe_stats["unique"] < 40:
            warnings.append("Few unique works found. Try broader keywords or a wider year range.")
        if filter_stats["works_in"] and filter_stats["works_out"] < 0.25 * filter_stats["works_in"]:
            warnings.append(
                f"Your filters kept {filter_stats['works_out']} of {filter_stats['works_in']} works "
                f"({filter_stats['dropped_type']} typed out, {filter_stats['dropped_country']} from another "
                f"country, {filter_stats['unknown_country']} with no institution country). "
                "A deeper run or a wider year range may find more."
            )

        resolved_works = sum(1 for work in works if venue_by_work.get(work["id"]))
        paper_venue_pct = round(100 * resolved_works / len(works), 1) if works else 0.0
        venue_total = len(venue_rows)
        venues_with_url = sum(1 for row in venue_rows if row.get("homepage_url"))
        venues_diamond = sum(1 for row in venue_rows if row.get("is_diamond") is True)
        venues_diamond_known = sum(1 for row in venue_rows if row.get("is_diamond") is not None)
        venues_ambiguous = sum(1 for row in venue_rows if row.get("ambiguous"))
        venue_coverage = {
            "total": venue_total,
            "ambiguous": venues_ambiguous,
            "papers_resolved": resolved_works,
            "pct_papers": paper_venue_pct,
            "with_url": venues_with_url,
            "pct_with_url": round(100 * venues_with_url / venue_total, 1) if venue_total else 0.0,
            "diamond": venues_diamond,
            "diamond_known": venues_diamond_known,
            "pct_diamond_known": round(100 * venues_diamond_known / venue_total, 1) if venue_total else 0.0,
            "openalex_enriched": venue_stats.get("openalex", 0),
            "doaj_enriched": venue_stats.get("doaj", 0),
            "url_verified": url_stats.get("verified", 0),
            "url_blocked": url_stats.get("blocked", 0),
            "url_unreachable": url_stats.get("unreachable", 0),
            "url_skipped": url_stats.get("skipped", 0),
            "email_sources": dict(email_sources),
        }

        coverage = {
            "schema_version": SCHEMA_VERSION,
            "sources": source_coverage or [r.as_coverage() for r in results],
            "dedupe": dedupe_stats,
            "authors": {
                "total": len(authors),
                "with_country": with_country,
                "pct_country": coverage_pct,
                "with_email": with_email,
                "emails_found": emails_found,
                "email_sources": dict(email_sources),
            },
            "country_sources": country_sources,
            "enriched_works": enriched,
            "filters": filter_stats,
            "venues": venue_coverage,
            "warnings": warnings,
            "timings_ms": {"total": int((time.monotonic() - started) * 1000)},
            "plan": plan.as_dict(),
        }

        save_artifact(
            job_id, authors, papers, coverage,
            venues=venue_rows, schema_version=SCHEMA_VERSION,
        )

        stats = {
            "works": len(works),
            "authors": len(authors),
            "papers": len(papers),
            "venues": venue_total,
            "diamond_venues": venues_diamond,
            "venues_with_url": venues_with_url,
            "papers_with_venue_pct": paper_venue_pct,
            "countries_resolved": with_country,
            "country_pct": coverage_pct,
            "sources_ok": len(ok_sources),
            "sources_total": len(results),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
        status = "done" if not any(r.error for r in results) else "partial"
        update_job(job_id, status=status, stage="done", progress=100, stats=stats,
                   finished_at=time.time(), error=None)
        add_event(
            job_id, "done",
                            f"Done — {len(authors)} researchers, {len(papers)} papers, "
            f"{venue_total} venues ({paper_venue_pct}% of papers with a venue)",
            {"stats": stats},
        )
    except Exception as exc:  # noqa: BLE001 — a failed job must always resolve to a state
        message = str(exc) or type(exc).__name__
        update_job(job_id, status="failed", stage="failed", error=message,
                   finished_at=time.time(), progress=100)
        add_event(job_id, "failed", message)
    finally:
        activity.unbind()


def _cp_save(job_id: str, stage: str, data: Any) -> None:
    """Best-effort checkpoint: an unserialisable payload must never fail the run."""
    try:
        checkpoints.save(job_id, stage, data)
    except Exception as exc:  # noqa: BLE001 — checkpointing degrades, the run continues
        add_event(job_id, "checkpoint", f"checkpoint {stage} skipped: {type(exc).__name__}")


def regenerate_csv(job_id: str, view: str) -> bytes | None:
    artifact = get_artifact(job_id)
    if not artifact:
        return None
    if view == "papers":
        return to_csv(artifact["papers"], PAPER_COLUMNS)
    if view == "venues":
        return to_csv(artifact["venues"], VENUE_COLUMNS)
    if view == "leads":
        return to_csv(lead_rows(artifact["authors"]), LEAD_COLUMNS)
    return to_csv(artifact["authors"], RESEARCHER_COLUMNS)
