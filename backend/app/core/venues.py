"""Venue identity: extraction, normalisation, clustering and the canonical venue record.

A venue is the journal, preprint server, conference, repository or book series a work
appeared in. This module only *identifies* venues; enrichment (OpenAlex/DOAJ metadata),
URL resolution, diamond detection and export live elsewhere and fill the blank fields.

Identity precedence is fixed: ISSN-L > any ISSN > OpenAlex source ID > DOAJ journal ID >
Wikidata QID > publisher + normalised name > normalised name only. Name matching may only
PROPOSE a merge: two venues are merged only when they share one of the strong identifiers
above, or when a name-less-of-identifiers signal exactly matches a single strong venue.
Anything else is left apart and flagged ``ambiguous`` with the candidates listed, so the
UI never shows a single auto-picked homepage for an uncertain venue.

A blank field is deliberate. Nothing here guesses an APC, URL, country or research metric.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Iterable

from .names import clean_text

VENUE_TYPES = ("journal", "preprint", "conference", "repository", "book_series", "unknown")

# Two different normalised names are only ever a *proposal* above this similarity.
FUZZY_THRESHOLD = 0.88
# A name that is a prefix of another is a proposal too, once it is this long ("Nature"
# vs "Nature Energy" is too generic to propose; "SciNexus" vs "SciNexus Letters" is not).
_PREFIX_MIN = 8

IDENTITY_CONFIDENCE: dict[str, float] = {
    "issn_l": 0.98,
    "issn": 0.95,
    "openalex": 0.90,
    "doaj": 0.88,
    "wikidata": 0.85,
    "name_publisher": 0.70,
    "name": 0.55,
}

OPENALEX_SOURCE_TYPES: dict[str, str] = {
    "journal": "journal",
    "conference": "conference",
    "repository": "repository",
    "book series": "book_series",
}

CROSSREF_VENUE_TYPES: dict[str, str] = {
    "journal-article": "journal",
    "proceedings-article": "conference",
    "posted-content": "preprint",
    "book": "book_series",
    "book-chapter": "book_series",
    "monograph": "book_series",
    "edited-book": "book_series",
    "reference-book": "book_series",
}

_TYPE_ALIASES = {
    "journal": "journal",
    "preprint": "preprint",
    "conference": "conference",
    "proceedings": "conference",
    "repository": "repository",
    "book_series": "book_series",
    "book series": "book_series",
    "book-series": "book_series",
}


# --------------------------------------------------------------------------- normalisation

_ISSN = re.compile(r"^(\d{4})-?([\dXx]{4})$")
_WHITESPACE = re.compile(r"\s+")
_LEADING_THE = re.compile(r"^the\s+")
_LEADING_VOLUME = re.compile(
    r"^(?:(?:vol(?:ume)?|no|issue|pp?|part|pt)\.?\s*\d+[\s,.:;\-/]*|\d{1,4}[\s,.:;\-]+)"
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def normalize_issn(value: Any) -> str:
    """'1234567x' / '1234 567X' -> '1234-567X'. Anything else is discarded, not guessed."""
    if not value:
        return ""
    match = _ISSN.match(_WHITESPACE.sub("", str(value)).upper())
    return f"{match.group(1)}-{match.group(2)}" if match else ""


def normalize_issns(values: Iterable[Any]) -> list[str]:
    return sorted({normalized for normalized in (normalize_issn(v) for v in values) if normalized})


def normalize_venue_name(name: Any) -> str:
    """Comparison form of a venue name: casefolded, '&' spelled out, volume tokens gone."""
    value = clean_text(name).casefold().replace("&", " and ")
    value = _WHITESPACE.sub(" ", value).strip(" .,;:-")
    while True:
        stripped = _LEADING_THE.sub("", value)
        stripped = _LEADING_VOLUME.sub("", stripped).strip(" .,;:-")
        if stripped == value:
            break
        value = stripped
    return _WHITESPACE.sub(" ", value).strip(" .,;:-")


def _squash(name: str) -> str:
    """Letter/digit-only form: 'Sci Nexus', 'SciNexus' and 'SCI-NEXUS' are one name."""
    return _NON_ALNUM.sub("", normalize_venue_name(name))


def coerce_venue_type(value: Any) -> str:
    return _TYPE_ALIASES.get(str(value or "").strip().lower(), "unknown")


# ---------------------------------------------------------------------- static preprint table

@dataclass(frozen=True)
class PreprintServer:
    key: str
    name: str
    aliases: tuple[str, ...]
    homepage_url: str = ""
    submission_url: str = ""


# Only servers whose public home is well established are given URLs; a missing URL is
# better than an inventable one. Phase C verifies and flags these like any other URL.
PREPRINT_SERVERS: tuple[PreprintServer, ...] = (
    PreprintServer("arxiv", "arXiv", ("arxiv", "arxiv.org", "arxiv preprint", "arxiv e-prints"),
                   "https://arxiv.org", "https://arxiv.org/submit"),
    PreprintServer("biorxiv", "bioRxiv", ("biorxiv", "bio rxiv"),
                   "https://www.biorxiv.org", "https://www.biorxiv.org/submit-a-manuscript"),
    PreprintServer("medrxiv", "medRxiv", ("medrxiv", "med rxiv"),
                   "https://www.medrxiv.org", "https://www.medrxiv.org/submit-a-manuscript"),
    PreprintServer("chemrxiv", "ChemRxiv", ("chemrxiv",), "https://chemrxiv.org"),
    PreprintServer("techrxiv", "TechRxiv", ("techrxiv",), "https://www.techrxiv.org"),
    PreprintServer("ssrn", "SSRN", ("ssrn", "ssrn electronic journal", "social science research network"),
                   "https://www.ssrn.com"),
    PreprintServer("researchsquare", "Research Square", ("research square", "researchsquare"),
                   "https://www.researchsquare.com"),
    PreprintServer("authorea", "Authorea", ("authorea",), "https://www.authorea.com"),
    PreprintServer("preprintsorg", "Preprints.org", ("preprints.org", "preprints"),
                   "https://www.preprints.org"),
    PreprintServer("zenodo", "Zenodo", ("zenodo",), "https://zenodo.org"),
    PreprintServer("hal", "HAL", ("hal", "hal open science", "hal science"), "https://hal.science"),
    PreprintServer("scielo", "SciELO Preprints", ("scielo preprints", "scielo"),
                   "https://preprints.scielo.org"),
    PreprintServer("indiarxiv", "IndiaRxiv", ("indiarxiv",), "https://osf.io/preprints/indiarxiv"),
    PreprintServer("jxiv", "Jxiv", ("jxiv",), "https://jxiv.jst.go.jp"),
    PreprintServer("beilstein", "Beilstein Archives", ("beilstein archives",),
                   "https://www.beilstein-archives.org"),
    PreprintServer("eartharxiv", "EarthArXiv", ("eartharxiv",), "https://eartharxiv.org"),
    PreprintServer("socarxiv", "SocArXiv", ("socarxiv",), "https://osf.io/preprints/socarxiv"),
    PreprintServer("psyarxiv", "PsyArXiv", ("psyarxiv",), "https://osf.io/preprints/psyarxiv"),
    PreprintServer("sportrxiv", "SportRxiv", ("sportrxiv",), "https://osf.io/preprints/sportrxiv"),
    PreprintServer("repec", "RePEc/EconStor", ("repec", "repec/econstor", "econstor"),
                   "https://repec.org"),
    PreprintServer("osf", "OSF Preprints", ("osf preprints", "osf"),
                   "https://osf.io/preprints"),
)

_PREPRINT_INDEX: dict[str, PreprintServer] = {}


def _preprint_index() -> dict[str, PreprintServer]:
    if not _PREPRINT_INDEX:
        for server in PREPRINT_SERVERS:
            for alias in (server.name, *server.aliases):
                _PREPRINT_INDEX.setdefault(normalize_venue_name(alias), server)
    return _PREPRINT_INDEX


def preprint_server_for(name: str) -> PreprintServer | None:
    return _preprint_index().get(normalize_venue_name(name))


# -------------------------------------------------------------------------------- signals

@dataclass(frozen=True)
class VenueSignal:
    """What one work says about the venue it appeared in, before clustering."""

    name: str
    venue_type: str = "unknown"
    issn_l: str = ""
    issns: tuple[str, ...] = ()
    eissn: str = ""
    openalex_source_id: str = ""
    doaj_id: str = ""
    wikidata_qid: str = ""
    publisher: str = ""
    url: str = ""
    source: str = ""


def signal_from_work(work: dict[str, Any]) -> VenueSignal | None:
    """Build a signal from a harvested work's ``venue_meta`` (falling back to ``venue``)."""
    meta = work.get("venue_meta") or {}
    name = clean_text(meta.get("name") or work.get("venue"))
    if not name:
        return None
    eissn = normalize_issn(meta.get("eissn"))
    issns = normalize_issns([*(meta.get("issns") or []), meta.get("issn_l"), eissn])
    return VenueSignal(
        name=name,
        venue_type=coerce_venue_type(meta.get("venue_type")),
        issn_l=normalize_issn(meta.get("issn_l")),
        issns=tuple(issns),
        eissn=eissn,
        openalex_source_id=clean_text(meta.get("openalex_source_id")),
        doaj_id=clean_text(meta.get("doaj_id")),
        wikidata_qid=clean_text(meta.get("wikidata_qid")),
        publisher=clean_text(meta.get("publisher") or work.get("publisher")),
        url=clean_text(meta.get("url")),
        source=clean_text(meta.get("source") or work.get("source") or ""),
    )


