# Free email discovery — source notes

Goal: recover a researcher's **published professional email** without paid APIs, scraping,
or guessing. Every address must be traceable to a public record and to the person it
belongs to.

## Sources

| Source | API | Key | Rate | Attribution evidence | Observed contribution |
| --- | --- | --- | --- | --- | --- |
| Affiliation strings | OpenAlex, Crossref, PubMed, Europe PMC, DOAJ | none | existing harvest limits | Surname in the local part, `Electronic address:`, or corresponding-author flag | Baseline; strongest in MEDLINE/PMC records |
| **ORCID public record** | `https://pub.orcid.org/v3.0/{id}/person` | none | 24 req/s (we use 6/s) | The paper carries the ORCID iD; the researcher self-published the address on that record. When the paper omits the iD, the author's OpenAlex author record supplies it first | 44 author records / 38 unique researchers in the probe |
| **PMC full text** | NCBI E-utilities `efetch.fcgi?db=pmc&id={pmcid}` | none | 3 req/s shared with PubMed | `<corresp>` address linked to a `<contrib>` by `xref rid` | 37 author records / 35 unique researchers in the probe |
| **arXiv PDFs** | `https://arxiv.org/pdf/{id}` | none | 1 req/s | Surname in the local part, or a unique given-name match; address must appear in the paper's own text | 36 author records in the "federated learning" probe |
| **Open-access PDF** | OpenAlex `best_oa_location` + `locations` (all `pdf_url` copies), Europe PMC full-text links, then Unpaywall `https://api.unpaywall.org/v2/{doi}` | none (contact email) | 100k calls/day (Unpaywall) | Same rules as arXiv: the address must be printed in the paper's own PDF and carry the author's name. Every known copy is tried; a publisher 403 does not end the search | pdf 14 of 251 addresses on the 2026-12-12 "perovskite" run; 2 of 12 top-cited works in the spot check |
| **Europe PMC DOI → PMCID** | `https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=DOI:"…"` | none | shared with the Europe PMC harvester (8/s) | Not an address source: it tells the PMC pass which works have an open full text the harvest record never mentioned, and reports their free PDF links | pmcid 1–2 per 120-work sweep |
| Optional web search | Tavily / Serper | required | vendor | Surname in the local part, same conservative rules | 0 without keys; opt-in only |

### Measured and rejected (2026-12-12)

- **Wikidata `P968` (email address)** joined on `P496` (ORCID): only **2,515 people
  worldwide** carry both, so the expected yield on any real run is ~0. Not wired in.
- **bioRxiv / medRxiv full-text PDFs**: Cloudflare answers 403 to every request from
  this client (both `www.biorxiv.org` and `www.medrxiv.org`); nothing readable.
- **Europe PMC `fullTextXML`**: still hangs from this host; the PMCID search plus the
  NCBI `efetch` JATS already covers the same articles.

### Why ORCID is the best free win

- Keyless public API, JSON, one request per iD.
- The iD is already present on 40–60% of author records from OpenAlex/Crossref/PubMed.
- The address is self-asserted by the researcher, so no surname heuristic is needed.
- We still sanity-check the profile name and drop role mailboxes.

### Why PMC full text is the second win

- PubMed/Europe PMC records carry a PMCID; NCBI returns the JATS XML in ~1.5 s.
- Corresponding-author emails sit in `<author-notes><corresp>` and are linked to a
  specific `<contrib>`. That link is the attribution — a group address is never copied
  onto every author.
- If PMC is down, the agent stops after three consecutive failures instead of waiting on
  every work.

### Why arXiv PDFs are the third win

- arXiv is already one of the harvesters, so every preprint arrives with an `arxiv_id`.
- Many preprints put the corresponding author's address on the title page; `pypdf` extracts
  the text in one request and the address is cached per arXiv id.
- Attribution is conservative: the local part must contain the author's surname, or the
  given name must be unique in that paper's author list. A shared group address is never
  copied onto every author.
- PDFs are larger than JSON, so the agent caps the pass (`EMAIL_ARXIV_LIMIT`, default 30)
  and stops early after repeated failures.

### Why the open-access PDF is the broadest free win

- Unpaywall is free, keyless (a contact email only) and reports, per DOI, every free copy a
  publisher or repository hosts. `best_oa_location.url_for_pdf` is usually a direct file.
- The PDF is the paper's own text — the same evidence arXiv PDFs already provide — so the
  attribution rules do not change.
- It covers journal articles, not just preprints, and often finds the corresponding author's
  address even when the indexed affiliation strings omit it.
- PDFs are heavy, so the pass is capped (`EMAIL_PDF_LIMIT`, default 150 works, most cited first),
  runs at concurrency 4, skips files over 25 MB (`EMAIL_PDF_MAX_BYTES`), gives each download at
  most 12s (`EMAIL_PDF_TIMEOUT`), stops after four failures, and caches the extracted addresses
  per DOI.
- An arXiv DOI (`10.48550/arxiv.*`) *is* the preprint iD. Dedupe derives `arxiv_id` from it, so
  papers harvested with only the DOI still reach the arXiv pass. Without that, most ML papers
  were invisible to the richest free source.

### Finding emails for a finished run

`backend/scripts/find_emails.py` rebuilds the run's works from its stored paper rows, asks
OpenAlex for the PMCID / arXiv iD / ORCID of each DOI, runs every free pass above, and writes the
new addresses back into the job artifact and its CSVs. It is the tool to use when an existing run
has fewer addresses than you need — no re-harvest, no UI click-through.

```bash
cd backend
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job <id> --dry-run
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job <id> --country India --limit 200
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job <id> --deep   # double every cap
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job <id> --all    # no caps at all
```

