"""Optional enrichment agent: find a researcher's published email by name.

Everything the deterministic core does is limited to addresses already printed inside
an affiliation string. This agent goes one step further and searches the open web for
an address a researcher has published somewhere (their group page, a paper PDF, an
ORCID record), then applies the same conservative attribution rules as
``core.emails`` so we still never guess or invent an address.

It only runs when ``TAVILY_API_KEY`` or ``SERPER_API_KEY`` is set; with neither key
the pipeline skips it silently, so the base behaviour is unchanged.
"""

from __future__ import annotations

import asyncio
from typing import Any

from ..config import settings
from ..core import http
from ..core.emails import email_for_author
from ..core.names import clean_text


def available() -> bool:
    return bool(settings.tavily_api_key or settings.serper_api_key)


def _institution(author: dict[str, Any]) -> str:
    if author.get("affiliation"):
        return clean_text(author["affiliation"])
    names = [i.get("name", "") for i in (author.get("institutions") or []) if i.get("name")]
    return "; ".join(names)


async def _search_text(name: str, institution: str) -> str:
    query = f'"{name}" "{institution}" email contact'
    if settings.tavily_api_key:
        return await _tavily(query)
    return await _serper(query)


async def _tavily(query: str) -> str:
    host = "api.tavily.com"
    await http.bucket_for(host).take()
    response = await http.send(
        "POST",
        "https://api.tavily.com/search",
        json={
            "api_key": settings.tavily_api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": 5,
            "include_answer": True,
        },
    )
    if response.status_code != 200:
        raise RuntimeError(f"tavily HTTP {response.status_code}")
    data = response.json()
    parts = [data.get("answer") or ""]
    for item in data.get("results") or []:
        parts.append(" ".join(str(item.get(k) or "") for k in ("title", "content", "url")))
    return "\n".join(parts)


async def _serper(query: str) -> str:
    host = "google.serper.dev"
    await http.bucket_for(host).take()
    response = await http.send(
        "POST",
        "https://google.serper.dev/search",
        headers={"X-API-KEY": settings.serper_api_key},
        json={"q": query, "num": 5},
    )
    if response.status_code != 200:
        raise RuntimeError(f"serper HTTP {response.status_code}")
    data = response.json()
    parts = []
    answer_box = data.get("answerBox") or {}
    if isinstance(answer_box, dict):
        parts.append(str(answer_box.get("answer") or answer_box.get("snippet") or ""))
    knowledge = data.get("knowledgeGraph") or {}
    if isinstance(knowledge, dict):
        parts.append(str(knowledge.get("description") or ""))
    for item in data.get("organic") or []:
        parts.append(" ".join(str(item.get(k) or "") for k in ("title", "snippet", "link")))
    return "\n".join(parts)


def extract_email_from_search(name: str, institution: str, text: str) -> str:
    """Pure, testable: apply the same attribution rules to a search-result blob."""
    author = {"name": name, "affiliations": [institution], "corresponding": False}
    return email_for_author(author, [text])


async def enrich_author_emails(works: list[dict[str, Any]], *, limit: int = 50) -> int:
    """Fill ``author['email']`` for authors that have none, via a web search.

    Returns the number of distinct (name, institution) groups that gained an address.
    Bounded by ``limit`` so a large run cannot turn into thousands of searches.
    """
    if not available() or not works:
        return 0

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for work in works:
        for author in work.get("authors") or []:
            if author.get("email"):
                continue
            name = (author.get("name") or "").strip()
            if not name:
                continue
            inst = _institution(author)
            groups.setdefault((name, inst), []).append(author)

    keys = list(groups)[:limit]
    if not keys:
        return 0

    semaphore = asyncio.Semaphore(4)

    async def process(key: tuple[str, str]) -> int:
        name, inst = key
        async with semaphore:
            try:
                text = await _search_text(name, inst)
            except Exception:  # noqa: BLE001 — a failed lookup costs nothing
                return 0
            email = extract_email_from_search(name, inst, text)
            if not email:
                return 0
            for author in groups[key]:
                if not author.get("email"):
                    author["email"] = email
                    author["email_source"] = "web"
            return 1

    results = await asyncio.gather(*(process(k) for k in keys), return_exceptions=True)
    return sum(r for r in results if isinstance(r, int))
