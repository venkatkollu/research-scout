---
name: email-harvesting
description: Work on the free email discovery pipeline in this Research Tool — ORCID public records, PMC full text, arXiv PDFs, affiliation-string parsing, attribution rules, provenance columns, and low-yield debugging. Use when changing email harvesters, adding a free email source, fixing wrong or missing email_public values, or explaining where an address came from.
---

# Email harvesting (Research Tool)

Free, keyless email discovery for researchers. The pipeline is **conservative**: it only
collects addresses that are already published, and it records where each one came from.

## What "working" means

- `researchers.csv` has `email_public` + `email_source`.
- `papers.csv` has `author_email` + `author_email_source`.
- Sources: affiliation strings, ORCID public profiles, PMC full text, arXiv PDFs, optional web search.
- No paid API is required. `TAVILY_API_KEY` / `SERPER_API_KEY` are optional bonuses.
- A blank email is correct when no public address exists.

## Key files

| File | Role |
| --- | --- |
| `backend/app/core/emails.py` | Parse affiliation strings, role-mailbox filter, `email_for_author`, `attach_author_emails` |
| `backend/app/core/orcid.py` | ORCID public API lookup, name sanity check, primary/verified selection |
| `backend/app/core/pmc.py` | NCBI PMC `efetch` JATS parser, `<corresp>` → `<contrib>` mapping |
| `backend/app/core/pdf.py` | arXiv PDF download, `pypdf` text extraction, cached emails, surname/unique-given-name attribution |
| `backend/app/agents/email_enrich.py` | Orchestrates ORCID + PMC + arXiv + optional web search, sets `email_source` |
| `backend/app/agents/email_search.py` | Optional Tavily/Serper name search (only with keys) |
| `backend/app/core/http.py` | Per-host token buckets, retries, 7-day disk cache |
| `backend/app/authors.py` | Clusters emails, ranks provenance, builds researcher/paper rows |
| `backend/app/pipeline.py` | Wires enrichment into the job after OpenAlex identity enrichment |
| `backend/app/export.py` | CSV column contract (`email_source`, `author_email_source`) |
| `backend/scripts/email_probe.py` | Live yield probe by source |
| `docs/EMAIL_SOURCES.md` | Research notes, observed yields, rejected sources |

## Commands

```bash
cd backend
env PYTHONPATH=. .venv/bin/python -m pytest tests -q

# Quick live probe (100 ORCID iDs, 30 PMC works, 10 arXiv PDFs)
env PYTHONPATH=. .venv/bin/python scripts/email_probe.py "perovskite stability" 40

# Full limits (300 ORCID iDs, 80 PMC works, 30 arXiv PDFs)
env PYTHONPATH=. .venv/bin/python scripts/email_probe.py "perovskite stability" 40 full

cd ../frontend && npm run build
```

## Attribution rules (do not weaken)

1. **ORCID** — the iD on the paper and the iD on the profile are the same person. Reject a
   profile whose name shares no token with the author name.
2. **PMC** — assign a `<corresp>` email only to the `<contrib>` whose `xref rid` points at
   that `<corresp>`. Never copy a group address onto every author.
3. **arXiv** — assign only an address found in the paper's own PDF text when the local part
   contains the author's surname, or when the given name is unique in that author list.
4. **Affiliation** — assign when the local part contains the surname, when the text says
   `Electronic address:`, or when the author is flagged corresponding.
5. **Always** drop role mailboxes (`editor@`, `info@`, `noreply@`, …) and placeholder domains.
6. **Never** synthesize `first.last@domain` or use an email domain to invent an address.

## Adding a free source

1. Add `backend/app/core/<source>.py` with a pure parser and an async fetcher.
2. Reuse `core.http.fetch` (rate limit + cache + retries). Add the host to `HOST_RATES`.
3. Return `{name, email, source}` entries and set `author["email_source"]`.
4. Wire it into `agents/email_enrich.py`; bound it with a setting in `config.py`.
5. Add a fixture-shaped parser test in `tests/test_email_sources.py`.
6. Run the probe and record the yield in `docs/EMAIL_SOURCES.md`.
7. Update `AGENTS.md` if the CSV contract changes.

## Debugging low yield

- `email_probe.py` prints `before enrichment`, per-source gains, and unique-researcher yield.
- No ORCIDs? Check the source harvesters capture `author["orcid"]`; OpenAlex `ids`/authorships
  and PubMed `Identifier Source="ORCID"` are the main paths.
- No PMCIDs? Check `blank_work["pmcid"]`, Europe PMC `raw["pmcid"]`, PubMed `ArticleId IdType="pmc"`,
  OpenAlex `ids.pmcid`, and dedupe `_merge_into`.
- All ORCID lookups return 404/HTML? ORCID may be rate-limiting or blocked; check the
  `Accept: application/json` header and the 6 req/s bucket.
- PMC failures? The agent stops after 3 consecutive failures. Check NCBI E-utilities status
  and the 3 req/s bucket shared with PubMed.
- No arXiv emails? Confirm the work carries `arxiv_id`; PDF downloads use `arxiv.org` at 1 req/s.
  A PDF that yields no addresses is cached as empty, so clear the cache (`DELETE /api/cache`)
  after a parser fix. `pypdf` must be installed (`uv sync`); font warnings are suppressed to ERROR.
- Emails exist but the row is blank? Check dedupe `_backfill_emails`, cluster `email_sources`,
  and the `pick_email` tie-break.
- Old jobs show no source? Artifacts are cached JSON; re-run the job to regenerate.

## Privacy

Published professional addresses only. No scraping, no guessing, no purchased data.
`email_source` is the audit trail; keep it accurate.
