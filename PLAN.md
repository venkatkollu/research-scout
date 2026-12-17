# Research Scout — Build Plan

**A topic-in, researchers-out research discovery tool. Free APIs only.**

Status: planning document · Version 1.0 · Nov 2026
Owner: you · Builder: Buffy

> **Implementation status (Nov 2026):** the deterministic core of M0–M4 is built and running —
> five live sources, dedupe, author clusters, OpenAlex identity enrichment, country resolution
> with provenance, both CSV views, SSE progress and the results UI. See `README.md` for how to run
> it and what is still pending (M5 LLM layer, M6 web enrichment, ORCID employment lookup).

---

## 0. Executive summary

Research Scout takes a topic — "CRISPR delivery in solid tumors", "federated learning for
medical imaging", "perovskite stability" — and produces a clean, downloadable dataset of
**researchers, their papers, their topics, and their institutional country**, with links and
provenance for every field.

The whole thing runs on free infrastructure:

| Layer | Choice | Cost |
|---|---|---|
| Scholarly metadata | OpenAlex + Semantic Scholar + arXiv + Crossref + Europe PMC + PubMed + DOAJ + HAL | $0 |
| Author identity | ORCID public API + ROR institution IDs | $0 |
| Web search (optional) | Tavily / Exa / Brave / self-hosted SearXNG fallback | $0 on free tiers |
| LLM reasoning | OpenRouter `:free` → NVIDIA NIM → Groq → Gemini → local Ollama | $0 |
| Backend | Python 3.11 + FastAPI + SQLite | $0 |
| Frontend | Next.js + Tailwind + shadcn/ui | $0 |

**The one promise this tool will not make:** it does not report a researcher's *nationality*.
It reports the **country of their institutional affiliation**, with the source and a confidence
score. Those are different things. Any tool that silently conflates them is producing fiction.
This design keeps them separate and always auditable — that is what makes it look professional
rather than like a scraper demo.

---

## 1. Product definition

### 1.1 User story

> As a researcher / analyst / student, I type a topic, optionally set a year range and a result
> cap, and press **Run**. In 30–90 seconds I get a table of the people working on that topic:
> name, current institution, country, their most relevant papers, their topics, citation counts,
> and links. I can filter, inspect why each row exists, and download CSV.

### 1.2 Inputs (the form)

- **Topic** (required, free text)
- Optional: year range (default 2019–now), max works (default 200, cap 1,000)
- Optional: source toggles (OpenAlex, Semantic Scholar, arXiv, Crossref, PubMed, web)
- Optional: country filter (applied after enrichment), min papers per author (default 1)
- Optional: "deep mode" — allow more LLM calls for author disambiguation and web enrichment

### 1.3 Outputs

1. `researchers.csv` — one row per researcher (the main deliverable)
2. `papers.csv` — one row per paper–author pair (for pivoting/analysis)
3. `coverage.json` — per-source hit counts, errors, cache hits, % country resolved
4. On-screen table with the same data, plus a per-row evidence drawer

### 1.4 Success criteria (v1)

| Criterion | Target |
|---|---|
| A 200-work run completes without manual intervention | 100% of runs |
| Duplicate papers after merging | < 3% |
| Rows with country resolved | ≥ 70% of authors in OpenAlex-covered fields |
| Fields that are guessed have a confidence < 1.0 and a `*_source` label | 100% |
| CSV opens cleanly in Excel with correct accents/Unicode | yes (UTF-8 BOM) |
| Run cost | $0 |
| Runtime for 200 works | < 90 s |

### 1.5 Non-goals (explicitly out of scope for v1)

- Scraping Google Scholar HTML (violates ToS, gets IP-blocked, breaks weekly)
- Downloading paywalled PDFs
- Harvesting personal emails that are not already public
- Claiming nationality, ethnicity, gender, or seniority
- Real-time monitoring / alerts
- Multi-tenant auth and billing

---

## 2. Reality check: which "sources" actually work for free

This is the part most plans get wrong. "Search Google Scholar" is not an API. Here is what is
actually available, verified against current docs:

