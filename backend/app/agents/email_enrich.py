"""Free-first email enrichment agent.

Independent passes, strongest evidence first:

0. **Email memory** — every address any earlier run found, keyed by ORCID or by
   (paper, author name). Nothing is fetched; the contactable pool compounds run over run.
1. **ORCID public profiles** — the paper already carries an ORCID iD, and the
   researcher self-published an address on that record. When the paper omits the iD,
   the author's OpenAlex record is asked for it first (``fill_orcids``). Keyless.
2. **PMC full text** — the corresponding author's address is printed in the JATS
   XML and linked to that author's contrib. Worked records often omit the PMCID, so
   Europe PMC is asked which DOI has one before this pass runs. Keyless.
3. **arXiv PDF** — the first pages of the preprint print author addresses; the
   address is assigned only when the local part carries the author's surname. Keyless.
4. **Open-access PDF** — the paper's own free copies (OpenAlex OA locations, Europe
   PMC full-text links, Unpaywall) print the corresponding address. Every known copy
   is tried in turn: one dead publisher link must not hide a readable repository copy.
5. **Web search** — optional, only when ``TAVILY_API_KEY`` or ``SERPER_API_KEY`` is
   configured. Kept as a bonus, never required.

Every pass writes ``author["email_source"]`` so the CSV can say where an address
came from. A failing source returns zero and never fails the job.

Caps auto-scale to the run (every work with a missing address is examined); the real
bound is ``settings.email_pass_budget_seconds``, a wall-clock budget per pass, so a big
search cannot lose half its papers to a fixed count nor run for an hour.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Iterable

from ..config import settings
from ..core import orcid, pdf, pmc
from ..core.emails import EMAIL_SOURCE_RANK
from ..core.names import name_slug
from ..store import known_author_emails, remember_author_email
from ..tools import openalex
from .email_search import available as web_search_available, enrich_author_emails


class Budget:
    """Wall-clock guard for one network-heavy pass.

    Caps are no longer the way a run is bounded, so each pass stops *starting* new
    lookups once its share of the run has been used. Work already in flight finishes.
    ``email_pass_budget_seconds = 0`` means no limit (``find_emails.py --all``).
    """

    def __init__(self, seconds: float | None = None) -> None:
        self.seconds = settings.email_pass_budget_seconds if seconds is None else seconds
        self.started = time.monotonic()

    def expired(self) -> bool:
        return bool(self.seconds) and (time.monotonic() - self.started) > float(self.seconds)


def same_person(left: str, right: str) -> bool:
    """Match names across sources without inventing an identity."""
    first, second = name_slug(left), name_slug(right)
    if not first or not second:
        return False
    if first == second or set(first.split()) == set(second.split()):
        return True
    first_parts, second_parts = first.split(), second.split()
    return (
        first_parts[-1] == second_parts[-1]
        and first_parts[0][:1] == second_parts[0][:1]
    )


def _authors(works: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for work in works:
        for author in work.get("authors") or []:
            yield author


def _missing(work: dict[str, Any]) -> int:
    return sum(1 for author in work.get("authors") or [] if not author.get("email"))


def _ranked(candidates: list[tuple[dict[str, Any], str]], cap: int) -> list[tuple[dict[str, Any], str]]:
    """Most people-per-PDF first, then citations, then recency.

    Sorting by citations alone spends a download on a famous paper whose authors all
    already have addresses. The point of the pass is people still missing one.
    """
    candidates.sort(
        key=lambda item: (
            _missing(item[0]),
            item[0].get("citations") or 0,
            item[0].get("year") or 0,
        ),
        reverse=True,
    )
    return candidates[: max(cap, len(candidates))]


# ---------------------------------------------------------------- email memory

def _author_keys(work: dict[str, Any], author: dict[str, Any]) -> list[str]:
    """Identity keys an address can safely be filed under.

    An ORCID iD is the person; a DOI plus the byline name is the same paper, same
    person. Nothing is keyed by bare name — that would attach a namesake's address.
    """
    keys: list[str] = []
    oid = orcid.normalize_orcid(author.get("orcid"))
    if oid:
        keys.append(f"orcid:{oid}")
    slug = name_slug(author.get("name") or "")
    doi = (work.get("doi") or "").strip().lower()
    arxiv_id = (work.get("arxiv_id") or "").strip()
    if slug and doi:
        keys.append(f"doi:{doi}|name:{slug}")
    elif slug and arxiv_id:
        keys.append(f"arxiv:{arxiv_id}|name:{slug}")
    return keys


def apply_email_memory(works: list[dict[str, Any]]) -> int:
    """Give authors back addresses an earlier run already found. No requests."""
    pending: list[tuple[dict[str, Any], list[str]]] = [
        (author, _author_keys(work, author))
        for work in works
        for author in work.get("authors") or []
        if not author.get("email")
    ]
    if not pending:
        return 0
    known = known_author_emails([key for _, keys in pending for key in keys])
    gained = 0
    for author, keys in pending:
        best: dict[str, str] | None = None
        for key in keys:
            entry = known.get(key)
            if not entry:
                continue
            if best is None or EMAIL_SOURCE_RANK.get(entry["source"], 0) > EMAIL_SOURCE_RANK.get(best["source"], 0):
                best = entry
        if best:
            author["email"] = best["email"]
            author["email_source"] = best["source"] or ""
            gained += 1
    return gained


def remember_found_emails(works: list[dict[str, Any]]) -> int:
    """Persist this run's addresses so every later search starts ahead."""
    saved = 0
    for work in works:
        for author in work.get("authors") or []:
            email = (author.get("email") or "").strip()
            if not email:
                continue
            source = author.get("email_source") or ""
            for key in _author_keys(work, author):
                if remember_author_email(key, email, source):
                    saved += 1
    return saved


