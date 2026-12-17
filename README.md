# Research Scout

Type a research topic, get a downloadable table of **researchers, their papers, institutions,
institutional country and published emails** — assembled from free scholarly APIs, with the
evidence for every field. Then turn a finished run into a **reviewed outreach campaign**:
draft invitations, approve them by hand, send over SMTP, track replies and bounces, and hand
real conversations to a person.

No API keys required for search. No paid services. Nothing scraped from Google Scholar.

![stack](https://img.shields.io/badge/backend-FastAPI%20%2B%20httpx-0b0d10) ![stack](https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite%20%2B%20Tailwind%204-0b0d10)

---

## Quickstart

```bash
cp .env.example .env          # optional: put your email in CONTACT_EMAIL
make install                  # uv sync + npm install
make dev                      # API on :8000, UI on :5173
```

Open <http://localhost:5173>.

Production-style single process:

```bash
make build                    # frontend -> frontend/dist
make api                      # http://localhost:8000 serves the built UI + API
```

Requires Python 3.12+ (`uv` manages the venv) and Node 20+.

---

## Desktop app (Linux AppImage · Windows installer)

The whole tool also ships as a native desktop application built in **Rust with
[Tauri v2](https://tauri.app)**: one window, no terminal, no Python install. The React UI
and the FastAPI backend are frozen inside it (PyInstaller), the shell picks a free
loopback port, starts the backend, and opens the UI it serves — closing the window (or
shutting the app down) stops the backend with it.

```bash
# Linux (this is what produces the AppImage)
desktop/build.sh          # frontend -> PyInstaller -> tauri build
#   desktop/src-tauri/target/release/bundle/appimage/Research Scout-*.AppImage

# Windows (run on a Windows machine)
desktop\build.ps1         # same pipeline, bundles .msi + NSIS .exe
```

Requirements: `rustup` (Rust 1.77+), Node 20+, `uv`. On Linux also the Tauri system
libraries — `libwebkit2gtk-4.1-dev build-essential libayatana-appindicator3-dev
librsvg2-dev libssl-dev patchelf` (Fedora: `webkit2gtk4.1-devel gcc-c++ openssl-devel
libappindicator-gtk3-devel librsvg2-devel patchelf`).

**CI:** `.github/workflows/desktop.yml` builds both artifacts on every `v*` tag (or by
*Run workflow*) — Linux produces the AppImage, Windows produces the `.msi` and the NSIS
`.exe`. `desktop/build.sh --debug` / `build.ps1 -Debug` compile without bundling, and
`tauri dev` (from `desktop/`) hot-reloads the shell against a previously built backend.

Packaged builds keep their data in a per-user folder, separate from the repo:

| Platform | Data (runs, exports, `data/local.json`) |
|---|---|
| Linux | `~/.local/share/research-scout/` (`$XDG_DATA_HOME` respected) |
| Windows | `%APPDATA%\ResearchScout\` |
| macOS | `~/Library/Application Support/ResearchScout/` |

`RESEARCH_SCOUT_HOME` overrides it anywhere, and a `.env` placed in that folder is read
by packaged builds (the repo `.env` is only used in development). The backend log for a
packaged run is `<data>/backend.log`.

Probe the free email sources without running the UI:

```bash
cd backend
env PYTHONPATH=. .venv/bin/python scripts/email_probe.py "perovskite stability" 40 full
```

Find the emails a finished run missed (re-runs every free pass on the stored works and writes
the new addresses back into the run and its CSV):

```bash
cd backend
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py            # latest run
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job <id> --country India --dry-run
env PYTHONPATH=. .venv/bin/python scripts/find_emails.py --job <id> --all   # no caps: every work
```

---

## What you get

Four CSVs per run, plus an on-screen table with a per-row evidence drawer and a Venues tab.

**`researchers.csv`** — one row per person: `full_name`, `name_variants`, `orcid`, `institution`,
`country`, `country_code`, `paper_count`, `citation_count`, `primary_topic`, `topics`, `papers`,
`co_author_count`, `country_source`, `country_confidence`, `identity_confidence`, `sources`, links,
`primary_venue`, `top_venues`, `n_journal`, `n_preprint`, `n_diamond_venue`, `diamond_share`,
`venues_evidence`, and more (36 columns).

**`papers.csv`** — one row per paper–author pair: DOI, arXiv ID, title, year, venue, publisher,
type, citations, topic, author position, `author_email`, institution, country, abstract excerpt, URL,
plus `venue_id`, `venue_type`, `is_diamond`, `apc_usd`, `venue_homepage_url`, `preprint_server`,
`published_version_doi`, `work_group_id`, `venue_oa_status` and `venue_provenance`.

**`venues.csv`** — one row per resolved venue: canonical name and aliases, type (journal /
conference / preprint / repository), ISSN-L and all ISSNs, publisher and society, OA status,
`is_diamond`, APC amount/currency/note, licence, homepage and submission URL with `url_source`,
`url_status`, `url_verified_at`, OpenAlex source ID, DOAJ ID, Wikidata QID, works/citation/h-index
metrics, papers and researchers in this run, and a provenance record for the identity and Diamond
verdict (35 columns).

**`leads.csv`** — the outreach list: one row per researcher with a **published** email, most cited
first, with name, address, `email_source`, institution, country, citation/paper counts and titles.
Generated on request from the run (`?view=leads`), so it also works for older runs.

**Diamond** means open access with no article processing charge. It is set only from evidence:
DOAJ `has_apc == false`, or OpenAlex `is_in_doaj && is_oa && apc_usd == 0`. A positive APC makes it
non-Diamond; anything else stays blank (never "no"). Venues merge only on a shared ISSN-L, ISSN,
OpenAlex source ID or DOAJ ID — fuzzy name matches are proposed and flagged, never silently merged.

**Emails** (`email_public`, `author_email`) come only from addresses authors already publish:
affiliation strings in OpenAlex/PubMed/Europe PMC/Crossref, the **ORCID public record** attached to
the author's iD (including an iD found on the author's OpenAlex record when the paper omits it),
**PMC full text** where the corresponding-author address is linked to that author, the **paper's
own arXiv PDF**, and the **paper's own open-access PDF** via Unpaywall's free OA-location index —
all when the address matches that author. `email_source` / `author_email_source` says which one
produced the address (`affiliation`, `orcid`, `pmc`, `arxiv`, `pdf`, `web`). An address is attributed to the author
whose surname it contains, to the author flagged as corresponding, when the record marks it as an
"electronic address", or when a given name is unique in the paper's author list; role mailboxes
(`editor@`, `noreply@`) are dropped. No email is ever guessed or pattern-generated.

Both are UTF-8 with BOM (Excel-safe) and guarded against CSV formula injection.

### The one rule that shapes the data

`country` is the country of the author's **institution** — never nationality. Every country value
carries the evidence that produced it:

| `country_source` | Meaning | Confidence |
|---|---|---|
| `openalex_institution` | OpenAlex/ROR institution with a `country_code` | 0.93 (0.81 if the author has moved) |
| `paper_affiliation` | Parsed from a free-text affiliation on a paper | 0.72 |
| *(blank)* | No affiliation evidence anywhere | 0 |

A blank cell is deliberate. A guessed country would be worse than no country.

---

## Search options

Every option is chosen before the run and is recorded in the run's coverage report.

| Option | Meaning |
|---|---|
| Topic, years, sources | The query itself; each source can be switched off |
| **Country** | Keep only works with at least one **author institution** in the selected countries, and then keep only the researchers and paper rows **whose own institution is in that country** — co-authors elsewhere are not leads. Pushed down to OpenAlex and applied to every source afterwards. A row with no institution record is dropped and counted as *no country evidence* — nothing is guessed |
| **Only published emails** | Drops researchers with no published address, so the run is outreach-ready. Addresses still come only from published metadata |
| **Types** | Articles, preprints, conference papers, reviews, book chapters. The bucket comes from the work's own type, refined by its venue: a conference venue typed "article" upstream still counts as a conference paper, and a known preprint server counts as a preprint |
| **Depth** | Quick / Standard / Exhaustive / Maximum: works requested per source (50 / 100 / 200 / 600) and OpenAlex pages (1 / 2 / 6 / 30). Exhaustive and Maximum also double the OpenAlex ceiling; Maximum assumes the work cap (8,000) when you do not pick a size, and gives the email passes a longer wall-clock budget. Measured on "perovskite solar cell stability" (2022–2026): Standard reached 1,210 distinct authors from OpenAlex, Maximum 14,298 |
| Works per source | Upper bound for the OpenAlex harvest; other sources are capped by the depth level |
| Min papers / author | Drops one-paper names from the researcher table |
| Venue enrichment | ISSN, APC and Diamond lookup plus one verified homepage per venue |

---

## How it works

```
topic
  │
  ├─ harvest (parallel, per-host rate limits)
  │    OpenAlex · Semantic Scholar · arXiv · Crossref · Europe PMC · PubMed · DOAJ · HAL
  │
  ├─ dedupe      DOI → arXiv ID → title+year → fuzzy (same year, same first-author surname)
  ├─ enrich      bulk OpenAlex DOI lookup: author IDs, ROR institutions, topics, venues
  ├─ filter      country + publication type (institution evidence only, works with no
  │                institution are dropped by a country filter, never assumed)
  ├─ resolve     cluster authors (ORCID > OpenAlex ID > name+institution > name-only)
  │              country = most recent evidenced institution country; a selected
  │              country now drops researchers whose own institution is elsewhere
  ├─ emails      published addresses only: affiliation · ORCID · PMC · arXiv · OA PDF
  ├─ venues      cluster by ISSN/OpenAlex source → OpenAlex + DOAJ metadata → Diamond rule
  │              → one homepage per venue, HEAD verified (403 = blocked, dead links kept
  │                and flagged; highest-evidence venues first, 150 per run)
  └─ export      researchers.csv · papers.csv · venues.csv · leads.csv · coverage.json
```

Everything is cached on disk by request hash, so re-running a topic costs zero API calls.
A failing source degrades the run; it never breaks it.

### Sources and the limits they impose

| Source | Used for | Limit respected |
|---|---|---|
| OpenAlex | works, authors, institutions, country codes | 8 req/s (10 allowed) |
| Semantic Scholar | extra coverage, abstracts | 1 req/s (needs free key, else shared pool) |
| arXiv | preprints | **1 request / 3 s**, single connection |
| Crossref | DOI/venue authority | 5 req/s + polite-pool `mailto` |
| Europe PMC | life sciences + affiliations | 8 req/s |
| PubMed | MEDLINE abstracts + per-author affiliations | 3 req/s keyless, 10 with `NCBI_API_KEY` |
| DOAJ | open-access journals, especially outside the US/EU core | 2 req/s, no key |
| HAL | French open archive: preprints, theses, conference papers | 2 req/s, no key |

All eight sources are free and need no account; only Semantic Scholar is painful without its
optional free key. HAL's search API exposes laboratories per record rather than per author, so
its authors arrive without institutions and their countries are resolved from other sources.

Google Scholar is intentionally **not** scraped: it has no API, its terms forbid it, and it blocks
aggressively. Anything Scholar-shaped comes from the sources above instead.

---

## Configuration

Copy `.env.example` to `.env`. All keys are optional:

| Key | Effect if set |
|---|---|
| `CONTACT_EMAIL` | Polite-pool access at Crossref/OpenAlex (please set this) |
| `OPENALEX_KEY` | 30 req/s instead of 10, and cursor paging past the 10,000th result (keyless Maximum runs still page via `page=` up to there) |
| `S2_API_KEY` | 1 req/s at Semantic Scholar instead of the throttled shared pool |
| `NCBI_API_KEY` | 10 req/s for PubMed-derived calls |
| `OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, `GROQ_API_KEY` | LLM writer for drafts if set (the UI's Settings screen can store a key instead) |
| `TAVILY_API_KEY`, `SERPER_API_KEY` | Reserved for web enrichment (M6) |

---

## Outreach: reviewed mail campaigns

Top nav: **Search · Dashboard · Outreach · Settings**. A finished run's results page has a
**Start outreach** button that opens the campaign form with that run preselected.

**Nothing leaves without your click.** The flow is always:

```
create campaign  →  Generate drafts  →  Review (edit / regenerate)  →  Approve  →  Send
   imports the       LLM if a key is       subject + body are          approval        SMTP,
   run's people      saved, template       editable per person;        covers the      daily cap,
   with a            otherwise             sent mail is immutable      exact text      delay
   published email
```

- **Drafts** are written from the researcher's evidenced fields only — never claims the paper
  was read, accepted or reviewed, always an invitation to *consider submitting*, and always
  ends with an opt-out line. No LLM key? The built-in template does the same job.
- **Review** tab: edit subject/body (save re-opens approval — approval covers the exact text
  you saw), approve one by one or all, regenerate any draft. Sent messages are immutable.
- **Send** refuses with a clear message until SMTP is configured, respects the campaign's
  daily cap and delay, threads `In-Reply-To`/`References`, and treats permanent bounces as
  hard stops.
- **Replies** are matched by threading headers → sender address → DSN body for bounces, on an
  automatic IMAP poll (read-only; the UID cursor only resets when the mailbox itself changes)
  or via **Check replies**. Auto-replies are counted separately and never as responses; a
  reply, opt-out or bounce cancels everything still queued for that person.
- **Follow-ups** at 3, 7 and 14 days after the last send, drafted for your approval, never
  sent to someone who replied or opted out.
- **Hand off**: detected replies are forwarded to the human address you set, quoting the
  thread and the campaign history, and the contact is marked handed over.
- **Dashboard** shows the funnel (imported → drafted → approved → sent → replied), response
  rate and a live activity feed; every campaign exports its contacts as CSV.

### Setting it up

Open **Settings** — everything is stored in `data/local.json` (mode 0600) on your machine,
never echoed back to the page (a blank password field means "keep what is stored"):

| Section | What to enter |
|---|---|
| Sender & journal | Who the invitation is from, the journal it invites submissions to, and the human address that receives replies |
| Sending — SMTP | Host/port/user/password (e.g. an app password), STARTTLS or SSL, **Test SMTP** optionally sends a test message |
| Receiving — IMAP | Same for the mailbox that receives replies; **Test IMAP** connects and lists the folder |
| AI writer | An OpenAI-compatible key (OpenRouter, Groq, NVIDIA, …) plus model/endpoint, with **Test writer**; blank falls back to the template |

Searches stay free and keyless: SMTP, IMAP and the writer key are the only secrets the tool
holds, and all three are yours.

---

## API

```
POST   /api/jobs                 {topic, year_from, year_to, max_works, min_papers, sources[],
                                  countries[] (ISO-2 or names), work_types[], depth (1-4),
                                  venue_enrich, email_only, deep (legacy alias for depth 3)}
GET    /api/countries            ISO-3166 country list for the picker
GET    /api/jobs                 recent runs
GET    /api/jobs/{id}            status, stage, stats
GET    /api/jobs/{id}/events     SSE stream of stage events
GET    /api/jobs/{id}/results    ?view=researchers|papers&q=&country=&min_papers=&confident_only=
GET    /api/jobs/{id}/coverage   per-source coverage, dedupe stats, country-source breakdown
GET    /api/jobs/{id}/export     ?view=researchers|papers|venues|leads → CSV
DELETE /api/jobs/{id}
GET    /api/providers            source health (?live=1 for a real probe)
GET    /api/cache, DELETE /api/cache

GET    /api/settings, PUT /api/settings        identity + SMTP/IMAP (passwords write-only)
POST   /api/settings/smtp/test (?send_to=) · POST /api/settings/imap/test
GET    /api/mail/status                        what is configured, hints only
GET|PUT /api/writers · DELETE /api/writers/{id} · POST /api/writers/test
GET    /api/dashboard                          funnel, response rate, recent activity
POST|GET /api/campaigns · GET|PATCH|DELETE /api/campaigns/{id}
GET    /api/campaigns/{id}/contacts (?status=&q=&sort=) · PATCH …/contacts/{contact_id}
POST   /api/campaigns/{id}/draft (kind, contact_ids, limit) · GET …/draft-status
POST   /api/campaigns/{id}/approve · POST …/send · GET …/send-status
POST   /api/campaigns/{id}/followups · POST …/poll · POST …/handoff
GET    /api/campaigns/{id}/activity · GET …/messages · PATCH …/messages/{id}
GET    /api/campaigns/{id}/export               campaign CSV
```

Runs are shareable: open the UI with `?job=<id>` to jump straight to a finished run.

---

## Layout

```
backend/
  app/
    agents/plan.py       deterministic query planning
    agents/campaign_copy.py  invitation + follow-up copy (LLM or template)
    tools/               one module per source (openalex, arxiv, crossref, s2, europepmc,
                         pubmed, doaj, hal)
    core/                http + rate limits + cache, dedupe, countries, affiliations, names,
                         emails, orcid, pmc, pdf, venues, workfilter (country/type filters),
                         mailer (SMTP/IMAP), local (data/local.json: prefs + keys)
    authors.py           identity clustering + country resolution
    campaigns.py         outreach store: contact/message state machines, follow-ups, stats
    campaigns_runner.py  draft/send/poll/handoff workers + 60s ticker
    pipeline.py          job stages, enrichment, export
    export.py            CSV contract
    main.py              FastAPI + SSE
  tests/                 unit tests for the parts that silently corrupt data
  scripts/outreach.py    journal-invitation drafts (.eml + CSV) from a finished run,
                         opt-in SMTP send
  scripts/find_emails.py re-run every free email pass on a finished run and write the
                         new addresses back into it
frontend/
  src/components/        SearchForm, RunView, ResultsView, EvidenceDrawer, CoveragePanel,
                         DashboardView, CampaignsView, CampaignDetail, SettingsView
```

```bash
make test     # unit tests: dedupe, country parsing, clustering, emails, CSV safety,
              # campaign/contact/message state machines, credential handling
```

For an agent-facing map with the module dependency graph and a work log, see
[`AGENTS.md`](AGENTS.md).

---

## Status

Done: eight live sources, dedupe, author clustering, OpenAlex identity enrichment, country
resolution with provenance, CSV export, saved runs, SSE progress, coverage report, sortable/paginated
tables with confidence dots, an evidence drawer — plus reviewed outreach campaigns (draft →
review → approve → send, IMAP reply/bounce detection, scheduled follow-ups, reply hand-off to
a human, dashboard) configured entirely from the Settings screen.

Not yet built (see `PLAN.md`): batched free-LLM query expansion and disambiguation, ORCID
employment lookup, web enrichment for homepages/positions, saved monitors, Postgres/multi-user.

## Attribution

Metadata from [OpenAlex](https://openalex.org) (CC0), [Crossref](https://www.crossref.org),
[Semantic Scholar](https://www.semanticscholar.org), [Europe PMC](https://europepmc.org),
[PubMed](https://pubmed.ncbi.nlm.nih.gov), [DOAJ](https://doaj.org), [HAL](https://hal.science)
and [arXiv](https://arxiv.org) — *thank you to arXiv for use of its open access interoperability*.
Country data derives from institution records via [ROR](https://ror.org).