| Source | Free? | What it gives us | Country data | Limits we must respect |
|---|---|---|---|---|
| **OpenAlex** | Yes, CC0 | ~324M works, authors, institutions, topics, citations, OA links | **Best in class**: `authorships.institutions.country_code`, `last_known_institutions` | 10 req/s keyless, 30 req/s with free key; free key = $1/day budget |
| **Semantic Scholar** | Yes | 200M+ papers, abstracts, TLDRs, citation graph, author profiles | Weak / inconsistent affiliations | 1 req/s with free key; anonymous pool is shared and throttled |
| **arXiv** | Yes, metadata CC0 | Preprints, authors, categories, versions | **None** (affiliations rarely in metadata) | **1 request / 3 s, one connection**, ≤30k results/query; must credit arXiv |
| **Crossref** | Yes | Authoritative DOI metadata, publisher, venue, ORCID links, funders | Partial (affiliation strings, often messy) | 5 req/s public, 10 req/s with `mailto` polite pool |
| **Europe PMC** | Yes | Biomedical + life sciences, MeSH terms, affiliations | Good for medicine | 10 req/s |
| **PubMed** | Yes | MEDLINE records, abstracts, per-author affiliations + ORCID | Good | 3 req/s keyless; 10 req/s with free `NCBI_API_KEY` |
| **DOAJ** | Yes | Open-access journals, strong outside the US/EU core | Via author affiliation strings | 2 req/s, no key |
| **HAL** | Yes | French open archive: preprints, theses, conference papers | Record-level labs only, no per-author affiliation | 2 req/s, no key |
| **ORCID** | Yes for public data | Researcher identity, employment history, country, works | **Excellent**: ISO-3166 country per employment | ~24 req/s; public API is **non-commercial use** only |
| **ROR** | Yes | Canonical institution names, country, type | **Excellent** (institution → country) | Generous; cache it |
| **Google Scholar** | **No API** | — | — | Scraping is against ToS. Use a SERP provider's free tier (Serper 2,500 one-time queries) as a *best-effort optional* source, clearly marked |
| Tavily / Exa / Brave | Free tiers | General web search for lab pages, profiles, recent moves | Via page text + LLM extraction | Tavily 1,000 credits/mo, Exa $10/mo, Brave $5/mo (card required) |
| SearXNG | Self-hosted | Meta-search fallback, no key | Same as above | Your own instance's limits |

**Design consequence:** country comes from *institutions*, not from papers. A paper's author list
gives us an institution; ROR/OpenAlex gives that institution a country. That chain is
deterministic, free, and defensible. Everything else (web pages, LLM inference) is a fallback
that must be labeled.

---

## 3. Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│  Next.js frontend (localhost:3000)                                   │
│  Search form → live run timeline → results table → evidence drawer    │
│  → CSV / XLSX / JSON download                                        │
└───────────────────────────┬──────────────────────────────────────────┘
                            │ REST + SSE (progress stream)
┌───────────────────────────▼──────────────────────────────────────────┐
│  FastAPI backend (localhost:8000)                                    │
│                                                                      │
│  ┌────────────────── Orchestrator (job state machine) ─────────────┐ │
│  │                                                                  │ │
│  │  1 QueryPlanner      → keywords, synonyms, arXiv cats, OA topics │ │
│  │  2 Harvesters (fan-out, async, per-source rate limiters)         │ │
│  │       OpenAlex │ S2 │ arXiv │ Crossref │ EuropePMC │ Serper?     │ │
│  │  3 Normalizer        → canonical Work / Author / Institution     │ │
│  │  4 Deduper           → DOI → arXiv ID → title+year fuzzy        │ │
│  │  5 Enricher          → OpenAlex bulk DOI → ROR → ORCID           │ │
│  │  6 AuthorResolver    → cluster identities, score confidence      │ │
│  │  7 CountryResolver   → precedence chain + source + confidence    │ │
│  │  8 TopicTagger       → OpenAlex topics + LLM keywords            │ │
│  │  9 WebAgent (opt.)   → homepage / profile / recent affiliation   │ │
│  │ 10 Exporter          → CSV (2 views), XLSX, JSON + coverage      │ │
│  └──────────────────────────────────────────────────────────────────┘ │
│                                                                      │
│  Shared: SQLite job/record store · disk cache · quota ledger ·       │
│          LLM router with fallback chain · typed tool registry        │
└──────────────────────────────────────────────────────────────────────┘
```

### 3.1 Why this shape

- **Deterministic core, LLM at the edges.** Fetching and merging is code. LLMs only do judgement
  calls (query expansion, ambiguous identity, messy affiliation parsing, summaries). This keeps
  quality stable and LLM usage at ~3–6 calls per run instead of one per paper.
- **Everything cached on disk, keyed by request hash.** Re-running a topic is instant and costs
  zero quota. This is the single biggest quality-of-life feature on free tiers.
- **One job = one immutable run record.** Resumable: if OpenAlex times out, retry only that stage.
- **Provenance on every field.** Each value knows where it came from. The UI shows it.

### 3.2 Job state machine

```
queued → planning → harvesting → deduping → enriching
       → resolving_authors → resolving_countries → tagging
       → (web_enriching) → exporting → done
                                     ↘ partial (some sources failed)
                                     ↘ failed (all sources failed)