# ---------------------------------------------------------------- identifiers

async def fill_orcids(works: list[dict[str, Any]], *, limit: int | None = None) -> int:
    """Give authors their ORCID from their OpenAlex author record.

    Papers routinely list an author without an ORCID even though the linked OpenAlex
    author record has one. The iD is the identity proof that makes an ORCID email
    exact, so collecting it first raises both coverage and cluster quality.
    """
    limit = settings.email_openalex_orcid_limit if limit is None else limit
    pending: dict[str, list[dict[str, Any]]] = {}
    for author in _authors(works):
        if author.get("orcid") or author.get("email"):
            continue
        oid = (author.get("openalex_id") or "").strip()
        if oid:
            pending.setdefault(oid, []).append(author)
    if not pending:
        return 0

    ranked = sorted(pending, key=lambda oid: len(pending[oid]), reverse=True)
    ranked = ranked[: max(limit, len(ranked))]
    try:
        found = await openalex.author_orcids(ranked)
    except Exception:  # noqa: BLE001 — a source outage must not fail the job
        return 0

    gained = 0
    for oid, value in found.items():
        for author in pending.get(oid, []):
            if not author.get("orcid"):
                author["orcid"] = value
                gained += 1
    return gained


async def resolve_pmcids(
    works: list[dict[str, Any]],
    *,
    budget: Budget | None = None,
    budget_seconds: float | None = None,
) -> int:
    """Ask Europe PMC which works have an open PMC full text we had not seen.

    A work harvested from OpenAlex or Crossref often has a PMCID that its harvest
    record never carried; without this lookup the full-text parser never sees it.
    Also collects the free PDF links Europe PMC reports for the PDF pass.
    """
    budget = budget or Budget(budget_seconds)
    pending = [
        work for work in works
        if not work.get("pmcid") and (work.get("doi") or "").strip() and _missing(work)
    ]
    if not pending:
        return 0
    pending.sort(key=lambda work: (_missing(work), work.get("citations") or 0), reverse=True)

    semaphore = asyncio.Semaphore(settings.email_pmc_lookup_concurrency)
    gained = 0

    async def process(work: dict[str, Any]) -> None:
        nonlocal gained
        async with semaphore:
            if budget.expired():
                return
            try:
                pmcid_value, urls = await pmc.lookup_doi(work["doi"])
            except Exception:  # noqa: BLE001 — a source outage must not fail the job
                return
            if pmcid_value and not work.get("pmcid"):
                work["pmcid"] = pmcid_value
                gained += 1
            if urls:
                work["pdf_urls"] = list(dict.fromkeys([*(work.get("pdf_urls") or []), *urls]))

    await asyncio.gather(*(process(work) for work in pending), return_exceptions=True)
    return gained


