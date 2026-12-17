"""Live yield probe for the free email sources.

Usage:
    cd backend
    env PYTHONPATH=. .venv/bin/python scripts/email_probe.py "perovskite stability" 40

It harvests a small sample, applies the same attribution rules as a real job, runs
ORCID + PMC enrichment, and prints how many addresses each source contributed. No
keys are required. Results are cached, so a second run is much faster.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections import Counter

from app.agents.email_enrich import enrich_emails
from app.authors import build_author_rows
from app.config import settings
from app.core.dedupe import dedupe
from app.core.emails import attach_author_emails
from app.tools import arxiv, europepmc, openalex, pubmed


def _source_counts(works) -> Counter:
    return Counter(
        author.get("email_source") or "none"
        for work in works
        for author in work.get("authors") or []
        if author.get("email")
    )


async def main() -> None:
    topic = sys.argv[1] if len(sys.argv) > 1 else "perovskite stability"
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    if len(sys.argv) <= 3:  # default to a quick probe; pass a third arg for full limits
        settings.email_orcid_limit = min(settings.email_orcid_limit, 100)
        settings.email_pmc_limit = min(settings.email_pmc_limit, 30)
        settings.email_arxiv_limit = min(settings.email_arxiv_limit, 10)

    started = time.time()
    results = await asyncio.gather(
        openalex.harvest(topic, year_from=2019, year_to=2026, limit=limit),
        pubmed.harvest(topic, year_from=2019, year_to=2026, limit=limit),
        europepmc.harvest(topic, year_from=2019, year_to=2026, limit=limit),
        arxiv.harvest(topic, year_from=2019, year_to=2026, limit=limit),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, Exception):
            print("harvest error:", type(result).__name__, result)
        else:
            print(f"{result.source:12s} works={len(result.works):3d} err={result.error}")

    works = [
        work for result in results if not isinstance(result, Exception)
        for work in result.works
    ]
    for work in works:
        for author in work.get("authors") or []:
            attach_author_emails(author)
    works, stats = dedupe(works)

    pmcids = sum(1 for work in works if work.get("pmcid"))
    orcids = len({
        author.get("orcid") for work in works for author in work.get("authors") or []
        if author.get("orcid")
    })
    before = _source_counts(works)
    print(f"\nunique works={len(works)} pmcids={pmcids} orcids={orcids}")
    print("before enrichment:", dict(before))

    email_stats = await enrich_emails(works)
    after = _source_counts(works)
    print("enrichment:", email_stats)
    print("after enrichment: ", dict(after))

    rows = build_author_rows(works)
    with_email = sum(1 for row in rows if row["email_public"])
    print(
        f"\nresearchers={len(rows)} with_email={with_email} "
        f"({100 * with_email / max(1, len(rows)):.1f}%)"
    )
    print("researcher sources:", dict(Counter(
        row["email_source"] or "unknown" for row in rows if row["email_public"]
    )))
    print(f"elapsed={time.time() - started:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
