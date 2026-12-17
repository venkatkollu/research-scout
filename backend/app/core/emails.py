"""Public author emails recovered from published affiliation metadata.

No scholarly API offers a clean author-email field, but corresponding authors usually
publish theirs inside the affiliation string ("... Beijing 100084 China. shyzhao@cqu.edu.cn").
We parse those, and we keep the attribution honest:

* an address counts for an author when the affiliation marks it as an electronic address
  ("Electronic address: x@y.edu"), or when its local part carries the author's surname;
* otherwise it is assigned only to the author flagged as corresponding, because PubMed and
  OpenAlex copy one group affiliation onto every author in that group.

Addresses are always public metadata, never guessed, and role mailboxes (editor@, info@,
noreply@) are dropped so the column stays worth reading.
"""

from __future__ import annotations

import re

from .names import name_slug

#: How much an address's provenance can be trusted, strongest first. Used when one
#: person has several candidate addresses (and by the cross-run email memory).
EMAIL_SOURCE_RANK = {"orcid": 4, "pmc": 4, "affiliation": 3, "arxiv": 3, "pdf": 3, "web": 2}

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")
_ELECTRONIC = re.compile(r"electronic\s+address|e-?mail\s*(address)?\s*:", re.I)

_ROLE_LOCAL = {
    "admin", "contact", "editor", "editors", "editorial", "help", "info", "mail", "noreply",
    "no-reply", "office", "press", "publisher", "sales", "secretary", "submit", "support",
    "webmaster", "journal", "journals", "subscriptions", "permissions", "reprints", "author",
}
_PLACEHOLDER_DOMAINS = {
    "example.com", "example.org", "example.net", "test.com", "domain.com", "email.com",
    "localhost", "yourdomain.com", "xxx.com", "aol.com",  # aol only appears as a placeholder here
}


def extract_emails(text: str | None) -> list[str]:
    """All plausible addresses in a block of affiliation text, in reading order."""
    if not text or "@" not in text:
        return []
    found: list[str] = []
    for match in _EMAIL.finditer(text):
        address = match.group(0).strip(".").lower()
        local, _, domain = address.partition("@")
        domain = domain.strip(".")
        if not local or not domain or domain.count(".") < 1:
            continue
        if local in _ROLE_LOCAL or domain in _PLACEHOLDER_DOMAINS:
            continue
        if ".." in address or domain.split(".")[-1].isdigit():
            continue
        if address not in found:
            found.append(address)
    return found


def local_matches_name(email: str, name: str) -> bool:
    """'shyzhao@cqu.edu.cn' belongs to 'Shuyan Zhao': the surname sits in the local part.

    Short surnames (Li, Wu, Xu) are common, so they only count together with the given
    name. That stops ``wei@`` from being handed to every Wei Li in the dataset.
    """
    local = email.partition("@")[0].replace(".", "").replace("_", "").replace("-", "")
    parts = name_slug(name).split()
    if not parts:
        return False
    if len(parts) == 1:
        return len(parts[0]) >= 3 and parts[0] in local
    family = parts[-1]
    if len(family) >= 3:
        return family in local
    given = parts[-2]
    return len(given) >= 2 and given in local and family in local


def email_for_author(author: dict, affiliations: list[str] | None = None) -> str:
    """The address this author published, or "" when the metadata doesn't say."""
    texts = list(dict.fromkeys([*(affiliations or []), *(author.get("affiliations") or [])]))
    if author.get("affiliation"):
        texts.append(author["affiliation"])
    candidates: list[tuple[bool, str]] = []
    for text in texts:
        for email in extract_emails(text):
            explicit = bool(_ELECTRONIC.search(text))
            named = local_matches_name(email, author.get("name") or "")
            if explicit or named:
                candidates.append((True, email))
            elif author.get("corresponding"):
                candidates.append((False, email))

    if not candidates:
        return ""
    confident = [email for strong, email in candidates if strong]
    return (confident or [email for _, email in candidates])[0]


def pick_email(candidates: list[tuple[str, int, int]]) -> str:
    """Choose the address a cluster publishes most: (email, papers, latest_year)."""
    if not candidates:
        return ""
    return max(candidates, key=lambda item: (item[1], item[2], -len(item[0])))[0]


def attach_author_emails(author: dict, affiliations: list[str] | None = None) -> None:
    if author.get("email"):
        return
    email = email_for_author(author, affiliations or author.get("affiliations"))
    if email:
        author["email"] = email
        author["email_source"] = author.get("email_source") or "affiliation"
