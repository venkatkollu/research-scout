"""arXiv and open-access PDF emails — free, direct, conservative.

No scholarly API exposes author emails, but the paper's own PDF prints them. We read
the first pages of the file, cache the extracted addresses, and attribute an address
only when the name evidence is strong. A PDF that cannot be read contributes nothing;
it never fails the job.

A paper often has several free copies (publisher, repository, PMC mirror), so the
email pass works through *all* of them: one dead publisher link must not hide the copy
that is readable.
"""

from __future__ import annotations

import hashlib
import io
import logging
from typing import Any, Iterable

import orjson

from ..config import settings
from ..store import cache_get, cache_put
from .emails import extract_emails, local_matches_name
from .http import FetchError, fetch_bytes, get_json
from .names import name_slug

# pypdf is chatty about malformed font tables in real-world PDFs; those are not our errors.
logging.getLogger("pypdf").setLevel(logging.ERROR)

PDF_BASE = "https://arxiv.org/pdf"
UNPAYWALL_BASE = "https://api.unpaywall.org/v2"


def pdf_url(arxiv_id: str) -> str:
    value = (arxiv_id or "").strip().strip("/")
    return f"{PDF_BASE}/{value}" if value else ""


def is_pdf_url(url: str) -> bool:
    return bool(url) and url.split("?")[0].lower().endswith(".pdf")


def _extract_text(data: bytes, max_pages: int, mode: str | None) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover — pypdf is a declared dependency
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        parts: list[str] = []
        for page in reader.pages[:max_pages]:
            try:
                # Layout mode keeps two-column author blocks readable, but is slower
                # and needs pypdf >= 4; callers only ask for it after plain failed.
                parts.append(page.extract_text(extraction_mode=mode) if mode else page.extract_text() or "")
            except TypeError:  # pragma: no cover — older pypdf without layout mode
                parts.append(page.extract_text() or "")
        return "\n".join(part for part in parts if part)
    except Exception:  # noqa: BLE001 — a broken PDF is not a job failure
        return ""


def extract_emails_from_pdf(data: bytes, max_pages: int = 3) -> list[str]:
    """Addresses printed in the first ``max_pages`` pages.

    Two extraction passes: plain text first, then pypdf's layout mode, which recovers
    text from some LaTeX PDFs where the default reader finds nothing at all.
    """
    for mode in (None, "layout"):
        text = _extract_text(data, max_pages, mode)
        if not text:
            continue
        emails = extract_emails(text)
        if emails:
            return emails
    return []


def _local(email: str) -> str:
    return email.partition("@")[0].replace(".", "").replace("_", "").replace("-", "")


def attribute_emails(
    authors: list[dict[str, Any]], emails: list[str]
) -> list[tuple[dict[str, Any], str]]:
    """Assign an address only when the name evidence is strong.

    Pass 1: the surname sits in the local part (``lukaszkaiser@``).
    Pass 2: arXiv's first-name style (``aidan@``) — only when the local part starts
    with the author's given name and that given name is unique among the authors.
    An address is never handed to two people.
    """
    pending = [author for author in authors if not author.get("email")]
    pairs: list[tuple[dict[str, Any], str]] = []
    used: set[str] = set()
    assigned: set[int] = set()

    for author in pending:
        for email in emails:
            if email in used:
                continue
            if local_matches_name(email, author.get("name", "")):
                pairs.append((author, email))
                used.add(email)
                assigned.add(id(author))
                break

    for author in pending:
        if id(author) in assigned:
            continue
        tokens = [token for token in name_slug(author.get("name", "")).split() if len(token) >= 3]
        if len(tokens) < 2:
            continue
        given = tokens[0]
        peers = [
            other for other in pending
            if id(other) not in assigned
            and name_slug(other.get("name", "")).split()[:1] == [given]
        ]
        if len(peers) != 1:
            continue
        for email in emails:
            if email in used:
                continue
            if _local(email).startswith(given):
                pairs.append((author, email))
                used.add(email)
                assigned.add(id(author))
                break

    return pairs


def unpaywall_pdf_urls(payload: dict[str, Any], *, limit: int = 3) -> list[str]:
    """Every free PDF link Unpaywall reports for a DOI, best location first."""
    urls: list[str] = []
    locations = [payload.get("best_oa_location") or {}, *(payload.get("oa_locations") or [])]
    for location in locations:
        if not isinstance(location, dict):
            continue
        for key in ("url_for_pdf", "url"):
            url = (location.get(key) or "").strip()
            # A landing page is not readable by pypdf; only accept an actual PDF file.
            if is_pdf_url(url) and url not in urls:
                urls.append(url)
    return urls[:limit]