def merge_venue_meta(base: dict[str, Any] | None, other: dict[str, Any] | None) -> dict[str, Any]:
    """Merge two sources' venue identity fields without discarding either ISSN list."""
    base = dict(base or {})
    other = other or {}
    merged = dict(base)
    for key in (
        "name", "venue_type", "issn_l", "eissn", "openalex_source_id", "doaj_id",
        "wikidata_qid", "publisher", "url", "source", "journal_ref",
    ):
        if not merged.get(key) and other.get(key):
            merged[key] = other[key]
    merged["issns"] = list(dict.fromkeys([*(base.get("issns") or []), *(other.get("issns") or [])]))
    return merged


def strong_keys(signal: VenueSignal) -> list[str]:
    """Identity keys usable on their own. ISSN-L doubles as a plain ISSN for matching."""
    keys: list[str] = []
    if signal.issn_l:
        keys.append(f"issn_l:{signal.issn_l}")
        keys.append(f"issn:{signal.issn_l}")
    keys.extend(f"issn:{issn}" for issn in signal.issns)
    if signal.openalex_source_id:
        keys.append(f"openalex:{signal.openalex_source_id}")
    if signal.doaj_id:
        keys.append(f"doaj:{signal.doaj_id}")
    if signal.wikidata_qid:
        keys.append(f"wikidata:{signal.wikidata_qid.upper()}")
    return list(dict.fromkeys(keys))


