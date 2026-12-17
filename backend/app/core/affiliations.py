"""Turn messy affiliation strings into a usable institution name.

'Department of Chemistry, Northwestern University, Evanston, IL 60208, USA.'
  -> 'Northwestern University'
"""

from __future__ import annotations

import re

from .countries import parse_country
from .names import clean_text

_DEPT = re.compile(
    r"^(department|dept\.?|school of|faculty|division of|graduate (school|program)|"
    r"program(me)? in|centre for|center for|chair of|unit of|research group|group of)\b",
    re.I,
)
_STRONG = re.compile(
    r"(universit|institut|college|academy|polytechnic|hospital|school of medicine|"
    r"\beth\b|\bepfl\b|\bmit\b|\bcnrs\b|\binc\b|\bltd\b|\bllc\b|corporation|company|"
    r"\bnational laboratory\b|\bresearch cent(er|re)\b|\bcsic\b|\bkaust\b|\bcea\b|"
    r"\bcern\b|\bnia\b|\bnist\b|\briken\b|\bmax planck\b|\bfraunhofer\b)",
    re.I,
)
_CITY_NOISE = re.compile(r"\b\d{4,6}\b")


def _segments(text: str) -> list[str]:
    parts = re.split(r",|;|\||\s{2,}", text)
    return [clean_text(p) for p in parts if p and clean_text(p)]


def institution_name_from_affiliation(affiliation: str | None) -> str:
    if not affiliation:
        return ""
    text = clean_text(affiliation)
    # A single long sentence with no commas: strip a trailing country mention.
    if "," not in text and len(text) > 90:
        text = text[:90].rsplit(" ", 1)[0]
    segments = _segments(text)
    if not segments:
        return ""

    candidates = []
    for segment in segments:
        if _DEPT.match(segment):
            continue
        if len(segment) <= 2 or _CITY_NOISE.search(segment) and len(segment.split()) <= 2:
            continue
        if parse_country(segment) and len(segment.split()) <= 4:
            continue
        candidates.append(segment)

    strong = [segment for segment in candidates if _STRONG.search(segment)]
    if strong:
        return max(strong, key=len) if len(strong) > 1 else strong[0]
    if candidates:
        return max(candidates, key=len)
    return segments[0]