```

Each transition writes an event row; the frontend subscribes to `/events` via SSE and renders
the timeline. No polling loops in the UI.

---

## 4. The agent / tool system

The user asked for "agents, tools, skills". Implemented as a **typed tool registry + specialist
agents on a shared blackboard**, not as a free-roaming chatbot. That is what makes agentic systems
reliable.

### 4.1 Tools (each is a Python function with a Pydantic I/O contract)

| Tool | Signature (conceptually) | Notes |
|---|---|---|
| `search_openalex` | `(query, year_from, year_to, limit) → Work[]` | cursor paging, `select=` fields, filter |
| `search_semantic_scholar` | `(query, limit) → Work[]` | `fields=` to keep payloads small |
| `search_arxiv` | `(query, category, limit) → Work[]` | 3 s spacer, Atom XML parse |
| `search_crossref` | `(query, year, limit) → Work[]` | `mailto` polite pool |
| `search_pubmed` | `(query, limit) → Work[]` | E-utilities, esearch+efetch |
| `lookup_works_by_doi` | `(dois[]) → Work[]` | OpenAlex bulk, 50/batch |
| `get_author` | `(openalex_id \| orcid \| s2_id) → Author` | merges sources |
| `get_institution` | `(ror_id \| name) → Institution` | name → country |
| `get_orcid_record` | `(orcid) → Employments[]` | country, role, dates |
| `web_search` | `(query, n) → Result[]` | Tavily → Exa → Brave → SearXNG |
| `read_page` | `(url) → text` | trafilatura/Jina Reader, capped |
| `llm_json` | `(prompt, schema, tier) → dict` | router with fallback + repair |
| `export_csv` | `(rows, view) → path` | authors / papers views |

Every tool: timeout, retry with exponential backoff, per-host token bucket, response cache,
and a structured error object. Failures degrade the run; they never crash it.

### 4.2 Agents

| Agent | Input | Output | LLM? |
|---|---|---|---|
| **QueryPlanner** | topic string | 3–8 search strings, synonyms, arXiv categories, OpenAlex topic IDs, 5–10 canonical keywords | 1 call |
| **Harvester** | plan | raw `Work[]` per source | no |
| **Normalizer** | raw | canonical records | no |
| **Deduper** | works | merged works + merge log | no |
| **AuthorResolver** | authors across works | identity clusters + confidence | 1 call per 25 ambiguous names |
| **CountryResolver** | author + affiliations | country, country_code, source, confidence | only when strings are unparseable |
| **TopicTagger** | titles+abstracts | topic list, primary topic | optional (OpenAlex topics free) |
| **WebEnricher** | top N authors | homepage, position, recent affiliation | 1 batched call per 10 results |
| **Exporter** | final graph | CSV/XLSX/JSON + coverage report | 1 summary call (optional) |

`QueryPlanner` output is cached by normalized topic, so popular topics never re-spend quota.

### 4.3 Skills (reusable procedural modules)

- `rate_limit_guard` — token bucket per host, reads limits from config
- `quota_ledger` — counts LLM/web calls per provider per day, persisted in SQLite
- `json_repair` — strips markdown fences, fixes trailing commas, retries once with a stricter prompt
- `name_normalizer` — Unicode fold, initials expansion, particle handling ("van der Waals")
- `affiliation_parser` — "Dept. of X, Univ. of Y, City, Country" → structured parts
- `csv_safety` — UTF-8 BOM, formula-injection guard (`=`, `+`, `-`, `@` prefixed cells)
- `provenance` — decorator that attaches `{value, source, confidence, fetched_at}`

---

## 5. Data model and the CSV contract

### 5.1 Entities

```
Job(id, topic, params_json, status, created_at, finished_at, stats_json)
Work(id, doi, arxiv_id, title, normalized_title, year, venue, type, is_oa,
     citation_count, abstract, source_ids_json, fetched_at)
WorkAuthor(work_id, author_key, position, is_corresponding, raw_affiliation,
           institution_id, country_code_at_pub)
Author(id, display_name, name_variants, orcid, openalex_id, s2_id,
       institution_id, department, position, country_code, city,
       country_source, country_confidence, homepage, scholar_url,
       email_public, paper_count, first_year, last_year, citations,
       topics_json, confidence, last_updated)