def _most_common(counter: Counter) -> str:
    """Most frequent value; ties go to the shortest, then lexicographic, for stability."""
    return max(counter.items(), key=lambda item: (item[1], -len(item[0]), item[0]))[0]


def strongest_identity(signals: list[VenueSignal]) -> tuple[str, str, float]:
    """The strongest identifier the cluster holds, in audit order."""
    issn_ls = Counter(signal.issn_l for signal in signals if signal.issn_l)
    if issn_ls:
        value = _most_common(issn_ls)
        return "issn_l", value, IDENTITY_CONFIDENCE["issn_l"]

    issns = sorted({issn for signal in signals for issn in signal.issns})
    if issns:
        return "issn", issns[0], IDENTITY_CONFIDENCE["issn"]

    for kind, attribute in (
        ("openalex", "openalex_source_id"),
        ("doaj", "doaj_id"),
        ("wikidata", "wikidata_qid"),
    ):
        values = Counter(getattr(signal, attribute) for signal in signals if getattr(signal, attribute))
        if values:
            return kind, _most_common(values), IDENTITY_CONFIDENCE[kind]

    names = Counter(normalize_venue_name(signal.name) for signal in signals if normalize_venue_name(signal.name))
    if not names:
        return "name", "", IDENTITY_CONFIDENCE["name"]
    name = _most_common(names)
    publishers = Counter(signal.publisher.strip().casefold() for signal in signals if signal.publisher.strip())
    if publishers:
        return "name_publisher", f"{_most_common(publishers)}|{name}", IDENTITY_CONFIDENCE["name_publisher"]
    return "name", name, IDENTITY_CONFIDENCE["name"]