# ---------------------------------------------------------------- email passes

async def enrich_from_orcid(works: list[dict[str, Any]], *, limit: int | None = None) -> int:
    """Fill authors that carry an ORCID iD but no address yet."""
    limit = settings.email_orcid_limit if limit is None else limit
    pending: dict[str, list[dict[str, Any]]] = {}
    for author in _authors(works):
        if author.get("email"):
            continue
        oid = orcid.normalize_orcid(author.get("orcid"))
        if oid:
            pending.setdefault(oid, []).append(author)
    if not pending:
        return 0

    # Prolific authors first: one lookup can fill several papers.
    ranked = sorted(pending, key=lambda oid: len(pending[oid]), reverse=True)
    found = await orcid.lookup_many(ranked, limit=max(limit, len(ranked)))

    gained = 0
    for oid, profile in found.items():
        for author in pending.get(oid, []):
            if author.get("email"):
                continue
            if not orcid.name_compatible(author.get("name", ""), profile.get("name", "")):
                continue
            author["email"] = profile["email"]
            author["email_source"] = "orcid"
            gained += 1
    return gained


async def enrich_from_pmc(
    works: list[dict[str, Any]], *, limit: int | None = None, budget_seconds: float | None = None
) -> int:
    """Fill authors from the corresponding-author links in PMC full text."""
    limit = settings.email_pmc_limit if limit is None else limit
    budget = Budget(budget_seconds)
    candidates: list[tuple[dict[str, Any], str]] = []
    for work in works:
        oid = pmc.normalize_pmcid(work.get("pmcid"))
        if not oid or not _missing(work):
            continue
        candidates.append((work, oid))
    candidates = _ranked(candidates, limit)
    if not candidates:
        return 0

    semaphore = asyncio.Semaphore(settings.email_pmc_concurrency)
    failures = 0
    gained = 0

    async def process(work: dict[str, Any], pmcid_value: str) -> None:
        nonlocal failures, gained
        async with semaphore:
            # If PMC is down, stop after a few failures instead of waiting on every work.
            if failures >= 3 or budget.expired():
                return
            try:
                xml_text = await pmc.fetch_xml(pmcid_value)
            except Exception:  # noqa: BLE001 — a source outage must not fail the job
                failures += 1
                return
            if not xml_text:
                return  # no open full text; not evidence that PMC is down
            failures = 0
            entries = pmc.extract_author_emails(xml_text)
            for entry in entries:
                authors = work.get("authors") or []
                entry_slug = name_slug(entry["name"])
                exact = [author for author in authors
                         if name_slug(author.get("name", "")) == entry_slug]
                matches = exact or [author for author in authors
                                    if same_person(author.get("name", ""), entry["name"])]
                # PMC contributor names can be abbreviated. A surname plus initial is
                # not enough when a paper has multiple matching authors; leave that
                # email unattributed instead of assigning it to the first candidate.
                author = matches[0] if len(matches) == 1 else None
                if author is not None and not author.get("email"):
                    author["email"] = entry["email"]
                    author["email_source"] = "pmc"
                    gained += 1

    await asyncio.gather(
        *(process(work, oid) for work, oid in candidates),
        return_exceptions=True,
    )
    return gained