Institution(id, ror_id, name, country_code, city, type, homepage)
SourceHit(job_id, source, query, count, status, error, latency_ms)
LLMCall(id, provider, model, purpose, tokens_in, tokens_out, ok, created_at)
```

### 5.2 `researchers.csv` — exact columns

| # | Column | Example | Source of truth |
|---|---|---|---|
| 1 | `researcher_id` | `A5023888391` or `local:9f2c…` | OpenAlex / internal |
| 2 | `full_name` | `Heather A. Piwowar` | OpenAlex, ORCID preferred |
| 3 | `name_variants` | `H. Piwowar; Heather Piwowar` | merged aliases |
| 4 | `orcid` | `0000-0003-1613-5981` | ORCID |
| 5 | `institution` | `OurResearch` | ORCID > OpenAlex > paper |
| 6 | `department` | `` | ORCID / paper |
| 7 | `city` | `Vancouver` | institution record |
| 8 | `country` | `Canada` | institution → ROR |
| 9 | `country_code` | `CA` | ISO 3166-1 alpha-2 |
| 10 | `position` | `CEO` | ORCID role / web |
| 11 | `email_public` | *(blank unless published)* | affiliation / ORCID / PMC / arXiv / web |
| 12 | `homepage_url` | `https://ourresearch.org` | web agent |
| 13 | `profile_url` | `https://openalex.org/A5023888391` | OpenAlex |
| 14 | `scholar_profile_url` | *(optional)* | SERP, best effort |
| 15 | `paper_count` | `42` | count in this run |
| 16 | `first_year` / `last_year` | `2011` / `2026` | works |
| 17 | `citation_count` | `9134` | OpenAlex (sum, deduped) |
| 18 | `primary_topic` | `Scholarly Publishing` | OpenAlex topic |
| 19 | `topics` | `Open Science; Meta-research; Data sharing` | OpenAlex + LLM |
| 20 | `papers` | `Data citation… (2013) [10.1038/…] \| …` | top 5–10, `\|` separated |
| 21 | `paper_titles` | `…` | convenience, same order |
| 22 | `co_author_count` | `118` | graph |
| 23 | `country_source` | `orcid_employment` / `openalex_institution` / `paper_affiliation` / `web_page` / `llm_inferred` | **required** |
| 24 | `country_confidence` | `0.95` | 0–1 |
| 25 | `identity_confidence` | `0.88` | 0–1 |
| 26 | `sources` | `openalex;semantic_scholar;arxiv` | provenance |
| 27 | `last_updated` | `2026-11-27T09:12:00Z` | ISO 8601 |

### 5.3 `papers.csv` — one row per paper–author pair

`paper_id, doi, arxiv_id, title, year, publication_date, venue, publisher, type, is_open_access,
citation_count, primary_topic, topics, author_position, is_corresponding, author_name,
author_orcid, author_institution, author_country_code, abstract_short, url, sources`

### 5.4 Sample rows

```csv
researcher_id,full_name,orcid,institution,country,country_code,primary_topic,papers,country_source,country_confidence
A5023888391,Heather A. Piwowar,0000-0003-1613-5981,OurResearch,Canada,CA,Scholarly Publishing,"Data citation… (2013) [10.1038/nature.2013.13512]",openalex_institution,0.95
A5064379212,Wei Zhang,,Tsinghua University,China,CN,Perovskite Solar Cells,"Stability of… (2024) [10.1016/j.joule.2024.01.001]",paper_affiliation,0.80
```

Two views because analysts want both: per-person for outreach/landscape mapping, per-paper for
bibliometrics. Generating both costs nothing extra.

---

## 6. The three hard problems, and how we solve them

### 6.1 Deduplication

1. Exact `doi` (case-insensitive, strip `https://doi.org/`)
2. Exact `arxiv_id`, then map arXiv DOI (`10.48550/arXiv.XXXX`) to the published DOI when both exist
3. `normalized_title` (lowercase, strip punctuation/math) + year, fuzzy ratio ≥ 92 → merge
4. Keep the union of source IDs; prefer OpenAlex for citations, Crossref for venue, arXiv for preprint date

Merges are logged so the UI can show "3 records merged into this paper".

### 6.2 Author identity (the real difficulty)

Precedence:

1. **ORCID present and equal** → same person (0.98)
2. **OpenAlex author ID equal** → same person (0.95)
3. **Normalized name equal + same ROR institution + ≥1 shared co-author** (0.85)
4. **Normalized name equal + same institution** (0.70)
5. **Name similar + same primary topic + overlapping years** (0.55)
6. **Name only** → *do not merge across institutions by default* (0.35, flagged)

Rules: never merge two records with different ORCIDs. Never merge a record with a different
OpenAlex ID unless name+institution+co-author evidence agrees. Ambiguous clusters (score 0.4–0.8)
go to the LLM in batches of 25 with compact evidence (name, institution, years, 3 paper titles)
and a strict JSON answer; disagreements stay separate and are flagged `identity_confidence < 0.6`.

### 6.3 Country

Precedence chain, highest first:

1. **ORCID employment** with a current/ended-latest organization country → `orcid_employment`
2. **OpenAlex `last_known_institutions[0].country_code`** → `openalex_institution`
3. **Most recent paper's affiliation country** (from `authorships[].institutions[]`) → `paper_affiliation`
4. **Web agent** finds a lab/homepage/profile page stating affiliation → `web_page` (with URL)
5. **LLM parses a messy affiliation string** into institution + country → `llm_inferred`
6. Otherwise blank — never guess from name, language, or email domain

The UI always shows the source and confidence. The CSV always carries both. A blank cell is
honest; a wrong country is worse than no country.

**Known limitation to state in the UI:** an author's country is where their *institution* is,
which may differ from where they were born or currently live. Multi-affiliation authors get the
most recent, most frequent affiliation, and the evidence drawer lists all of them.

---

## 7. Free model layer

### 7.1 Provider chain

All providers are OpenAI-compatible, so one client works for all.

| Priority | Provider | Endpoint | Free limits (verified Nov 2026) | Use for |
|---|---|---|---|---|
| 1 | **OpenRouter** `:free` | `openrouter.ai/api/v1` | 20 req/min, 50 req/day (1,000/day after a one-time $10 purchase); variants rotate | primary reasoning |
| 2 | **NVIDIA NIM** | `integrate.api.nvidia.com/v1` | free *prototyping* tier, ~40 req/min reported, per-model caps in console; terms bar production use | bulk disambiguation |
| 3 | **Groq** | `api.groq.com/openai/v1` | 30 req/min, 1,000 req/day, 8k tokens/min, 200k tokens/day per model | fast JSON calls |
| 4 | **Google AI Studio** | Gemini OpenAI-compat | per-project caps shown in AI Studio; free-tier data is used for training | long-context batches |
| 5 | **Mistral** free mode | `api.mistral.ai/v1` | per-project caps in console | backup |
| 6 | **Cloudflare Workers AI** | OpenAI-compat | 10,000 Neurons/day, 300 req/min | backup |
| 7 | **Ollama (local)** | `localhost:11434/v1` | unlimited | zero-quota offline mode |

### 7.2 Routing rules

- Each provider has a **daily ledger** in SQLite; a provider is skipped when it hits 80% of its cap.
- On `429`: read `Retry-After`, sleep, retry once, then **fail over** to the next provider.
- Never fall back to a *paid* model silently. The router only knows free model IDs from config.
- If every LLM is exhausted: **the pipeline still completes** using deterministic fallbacks
  (keyword expansion from OpenAlex topic names, no disambiguation merges, OpenAlex topics only).
  LLM is an enhancement, not a dependency.
- Structured output: JSON schema in the prompt + `json_repair` + one strict retry + typed
  validation. Any failure degrades that single step, not the run.

### 7.3 Quota budget for one 200-work run

| Step | Calls |
|---|---|
| Query plan | 1 |
| Author disambiguation (25 ambiguous clusters/call) | 2–4 |
| Messy affiliation parsing (batched 40) | 0–2 |
| Web enrichment summary | 1 |
| **Total** | **~4–8 LLM calls** |

So a 50 req/day OpenRouter key supports ~6–10 full runs/day on its own; with the other providers
in the chain, effectively unlimited for personal use. This is exactly why the design refuses to
call an LLM per paper.

---

## 8. Web search layer

Used only for: author homepages, lab pages, "where is this person now", Google Scholar profile
links, and disambiguating identical names at different institutions.

| Order | Provider | Free allowance | Key |
|---|---|---|---|
| 1 | Tavily | 1,000 credits/month, no card | `TAVILY_API_KEY` |
| 2 | Exa | $10/month credit (~2,500 lite searches) | `EXA_API_KEY` |
| 3 | Brave Search | $5/month credit (card required) | `BRAVE_API_KEY` |
| 4 | Serper | 2,500 one-time Google queries (best proxy for Scholar SERPs) | `SERPER_API_KEY` |
| 5 | SearXNG (self-host) | unlimited on your own instance | `SEARXNG_URL` |
| 6 | none | web agent disabled, everything else works | — |

Page fetching uses `trafilatura` (local, free) with a 200 KB cap and an SSRF guard (no
localhost/private IPs, http/https only). All results cached 30 days.

**Google Scholar policy:** no HTML scraping, no proxy rotation, no CAPTCHA solving. If a Scholar
profile URL appears in SERP results, we store the URL; we do not crawl it. That single rule keeps
the tool legal and un-blockable.

---

## 9. Backend specification

### 9.1 Endpoints