def unpaywall_pdf_url(payload: dict[str, Any]) -> str:
    """The best free PDF link Unpaywall reports for a DOI (kept for callers)."""
    urls = unpaywall_pdf_urls(payload, limit=1)
    return urls[0] if urls else ""


def _cached_list(key: str) -> list[str] | None:
    cached = cache_get(key, settings.cache_ttl_seconds)
    if not cached:
        return None
    try:
        value = orjson.loads(cached)
    except ValueError:
        return None
    return [str(item) for item in value] if isinstance(value, list) else None


def _remember(key: str, values: Iterable[str]) -> None:
    cache_put(key, orjson.dumps(list(values)).decode())


async def unpaywall_locations(doi: str) -> list[str]:
    """Free PDF URLs for a DOI per Unpaywall; empty when it knows of none."""
    doi = (doi or "").strip().lower()
    if not doi:
        return []
    key = f"pdf-urls:doi:{doi}"
    cached = _cached_list(key)
    if cached is not None:
        return cached
    try:
        payload, _ = await get_json(
            f"{UNPAYWALL_BASE}/{doi}", params={"email": settings.contact_email}, retries=1
        )
    except (FetchError, ValueError):
        # 404/422 = Unpaywall has no record (arXiv DOIs land here); cache the miss.
        _remember(key, [])
        return []
    urls = unpaywall_pdf_urls(payload, limit=settings.email_pdf_candidates)
    _remember(key, urls)
    return urls


async def emails_for_urls(
    urls: Iterable[str], *, max_pages: int | None = None
) -> list[str]:
    """Addresses from the first of these PDF URLs that can actually be read.

    A 403, a timeout or an HTML paywall returns nothing for that URL only: the next
    candidate is tried, because a repository copy of the same paper usually works.
    """
    max_pages = settings.email_pdf_pages if max_pages is None else max_pages
    for url in urls:
        if not is_pdf_url(url):
            continue
        try:
            data = await fetch_bytes(
                url,
                retries=0,
                max_bytes=settings.email_pdf_max_bytes,
                timeout=settings.email_pdf_timeout,
            )
        except FetchError:
            continue  # publisher wall, timeout, or a redirect to HTML: no evidence lost
        if not data:
            continue
        emails = extract_emails_from_pdf(data, max_pages=max_pages)
        if emails:
            return emails
    return []


def _work_key(doi: str, urls: Iterable[str]) -> str:
    """Cache key that includes *which* copies were tried.

    A negative result only says "these URLs printed nothing". Keying by the URL set
    means a copy discovered later (OpenAlex adds OA locations all the time) is tried
    immediately instead of being suppressed by an older miss.
    """
    digest = hashlib.sha1("|".join(sorted(urls)).encode("utf-8")).hexdigest()[:12]
    return f"pdf-emails:doi:{doi}:{digest}"


async def emails_for_work(
    doi: str, extra_urls: Iterable[str] = (), *, max_pages: int | None = None
) -> list[str]:
    """Addresses in the paper's own free PDF, trying every known copy.

    ``extra_urls`` are locations another source reported (OpenAlex, Europe PMC);
    Unpaywall is asked only when none of them yielded anything.
    """
    doi = (doi or "").strip().lower()
    urls = list(dict.fromkeys(url for url in extra_urls if is_pdf_url(url)))
    key = _work_key(doi, urls) if doi else ""
    if key:
        cached = _cached_list(key)
        if cached is not None:
            return cached

    emails = await emails_for_urls(urls, max_pages=max_pages)
    if not emails and doi:
        emails = await emails_for_urls(await unpaywall_locations(doi), max_pages=max_pages)
    if key:
        _remember(key, emails)
    return emails


async def emails_for_doi(doi: str) -> list[str]:
    """Addresses printed in the paper's own open-access PDF (kept for callers)."""
    return await emails_for_work(doi)


async def emails_for_arxiv(arxiv_id: str, *, max_pages: int | None = None) -> list[str]:
    """Extracted addresses for one arXiv iD, cached as JSON for the cache TTL.

    The ``v2`` prefix retires results cached when only two pages were read.
    """
    key = f"pdf-emails:v2:{arxiv_id}"
    cached = _cached_list(key)
    if cached is not None:
        return cached

    url = pdf_url(arxiv_id)
    if not url:
        return []
    max_pages = settings.email_pdf_pages if max_pages is None else max_pages
    try:
        data = await fetch_bytes(url, retries=1, timeout=settings.email_pdf_timeout)
    except FetchError as exc:
        if exc.status in (400, 404):
            return []  # withdrawn or unavailable PDF
        raise
    emails = extract_emails_from_pdf(data, max_pages=max_pages)
    _remember(key, emails)
    return emails