async def enrich_from_arxiv(
    works: list[dict[str, Any]], *, limit: int | None = None, budget_seconds: float | None = None
) -> int:
    """Fill authors from addresses printed on the first pages of arXiv PDFs."""
    limit = settings.email_arxiv_limit if limit is None else limit
    budget = Budget(budget_seconds)
    candidates: list[tuple[dict[str, Any], str]] = []
    for work in works:
        arxiv_id = (work.get("arxiv_id") or "").strip()
        if not arxiv_id or not _missing(work):
            continue
        candidates.append((work, arxiv_id))
    candidates = _ranked(candidates, limit)
    if not candidates:
        return 0

    semaphore = asyncio.Semaphore(settings.email_arxiv_concurrency)
    failures = 0
    gained = 0

    async def process(work: dict[str, Any], arxiv_id: str) -> None:
        nonlocal failures, gained
        async with semaphore:
            if failures >= 3 or budget.expired():
                return
            try:
                emails = await pdf.emails_for_arxiv(arxiv_id)
            except Exception:  # noqa: BLE001 — a source outage must not fail the job
                failures += 1
                return
            failures = 0
            for author, email in pdf.attribute_emails(work.get("authors") or [], emails):
                author["email"] = email
                author["email_source"] = "arxiv"
                gained += 1

    await asyncio.gather(
        *(process(work, arxiv_id) for work, arxiv_id in candidates),
        return_exceptions=True,
    )
    return gained


async def enrich_from_oa_pdf(
    works: list[dict[str, Any]], *, limit: int | None = None, budget_seconds: float | None = None
) -> int:
    """Fill authors from the addresses printed in the paper's own free PDFs."""
    limit = settings.email_pdf_limit if limit is None else limit
    budget = Budget(budget_seconds)
    candidates: list[tuple[dict[str, Any], str]] = []
    for work in works:
        doi = (work.get("doi") or "").strip()
        if doi.startswith("10.48550/arxiv"):
            continue  # arXiv DOIs are already covered by the PDF pass above
        if not _missing(work):
            continue
        if not doi and not (work.get("pdf_urls") or []):
            continue
        candidates.append((work, doi))
    candidates = _ranked(candidates, limit)
    if not candidates:
        return 0

    semaphore = asyncio.Semaphore(settings.email_pdf_concurrency)
    failures = 0
    gained = 0

    async def process(work: dict[str, Any], doi: str) -> None:
        nonlocal failures, gained
        async with semaphore:
            if failures >= 4 or budget.expired():
                return  # the hosting sites are down; stop wasting calls
            try:
                emails = await pdf.emails_for_work(doi, work.get("pdf_urls") or [])
            except Exception:  # noqa: BLE001 — a source outage must not fail the job
                failures += 1
                return
            failures = 0
            for author, email in pdf.attribute_emails(work.get("authors") or [], emails):
                author["email"] = email
                author["email_source"] = "pdf"
                gained += 1

    await asyncio.gather(
        *(process(work, doi) for work, doi in candidates),
        return_exceptions=True,
    )
    return gained


# ---------------------------------------------------------------- orchestration

def _count(result: Any) -> int:
    return result if isinstance(result, int) else 0


async def enrich_emails(
    works: list[dict[str, Any]],
    *,
    remember: bool = True,
    budget_seconds: float | None = None,
) -> dict[str, int]:
    """Run every free pass, reusing what earlier runs already found.

    ``remember=False`` keeps the cross-run memory untouched (``--dry-run``).
    """
    if not works:
        return {"memory": 0, "pmcid": 0, "orcid": 0, "pmc": 0, "arxiv": 0, "pdf": 0, "web": 0}

    stats = {
        "memory": apply_email_memory(works),
        # Identifier lookups first: their output is what the passes below consume.
        "pmcid": await resolve_pmcids(works, budget_seconds=budget_seconds),
        "orcid": 0,
    }
    await fill_orcids(works)

    orcid_result, pmc_result, arxiv_result, pdf_result = await asyncio.gather(
        enrich_from_orcid(works),
        enrich_from_pmc(works, budget_seconds=budget_seconds),
        enrich_from_arxiv(works, budget_seconds=budget_seconds),
        enrich_from_oa_pdf(works, budget_seconds=budget_seconds),
        return_exceptions=True,
    )
    stats["orcid"] = _count(orcid_result)
    stats["pmc"] = _count(pmc_result)
    stats["arxiv"] = _count(arxiv_result)
    stats["pdf"] = _count(pdf_result)
    stats["web"] = 0

    if web_search_available():
        try:
            stats["web"] = await enrich_author_emails(works)
        except Exception:  # noqa: BLE001 — enrichment must not fail the job
            stats["web"] = 0

    if remember:
        remember_found_emails(works)
    return stats
