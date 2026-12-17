"""Find the author emails a run could not: re-run every free source on a finished job.

Usage:
    cd backend
    env PYTHONPATH=. .venv/bin/python scripts/find_emails.py            # latest job
    env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job ea6334541edd
    env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --country India --limit 200
    env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --dry-run   # preview only

It rebuilds the job's works from the stored paper rows, looks up the OpenAlex records
that carry PMCID / arXiv iD / ORCID, then runs the same free passes as a normal run:
ORCID profiles (including ORCIDs that only the OpenAlex author record knows), PMC full
text, arXiv PDFs and the paper's own open-access PDF via Unpaywall. Addresses found are
written back to the job: researchers.csv, papers.csv, the results API and the coverage
block. No API keys are required; the optional web-search pass runs only if one is set.

Nothing is guessed. Every address is published metadata, attributed with the same
conservative rules a normal run uses, and ``email_source`` records where it came from.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections import Counter
from typing import Any

from app.agents.email_enrich import enrich_emails
from app.authors import EMAIL_SOURCE_RANK
from app.config import EXPORT_DIR, settings
from app.core.countries import resolve_country_code
from app.core.names import arxiv_id_from, name_slug
from app.export import PAPER_COLUMNS, RESEARCHER_COLUMNS, to_csv
from app.store import add_event, get_artifact, get_job, list_jobs, save_artifact, update_job
from app.tools import openalex


# ---------------------------------------------------------------- job loading


def latest_job_id() -> str:
    """Most recent job that still has stored results."""
    for job in list_jobs(limit=50):
        if get_artifact(job["id"]):
            return job["id"]
    raise SystemExit("No finished job with stored results. Run a search first.")


# ---------------------------------------------------------------- works from rows


def build_works(papers: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Recreate minimal work records from the stored paper rows.

    ``refs[work_id]`` stays index-aligned with ``work['authors']`` so an address found
    for author *n* is written back to exactly the row it came from.
    """
    works: dict[str, dict[str, Any]] = {}
    refs: dict[str, list[dict[str, Any]]] = {}

    for row in papers:
        work_id = row.get("paper_id") or row.get("doi") or row.get("title") or ""
        if not work_id:
            continue
        work = works.get(work_id)
        if work is None:
            doi = row.get("doi") or ""
            arxiv_id = row.get("arxiv_id") or ""
            if not arxiv_id and doi.startswith("10.48550/arxiv."):
                arxiv_id = arxiv_id_from(doi)
            work = works[work_id] = {
                "id": work_id,
                "doi": doi,
                "arxiv_id": arxiv_id,
                "pmcid": "",
                "title": row.get("title") or "",
                "year": row.get("year") or None,
                "citations": row.get("citation_count") or 0,
                "sources": [],
                "authors": [],
            }
            refs[work_id] = []
        institution = row.get("author_institution") or ""
        work["authors"].append(
            {
                "name": row.get("author_name") or "",
                "orcid": row.get("author_orcid") or "",
                "openalex_id": "",
                "position": row.get("author_position") or 0,
                "corresponding": bool(row.get("is_corresponding")),
                "affiliation": institution,
                "affiliations": [institution] if institution else [],
                "email": row.get("author_email") or "",
                "email_source": row.get("author_email_source") or "",
                "institutions": [],
            }
        )
        refs[work_id].append(row)

    return works, refs


async def attach_openalex(works: list[dict[str, Any]], *, limit: int | None = None) -> int:
    limit = settings.enrich_openalex_works_limit if limit is None else limit
    """Fill PMCID / arXiv iD / ORCID / emails from the OpenAlex record of each DOI."""
    candidates = [
        work for work in works
        if work.get("doi")
        and (not work.get("pmcid") or any(not author.get("email") for author in work["authors"]))
    ]
    if not candidates:
        return 0

    lookup = await openalex.works_by_dois([work["doi"] for work in candidates][:limit])
    gained = 0
    for work in candidates:
        match = lookup.get(work["doi"])
        if not match:
            continue
        if not work.get("pmcid"):
            work["pmcid"] = match.get("pmcid") or ""
        if not work.get("arxiv_id"):
            work["arxiv_id"] = match.get("arxiv_id") or ""
        if match.get("pdf_urls"):
            work["pdf_urls"] = list(dict.fromkeys([
                *(work.get("pdf_urls") or []), *match["pdf_urls"],
            ]))
        by_name: dict[str, dict[str, Any]] = {}
        for author in match.get("authors") or []:
            slug = name_slug(author.get("name", ""))
            if slug:
                by_name.setdefault(slug, author)
        for author in work["authors"]:
            counterpart = by_name.get(name_slug(author.get("name", "")))
            if not counterpart:
                continue
            if not author.get("orcid") and counterpart.get("orcid"):
                author["orcid"] = counterpart["orcid"]
                gained += 1
            if not author.get("email") and counterpart.get("email"):
                author["email"] = counterpart["email"]
                author["email_source"] = counterpart.get("email_source") or "affiliation"
                gained += 1
            if not author.get("openalex_id") and counterpart.get("openalex_id"):
                author["openalex_id"] = counterpart["openalex_id"]
                gained += 1
    return gained