def venue_id_for(identity: tuple[str, str, float] | tuple[str, str]) -> str:
    """Stable hash of the strongest identity available ('v' + 12 hex chars)."""
    kind, value = identity[0], identity[1]
    return "v" + hashlib.sha1(f"{kind}:{value}".encode()).hexdigest()[:12]


# ------------------------------------------------------------------------------- diamond

DIAMOND_RULES = {
    "doaj_no_apc": 0.95,
    "openalex_in_doaj_zero_apc": 0.85,
    "doaj_positive_apc": 0.95,
    "openalex_positive_apc": 0.85,
    "unknown": 0.0,
}


def diamond_status(
    *,
    doaj_has_apc: bool | None = None,
    openalex_is_in_doaj: bool | None = None,
    openalex_is_oa: bool | None = None,
    openalex_apc_usd: float | None = None,
    doaj_apc_price: float | None = None,
) -> tuple[bool | None, str]:
    """Apply the auditable diamond rules in order and return (verdict, rule_that_fired).

    True means a Diamond journal: open access with no article processing charge. None
    means the evidence is insufficient — it is never downgraded to False.
    """
    if doaj_has_apc is False:
        return True, "doaj_no_apc"
    if (
        openalex_is_in_doaj is True
        and openalex_is_oa is True
        and openalex_apc_usd is not None
        and float(openalex_apc_usd) == 0.0
    ):
        return True, "openalex_in_doaj_zero_apc"
    if doaj_has_apc is True and doaj_apc_price is not None and doaj_apc_price > 0:
        return False, "doaj_positive_apc"
    if openalex_apc_usd is not None and openalex_apc_usd > 0:
        return False, "openalex_positive_apc"
    return None, "unknown"


def finalize_oa(record: VenueRecord) -> None:
    """Compute is_diamond, APC fields and oa_status from the evidence held on the record.

    Only an evidenced positive APC amount makes a venue non-diamond; missing evidence
    leaves ``is_diamond`` as None (blank in the CSV), never False.
    """
    is_diamond, rule = diamond_status(
        doaj_has_apc=record.doaj_has_apc,
        openalex_is_in_doaj=record.openalex_is_in_doaj,
        openalex_is_oa=record.openalex_is_oa,
        openalex_apc_usd=record.openalex_apc_usd,
        doaj_apc_price=record.doaj_apc_price,
    )
    record.is_diamond = is_diamond

    if record.doaj_has_apc is False:
        record.apc_usd = 0.0
        record.apc_currency = "USD"
        record.apc_note = "DOAJ: no article processing charge"
    elif record.doaj_apc_price is not None and record.doaj_apc_price > 0:
        currency = record.doaj_apc_currency or ""
        record.apc_currency = currency
        if currency.upper() == "USD":
            record.apc_usd = float(record.doaj_apc_price)
        record.apc_note = f"DOAJ: {record.doaj_apc_price:g} {currency}".strip()
    elif record.openalex_apc_usd is not None:
        record.apc_usd = float(record.openalex_apc_usd)
        record.apc_currency = "USD"
        record.apc_note = "OpenAlex APC in USD"

    if is_diamond is True:
        record.oa_status = "diamond"
    elif (
        (record.doaj_has_apc is True and (record.doaj_apc_price or 0) > 0)
        or (record.openalex_is_oa is True and (record.openalex_apc_usd or 0) > 0)
    ):
        record.oa_status = "gold"
    else:
        record.oa_status = "unknown"

    record.provenance["is_diamond"] = {
        "value": is_diamond,
        "source": rule,
        "confidence": DIAMOND_RULES.get(rule, 0.0),
    }
    if record.apc_usd is not None or record.apc_note:
        record.provenance["apc"] = {
            "value": record.apc_usd if record.apc_usd is not None else record.apc_note,
            "source": "doaj" if record.doaj_has_apc is not None else "openalex",
            "confidence": DIAMOND_RULES.get(rule, 0.0),
        }
    if record.oa_status != "unknown":
        record.provenance["oa_status"] = {
            "value": record.oa_status,
            "source": "doaj" if record.doaj_has_apc is not None else "openalex",
            "confidence": DIAMOND_RULES.get(rule, 0.5),
        }


