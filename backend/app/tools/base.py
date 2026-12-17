"""Shared types and small helpers for source harvesters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.names import clean_text


@dataclass
class FetchResult:
    source: str
    works: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    requests: int = 0
    cached: int = 0
    ms: int = 0

    def as_coverage(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "returned": len(self.works),
            "requests": self.requests,
            "cached": self.cached,
            "ms": self.ms,
            "status": "error" if self.error else "ok",
            "error": self.error,
        }


def blank_work(source: str) -> dict[str, Any]:
    return {
        "doi": "",
        "arxiv_id": "",
        "pmcid": "",
        "title": "",
        "year": None,
        "date": "",
        "venue": "",
        "venue_meta": {},
        "publisher": "",
        "type": "article",
        "is_oa": None,
        "citations": 0,
        "abstract": "",
        "url": "",
        # Free PDF copies of this exact paper, when the source knows them
        # (OpenAlex OA locations). Feeds the PDF email pass.
        "pdf_urls": [],
        "primary_topic": "",
        "topics": [],
        "authors": [],
        "sources": [source],
        "source": source,
        "merged_from": 1,
    }


def blank_author(name: str) -> dict[str, Any]:
    return {
        "name": clean_text(name),
        "orcid": "",
        "openalex_id": "",
        "s2_id": "",
        "position": 0,
        "corresponding": False,
        "affiliation": "",
        "affiliations": [],
        "email": "",
        "email_source": "",
        "institutions": [],
    }


def split_name(name: str) -> str:
    """'Zhang, Wei' -> 'Wei Zhang'; leaves already-natural order names alone."""
    if "," in name and name.count(",") == 1:
        family, given = [part.strip() for part in name.split(",", 1)]
        if family and given:
            return f"{given} {family}"
    return name
