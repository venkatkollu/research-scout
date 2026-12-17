"""Normalisation helpers shared by harvesters, dedupe and export."""

from __future__ import annotations

import re
import unicodedata

_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^a-z0-9 ]+")
_DOI_PREFIX = re.compile(r"^(https?://(dx\.)?doi\.org/|doi:|doi\s)", re.I)
_ARXIV_DOI = re.compile(r"10\.48550/arxiv\.(.+)$", re.I)
_ARXIV_URL = re.compile(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{5}|[a-z\-]+/\d{7})(v\d+)?", re.I)


def ascii_fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def clean_text(text: str | None, limit: int | None = None) -> str:
    if not text:
        return ""
    value = _TAGS.sub(" ", str(text))
    value = value.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    value = _WS.sub(" ", value).strip()
    if limit and len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def clean_title(title: str | None) -> str:
    return clean_text(title).rstrip(".")


def title_key(title: str | None) -> str:
    """Comparison key for fuzzy dedupe: no case, accents, punctuation or spacing."""
    folded = ascii_fold(clean_text(title).lower())
    return _WS.sub(" ", _NON_WORD.sub(" ", folded)).strip()


def norm_doi(value: str | None) -> str:
    if not value:
        return ""
    doi = _DOI_PREFIX.sub("", str(value).strip()).strip().lower()
    return doi.rstrip(".,;)")


def arxiv_id_from(value: str | None) -> str:
    if not value:
        return ""
    text = str(value).strip()
    match = _ARXIV_DOI.search(text)
    if match:
        return match.group(1).lower()
    match = _ARXIV_URL.search(text)
    if match:
        return match.group(1).lower()
    if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", text, re.I):
        return re.sub(r"v\d+$", "", text).lower()
    return ""


def name_slug(name: str | None) -> str:
    """Identity key for a person's name: accents folded, punctuation dropped."""
    if not name:
        return ""
    folded = ascii_fold(name.lower())
    folded = folded.replace("-", " ").replace("'", "")
    return _WS.sub(" ", _NON_WORD.sub(" ", folded)).strip()


def clean_name(name: str | None) -> str:
    value = clean_text(name)
    # "Zhang, Wei" -> "Wei Zhang" is handled per-source; here we only tidy whitespace.
    return value.strip(" ,;")


def surname(name: str) -> str:
    parts = clean_name(name).split()
    return parts[-1].lower() if parts else ""


def truncate_join(values: list[str], sep: str = "; ", limit: int = 8) -> str:
    unique: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = value.strip().lower()
        if key and key not in seen:
            seen.add(key)
            unique.append(value.strip())
    return sep.join(unique[:limit])