def _is_url(value: Any) -> bool:
    text = clean_text(value)
    return text.startswith("http://") or text.startswith("https://")


def _server_for_record(record: VenueRecord) -> PreprintServer | None:
    for name in (record.display_name, *record.aliases):
        server = preprint_server_for(name)
        if server is not None:
            return server
    for signal in record.signals:
        server = preprint_server_for(signal.name)
        if server is not None:
            return server
    return None


def resolve_homepage(record: VenueRecord) -> tuple[str, str]:
    """First evidenced URL wins, in the documented order: DOAJ, OpenAlex, Crossref,
    the static preprint table, then Wikidata. Returns (url, source) or ("", "")."""
    if _is_url(record.doaj_homepage_url):
        return record.doaj_homepage_url, "doaj"
    if _is_url(record.openalex_homepage_url):
        return record.openalex_homepage_url, "openalex"
    server = _server_for_record(record)
    if server is not None and _is_url(server.homepage_url):
        return server.homepage_url, "static_table"
    if _is_url(record.wikidata_url):
        return record.wikidata_url, "wikidata"
    return "", ""


def resolve_submission(record: VenueRecord) -> tuple[str, str]:
    if _is_url(record.doaj_submission_url):
        return record.doaj_submission_url, "doaj"
    server = _server_for_record(record)
    if server is not None and _is_url(server.submission_url):
        return server.submission_url, "static_table"
    return "", ""


def refresh_venue_id(record: VenueRecord) -> None:
    """Re-hash the identity after enrichment, where a learned ISSN-L now outranks an ID."""
    enriched = VenueSignal(
        name=record.display_name or "venue",
        issn_l=record.issn_l,
        issns=tuple(record.issns),
        openalex_source_id=record.openalex_source_id,
        doaj_id=record.doaj_id,
        wikidata_qid=record.wikidata_qid,
    )
    identity = strongest_identity([*record.signals, enriched])
    record.identity = identity
    record.venue_id = venue_id_for(identity)
    record.match_confidence = identity[2]
    record.provenance["identity"] = {
        "value": f"{identity[0]}:{identity[1]}",
        "source": identity[0],
        "confidence": round(identity[2], 2),
    }


# ------------------------------------------------------------------------- canonical record

@dataclass
class VenueRecord:
    venue_id: str = ""
    display_name: str = ""
    aliases: list[str] = field(default_factory=list)
    venue_type: str = "unknown"
    issn_l: str = ""
    issns: list[str] = field(default_factory=list)
    eissn: str = ""
    publisher: str = ""
    society: str = ""
    publisher_country: str = ""
    oa_status: str = "unknown"
    is_diamond: bool | None = None  # None = unknown; never written as "false"
    apc_usd: float | None = None
    apc_currency: str = ""
    apc_note: str = ""
    license: str = ""
    homepage_url: str = ""
    submission_url: str = ""
    doaj_url: str = ""
    url_source: str = ""
    url_status: str = ""
    url_verified_at: str = ""
    openalex_source_id: str = ""
    wikidata_qid: str = ""
    doaj_id: str = ""
    works_count: int | None = None
    cited_by_count: int | None = None
    h_index: int | None = None
    two_yr_mean_citedness: float | None = None
    papers_in_run: int = 0
    researchers_in_run: int = 0
    topics: list[str] = field(default_factory=list)
    ambiguous: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)
    provenance: dict[str, Any] = field(default_factory=dict)

    # Internal, never exported: identity evidence, the raw signals and match confidence.
    identity: tuple[str, str, float] = ("name", "", 0.0)
    signals: list[VenueSignal] = field(default_factory=list)
    match_confidence: float = 0.0
    # Internal upstream evidence for the diamond rule; never exported directly.
    openalex_is_oa: bool | None = None
    openalex_is_in_doaj: bool | None = None
    openalex_apc_usd: float | None = None
    doaj_has_apc: bool | None = None
    doaj_apc_price: float | None = None
    doaj_apc_currency: str = ""
    doaj_license: str = ""
    # Internal, never exported: candidate URLs from each source. Phase C resolves which
    # one becomes ``homepage_url`` and verifies it; candidates are never auto-picked.
    doaj_homepage_url: str = ""
    doaj_submission_url: str = ""
    openalex_homepage_url: str = ""
    wikidata_url: str = ""

    def as_row(self) -> dict[str, Any]:
        """One row of venues.csv. Lists are '; '-joined, structures are compact JSON."""
        return {
            "venue_id": self.venue_id,
            "display_name": self.display_name,
            "aliases": "; ".join(self.aliases),
            "venue_type": self.venue_type,
            "issn_l": self.issn_l,
            "issns": "; ".join(self.issns),
            "eissn": self.eissn,
            "publisher": self.publisher,
            "society": self.society,
            "publisher_country": self.publisher_country,
            "oa_status": self.oa_status,
            "is_diamond": self.is_diamond,
            "apc_usd": self.apc_usd,
            "apc_currency": self.apc_currency,
            "apc_note": self.apc_note,
            "license": self.license,
            "homepage_url": self.homepage_url,
            "submission_url": self.submission_url,
            "doaj_url": self.doaj_url,
            "url_source": self.url_source,
            "url_status": self.url_status,
            "url_verified_at": self.url_verified_at,
            "openalex_source_id": self.openalex_source_id,
            "wikidata_qid": self.wikidata_qid,
            "doaj_id": self.doaj_id,
            "works_count": self.works_count,
            "cited_by_count": self.cited_by_count,
            "h_index": self.h_index,
            "two_yr_mean_citedness": self.two_yr_mean_citedness,
            "papers_in_run": self.papers_in_run,
            "researchers_in_run": self.researchers_in_run,
            "topics": "; ".join(self.topics),
            "ambiguous": self.ambiguous,
            "candidates": json.dumps(self.candidates, sort_keys=True) if self.candidates else "",
            "provenance": json.dumps(self.provenance, sort_keys=True) if self.provenance else "",
        }