```
POST /api/jobs                  {topic, year_from, year_to, max_works, sources[], deep_mode}
GET  /api/jobs/{id}             status, stage, counters, warnings
GET  /api/jobs/{id}/events      SSE stream of stage transitions + progress
GET  /api/jobs/{id}/results     ?view=researchers|papers & filters & sort & page
GET  /api/jobs/{id}/export      ?format=csv|xlsx|json &view=authors|papers
GET  /api/jobs                  history list
DELETE /api/jobs/{id}           delete run + cached artifacts
GET  /api/providers             per-provider health, quota used/remaining, last error
GET  /api/health                liveness
```

### 9.2 Cross-cutting

- **Rate limiting:** one `asyncio.Semaphore` + token bucket per host. arXiv gets a dedicated
  single-slot lock with a 3.1 s spacer (terms of use: one connection, one request per 3 s).
- **HTTP:** `httpx.AsyncClient`, 20 s timeout, 2 retries, `User-Agent: ResearchScout/1.0 (mailto:you@example.com)`.
  A real contact email is required for Crossref/OpenAlex polite pools.
- **Cache:** `diskcache` under `data/cache/`, key = SHA-256 of (tool, params). TTL: works 7 days,
  author 30 days, institution 180 days, web 30 days.
- **Storage:** SQLite via SQLAlchemy 2.0 in WAL mode. Swappable to Postgres by URL only.
- **Config:** `.env` + `pydantic-settings`; `.env.example` committed, real keys never.
- **Secrets:** keys stay server-side; the browser never sees them.
- **Logging:** structured JSON logs per stage, with counts and latencies; errors surfaced in
  `coverage.json`, not swallowed.

### 9.3 Failure policy

| Failure | Behavior |
|---|---|
| One source 500s | mark `partial`, continue with remaining sources |
| All sources fail | job `failed` with actionable error (key missing? offline?) |
| LLM quota exhausted | continue deterministically, warn in UI |
| Country unresolved | blank + `country_source=none`, counted in coverage |
| Export fails | retry once, then serve JSON instead of CSV |

---

## 10. Frontend specification

Next.js 15 (App Router) + TypeScript + Tailwind + shadcn/ui + TanStack Table. Local-first, no auth.

### 10.1 Screens

**1. Home / Search** — single centered card, not a dashboard. Large topic input with 3 example
chips ("perovskite stability", "federated learning healthcare", "CRISPR delivery"). Collapsible
"Advanced" for years, max works, sources, deep mode. Primary button: **Find researchers**.
Below: last 3 runs as compact rows. Right rail: provider status dots (OpenAlex, S2, arXiv,
OpenRouter, Tavily) — green/amber/red, with "3 of 5 sources ready".

**2. Run** — replaces the form. Vertical stage timeline with real counts:

```
✓ Planning query            8 search terms · 3 arXiv categories
✓ Harvesting OpenAlex       200 works · 1.2s
✓ Harvesting Semantic Scholar 148 works · 2.8s
● Deduplicating             312 → 205 unique
○ Enriching affiliations
○ Resolving authors
○ Exporting
```

A live counter strip: works found / unique / authors / countries resolved. Cancel button.

**3. Results** — the product. Tabbed: **Researchers (142)** · **Papers (205)** · **Coverage**.

- Sticky filter bar: country multi-select, year range, min papers, min citations, source, search
  within results, "only high-confidence country".
- TanStack Table: name (+ORCID badge), institution, country with flag, primary topic, papers,
  citations, confidence chip. Sortable, resizable, sticky header, virtualized rows.
- Row click → right drawer: identity evidence (why these records merged), country evidence with
  source + links, all papers with DOIs, topics, raw affiliations. Copy row, open profile.
- Footer bar: "142 researchers · 68% country resolved · 4 sources" + **Download CSV** split button
  (Researchers / Papers / Both as ZIP).

**4. Coverage** — per-source table (queried, returned, failed, latency), dedupe stats, country
source breakdown (bar), LLM calls used, warnings. This screen is what makes the tool trustworthy.

**5. Settings** — provider cards with key status (set/missing), quota meters for today, cache size
+ clear button, default export options, "test connection" per provider.

### 10.2 Visual language

Dark, dense, calm — the aesthetic of a research tool, not a marketing site. Near-black background
(`#0B0D10`), one accent (a desaturated teal `#4FD1C5`) reserved for primary actions and progress,
neutral grays for everything else. Inter for UI, JetBrains Mono for IDs/DOIs. 8 px spacing grid,
`rounded-lg`, 1 px `white/8` borders, no shadows except the drawer. Country flags as small SVG
chips. Confidence rendered as a three-state chip (high ≥0.8 / medium 0.5–0.8 / low <0.5), never
as a raw decimal in the table.

### 10.3 States that must exist

