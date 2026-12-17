"""ISO-3166 helpers: code -> country name, and country extraction from affiliation strings.

The country we report is the country of a researcher's *institution*. Everything here
serves that one job, and nothing guesses a country from a name or an email domain.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from pycountry import countries

NAME_TO_CODE: dict[str, str] = {}
NAME_TO_CODE_UPPER: dict[str, str] = {}
for _c in countries:
    for _attr in ("name", "official_name", "common_name"):
        _value = getattr(_c, _attr, None)
        if _value:
            NAME_TO_CODE[unicodedata.normalize("NFKD", _value).encode("ascii", "ignore").decode().lower()] = _c.alpha_2
            NAME_TO_CODE_UPPER[_value.upper()] = _c.alpha_2

ALIASES = {
    "usa": "US", "u.s.a.": "US", "u.s.": "US", "united states of america": "US",
    "us": "US", "america": "US",
    "uk": "GB", "u.k.": "GB", "united kingdom": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "northern ireland": "GB", "great britain": "GB",
    "south korea": "KR", "korea": "KR", "republic of korea": "KR", "korea, republic of": "KR",
    "north korea": "KP", "russia": "RU", "russian federation": "RU",
    "iran": "IR", "islamic republic of iran": "IR", "vietnam": "VN", "viet nam": "VN",
    "czech republic": "CZ", "czechia": "CZ", "taiwan": "TW", "hong kong": "HK",
    "macau": "MO", "macao": "MO", "uae": "AE", "united arab emirates": "AE",
    "saudi arabia": "SA", "turkey": "TR", "turkiye": "TR", "türkiye": "TR",
    "netherlands": "NL", "the netherlands": "NL", "holland": "NL",
    "switzerland": "CH", "swiss": "CH", "germany": "DE", "deutschland": "DE",
    "china": "CN", "prc": "CN", "peoples republic of china": "CN",
    "india": "IN", "japan": "JP", "brazil": "BR", "brasil": "BR",
    "mexico": "MX", "spain": "ES", "italy": "IT", "france": "FR",
    "canada": "CA", "australia": "AU", "singapore": "SG", "israel": "IL",
    "egypt": "EG", "south africa": "ZA", "nigeria": "NG", "kenya": "KE",
    "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK", "nepal": "NP",
    "indonesia": "ID", "malaysia": "MY", "thailand": "TH", "philippines": "PH",
    "poland": "PL", "portugal": "PT", "greece": "GR", "ireland": "IE",
    "sweden": "SE", "norway": "NO", "denmark": "DK", "finland": "FI",
    "belgium": "BE", "austria": "AT", "hungary": "HU", "romania": "RO",
    "ukraine": "UA", "argentina": "AR", "chile": "CL", "colombia": "CO",
    "peru": "PE", "uruguay": "UY", "new zealand": "NZ", "russia federation": "RU",
}

# "Cambridge, MA 02139, USA" style strings: a trailing 2-letter state/province code is
# not a country, so only accept 2-letter tokens that pycountry actually knows.
_STATE_LIKE = {"MA", "CA", "NY", "TX", "WA", "IL", "PA", "OH", "MI", "GA", "NC", "NJ", "VA",
               "AZ", "CO", "FL", "OR", "MN", "MO", "MD", "WI", "IN", "TN", "AL", "KY", "SC",
               "OK", "CT", "UT", "IA", "NV", "AR", "MS", "KS", "NM", "NE", "WV", "ID", "HI",
               "NH", "ME", "MT", "RI", "DE", "SD", "ND", "AK", "VT", "WY", "DC", "ON", "QC",
               "BC", "AB", "MB", "SK", "NS", "NB", "NL", "PE"}

_SPLIT = re.compile(r"[,;|]|\s{2,}")
_POSTCODE = re.compile(r"\b\d{4,6}(-\d{4})?\b")


@lru_cache(maxsize=512)
def code_to_name(code: str | None) -> str:
    if not code:
        return ""
    record = countries.get(alpha_2=code.upper())
    if not record:
        return code.upper()
    # "Iran, Islamic Republic of" -> "Iran"; "Türkiye" stays as is.
    return getattr(record, "common_name", None) or record.name


def _match_country(token: str) -> str | None:
    raw = token.strip().strip(".").strip()
    if not raw:
        return None
    upper = raw.upper()
    if len(upper) == 2 and upper not in _STATE_LIKE:
        record = countries.get(alpha_2=upper)
        if record:
            return record.alpha_2
    lowered = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode().lower()
    if lowered in ALIASES:
        return ALIASES[lowered]
    if lowered in NAME_TO_CODE:
        return NAME_TO_CODE[lowered]
    if upper in NAME_TO_CODE_UPPER:
        return NAME_TO_CODE_UPPER[upper]
    # handles "Beijing 100084, P.R. China" -> "p.r. china"
    stripped = re.sub(r"^(p\.?\s?r\.?\s?|republic of\s+|the\s+)", "", lowered).strip()
    if stripped in ALIASES:
        return ALIASES[stripped]
    if stripped in NAME_TO_CODE:
        return NAME_TO_CODE[stripped]
    # last resort: country name as the final words of the segment
    for name, code in NAME_TO_CODE.items():
        if len(name) > 3 and lowered.endswith(name):
            return code
    return None


def resolve_country_code(value: str | None) -> str:
    """A user- or caller-supplied country ('CA', 'Canada', 'united states') -> ISO-3166 alpha-2.

    Unlike :func:`parse_country` this trusts an explicit two-letter code, so 'CA' means
    Canada even though the same token is a US state abbreviation in a free-text address.
    """
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) == 2:
        record = countries.get(alpha_2=text.upper())
        if record:
            return record.alpha_2
    return _match_country(text) or ""


@lru_cache(maxsize=1)
def country_options() -> tuple[dict[str, str], ...]:
    """Every ISO-3166 country as ``{"code": "DE", "name": "Germany"}``, sorted by name."""
    options: list[dict[str, str]] = []
    for record in countries:
        name = getattr(record, "common_name", None) or record.name
        options.append({"code": record.alpha_2, "name": name})
    return tuple(sorted(options, key=lambda item: item["name"].casefold()))


def parse_country(text: str | None) -> str | None:
    """Pull a country code out of a free-text affiliation, preferring the tail.

    Affiliations are conventionally '..., City, Country' or '..., City ZIP, Country',
    so we scan segments from the end and stop at the first country we recognise.
    """
    if not text:
        return None
    cleaned = _POSTCODE.sub(" ", text)
    segments = [s for s in _SPLIT.split(cleaned) if s and s.strip()]
    for segment in reversed(segments[-5:]):
        code = _match_country(segment)
        if code:
            return code
    return None