# ------------------------------------------------------------------------------- clustering

def _pick_issn_l(signals: list[VenueSignal]) -> str:
    values = Counter(signal.issn_l for signal in signals if signal.issn_l)
    return _most_common(values) if values else ""


def _pick_eissn(signals: list[VenueSignal]) -> str:
    values = Counter(signal.eissn for signal in signals if signal.eissn)
    return _most_common(values) if values else ""


def _venue_type(signals: list[VenueSignal]) -> tuple[str, str]:
    votes = Counter(signal.venue_type for signal in signals if signal.venue_type != "unknown")
    if votes:
        return _most_common(votes), "harvest"
    for signal in signals:
        if preprint_server_for(signal.name):
            return "preprint", "static_table"
    return "unknown", ""


def _record_for(signals: list[VenueSignal], *, ambiguous: bool = False) -> VenueRecord:
    identity = strongest_identity(signals)
    names = Counter(clean_text(signal.name) for signal in signals if clean_text(signal.name))
    server = next(
        (found for found in (preprint_server_for(signal.name) for signal in signals) if found),
        None,
    )
    display_name = server.name if server else (_most_common(names) if names else "")
    ranked_names = sorted(names.items(), key=lambda item: (-item[1], item[0]))
    aliases = [name for name, _ in ranked_names if name != display_name]

    issn_l = _pick_issn_l(signals)
    eissn = _pick_eissn(signals)
    issns = sorted({issn for signal in signals for issn in signal.issns} | ({issn_l} if issn_l else set()))
    venue_type, type_source = _venue_type(signals)
    publishers = Counter(signal.publisher.strip() for signal in signals if signal.publisher.strip())
    publisher = _most_common(publishers) if publishers else ""

    def pick(attribute: str) -> str:
        values = Counter(
            getattr(signal, attribute) for signal in signals if getattr(signal, attribute)
        )
        return _most_common(values) if values else ""

    provenance: dict[str, Any] = {}
    if display_name:
        provenance["display_name"] = {
            "value": display_name,
            "source": "static_table" if server else "harvest",
            "confidence": round(identity[2] if server else 0.6, 2),
        }
    if venue_type != "unknown":
        provenance["venue_type"] = {
            "value": venue_type,
            "source": type_source,
            "confidence": 0.9 if type_source == "static_table" else 0.75,
        }
    if issns:
        provenance["issns"] = {"value": issns, "source": "harvest", "confidence": identity[2]}
    if publisher:
        provenance["publisher"] = {"value": publisher, "source": "harvest", "confidence": 0.7}
    provenance["identity"] = {
        "value": f"{identity[0]}:{identity[1]}",
        "source": identity[0],
        "confidence": round(identity[2], 2),
    }

    return VenueRecord(
        venue_id=venue_id_for(identity),
        display_name=display_name,
        aliases=aliases,
        venue_type=venue_type,
        issn_l=issn_l,
        issns=issns,
        eissn=eissn,
        publisher=publisher,
        openalex_source_id=pick("openalex_source_id"),
        doaj_id=pick("doaj_id"),
        wikidata_qid=pick("wikidata_qid").upper(),
        ambiguous=ambiguous,
        provenance=provenance,
        identity=identity,
        signals=list(signals),
        match_confidence=identity[2],
    )


