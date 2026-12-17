"""arXiv harvester. Respects the 1-request-per-3-seconds rule enforced in core.http."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from typing import Any

from ..config import settings
from ..core.affiliations import institution_name_from_affiliation
from ..core.http import FetchError, fetch
from ..core.names import arxiv_id_from, clean_text, clean_title, norm_doi
from .base import FetchResult, blank_author, blank_work

BASE = "http://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"

# arXiv taxonomy codes are not topics a person would want in a spreadsheet.
CATEGORY_LABELS = {
    "quant-ph": "Quantum Physics",
    "cond-mat.mtrl-sci": "Materials Science",
    "cond-mat.str-el": "Condensed Matter Physics",
    "cond-mat.soft": "Soft Condensed Matter",
    "cond-mat.mes-hall": "Condensed Matter Physics",
    "cond-mat.supr-con": "Superconductivity",
    "cs.LG": "Machine Learning",
    "cs.CV": "Computer Vision",
    "cs.AI": "Artificial Intelligence",
    "cs.CL": "Natural Language Processing",
    "cs.CR": "Computer Security",
    "cs.DC": "Distributed Computing",
    "cs.RO": "Robotics",
    "cs.NI": "Networking",
    "stat.ML": "Machine Learning",
    "math.OC": "Optimization",
    "math.NA": "Numerical Analysis",
    "physics.optics": "Optics",
    "physics.comp-ph": "Computational Physics",
    "physics.med-ph": "Medical Physics",
    "hep-th": "High Energy Physics",
    "hep-ph": "High Energy Physics",
    "hep-ex": "High Energy Physics",
    "astro-ph": "Astrophysics",
    "nucl-th": "Nuclear Physics",
    "q-bio.QM": "Quantitative Biology",
    "eess.IV": "Image Processing",
    "eess.SP": "Signal Processing",
    "econ.EM": "Econometrics",
}


def category_label(code: str) -> str:
    return CATEGORY_LABELS.get(code) or CATEGORY_LABELS.get(code.split(".")[0]) or ""


def build_query(topic: str, keywords: list[str]) -> str:
    terms = [f'all:"{topic}"'] if " " in topic.strip() else [f"all:{topic.strip()}"]
    if keywords:
        terms.append(" AND ".join(f"all:{word}" for word in keywords[:4]))
    return " OR ".join(terms)


def convert(entry: ET.Element) -> dict[str, Any] | None:
    title = clean_title(entry.findtext(f"{ATOM}title"))
    if not title:
        return None
    work = blank_work("arxiv")
    work["title"] = title
    work["abstract"] = clean_text(entry.findtext(f"{ATOM}summary"), limit=4000)
    published = entry.findtext(f"{ATOM}published") or ""
    work["date"] = published[:10]
    work["year"] = int(published[:4]) if published[:4].isdigit() else None
    identifier = entry.findtext(f"{ATOM}id") or ""
    work["arxiv_id"] = arxiv_id_from(identifier)
    work["url"] = identifier.replace("http://", "https://")
    work["doi"] = norm_doi(entry.findtext(f"{ARXIV}doi"))
    work["type"] = "preprint"
    journal_ref = clean_text(entry.findtext(f"{ARXIV}journal_ref"))
    work["venue"] = journal_ref or "arXiv"
    work["publisher"] = "arXiv"
    # The venue of an arXiv record is the preprint server itself; a journal_ref is the
    # published version and is linked separately, never used as the venue's name.
    work["venue_meta"] = {
        "name": "arXiv",
        "venue_type": "preprint",
        "url": "https://arxiv.org",
        "source": "arxiv",
        "journal_ref": journal_ref,
    }
    labels: list[str] = []
    for node in entry.findall(f"{ATOM}category"):
        label = category_label(node.get("term") or "")
        if label and label not in labels:
            labels.append(label)
    work["topics"] = labels[:4]
    work["primary_topic"] = labels[0] if labels else ""

    for position, node in enumerate(entry.findall(f"{ATOM}author")):
        name = clean_text(node.findtext(f"{ATOM}name"))
        if not name:
            continue
        author = blank_author(name)
        author["position"] = position
        affiliation = clean_text(node.findtext(f"{ARXIV}affiliation"))
        author["affiliation"] = affiliation
        if affiliation:  # arXiv rarely has institutional IDs, so the raw string is all we get
            author["institutions"] = [{
                "name": institution_name_from_affiliation(affiliation),
                "ror": "",
                "openalex_id": "",
                "country_code": "",
            }]
        work["authors"].append(author)
    return work


async def harvest(topic: str, *, year_from: int, year_to: int, limit: int, deep: bool = False) -> FetchResult:
    started = time.monotonic()
    result = FetchResult(source="arxiv")
    query = build_query(topic, [w for w in topic.split() if len(w) > 3])
    params = {
        "search_query": query,
        "start": 0,
        "max_results": min(limit, 200),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    try:
        body, cached = await fetch(BASE, params=params, as_text=True)
    except FetchError as exc:
        result.error = exc.detail if exc.status else str(exc)
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    result.requests = 1
    result.cached = int(cached)
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        result.error = f"arXiv returned unparseable XML: {exc}"
        result.ms = int((time.monotonic() - started) * 1000)
        return result

    for entry in root.findall(f"{ATOM}entry"):
        work = convert(entry)
        if work and (work.get("year") is None or year_from <= work["year"] <= year_to):
            result.works.append(work)

    result.ms = int((time.monotonic() - started) * 1000)
    return result