# ---------------------------------------------------------------- write-back


def _researcher_index(authors: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    by_orcid: dict[str, dict[str, Any]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}
    for row in authors:
        if row.get("orcid"):
            by_orcid.setdefault(row["orcid"], row)
        names = [row.get("full_name") or ""]
        names += str(row.get("name_variants") or "").split(";")
        seen: set[str] = set()
        for name in names:
            slug = name_slug(name.strip())
            if slug and slug not in seen:
                seen.add(slug)
                by_name.setdefault(slug, []).append(row)
    return by_orcid, by_name


def _match_researcher(
    paper_row: dict[str, Any],
    by_orcid: dict[str, dict[str, Any]],
    by_name: dict[str, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    orcid = paper_row.get("author_orcid") or ""
    if orcid and orcid in by_orcid:
        return by_orcid[orcid]
    options = by_name.get(name_slug(paper_row.get("author_name") or "")) or []
    if len(options) == 1:
        return options[0]
    institution = name_slug(paper_row.get("author_institution") or "")
    if institution:
        matches = [
            row for row in options
            if name_slug(row.get("institution") or "") == institution
        ]
        if len(matches) == 1:
            return matches[0]
    return None  # ambiguous namesake: leave it blank rather than attach to the wrong person


def apply_gains(
    authors: list[dict[str, Any]],
    works: list[dict[str, Any]],
    refs: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Copy addresses found on works onto the paper and researcher rows."""
    by_orcid, by_name = _researcher_index(authors)
    found: dict[int, list[tuple[str, str, int]]] = {}
    examples: list[dict[str, str]] = []
    papers_gained = 0

    for work in works:
        rows = refs.get(work["id"]) or []
        for author, row in zip(work["authors"], rows):
            email = (author.get("email") or "").strip()
            if not email or row.get("author_email"):
                continue
            row["author_email"] = email
            row["author_email_source"] = author.get("email_source") or ""
            papers_gained += 1
            target = _match_researcher(row, by_orcid, by_name)
            if target is not None:
                found.setdefault(id(target), []).append(
                    (email, author.get("email_source") or "", work.get("year") or 0)
                )

    researchers_gained = 0
    for row in authors:
        entries = found.get(id(row)) or []
        if not entries:
            continue
        counts = Counter(email for email, _, _ in entries)
        best_email, best_source, _ = max(
            entries, key=lambda item: (counts[item[0]], item[2], EMAIL_SOURCE_RANK.get(item[1], 0))
        )
        current = row.get("email_public") or ""
        if current and EMAIL_SOURCE_RANK.get(row.get("email_source") or "", 0) >= EMAIL_SOURCE_RANK.get(best_source, 0):
            continue  # keep the stronger provenance we already had
        row["email_public"] = best_email
        row["email_source"] = best_source
        researchers_gained += 1
        examples.append(
            {
                "name": row.get("full_name") or "",
                "email": best_email,
                "source": best_source,
                "institution": row.get("institution") or "",
            }
        )

    return {"papers": papers_gained, "researchers": researchers_gained, "examples": examples}


def update_coverage(
    coverage: dict[str, Any], authors: list[dict[str, Any]], gained: int = 0
) -> dict[str, Any]:
    block = coverage.setdefault("authors", {})
    with_email = sum(1 for row in authors if row.get("email_public"))
    sources = Counter(row["email_source"] or "unknown" for row in authors if row.get("email_public"))
    block["with_email"] = with_email
    block["emails_found"] = (block.get("emails_found") or 0) + gained
    block["email_sources"] = dict(sources)
    if coverage.get("venues"):
        coverage["venues"]["email_sources"] = dict(sources)
    return block


# ---------------------------------------------------------------- main


def _select(rows: list[dict[str, Any]], country: str | None, field: str) -> list[dict[str, Any]]:
    if not country:
        return rows
    code = resolve_country_code(country)
    return [row for row in rows if code and row.get(field) == code]


async def run(args: argparse.Namespace) -> int:
    job_id = args.job or latest_job_id()
    artifact = get_artifact(job_id)
    if not artifact:
        print(f"No stored results for job {job_id}.")
        return 1

    authors: list[dict[str, Any]] = artifact["authors"]
    papers: list[dict[str, Any]] = artifact["papers"]
    coverage: dict[str, Any] = artifact["coverage"]
    before = sum(1 for row in authors if row.get("email_public"))

    scope_papers = _select(papers, args.country, "author_country_code")
    works, refs = build_works(scope_papers)
    missing = sum(1 for work in works.values() if any(not a.get("email") for a in work["authors"]))
    print(
        f"Job {job_id}: {len(authors)} researchers, {before} with email. "
        f"Checking {len(works)} works ({missing} with an author missing an address)."
    )
    if not works:
        return 0

    works = list(works.values())
    if args.limit:
        works = sorted(works, key=lambda w: w.get("citations") or 0, reverse=True)[: args.limit]

    started = time.time()
    orcids = await attach_openalex(works)
    print(f"OpenAlex records added {orcids} ORCID / identity fields.")
    stats = await enrich_emails(works, remember=not args.dry_run)
    print("free passes:", {key: value for key, value in stats.items() if value})

    gains = apply_gains(authors, works, refs)
    after = sum(1 for row in authors if row.get("email_public"))
    print(
        f"Found addresses for {gains['papers']} paper rows and {gains['researchers']} researchers "
        f"in {time.time() - started:.1f}s (total with email: {before} -> {after})."
    )

    if not gains["researchers"]:
        print("No new public addresses found. The remaining authors publish none in open metadata.")
        return 0

    if args.dry_run:
        print("\nDry run: nothing written. New addresses:")
        for item in gains["examples"][:25]:
            print(f"  {item['name']:<32} {item['email']:<38} [{item['source']}]  {item['institution']}")
        return 0

    block = update_coverage(coverage, authors, gains["papers"])
    save_artifact(
        job_id, authors, papers, coverage,
        venues=artifact.get("venues") or [],
        schema_version=artifact.get("schema_version") or 1,
    )
    for name, rows, columns in (
        ("researchers", authors, RESEARCHER_COLUMNS),
        ("papers", papers, PAPER_COLUMNS),
    ):
        (EXPORT_DIR / f"{job_id}_{name}.csv").write_bytes(to_csv(rows, columns))

    message = (
        f"Email finder: +{gains['researchers']} researchers with a public address "
        f"({before} -> {after}); sources {dict(block['email_sources'])}"
    )
    add_event(job_id, "emails", message, {"gains": gains, "passes": stats})
    job = get_job(job_id) or {}
    job_stats = job.get("stats") or {}
    job_stats["authors_with_email"] = after
    update_job(job_id, stats=job_stats)

    print(message)
    print("Updated the job artifact and researchers.csv / papers.csv.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Find missing author emails for an existing run.")
    parser.add_argument("--job", help="job id (default: latest job with results)")
    parser.add_argument("--country", help="only works with an author in this country (name or ISO)")
    parser.add_argument("--limit", type=int, help="check at most N works, most cited first")
    parser.add_argument(
        "--deep", action="store_true",
        help="double the per-pass caps (ORCID, PMC, arXiv, PDF) and the OpenAlex work cap",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="no caps at all: check every work and every author in the run (slowest, most complete)",
    )
    parser.add_argument("--dry-run", action="store_true", help="report what would be found, write nothing")
    args = parser.parse_args()
    if args.all:
        settings.email_orcid_limit = 100_000
        settings.email_pmc_limit = 100_000
        settings.email_arxiv_limit = 100_000
        settings.email_pdf_limit = 100_000
        settings.email_openalex_orcid_limit = 100_000
        settings.enrich_openalex_works_limit = 100_000
        settings.email_pass_budget_seconds = 0  # no wall-clock limit either
    elif args.deep:
        settings.email_orcid_limit *= 2
        settings.email_pmc_limit *= 2
        settings.email_arxiv_limit *= 2
        settings.email_pdf_limit *= 2
        settings.email_openalex_orcid_limit *= 2
        settings.enrich_openalex_works_limit *= 2
        settings.email_pass_budget_seconds *= 2
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