def _squashed(values: set[str]) -> set[str]:
    return {_squash(value) for value in values if _squash(value)}


def _name_relation(left: set[str], right: set[str]) -> str | None:
    """'exact', 'fuzzy' or None. Never a merge decision on its own."""
    left_keys, right_keys = _squashed(left), _squashed(right)
    if not left_keys or not right_keys:
        return None
    if left_keys & right_keys:
        return "exact"
    for a in left_keys:
        for b in right_keys:
            if min(len(a), len(b)) >= _PREFIX_MIN and (a in b or b in a):
                return "fuzzy"
            if SequenceMatcher(None, a, b).ratio() >= FUZZY_THRESHOLD:
                return "fuzzy"
    return None


def _publisher_conflict(left: set[str], right: set[str]) -> bool:
    """Two evidenced publishers that share nothing are evidence the venues differ."""
    return bool(left and right and not (left & right))


def _candidate(record: VenueRecord) -> dict[str, Any]:
    kind, value, confidence = record.identity
    return {
        "venue_id": record.venue_id,
        "display_name": record.display_name,
        "evidence": f"{kind}:{value}",
        "confidence": round(confidence, 2),
    }


class VenueClustering:
    """Clustered venues plus O(1) resolution of a work's signal back to its venue."""

    def __init__(self, venues: list[VenueRecord]) -> None:
        self.venues = venues
        self._by_key: dict[str, VenueRecord] = {}
        self._by_name: dict[str, VenueRecord] = {}
        self._ambiguous_names: set[str] = set()
        self.reindex()

    def reindex(self) -> None:
        """Rebuild the lookup maps after enrichment has changed identities or names."""
        self._by_key = {}
        self._by_name = {}
        self._ambiguous_names = set()
        for record in self.venues:
            for signal in record.signals:
                for key in strong_keys(signal):
                    self._by_key.setdefault(key, record)
                squashed = _squash(signal.name)
                if not squashed:
                    continue
                if squashed in self._by_name and self._by_name[squashed] is not record:
                    self._ambiguous_names.add(squashed)
                self._by_name.setdefault(squashed, record)
            # Enrichment can add identifiers/names that were not in the raw signals.
            for key in strong_keys(VenueSignal(
                name=record.display_name or "venue",
                issn_l=record.issn_l,
                issns=tuple(record.issns),
                openalex_source_id=record.openalex_source_id,
                doaj_id=record.doaj_id,
                wikidata_qid=record.wikidata_qid,
            )):
                self._by_key.setdefault(key, record)
            squashed = _squash(record.display_name)
            if squashed:
                if squashed in self._by_name and self._by_name[squashed] is not record:
                    self._ambiguous_names.add(squashed)
                self._by_name.setdefault(squashed, record)

    def venue_for(self, signal: VenueSignal | None) -> VenueRecord | None:
        if signal is None:
            return None
        for key in strong_keys(signal):
            record = self._by_key.get(key)
            if record is not None:
                return record
        squashed = _squash(signal.name)
        # A name shared by several venues is not evidence for any one of them.
        if not squashed or squashed in self._ambiguous_names:
            return None
        return self._by_name.get(squashed)

    def stats(self) -> dict[str, int]:
        return {
            "signals": sum(len(record.signals) for record in self.venues),
            "venues": len(self.venues),
            "ambiguous": sum(1 for record in self.venues if record.ambiguous),
        }