It never overwrites a stronger source with a weaker one (ORCID/PMC > affiliation/arXiv/PDF >
web) and refuses to attach an address when two researchers share a name and the institution
cannot tell them apart.

### Sources deliberately rejected

| Source | Why not |
| --- | --- |
| Google Scholar, ResearchGate, publisher HTML landing pages | Scraping; against the project rule and fragile |
| Guessing `first.last@domain` | Invents addresses; violates the core rule |
| HAL `authEmailDomain_s` | Domain only, not an address — using it would be a guess |
| HAL `authEmail_s` / DOAJ author `email` | Field exists in the API but is empty in practice (checked live on 2026-12-08 across several hundred records); kept out rather than pretending |
| GitHub profiles | Name matching is unreliable and rate limits are tight |
| OpenReview `/profiles` | The profile email is the login address and the endpoint sits behind a bot challenge; unusable keyless |
| arXiv HTML full text (`arxiv.org/html/<id>`) | Serves the compiled LaTeX, which prints no author addresses |
| bioRxiv JATS full text | Cloudflare challenge on `biorxiv.org`; Europe PMC `fullTextXML` hangs from this host |

## Live probes (2026-11-27)

Command:

```bash
cd backend
env PYTHONPATH=. .venv/bin/python scripts/email_probe.py "perovskite stability" 40 full
```

Sample: 3 sources × 40 records, 119 unique works, 37 PMCIDs, 552 distinct ORCIDs.

| Stage | Author records with email | Unique researchers with email |
| --- | --- | --- |
| Affiliation parsing only | 69 | 61 / 928 (6.6%) |
| + ORCID (300 iDs) | 113 | 99 / 928 (10.7%) |
| + PMC (80 works) | 150 | 134 / 928 (14.4%) |

Enrichment added 44 ORCID addresses and 37 PMC addresses in ~35 s (many responses cached).
A second run is faster because `core/http.py` caches both APIs for 7 days.

Second probe including arXiv (`"federated learning"`, 4 sources × 40 records):

Sample: 158 unique works, 62 PMCIDs, 664 distinct ORCIDs.

| Stage | Author records with email | Researcher provenance |
| --- | --- | --- |
| Affiliation parsing only | 63 | `affiliation` 62 |
| + ORCID (300 iDs) | +40 | `orcid` 39 |
| + PMC (80 works) | +64 | `pmc` 64 |
| + arXiv (30 PDFs) | +36 | `arxiv` 36 |

Result: 1918 researchers, **201 with email (10.5%)**, in 3 s once the HTTP cache was warm.
arXiv added 36 author records and is the cheapest source to run when the work already has an
`arxiv_id`; PDF extraction is cached per id.

## Live check (2026-12-08, after the arXiv-ID fix)

The same stored run, all 717 works, `scripts/find_emails.py --dry-run`:

| Pass | New addresses |
| --- | --- |
| ORCID (incl. iDs from OpenAlex author records) | 104 |
| arXiv PDF | 42 |
| Open-access PDF (Unpaywall) | 10 |
| PMC full text | 8 |
| **Total** | **161 researchers, 164 paper rows in 163 s; 196 → 357 with an email (+82%)** |

The arXiv pass was previously blind to 90 of those works because only the arXiv DOI was
stored. ORCID's keyless `doi-self:` search returns every ORCID that claims a DOI, which is
good for identity coverage, but the public email on those records is empty in practice.

## Live check (2026-12-08, before the arXiv-ID fix)

`scripts/find_emails.py` on a stored 8308-researcher run (60 most-cited works, dry run):

| Pass | New addresses |
| --- | --- |
| ORCID (incl. iDs from OpenAlex author records) | 14 |
| PMC full text | 2 |
| Open-access PDF (Unpaywall) | 1 |
| **Total** | **16 researchers, 17 paper rows** |

A fresh 3-source pipeline run ("perovskite solar cells", 603 researchers) reached
**95 with an email (15.8%)**: affiliation 32, ORCID 37, PMC 26. Coverage depends heavily on the
field: biomedical topics gain much more from ORCID/PMC than arXiv-heavy CS topics.

## Attribution rules (do not weaken)

1. ORCID: the iD on the paper and the iD on the profile must match. Reject a profile whose
   name shares no token with the author name.
2. PMC: only assign a `<corresp>` email to the `<contrib>` that references it.
3. arXiv and open-access PDFs: only assign an address found in the paper's own PDF text when
   the local part contains the author's surname, or when the given name is unique in that
   author list. The address must be printed in that PDF; a landing page is never parsed.
4. Affiliation strings: assign when the local part contains the surname, when the text says
   `Electronic address:`, or when the author is flagged corresponding.
5. Always drop role mailboxes (`editor@`, `info@`, `noreply@`, …) and placeholder domains.
6. Never synthesize an address from a name and a domain.

## Adding a new free source

1. Create `backend/app/core/<source>.py` with a pure parser and an async fetcher.
2. Reuse `core.http.fetch` for rate limits, retries and the disk cache.
3. Return `{name, email, source}` entries and set `author["email_source"]`.
4. Add the host to `HOST_RATES` in `core/http.py`.
5. Wire it into `agents/email_enrich.py`; bound it with the pass wall-clock budget
   (`email_pass_budget_seconds`) rather than a fixed count, and file any address it
   finds through `remember_found_emails` so later runs reuse it.
6. Add a parser test with a real-shaped fixture and a live probe run.
7. Update this file, `AGENTS.md`, and the CSV column docs if provenance changes.

## Privacy and ethics

- Only **published professional** addresses are collected: affiliation metadata, ORCID
  public records, and open-access full text.
- No scraping of protected pages, no purchased data, no pattern generation.
- `email_source` makes every address auditable; a blank is better than a wrong address.
- Respect rate limits and identify the client with `CONTACT_EMAIL` in the User-Agent.
