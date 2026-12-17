"""PubMed Central full-text emails via NCBI E-utilities — free, keyless.

PMC's JATS XML prints corresponding-author addresses in a ``<corresp>`` block and
links each one to a ``<contrib>`` through an ``<xref rid="...">``. That link is the
attribution: a group address is never copied onto every author. Direct ``<email>``
tags on a contrib and affiliation-level addresses (only when the local part carries
the author's surname) are handled too.

The same E-utilities host already powers the PubMed harvester, so this reuses the
existing 3 req/s token bucket and disk cache.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from ..config import settings
from ..core.emails import extract_emails, local_matches_name
from ..core.http import FetchError, fetch, get_json
from ..core.names import clean_text, name_slug

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
_PMCID = re.compile(r"(\d{3,})")


def normalize_pmcid(value: str | None) -> str:
    """'PMC7156144', '7156144', or a PMC URL -> 'PMC7156144'."""
    if not value:
        return ""
    match = _PMCID.search(clean_text(value).upper())
    return f"PMC{match.group(1)}" if match else ""


def _strip_doctype(xml_text: str) -> str:
    # ET does not fetch the external DTD, but removing the declaration keeps the
    # parser away from older entity edge cases.
    return re.sub(r"<!DOCTYPE[^>]*>", "", xml_text, count=1)


def _name(contrib: ET.Element) -> str:
    node = contrib.find("name")
    if node is None:
        return ""
    given = clean_text(node.findtext("given-names"))
    family = clean_text(node.findtext("surname"))
    return " ".join(filter(None, [given, family]))


def _emails(node: ET.Element) -> list[str]:
    out: list[str] = []
    for element in node.findall(".//email"):
        email = clean_text(element.text).lower()
        if email and extract_emails(email) and email not in out:
            out.append(email)
    return out


def extract_author_emails(xml_text: str) -> list[dict[str, str]]:
    """Structured {name, email, source} entries from one PMC JATS article."""
    try:
        root = ET.fromstring(_strip_doctype(xml_text))
    except ET.ParseError:
        return []

    corresp: dict[str, list[str]] = {}
    for node in root.iter("corresp"):
        if node.get("id"):
            corresp[node.get("id")] = _emails(node)

    aff_emails: dict[str, list[str]] = {}
    for node in root.iter("aff"):
        if node.get("id"):
            aff_emails[node.get("id")] = _emails(node)

    entries: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, email: str) -> None:
        key = (name_slug(name), email)
        if name and email and key not in seen:
            seen.add(key)
            entries.append({"name": name, "email": email, "source": "pmc"})

    contribs = [
        node for node in root.iter("contrib")
        if node.get("contrib-type") in (None, "author")
    ]
    for contrib in contribs:
        name = _name(contrib)
        if not name:
            continue
        for email in _emails(contrib):
            add(name, email)
        for ref in contrib.findall(".//xref"):
            rid = ref.get("rid") or ""
            for email in corresp.get(rid, []):
                add(name, email)
            for email in aff_emails.get(rid, []):
                if local_matches_name(email, name):
                    add(name, email)

    # Fallback for publishers that mark <contrib corresp="yes"> without an xref.
    flagged = [node for node in contribs if (node.get("corresp") or "").lower() == "yes"]
    fallback = [email for emails in corresp.values() for email in emails]
    if len(flagged) == 1 and len(fallback) == 1:
        add(_name(flagged[0]), fallback[0])

    return entries


async def lookup_doi(doi: str) -> tuple[str, list[str]]:
    """Europe PMC -> (PMCID, free PDF links) for this DOI.

    A work harvested from OpenAlex or Crossref often has an open PMC full text that
    the harvest record never mentioned, so this one cheap lookup is what puts it in
    front of the full-text parser. Keyless; the response is disk-cached.
    """
    doi = (doi or "").strip().lower()
    if not doi:
        return "", []
    params: dict[str, Any] = {
        "query": f'DOI:"{doi}"',
        "format": "json",
        "resultType": "core",
        "pageSize": 5,
    }
    if settings.ncbi_api_key:
        params["api_key"] = settings.ncbi_api_key
    try:
        payload, _ = await get_json(EPMC_SEARCH, params=params, retries=1)
    except (FetchError, ValueError):
        return "", []
    results = ((payload.get("resultList") or {}).get("result")) or []
    pmcid, pdfs = "", []
    for item in results:
        if not isinstance(item, dict):
            continue
        candidate = normalize_pmcid(item.get("pmcid"))
        if candidate and not pmcid:
            pmcid = candidate
        for link in ((item.get("fullTextUrlList") or {}).get("fullTextUrl")) or []:
            url = (link.get("url") or "").strip()
            if url.split("?")[0].lower().endswith(".pdf") and url not in pdfs:
                pdfs.append(url)
    return pmcid, pdfs


async def fetch_xml(pmcid: str) -> str:
    """Full JATS XML for a PMCID, or "" when PMC has no open full text."""
    oid = normalize_pmcid(pmcid)
    if not oid:
        return ""
    params: dict[str, Any] = {"db": "pmc", "id": oid.removeprefix("PMC"), "retmode": "xml"}
    if settings.ncbi_api_key:
        params["api_key"] = settings.ncbi_api_key
    try:
        body, _ = await fetch(BASE, params=params, as_text=True, retries=1)
    except FetchError as exc:
        if exc.status in (400, 404):
            return ""  # no open full text for this article, not a source outage
        raise
    return body if isinstance(body, str) else ""