def cluster_signals(signals: Iterable[VenueSignal]) -> VenueClustering:
    usable = [signal for signal in signals if normalize_venue_name(signal.name)]
    parent = list(range(len(usable)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    def groups() -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for index in range(len(usable)):
            out.setdefault(find(index), []).append(index)
        return out

    # 1. Strong identifiers finalise a merge.
    owner: dict[str, int] = {}
    for index, signal in enumerate(usable):
        for key in strong_keys(signal):
            if key in owner:
                union(index, owner[key])
            else:
                owner[key] = index

    def name_set(indices: list[int]) -> set[str]:
        return {normalize_venue_name(usable[index].name) for index in indices}

    def publisher_set(indices: list[int]) -> set[str]:
        return {usable[index].publisher.strip().casefold() for index in indices if usable[index].publisher.strip()}

    def has_strong(indices: list[int]) -> bool:
        return any(strong_keys(usable[index]) for index in indices)

    # 2. A signal with no identifier may join exactly one exact-name strong venue.
    current = groups()
    strong_roots = {root: indices for root, indices in current.items() if has_strong(indices)}
    # Ambiguity is tracked by signal index, so later unions cannot orphan a candidate.
    ambiguous_candidates: dict[int, list[int]] = {}

    for indices in current.values():
        if has_strong(indices):
            continue  # every root without strong keys is a single name-only signal
        candidates = [
            strong_indices
            for strong_indices in strong_roots.values()
            if _name_relation(name_set(indices), name_set(strong_indices))
        ]
        if len(candidates) == 1 and _name_relation(name_set(indices), name_set(candidates[0])) == "exact":
            winner = candidates[0]
            if not _publisher_conflict(publisher_set(indices), publisher_set(winner)):
                union(indices[0], winner[0])
                continue
        if candidates:
            ambiguous_candidates[indices[0]] = [candidate[0] for candidate in candidates]

    # 3. Remaining name-only signals merge with each other only on an exact name and a
    #    publisher that does not contradict.
    current = groups()
    buckets: dict[str, list[int]] = {}
    for indices in current.values():
        if has_strong(indices):
            continue
        buckets.setdefault(_squash(usable[indices[0]].name), []).append(indices[0])

    for indices in buckets.values():
        if len(indices) < 2:
            continue
        subgroups: list[list[int]] = []
        for index in indices:
            for subgroup in subgroups:
                if not _publisher_conflict(publisher_set([index]), publisher_set(subgroup)):
                    subgroup.append(index)
                    break
            else:
                subgroups.append([index])
        for subgroup in subgroups:
            for index in subgroup[1:]:
                union(subgroup[0], index)
        if len(subgroups) > 1:
            for subgroup in subgroups:
                ambiguous_candidates.setdefault(subgroup[0], []).extend(
                    other[0] for other in subgroups if other[0] != subgroup[0]
                )

    # 4. Fuzzy proposals between name-only venues stay unresolved and visible.
    current = groups()
    weak_roots = [indices[0] for indices in current.values() if not has_strong(indices)]
    for position, left in enumerate(weak_roots):
        for right in weak_roots[position + 1 :]:
            if _name_relation(name_set([left]), name_set([right])) == "fuzzy":
                ambiguous_candidates.setdefault(left, []).append(right)
                ambiguous_candidates.setdefault(right, []).append(left)

    # 5. Materialise one record per final cluster.
    final_groups = groups()
    records = {
        root: _record_for([usable[index] for index in indices])
        for root, indices in final_groups.items()
    }
    record_for_index = {index: records[find(index)] for index in range(len(usable))}
    for anchor, candidate_indices in ambiguous_candidates.items():
        record = record_for_index.get(anchor)
        if record is None:
            continue
        record.ambiguous = True
        seen = {candidate["venue_id"] for candidate in record.candidates}
        for candidate_index in candidate_indices:
            candidate = record_for_index.get(candidate_index)
            if candidate is None or candidate is record or candidate.venue_id in seen:
                continue
            seen.add(candidate.venue_id)
            record.candidates.append(_candidate(candidate))

    venues = sorted(records.values(), key=lambda record: (record.display_name.casefold(), record.venue_id))
    return VenueClustering(venues)


def cluster_venues(works: Iterable[dict[str, Any]]) -> VenueClustering:
    return cluster_signals(
        signal for signal in (signal_from_work(work) for work in works) if signal is not None
    )