- Empty (no runs yet) with example topics
- Loading skeleton rows (not a spinner) during enrichment
- Partial success banner: "Semantic Scholar timed out — results use 3 of 4 sources"
- Zero results: suggestions (broaden years, remove country filter, try synonyms)
- Provider down: amber dot + tooltip with the last error
- Error: plain-language message + "copy debug info"

---

## 11. Repository layout

```
research-scout/
├─ PLAN.md
├─ README.md
├─ .env.example
├─ docker-compose.yml            # optional: searxng + app
├─ backend/
│  ├─ pyproject.toml
│  ├─ app/
│  │  ├─ main.py                 # FastAPI app, CORS, routers
│  │  ├─ config.py               # pydantic-settings
│  │  ├─ db.py                   # engine, session, migrations
│  │  ├─ models.py               # SQLAlchemy tables
│  │  ├─ schemas.py              # Pydantic DTOs
│  │  ├─ api/                    # jobs.py, providers.py, export.py
│  │  ├─ orchestrator.py         # job state machine, SSE events
│  │  ├─ agents/                 # planner, resolver, country, web, tagger
│  │  ├─ tools/                  # openalex, s2, arxiv, crossref, pubmed,
│  │  │                          # orcid, ror, websearch, reader, llm
│  │  ├─ core/                   # rate_limit, cache, quota, dedupe, names,
│  │  │                          # provenance, csv_safety, json_repair
│  │  └─ export/                 # csv.py, xlsx.py, coverage.py
│  └─ tests/                     # fixtures + unit tests for the hard parts
├─ frontend/
│  ├─ app/                       # page.tsx, run/[id], results/[id], settings
│  ├─ components/                # SearchForm, StageTimeline, ResultsTable,
│  │                             # EvidenceDrawer, CoveragePanel, ProviderDot
│  ├─ lib/                       # api client, SSE hook, formatters
│  └─ public/
└─ data/                         # sqlite db, cache, exports (gitignored)
```

---

## 12. Build roadmap

Each milestone is independently demoable. Do not start the next until the acceptance check passes.

### M0 — Skeleton and provider smoke test (0.5 day)
FastAPI + Next.js running, `.env` wired, `/api/providers` returns live status by making one real
call per source.
**Done when:** the settings page shows green dots for OpenAlex, S2, arXiv and correctly shows
"missing key" for Tavily/OpenRouter.

### M1 — Harvest + dedupe (1.5 days)
QueryPlanner (deterministic first, no LLM), 4 harvesters, normalizer, deduper, SQLite persistence.
**Done when:** topic "perovskite stability" returns 200+ unique works with < 5% duplicates and a
source-attributed record for each.

### M2 — Export + minimal UI (1.5 days)
`researchers.csv` and `papers.csv` from raw author strings, plus the search form, run timeline,
and results table.
**Done when:** a CSV downloads, opens in Excel with correct Unicode, and contains paper titles +
author names for every row.

### M3 — Enrichment and country (2 days)
OpenAlex bulk DOI lookup, ROR mapping, ORCID employment lookup, country precedence chain,
confidence + source fields.
**Done when:** ≥ 70% of authors in a CS/physics topic have a country with a non-empty
`country_source`, and the evidence drawer shows the chain.

### M4 — Author resolution (2 days)
Clustering rules, confidence scoring, merge log, and the "don't merge across institutions" guard.
**Done when:** on a hand-labeled sample of 30 authors, precision ≥ 0.9 and no cross-person merges
in the log review.

### M5 — LLM layer (1.5 days)
Router, ledger, failover, JSON repair, structured schemas; QueryPlanner and disambiguation agents.
**Done when:** pulling the OpenRouter key mid-run degrades gracefully to Groq/NVIDIA/local and the
job still finishes.

### M6 — Web agent + polish (2 days)
Tavily/Exa/Brave/SearXNG chain, page reader, homepage/position enrichment, coverage screen,
partial-failure banners, empty/error states, XLSX/ZIP export.
**Done when:** "professional demo" checklist passes: partial failure handled, zero-result handled,
every field has provenance, 5 screens look intentional on a 1440 px and a 1280 px viewport.

### M7 — Hardening (optional, 1 day)
Resume from stage, retry failed source only, cache warm-up, request budget warnings, 20-paper
golden-file regression test.

Total: **~10–11 focused days** for one developer. M0–M3 (~5.5 days) is already a useful tool.

---

## 13. Quotas and cost math

One 200-work run, per source:

| Source | Requests | Daily free capacity | Runs/day |
|---|---|---|---|
| OpenAlex | 2 search + 2–4 bulk DOI | generous (10–30 req/s, $0.10–$1/day) | dozens |
| Semantic Scholar | 2–4 | 1 req/s with key | many |
| arXiv | 1–3 | 1 per 3 s | ~28k/day theoretical, plenty |
| Crossref | 2 | 5–10 req/s | plenty |
| ORCID | 10–40 (only for matched authors) | ~24 req/s, non-commercial | plenty |
| Tavily | 0–10 | 1,000/month | ~100 runs/month in deep mode |
| LLM | 4–8 | chain of 5 providers | ~10+ runs/day, more with local |

With caching, repeated topics cost zero. **Total monthly cost: $0.**

---

## 14. Legal, ethical, and compliance notes

- **Terms of use respected:** arXiv (1 req/3 s, single connection, no parallel harvesting),
  Crossref polite pool with real email, OpenAlex free key, S2 1 RPS, ORCID public API
  (non-commercial — fine for research/personal use, revisit before selling).
- **No Google Scholar scraping.** No CAPTCHA bypass, no proxy rotation, no anti-bot evasion.
- **robots.txt** honored for page fetches; no crawling beyond the single page needed.
- **PII:** names, institutions, publications are public professional data. Emails are included
  only when already published on a public page, and never harvested in bulk. Provide a per-run
  delete endpoint and a documented contact for removal requests.
- **Attribution:** display "Thank you to arXiv for use of its open access interoperability",
  credit OpenAlex (CC0), Semantic Scholar, Crossref, ORCID, and ROR in the About/README.
- **No inferred sensitive attributes.** No nationality, ethnicity, gender, or age inference. The
  country field is explicitly labeled "institution country".
- **Rate-limit citizenship:** the tool backs off rather than retries aggressively; a warning
  banner appears if any source returns 429 twice.

---

## 15. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Country missing for arXiv-heavy fields | Sparse `country` column | Prefer OpenAlex/Crossref match for affiliation; label blanks; coverage % shown honestly |
| Author name collisions | Wrong merges, embarrassing | Conservative rules, ORCID first, no cross-institution merges, confidence + evidence drawer |
| Free LLM quotas exhausted | Degraded quality | Deterministic fallbacks; multi-provider chain; local Ollama |
| Free model IDs rotate/disappear | Silent failures | Read live model list at startup, config-driven fallbacks, health check |
| Free-tier "prototyping only" terms (NVIDIA) | Non-compliance if commercialized | Documented in README; not the only provider; local option |
| Source API changes shape | Broken harvester | Contract tests with saved fixtures per source |
| Google Scholar expectation | User disappointment | UI states sources actually used; Serper optional; no fake "Scholar" column |
| Large result sets (1,000 works) | Slow enrichment, quota burn | Cap default 200, batch lookups, progress UI, hard caps |
| Free search API data policies | Privacy concern | Only public academic pages queried; no personal data sent to LLMs |
| Same person in two countries over time | "Which country?" | Most recent + most frequent, with all affiliations in the drawer |

---

## 16. Explicitly deferred (v2+)

- PDF parsing for affiliation extraction from first pages (would fix arXiv country gaps)
- Citation-graph expansion ("who cites this lab") via S2
- Saved topic monitors + email digest
- Postgres + multi-user, team workspaces
- Researcher deduplication against a local ORCID public data snapshot (offline, no rate limits)
- Embedding-based topic clustering for landscape maps
- MCP server exposing the tool registry so other agents can call it

---

## 17. Decisions made in this plan (and why)

1. **OpenAlex is the backbone, not Google Scholar.** It is the only free source with reliable
   institution → country data at scale, and it is CC0. Scholar is a UI, not a database.
2. **Country = institution country, always labeled.** Avoids the single most common failure mode
   of "author database" tools.
3. **LLM calls are batched judgement calls, not per-record generation.** Keeps free tiers viable
   and quality deterministic.
4. **CSV is a contract, not an afterthought.** Fixed columns, provenance, confidence, UTF-8 BOM,
   formula-injection guard.
5. **Two CSV views** (researchers / papers) because both are useful and cost nothing.
6. **Deterministic fallback everywhere.** The tool must produce a decent CSV with zero LLM keys.
7. **No Scraping of Scholar / no CAPTCHA evasion.** Longevity over features.

## 18. Open questions for you

1. Is this **personal/research use** or something you plan to sell? (ORCID public API is
   non-commercial; a commercial version needs a different identity source.)
2. Do you want **local-only** (SQLite, run on your laptop) or a **deployed** version (VPS + Postgres)?
3. Typical topic size: 200 works enough, or do you need 1,000+ per run?
4. Should `email_public` be included at all, or dropped to reduce privacy surface?
5. Preferred CSV shape: one row per researcher with papers joined, or one row per paper–author
   pair, or both (current plan: both)?

---

*Plan complete. Next action: confirm the five open questions, then start M0.*
