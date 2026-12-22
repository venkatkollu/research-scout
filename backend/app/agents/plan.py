"""Deterministic query planning. No LLM required; an LLM can refine this later."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..config import settings
from ..core.countries import resolve_country_code
from ..core.names import clean_text
from ..core.workfilter import TYPE_BUCKETS, normalize_work_types

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into", "is", "it",
    "of", "on", "or", "that", "the", "their", "to", "using", "via", "with", "within", "based",
    "study", "analysis", "review", "new", "novel", "towards", "toward", "between", "under",
}

ALL_SOURCES = (
    "openalex",
    "semantic_scholar",
    "arxiv",
    "crossref",
    "europepmc",
    "pubmed",
    "doaj",
    "hal",
)

#: How intensive a run is. 1 quick, 2 standard (the historical behaviour), 3 exhaustive,
#: 4 maximum (every person the sources can give: broad pages, high per-source caps).
DEFAULT_DEPTH = 2
MAX_DEPTH = 4
#: (works cap per non-OpenAlex source, OpenAlex pages) for each depth level.
#: 200 works per OpenAlex page, so depth 4 reaches up to 6,000 works from OpenAlex alone.
DEPTH_LIMITS: dict[int, tuple[int, int]] = {
    1: (50, 1),
    2: (100, 2),
    3: (200, 6),
    4: (600, 30),
}


@dataclass
class SearchPlan:
    topic: str
    year_from: int
    year_to: int
    max_works: int
    min_papers: int
    sources: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    deep: bool = False
    venue_enrich: bool = True
    #: ISO-3166 alpha-2 codes; empty means worldwide.
    countries: list[str] = field(default_factory=list)
    #: Publication-type buckets (see core/workfilter.TYPE_BUCKETS); empty means all.
    work_types: list[str] = field(default_factory=list)
    #: Keep only researchers (and their paper rows) with a published email.
    email_only: bool = False
    depth: int = DEFAULT_DEPTH

    @property
    def per_source_limit(self) -> int:
        return DEPTH_LIMITS.get(self.depth, DEPTH_LIMITS[DEFAULT_DEPTH])[0]

    @property
    def openalex_pages(self) -> int:
        return DEPTH_LIMITS.get(self.depth, DEPTH_LIMITS[DEFAULT_DEPTH])[1]

    def as_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "year_from": self.year_from,
            "year_to": self.year_to,
            "max_works": self.max_works,
            "min_papers": self.min_papers,
            "sources": self.sources,
            "keywords": self.keywords,
            "deep": self.deep,
            "venue_enrich": self.venue_enrich,
            "countries": self.countries,
            "work_types": self.work_types,
            "email_only": self.email_only,
            "depth": self.depth,
        }

    def cache_key(self) -> str:
        """Stable key for an identical search: same topic, filters and depth.

        Keywords are derived from the topic and ignored, and list order does not
        matter, so "Perovskite" with the same options hits the same saved run.
        Bump the version when result building changes in a way that should
        invalidate old saved searches.
        """
        payload = {
            "v": 1,
            "topic": self.topic.casefold(),
            "year_from": self.year_from,
            "year_to": self.year_to,
            "max_works": self.max_works,
            "min_papers": self.min_papers,
            "sources": sorted(self.sources),
            "venue_enrich": bool(self.venue_enrich),
            "countries": sorted(self.countries),
            "work_types": sorted(self.work_types),
            "email_only": bool(self.email_only),
            "depth": self.depth,
            "deep": bool(self.deep),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def normalize_topic(topic: str) -> str:
    value = clean_text(topic)
    value = re.sub(r"\s+", " ", value).strip(" .,;:-")
    return value


def keywords_for(topic: str, limit: int = 6) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", topic.lower())
    seen: list[str] = []
    for word in words:
        if word in STOPWORDS or word in seen:
            continue
        seen.append(word)
    return seen[:limit]


def build_plan(payload: dict[str, Any]) -> SearchPlan:
    topic = normalize_topic(str(payload.get("topic") or ""))
    if not topic:
        raise ValueError("A topic is required.")
    if len(topic) < 3:
        raise ValueError("Topic is too short — use at least a few characters.")

    # ``deep`` is the legacy alias for depth 3 (exhaustive), never for maximum.
    depth = int(payload.get("depth") or (3 if payload.get("deep") else DEFAULT_DEPTH))
    depth = max(1, min(depth, MAX_DEPTH))

    # Maximum depth means "as many people as the sources have": when the caller does
    # not pick a size, use the ceiling rather than the standard 200.
    default_size = settings.max_works_cap if depth >= MAX_DEPTH else settings.default_max_works
    max_works = int(payload.get("max_works") or default_size)
    max_works = max(20, min(max_works, settings.max_works_cap))

    requested = payload.get("sources") or list(ALL_SOURCES)
    sources = [s for s in ALL_SOURCES if s in requested] or list(ALL_SOURCES)

    # An unknown country is a user mistake worth surfacing, not something to silently drop.
    countries: list[str] = []
    for value in payload.get("countries") or []:
        code = resolve_country_code(str(value))
        if not code:
            raise ValueError(f"Unknown country: {value}")
        if code not in countries:
            countries.append(code)

    work_types = normalize_work_types(payload.get("work_types"))
    unknown_types = [
        value
        for value in payload.get("work_types") or []
        if str(value).strip().lower() not in TYPE_BUCKETS
    ]
    if unknown_types:
        raise ValueError(
            f"Unknown publication type: {unknown_types[0]} "
            f"(use one of {', '.join(TYPE_BUCKETS)})"
        )

    return SearchPlan(
        topic=topic,
        year_from=int(payload.get("year_from") or 2019),
        year_to=int(payload.get("year_to") or 2026),
        max_works=max_works,
        min_papers=max(1, int(payload.get("min_papers") or 1)),
        sources=sources,
        keywords=keywords_for(topic),
        # ``deep`` stays the legacy "exhaustive or better" flag the harvesters read.
        deep=depth >= 3 or bool(payload.get("deep")),
        venue_enrich=bool(payload.get("venue_enrich", True)),
        countries=countries,
        work_types=work_types,
        email_only=bool(payload.get("email_only")),
        depth=depth,
    )
