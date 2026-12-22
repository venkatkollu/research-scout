# AGENTS.md — map for coding agents

Topic-in → researchers-out scholarly discovery tool. FastAPI backend (async harvest +
pipeline) and a React/Vite frontend, joined by a job/event API. Keep this file current
when you add a module, route, source, or column.

## Commands

```bash
./linux.sh                                # Linux/macOS API + web launcher
windows.bat                               # Windows API + web launcher (separate command windows)
make dev                                  # alias for ./linux.sh
cd backend && env PYTHONPATH=. .venv/bin/python -m pytest tests -q
cd backend && env PYTHONPATH=. .venv/bin/python scripts/smoke.py
cd frontend && npm run build              # tsc --noEmit + vite build
desktop/build.sh                          # Linux AppImage (Rust/Tauri shell + frozen backend)
desktop/build.ps1                         # Windows .msi + NSIS .exe (run on Windows)
release/build-linux.sh                    # full Linux rebuild -> release/linux/ (AppImage + .deb)
release/build-windows.ps1                 # full Windows rebuild -> release/windows/ (run on Windows)
```

Backend must be run with `PYTHONPATH=backend`; config reads the **project-root** `.env`
in development, or `<data>/.env` in a packaged build (`FROZEN` in `app/config.py`).
Vite binds `localhost`/IPv6 only, so use `http://localhost:5173` (not `127.0.0.1`).
Port 5173 is often already taken by another dev server — `WEB_PORT=5174 ./linux.sh`.
A stray `PYTHONPATH` pointing at another interpreter's site-packages breaks the
PyInstaller analysis — `desktop/build.sh` unsets it for that reason.

## Architecture

```mermaid
flowchart LR
  subgraph UI["frontend/src (React 19 + Tailwind 4)"]
    A[App.tsx<br/>shell, view state, history]
    SF[SearchForm.tsx]
    RV[RunView.tsx<br/>SSE progress]
    RS[ResultsView.tsx<br/>tables, sort, filter, export, batches]
    CP[CoveragePanel.tsx]
    ED[EvidenceDrawer.tsx<br/>evidence + invitation brief]
    VD[VenueDrawer.tsx<br/>venue → researchers, emails, papers]
    PD[ProviderDots.tsx]
    UIu[ui.tsx<br/>Badge/Button/CountryCell/EmptyState]
    FMT[lib/format.ts<br/>SOURCES, STAGE_LABELS, confidence]
    BRF[lib/brief.ts<br/>template, placeholders, LLM brief/JSON]
    APIc[api.ts<br/>API base + fetch helpers]
    T[types.ts<br/>API contract types]
    DB[DashboardView.tsx<br/>funnel · stats · activity]
    CV[CampaignsView.tsx<br/>campaign list + create]
    CD[CampaignDetail.tsx<br/>contacts · review · activity]
    SV[SettingsView.tsx<br/>SMTP · IMAP · writer keys]
  end

  APIc -->|HTTP / SSE| MAIN

  subgraph BE["backend/app (FastAPI + asyncio)"]
    MAIN[main.py<br/>routes, jobs, SSE, exports, providers]
    STORE[store.py<br/>SQLite jobs/events/artifacts + cache]
    PLAN[agents/plan.py<br/>ALL_SOURCES, build_plan, keywords]
    PIPE[pipeline.py<br/>orchestrate, degrade, export]
    TOOLS["tools/* (one harvester per source)"]
    BASE[tools/base.py<br/>FetchResult, Work, blank_author]
    HTTP[core/http.py<br/>rate-limited cache-aware fetch]
    DEDUP[core/dedupe.py<br/>work/author merge]
    WF[core/workfilter.py<br/>country + type filters]
    VEN[core/venues.py<br/>venue identity + clustering]
    ACT[core/activity.py<br/>live visit feed: every HTTP call]
    AUTH[authors.py<br/>cluster → author rows → paper rows]
    MAIL[core/emails.py<br/>extract + attribute emails]
    ORC[core/orcid.py<br/>ORCID public profiles]
    PMC[core/pmc.py<br/>PMC full-text JATS]
    PDF[core/pdf.py<br/>arXiv PDF text + emails]
    ENR[agents/email_enrich.py<br/>free-first email agent]
    AFF[core/affiliations.py]
    CTY[core/countries.py]
    NAM[core/names.py]
    EXP[export.py<br/>CSV columns + sanitising]
    CFG[config.py<br/>Settings, paths — frozen builds re-root DATA/DIST/ENV]
  end

  subgraph OUT["outreach (campaigns)"]
    CAM[campaigns.py<br/>state machines · stats]
    RUN[campaigns_runner.py<br/>draft · send · poll · handoff]
    MLR[core/mailer.py<br/>SMTP + IMAP]
    CPY[agents/campaign_copy.py<br/>LLM or template copy]
    LOC[core/local.py<br/>prefs + keys, 0600]
  end

  subgraph DESK["desktop/ (Tauri v2, Rust)"]
    SH[src-tauri/src/main.rs<br/>free port · spawn · health gate · kill on exit]
    DCONF[tauri.conf.json · icons · build.sh/ps1]
  end

  subgraph SRC["External, all free/keyless"]
    OA[OpenAlex]; CR[Crossref]; AR[arXiv]; EPMC[Europe PMC]
    PM[PubMed E-utilities]; DOAJ[DOAJ]; HAL[HAL]; S2[Semantic Scholar]
    ORCAPI[ORCID public API]; PMCAPI[PMC via NCBI efetch]; ARXPDF[arXiv PDFs]
  end

  SF -->|createJob| APIc
  A --> RV & RS
  RS --> CP & ED
  RS --> VD
  A --> PD
  A --> DB & CV & SV
  RS -->|Start outreach| CV
  SH -->|spawns frozen backend on a free port| MAIN
  SH -->|window opens the UI it serves| A
  DB & CV & CD & SV --> FMT & UIu & T
  CD --> APIc
  RS & RV & CP & ED & VD --> FMT & UIu & T
  ED --> BRF

  MAIN --> STORE & PLAN & PIPE & HTTP & CFG
  MAIN --> CAM & RUN & MLR & LOC
  RUN --> CAM & MLR & CPY & LOC
  RUN -.->|reply matched| CAM
  CPY --> LOC
  PIPE --> PLAN & TOOLS & DEDUP & WF & AUTH & MAIL & EXP & STORE & ACT
  HTTP -.-> ACT
  ACT -.->|activity events| STORE
  PIPE --> ENR
  ENR --> ORC & PMC & PDF & MAIL
  ENR -.-> ORCAPI & PMCAPI & ARXPDF
  TOOLS --> BASE & HTTP & NAM & VEN
  DEDUP --> NAM & VEN
  AUTH --> NAM & CTY & MAIL
  TOOLS -.-> SRC
  PIPE -->|researchers.csv / papers.csv| EXPORTFILES[(data/exports/*.csv)]
  MAIN -->|serves| EXPORTFILES
```

## File map

| File | ~lines | Responsibility |
| --- | --- | --- |
| `backend/app/main.py` | 509 | App wiring, CORS, static mount, all `/api/*` routes, SSE stream, provider probes, the `find-emails` sweep (spawns `scripts/find_emails.py`, streams its log) |
| `backend/app/pipeline.py` | 290 | `run_job` / `regenerate_csv`: plan → harvest (bounded concurrent) → dedupe → cluster → emails → CSV; per-stage events; never crashes on one source |
| `backend/app/authors.py` | 581 | Author clustering (slug + ORCID), field voting, country/email counters, per-paper **authorship** (first/last/corresponding + `_paper_positions`), `build_author_rows`, `build_paper_rows`, optional venue columns incl. the `_venue_ids` join |
| `backend/app/core/venues.py` | ~720 | `VenueSignal` extraction, identity precedence, clustering (exact vs fuzzy/ambiguous), Diamond rule, URL resolution |
| `backend/app/agents/venue_enrich.py` | ~330 | OpenAlex source bulk lookup, DOAJ journal lookup, `apply_openalex`/`apply_doaj`, run-usage counts |
| `backend/app/agents/venue_urls.py` | ~215 | Wikidata P856 lookup, cached HEAD/GET URL verification (5s, concurrency 8, 150-URL cap, 30-day TTL; 403 = `blocked`) |
| `backend/app/store.py` | ~400 | SQLite: `jobs`, `events`, `artifacts`, `author_emails` (cross-run address memory), `campaigns`, `contacts`, `messages`, `campaign_events`, `connector_tokens` (Fernet-encrypted OAuth tokens) tables; job CRUD, event log, artifact cache, disk HTTP cache, `db_lock` |
| `backend/app/campaigns.py` | ~800 | Outreach store: contact + message state machines, `due_followups`, `update_message` (sent mail immutable), `approve_messages`, `campaign_stats`, `dashboard_stats`, event log |
| `backend/app/campaigns_runner.py` | ~470 | Workers: draft queue (LLM/template, concurrency 6), send queue (daily cap, delay, threading headers, permanent-bounce detection), IMAP reply matching, hand-off mail, 60s ticker (auto follow-ups + 300s mailbox poll) |
| `backend/app/core/mailer.py` | ~560 | SMTP send + `test_smtp`, read-only IMAP poll (UID cursor, reset only when the mailbox changes), credential storage in `data/local.json` (0600; blank password = unchanged), `classify()` reply/bounce/auto, `cut_quoted`/`_own_text` (the quoted original, one line or many) + `detect_opt_out`, `normalise_subject()` |
| `backend/app/core/local.py` | ~260 | `data/local.json` (0600): prefs (sender/journal/handoff), provider keys (`set_key`/`stored_keys`/`active_writer`; blank key = keep), `local_lock` shared with `mailer` |
| `backend/app/agents/campaign_copy.py` | ~370 | Invitation + follow-up copy: `values_for`/`render` placeholders, `draft_initial`/`draft_followup` (LLM via `active_writer()`, template fallback), `_system` (saved templates = the model's system prompt), `fill_placeholders`, `handoff_note`, `strip_quotes` |
| `backend/app/export.py` | 94 | `RESEARCHER_COLUMNS` / `PAPER_COLUMNS` / `LEAD_COLUMNS` contract, CSV with UTF-8 BOM + formula-injection guard |
| `backend/app/config.py` | ~95 | `Settings` from `.env`, `EXPORT_DIR`, cache path — plus **frozen mode** (`FROZEN`): `DATA_DIR`/`DIST_DIR`/`ENV_FILE`/`SCRIPTS_DIR` re-root to a per-user home (`RESEARCH_SCOUT_HOME` overrides) and the bundled web UI/scripts |
| `backend/app/agents/plan.py` | 92 | `ALL_SOURCES` order, stopwords, `build_plan`, keyword extraction (no LLM) |
| `backend/app/account.py` | ~110 | Local account from Google sign-in in `data/local.json`: deterministic `usr_…` id from the Google subject/email, skip flag, sign-out. Sign-in is optional; `gmail`/`google_drive` popup completion signs in when no account exists |
| `backend/app/backup.py` | ~260 | Backup/restore in one `.rsbackup` file (zip): consistent SQLite snapshot, `local.json`, `data/exports/*.csv`, `.env`, manifest; optional AES-256-GCM encryption with a passphrase (PBKDF2); validates before touching data and writes a safety copy to `data/backups/` |
| `backend/app/connectors.py` | ~800 | Connector registry + storage in `local.json` (masked secrets only): Google OAuth (Gmail send/read, Google Drive, Sheets push, Calendar reminders), Notion, Microsoft 365 Outlook send/read, Slack webhook + custom webhook notify; `transport_state` resolves send/read via `mail_transport` pref; `send_mail`/`poll_mailbox` used by the campaign runner |
| `backend/app/oauth.py` | ~460 | OAuth 2.0 popup flow for Gmail / Google Drive / Notion: one-time CSRF `state`, authorization-code exchange, Fernet-encrypted tokens in `connector_tokens` (`TOKEN_ENCRYPTION_KEY`, else key in `local.json`), `get_access_token` auto-refresh, `disconnect` (Google revoke + delete) |
| `backend/app/agents/email_search.py` | ~160 | Optional Tavily/Serper name-based email enrichment; degrades without keys |
| `backend/app/agents/email_enrich.py` | ~430 | Free-first email agent: cross-run memory → Europe PMC IDs → ORCID → PMC full text → arXiv PDFs → every known OA PDF copy → optional web search; auto-scaled caps with a wall-clock budget per pass |
| `backend/app/tools/base.py` | 76 | `FetchResult`, `Work`/`Article` helpers, `blank_author` (`email`, `email_source`, `affiliations`) |
| `backend/app/tools/openalex.py` | 214 | OpenAlex works + institution data (richest affiliation/email source), lazy researcher profile metrics |
| `backend/app/tools/pubmed.py` | 206 | NCBI E-utilities esearch/efetch, MEDLINE affiliations, "Electronic address" emails |
| `backend/app/tools/arxiv.py` | 142 | arXiv Atom API |
| `backend/app/tools/hal.py` | 110 | HAL Solr API (France) |
| `backend/app/tools/doaj.py` | 106 | DOAJ article API |
| `backend/app/tools/crossref.py` | 102 | Crossref works + DOI authority + ORCID |
| `backend/app/tools/europepmc.py` | 100 | Europe PMC REST |
| `backend/app/tools/semantic_scholar.py` | 87 | S2 graph API — **needs `S2_API_KEY`**, fails keyless → runs stay `partial` |
| `backend/app/core/http.py` | 297 | Shared httpx client, per-host rate limits, disk cache, retries, `send()` (records every visit) |
| `backend/app/core/activity.py` | 120 | Live activity feed: job bound in a contextvar → `activity` events for each resource read |
| `backend/app/core/dedupe.py` | ~185 | Work merge by DOI/arXiv/title; author merge + `_backfill_identity` (email, ORCID, OpenAlex iD) |
| `backend/app/core/workfilter.py` | ~140 | `TYPE_BUCKETS`, `work_bucket` (type refined by venue), `work_countries`, `filter_works` stats |
| `backend/app/core/venues.py` | 674 | Venue signals (`venue_meta`), name/ISSN normalisation, static preprint-server table (+21), `VenueRecord`/`VENUE_COLUMNS` contract, ISSN-first clustering with ambiguous candidates |
| `backend/app/core/emails.py` | 100 | `extract_emails`, `email_for_author`, `pick_email`, `attach_author_emails` |
| `backend/app/core/orcid.py` | ~110 | ORCID public API lookup, name sanity check, primary/verified email selection |
| `backend/app/core/pmc.py` | ~220 | NCBI PMC `efetch` JATS parser, `<corresp>` → `<contrib>` attribution, plus the Europe PMC DOI → PMCID / free-PDF lookup |
| `backend/app/core/pdf.py` | ~330 | arXiv PDF download + OA-PDF lookup (OpenAlex locations, then Unpaywall) via `pypdf`, plain-then-layout text extraction over the first 4 pages, tries every known copy, conservative attribution |
| `backend/app/core/affiliations.py` | 60 | Institution/department splitting from raw strings |
| `backend/app/core/countries.py` | 117 | Country name/code resolution + confidence |
| `backend/app/core/names.py` | 91 | `clean_name`, `clean_text`, `name_slug`, `norm_doi`, `title_key` |
| `backend/app/autonomy/` | — | Autonomy package: `repo.py`, `queue.py`, `checkpoint.py`, `breaker.py`, `outbox.py`, `policy.py`, `scoring.py`, `email_checks.py`, `verify.py`, `classify.py`, `unsubscribe.py`, `scheduler.py`, `goals.py`, `health.py`, `api.py`, `cli.py` (see work log 2026-12-17 and `docs/AUTONOMY.md`) |
| `backend/tests/test_core.py` | — | 18 tests: planning, names, dedupe, countries, export, emails |
| `backend/tests/test_positions.py` | 138 | 6 tests: first/last/corresponding counts, `_paper_positions`, CSV/lead contract, old rows |
| `backend/tests/test_email_sources.py` | — | 14 tests: ORCID lookup, PMC JATS mapping, arXiv PDF attribution, provenance, dedupe |
| `backend/tests/test_venues.py` | 283 | 17 tests: venue normalisation, clustering precedence, ambiguity guards, record/CSV contract, harvester capture |
| `backend/tests/test_campaigns.py` | — | 40 tests: campaign/contact/message state machines, credentials never echoed, IMAP cursor, reply/bounce/auto matching, copy templates, writer keys |
| `backend/tests/test_connectors.py` | — | 10 tests: connector masking/shared Google account, OAuth URL/state, transport resolution, Gmail MIME + poll parsing, Sheets push (new + saved), review flags, calendar reminders, Slack notify |
| `backend/scripts/run.py` / `smoke.py` | — | Dev entrypoints: uvicorn runner / end-to-end smoke job |
| `backend/scripts/email_probe.py` | — | Live yield probe for the free email sources |
| `backend/scripts/find_emails.py` | ~380 | Email finder for a finished run: rebuilds works from stored rows, attaches OpenAlex identities + OA PDF locations, re-runs every free pass, writes addresses back to the artifact + CSVs (`--deep` doubles caps and budget, `--all` removes both, `--dry-run` writes nothing) |
| `backend/scripts/outreach.py` | ~330 | Leads from a finished run → personalised `.eml` drafts + CSV; SMTP send only with `--send --yes` |
| `backend/scripts/frozen_app.py` | ~65 | **PyInstaller entry**: serves the API+UI on `RESEARCH_SCOUT_PORT` in the per-user data dir, or runs the bundled find-emails sweep when invoked as `--find-emails …` |
| `docs/EMAIL_SOURCES.md` | — | Research notes: free sources, observed yields, rejected sources |
| `.opencode/skills/email-harvesting/SKILL.md` | — | Agent playbook for changing/debugging email harvesting |
| `frontend/src/App.tsx` | 250 | Shell: top nav **Search · Dashboard · Outreach · Settings**, search vs run vs results, history list, outreach prefill from a finished run |
| `frontend/src/components/QuickStart.tsx` | ~200 | Home-screen **How it works** guide: four numbered steps (search, review, sending details, outreach), live setup status from `/api/setup/status` + connector mail transport, direct buttons; collapses via `localStorage` once setup is complete |
| `frontend/src/components/ResultsView.tsx` | ~1840 | Researcher/paper/venue tables, citation-first sort, dedicated email column, client filter (incl. with/missing email), **outreach batches** (100/300/500/600/1000, email-first ordering, full-sets summary, copy emails, batch CSV, quick + no-caps find-emails triggers), export links + **Start outreach**; a venue row opens `VenueDrawer` |
| `frontend/src/components/SearchForm.tsx` | ~455 | Topic, years, size, source picker, deep toggle, **Email mandatory** pill (default on → `email_only`) |
| `frontend/src/components/RunView.tsx` | 372 | Stage timeline driven by SSE events, plus the live **Visiting resources** feed (tail, host chips, stage dividers) |
| `frontend/src/components/EvidenceDrawer.tsx` | 488 | Per-researcher evidence: source links, OpenAlex profile metrics, affiliation history, public email, **invitation brief**, authorship stats and per-paper byline slots |
| `frontend/src/components/VenueDrawer.tsx` | 420 | Per-venue drawer opened from the Venues tab: the venue's researchers with public emails (filter, with-email, copy emails), its papers with every author + email, stats |
| `frontend/src/components/CoveragePanel.tsx` | 139 | Per-source counts, failures, coverage stats |
| `frontend/src/components/DashboardView.tsx` | ~300 | Funnel (imported → drafted → approved → sent → replied), search/campaign stats, response rate, recent activity feed |
| `frontend/src/components/CampaignsView.tsx` | ~340 | Campaign list (status chips, due follow-ups) + create form (job picker, import limit, citation floor) |
| `frontend/src/components/CampaignDetail.tsx` | ~990 | Campaign workspace: status selector + actions (Generate drafts / Approve all / Send / Follow-ups / Check replies / Hand off / Export), task progress banners, stats, **Contacts** (status chips, search, table, contact panel with thread + status control), **Review** (editable subject/body, save, approve, regenerate), **Activity** |
| `frontend/src/components/SettingsView.tsx` | ~690 | Tabs: Mail/writer/identity and Connectors. Sender & journal identity, SMTP/IMAP forms + tests, AI writer key save/test/remove, readiness checklist; secrets never echoed |
| `frontend/src/components/ConnectorsPanel.tsx` | ~380 | Connector cards (Gmail, Google Sheets, Google Calendar, Outlook, Slack, custom webhook): save OAuth client/keys, Connect (OAuth popup + manual code/redirect-URL completion), Test, Disconnect, mail transport selector |
| `frontend/src/components/TemplatesView.tsx` | ~400 | Sidebar **Templates**: invitation/follow-up subject+body editors with caret-insert placeholder chips, sample preview, Revert/Save, and **Write it with AI** (instruction → `POST /api/templates/improve` → Use/Discard suggestion) |
| `frontend/src/lib/format.ts` | 210 | `SOURCES` (must mirror `ALL_SOURCES`), labels, confidence tiers, email-source badges, `ordinal`/`authorSlot` |
| `frontend/src/lib/brief.ts` | 270 | Invitation template (localStorage), `{placeholder}` rendering from evidenced fields only, `llmBrief` plain-text block, `briefJson` |
| `frontend/src/api.ts` | ~330 | `VITE_API_BASE` (default `http://127.0.0.1:8000`) + typed helpers: jobs/results, email-finder, **campaigns/contacts/messages/activity, settings + SMTP/IMAP tests, writers**; desktop builds (`--mode desktop`, `frontend/.env.desktop`) set it empty → same-origin |
| `frontend/src/types.ts` | — | Mirrors API JSON (`Researcher`, `Paper`, `Job`, `Coverage`, …) |
| `desktop/src-tauri/src/main.rs` | ~270 | Rust shell: pick a free loopback port, spawn the frozen backend (`RESEARCH_SCOUT_PORT`/`_HOME`, log → `backend.log`), gate the window on `/api/health`, navigate + show, kill the backend process group on exit **or SIGTERM/SIGINT** (`ctrlc`), readable error page otherwise |
| `desktop/src-tauri/tauri.conf.json` | — | Window (hidden until the backend is healthy), icon set, `resources/backend`, AppImage target; Windows bundles come from `--bundles msi,nsis` |
| `desktop/build.sh` · `build.ps1` | — | Full pipeline: desktop-mode frontend → PyInstaller **onedir** → stage into `src-tauri/resources/backend` → `tauri build`; `--debug`/`-Debug` skips bundling |
| `desktop/make_icon.py` | — | Regenerates `desktop/icon.png` (Pillow); `npx tauri icon icon.png` expands it into `src-tauri/icons/` |
| `release/build-linux.sh` · `build-windows.ps1` | — | Build front door: full frontend → PyInstaller → `tauri build` rebuild, artifacts collected in `release/linux` / `release/windows` with a `BUILD_INFO.txt`; Linux picks `appimage,deb` (+ `rpm` when `rpmbuild` exists) |
| `.github/workflows/desktop.yml` | — | CI on every push and `v*` tags: AppImage + `.deb` on ubuntu-22.04, `.msi` + NSIS `.exe` on windows-latest; tag runs also attach the installers to a draft GitHub Release |

## Request lifecycle

1. `POST /api/jobs` → `build_plan` → row in `jobs`, background `run_job`.
2. `pipeline`: `planning` → `harvesting` (each harvester in `HARVESTERS`, failures degrade;
   OpenAlex gets the country pushdown and the depth-based page count) → `dedupe` → `enriching`
   (OpenAlex identities, then emails: ORCID incl. iDs from OpenAlex author records → PMC →
   arXiv → Unpaywall OA PDF → optional web) → `filtering` (country + publication type, `core/workfilter.py`)
   → `venues:resolve` → `venues:enrich` → `venues:verify` → `authors` → `export` → `done`,
   each step writing an event. Venue work can be disabled with the `venue_enrich` job flag; a
   filter set that keeps no works fails the run with an explicit message.
3. UI: `RunView` reads `GET /api/jobs/{id}/events` (SSE), then `GET .../results?view=`,
   `GET .../venues` + `GET .../coverage`; CSV via `GET .../export?view=researchers|papers|venues`
   (`kind=` is an alias).
4. Cached on disk by `core/http.py`; clear with `DELETE /api/cache`.

## Routes

`POST /api/jobs` · `GET /api/jobs` · `GET|DELETE /api/jobs/{id}` · `GET /api/countries` ·
`GET /api/jobs/{id}/events` (SSE) · `GET .../results` · `GET .../venues` ·
`GET /api/jobs/{id}/researchers/{researcher_id}/profile` (lazy OpenAlex author profile) ·
`GET .../coverage` · `GET .../export` (`view=researchers|papers|venues|leads`) ·
`GET /api/auth/{provider}/login` (popup OAuth redirect: gmail, google_drive, notion) ·
`GET /api/auth/{provider}/callback` (state check, token exchange, `OAUTH_SUCCESS` HTML) ·
`POST|DELETE /api/auth/{provider}/disconnect` (revoke + delete tokens) ·
`GET /api/connectors` · `PUT|DELETE /api/connectors/{id}` · `POST /api/connectors/{id}/connect` ·
`GET /api/connectors/{id}/callback` (legacy OAuth redirect HTML) · `POST /api/connectors/{id}/complete` ·
`POST /api/connectors/{id}/test` · `POST /api/jobs/{id}/connectors/sheets` ·
`POST /api/campaigns/{id}/connectors/sheets|calendar|notify` ·
`POST /api/campaigns/{id}/messages/{message_id}/review` ·
`POST|GET /api/jobs/{id}/find-emails` (sweep a finished run for missing addresses;
  `limit` caps works, `deep` doubles the caps, `all=1` removes them) ·
`GET|DELETE /api/cache` · `GET /api/account` · `POST /api/account/skip|logout` ·
`POST /api/backup` (download `.rsbackup`; optional `passphrase`) ·
`POST /api/backup/restore` (`{data: base64, passphrase}`) · `GET /api/providers` · `GET /api/health`.

Outreach (all under `/api`): `GET|PUT /api/settings` · `POST /api/settings/smtp/test`
(`?send_to=`) · `POST /api/settings/imap/test` · `GET /api/mail/status` ·
`GET|PUT /api/writers` · `DELETE /api/writers/{id}` · `POST /api/writers/test` ·
`GET|PUT /api/templates` · `POST /api/templates/improve` (LLM rewrite of the four
template fields; returns `warnings` naming placeholders nothing fills in) ·
`GET /api/dashboard` · `POST|GET /api/campaigns` · `GET|PATCH|DELETE /api/campaigns/{id}` ·
`GET /api/campaigns/{id}/contacts` (`status=`, `q=`, `sort=`) ·
`PATCH /api/campaigns/{id}/contacts/{contact_id}` (status + note) ·
`POST /api/campaigns/{id}/draft` (`kind=initial|followup`, `contact_ids`, `limit`) ·
`GET .../draft-status` · `POST .../approve` · `POST .../send` · `GET .../send-status` ·
`POST .../followups` · `POST .../poll` · `POST .../handoff` · `GET .../activity` ·
`GET .../messages` (`contact_id=`, `status=`, `kind=`) ·
`PATCH .../messages/{message_id}` (hand-edit a draft; sent mail is immutable) ·
`GET .../export` (campaign CSV).

## Data contract

- `RESEARCHER_COLUMNS` (40): identity (`researcher_id`, `full_name`, `name_variants`,
  `orcid`), place (`institution`, `department`, `city`, `country`, `country_code`),
  contact (`position`, **`email_public`**, **`email_source`**, `homepage_url`, `profile_url`,
  `scholar_profile_url`), output (`paper_count`, `first_year`, `last_year`,
  `citation_count`, `primary_topic`, `topics`, `papers`, `paper_titles`), provenance
  (`co_author_count`, `country_source`, `country_confidence`, `identity_confidence`,
  `sources`, `last_updated`), venue (`primary_venue`, `top_venues`, `n_journal`,
  `n_preprint`, `n_diamond_venue`, `diamond_share`, `venues_evidence`), authorship
  (schema 3: `first_author_papers`, `last_author_papers`, `corresponding_papers`,
  `author_position_summary`).
- `PAPER_COLUMNS` (36): work metadata + author slice incl. **`author_email`** and
  **`author_email_source`**, then 12 venue columns (`venue_id` … `venue_provenance`).
- `VENUE_COLUMNS` (35): identity/place, OA (`oa_status`, `is_diamond`, APC fields),
  URLs (`homepage_url`, `submission_url`, `doaj_url`, `url_source`, `url_status`,
  `url_verified_at`), IDs/metrics, run usage and JSON `candidates` / `provenance`.
- `LEAD_COLUMNS` (20): outreach list — identity/contact (`full_name`, `email_public`,
  `email_source`, `orcid`), place, output (`citation_count`, `paper_count`, topics,
  `paper_titles`, `papers`), profile link, authorship (schema 3, same four columns as
  researchers). Built on demand from authors with an email.
- `SCHEMA_VERSION` is 3. Old artifacts keep `schema_version` 1 or 2 and render with blank
  venue / authorship fields (the frontend defaults them to 0 and falls back to the plain
  `papers` labels); columns are appended, never reordered.
- `Researcher._venue_ids` (API only, deliberately **not** a CSV column): semicolon-separated ids
  of every venue the researcher published in, all of them, not just the top three. It is the join
  `ResultsView` uses to list a journal's researchers in `VenueDrawer`; the fallback for artifacts
  written before it existed is matching that venue's paper authors against researcher names.
- `Researcher._paper_positions` (API only): the researcher's papers sorted by citations, each
  with `position` (1-based byline slot), `total_authors`, `corresponding`, venue and DOI. This
  is what the invitation brief and the drawer's byline badges read; artifacts written before it
  fall back to `papers` labels without positions.
- `Researcher._affiliations` (API only): institution/country records observed in this run, with
  work counts, latest publication year, and evidence kind. It exposes the affiliation history
  behind the selected country/institution; it is not a claim of current employment.
- Adding a field = `blank_author`/harvester → `dedupe` → `authors.py` counter → row dict →
  `export.py` column → `types.ts` → UI. Missing a step silently drops the value.
- `author_emails` (SQLite, `store.SCHEMA`) is the cross-run **email memory**: key
  `orcid:<id>` or `doi:<doi>|name:<slug>` (arXiv works fall back to `arxiv:<id>|name:<slug>`) →
  `email`, `source`, `updated_at`. Every pass files what it finds (`remember_found_emails`)
  and every run reads it first (`apply_email_memory`), so an address found once is reused
  for free by later searches. It is a cache of published metadata, not a new source: a
  weaker `source` never replaces a stronger one, and nothing is keyed by bare name.
- Outreach lives in four SQLite tables (`store.SCHEMA`), never in the artifact:
  `campaigns` (job_id, name, status `draft|active|paused|done`, JSON `config`),
  `contacts` (status `pending|drafted|approved|sent|replied|bounced|opted_out|do_not_contact`,
  `followups_sent`, `last_sent_at`, `reply_at`/`reply_snippet`/`reply_from`, `bounced_at`,
  `handed_off_at`/`handed_off_to`), `messages` (kind `initial|followup`, `step`,
  status `draft|approved|sending|sent|failed|skipped`, `rfc_message_id` for threading —
  a sent row is never overwritten, a new draft is a new row), and `campaign_events`
  (append-only log). Deleting a job cascades to its campaigns.
- `CampaignConfig` (JSON on the campaign): sender + journal identity, subject/body
  templates with `{placeholders}` (the full set is `campaign_copy.values_for`), `use_llm`,
  `followup_days` (default `[3, 7, 14]`), `auto_draft_followups`, `auto_handoff`,
  `handoff_email`, `daily_cap`, `delay_seconds`, `max_initial`.
- Secrets (SMTP/IMAP passwords, provider keys) live only in `data/local.json` (mode 0600,
  written under `local_lock`). The API returns `password_set` + a masked `password_hint`
  and never the value; a **blank** password or key field means "keep what is stored".

## Rules that matter

- Free/keyless only. No scraping. Emails come **only** from published metadata:
  affiliation text, the ORCID public record attached to the author's iD (the iD may
  come from the author's OpenAlex record when the paper omits it), PMC full text where
  the corresponding-author address is linked to that author, and the paper's own arXiv
  or open-access PDF text (Unpaywall supplies the free copy of the exact DOI). Attribute
  conservatively (surname in local part, "electronic address" marker, corresponding
  author, exact ORCID iD, or a unique given name). Never guess or invent an address.
  `email_source` records which of `affiliation` / `orcid` / `pmc` / `arxiv` / `pdf` /
  `web` produced each address. To chase missing emails on an existing run use
  `scripts/find_emails.py` (`--deep` doubles the caps, `--all` removes them); it writes
  back to the artifact and CSVs.
- Sources degrade, they don't fail: one dead API must not fail a job.
- Email caps **auto-scale to the run** (the setting is a floor, not a truncation), so the
  real bound is `email_pass_budget_seconds` — a wall-clock budget per pass (default 240s,
  `0` = unlimited). `find_emails.py --deep` doubles it, `--all` removes it. Don't
  reintroduce a hard count that silently skips half a big run's papers.
- PDF email lookups must try **every** known free copy (OpenAlex `pdf_urls` → Europe PMC
  links → Unpaywall) and must cache misses keyed by the URL set, not by the DOI alone —
  otherwise a copy discovered later is suppressed by an older miss.
- Search filters are evidenced too: `countries` (ISO-3166) reads only the author institution
  records a source reported, and `work_types` (`article`/`preprint`/`conference`/`review`/`book`)
  refine the work's own type with its venue type. A work with no institution is dropped by a
  country filter and counted as `unknown_country`, never credited to a country. A selected
  country also scopes the **rows** (`scope_rows_to_countries`): researchers and paper rows
  whose own institution is elsewhere are dropped, never merely their works. `email_only`
  then keeps only rows with a published address. `depth` (1–4: quick / standard /
  exhaustive / maximum)
  only changes breadth (per-source caps 50/100/200, OpenAlex pages 1/2/6); `deep` remains a
  legacy alias for depth 3.
- `SOURCES` in `lib/format.ts` must stay in sync with `ALL_SOURCES` in `agents/plan.py`.
- Caches and exports live under `data/`; exports are written per job id and deleted with
  the job.

## Work log (newest first)

- **2026-12-18 — instant repeat search.** `POST /api/jobs` now keys each search by a canonical hash of topic, filters, sources and depth (`SearchPlan.cache_key()`). A matching finished run (`jobs.search_key`, additive column + index; old runs backfilled at startup) returns at once with `{cached: true, stale, finished_at, refresh_id}` and no new job. If the saved run is older than `search_cache_ttl_seconds` (default 24h, env `SEARCH_CACHE_TTL_SECONDS`, 0 disables) a background refresh job starts (deduplicated while one is queued/running). UI opens saved results with a notice; when a stale refresh finishes the view swaps to the fresh run. 3 tests (`test_repeat_search.py`); 270 pass (known `test_one_active_campaign_and_cooldown` still open); `npm run build` passes; verified live on the dev server: same search returned in ~0.2s with the notice.

- **2026-12-18 — live reply detection: two matching paths and the one-line Gmail reply.**
  Two bugs kept a real demo campaign showing "awaiting" (and then the wrong state).
  (1) **Matching** — `_apply_incoming` now has three paths: threading headers, the
  sender's address, and — new — the **subject we wrote** (only when exactly one sent
  message carries it). Gmail rewrites `Message-ID` on API sends, so a reply's
  `In-Reply-To`/`References` name ids we never stored; and `find_contact_by_email`
  gained `_bare_address` subaddressing (`name+tag@` ↔ `name@`, RFC 5233), accepted
  only when **one** contact owns the mailbox — two people sharing an address is no
  match, never a guess. (2) **Opt-out misfire** — Gmail's API returns a whole reply
  as **one line** (`mine On <who>, <addr> wrote: > theirs`), so `_own_text`'s
  line-based `>`/`On … wrote:` handling never fired and our own quoted "unsubscribe"
  line counted as theirs: interested replies became `opted_out`. New
  `mailer.cut_quoted` cuts at the quote header wherever it appears (newlines not
  required) and is what both `_own_text` and `campaign_copy.strip_quotes` now use.
  (3) A latent migration bug found while testing: `autonomy/repo.connection()`
  cached readiness by `id(conn)` — `sqlite3.Connection` can't be weak-referenced and
  a new connection can land on a freed one's address, silently skipping `migrate()`
  (`no such table: audit_log`); it now holds the connection itself (`_ready_conn`).
  6 new tests in `test_campaigns.py` (50) and 3 in `test_outreach_tools.py` (11);
  267 pass with only the known `test_one_active_campaign_and_cooldown` failure left
  open; `npm run build` passes. Verified live against the demo campaign
  `cmp_c9028285b3`: all three real replies read as their own words
  ("Thank you for your email", "Hyy…"), contacts flip `sent → replied` with
  `reply_class unclear` (0.45, "needs a human" — rules only, no LLM passed to
  `classify_reply`), the two false `opted_out` contacts + their do-not-contact
  entries were reset, and `auto_handoff` mailed the thread to the handoff address.
  `dry_run` stays `true`.

- **2026-12-18 — saved email templates + an AI writer for them.** New sidebar destination
  **Templates** (bottom of the left rail, `App.tsx` → `TemplatesView.tsx`): four editors
  (invitation subject/body, follow-up subject/body) with placeholder chips that insert at the
  caret, a live two-pane preview rendered with a sample researcher (unknown tags stay visible,
  so a typo shows up there instead of in an inbox), Revert/Save, and a **Write it with AI**
  panel where a free-text instruction (or a preset) is sent with the current templates to the
  configured writer and comes back as an editable suggestion you **Use** or **Discard** —
  nothing is saved until you press Save. Backend `main.py` gained `GET|PUT /api/templates`
  (defaults in `data/local.json` under `email_templates`, `create_campaign` already inherits
  them via `_saved_templates`) and `POST /api/templates/improve`, which prompts with the exact
  placeholder allow-list from `campaign_copy.values_for`, parses fenced/prose JSON, and returns
  a `warnings` string naming any placeholder the model invented. 3 new tests
  (`tests/test_templates.py`) pass; `npm run build` passes; GET/PUT/improve were exercised
  live against a running API (a real rewrite kept `{first_name}`/`{journal}` intact, warnings
  empty). The new screen was not viewed in a browser on this host.
  **The template is now the AI's system prompt:** `_messages()` takes the campaign
  config, and `_system()` appends the saved `subject_template`/`body_template`
  (or `followup_subject`/`followup_body`) to `SYSTEM_PROMPT` as the wording, order
  and tone to follow — the researcher's facts still arrive in the user message, and
  the honesty rules still bind. Before this, an LLM draft ignored the editor's copy
  entirely and only the keyless/fallback path used it. `fill_placeholders()` then
  renders any `{tag}` the model echoed back with `values_for`'s own values, so a
  tag can never reach an inbox (a stray non-tag brace leaves the draft alone).
  4 more tests in `test_campaigns.py` (45 total).
  **Suite hygiene (same day):** four `test_connectors.py` cases took only `local_file` and so
  read the real `data/research_scout.db`, which now holds a live Gmail token — they fail with
  "Stored connector token cannot be decrypted" as soon as anyone connects a mailbox. They take
  `fresh_db` now. One failure is left open on purpose:
  `test_autonomy_safety::test_one_active_campaign_and_cooldown` needs the same person in two
  campaigns, but `campaigns.add_contacts` now dedupes by email/ORCID **across** campaigns —
  policy vs. import needs a decision, not a test edit.

- **2026-12-17 — autonomy engine: durable queue, checkpoints, outbox, safety, goals, ops.**
  `docs/PLAN.md` and `docs/AUTONOMY.md` describe the design and the deferred items.
  New `backend/app/autonomy/` package: `repo.py` (SQLite default; optional Postgres via
  `RESEARCH_SCOUT_DATABASE_URL` + psycopg; versioned migrations with a pre-migration
  copy in `data/backups/`), `queue.py` (`autonomy_jobs`: leases, exponential backoff +
  jitter, Retry-After, dead-letter, idempotency), `checkpoint.py` (pipeline stages saved
  and resumed: plan, harvest, merge, enrich, filter, venues, people, export),
  `breaker.py` (per-host, wired into `core/http.py`), `outbox.py` (message + Message-ID
  persisted before send; recovery checks Sent via `connectors.check_sent_message`,
  else `needs_review` and never resent), `policy.py` (kill switch, dry-run default on,
  daily/domain caps, warm-up, auto-pause on bounce rate >3% after 50 sends or 3
  consecutive hard bounces, one active campaign per person, 90-day cooldown, country
  policy with Germany/unknown = manual review, audit log), `scoring.py` (0..1 relevance
  with topic/recency/authorship/email components, threshold 0.80), `email_checks.py`
  (syntax, MX via dnspython, source age; no SMTP probing), `verify.py` (opt-out line
  required, banned accepted/reviewed claims, quoted/year/citation claims must match
  evidence), `classify.py` (nine reply classes, low confidence escalates, never
  auto-answers, LLM hook optional), `unsubscribe.py` (signed one-click token; HTTPS on
  web, mailto on desktop), `scheduler.py` (reply poll 15m, follow-ups daily, backup
  daily, saved searches weekly), `goals.py` (deterministic search→score→enrich→draft→
  verify→approve→send→triage state machine, levels L0–L3), `health.py` (health snapshot,
  JSON logs, API budgets, SPF/DKIM/DMARC setup check, retention), `api.py` (all
  `/api/autonomy/*`, `/api/goals*`, `/api/scheduler*`, `/api/outbox*`,
  `/api/unsubscribe`, `/api/setup/status`, `/api/maintenance/retention` routes) and
  `cli.py` (`serve|worker|scheduler|tick|health|goals|advance`).
  `campaigns_runner` now gates every send through `policy.policy_check` and the outbox,
  adds `List-Unsubscribe` (and `List-Unsubscribe-Post` for HTTPS) via `mailer`, sends
  with a precomputed deterministic Message-ID, auto-pauses on auth failure, marks
  ambiguous network failures `needs_review`, and classifies replies into
  `contacts.reply_class`/`reply_confidence`. Additive columns on `contacts`:
  `reply_class`, `reply_confidence`, `relevance_score`, `relevance_components`,
  `email_checks`, `verified`. `main.py` lifespan applies migrations, recovers the
  outbox, registers scheduler defaults and starts queue/scheduler/goal loops.
  Frontend: Settings → **Autonomy** tab (`AutonomyPanel.tsx`) now has four sub-tabs:
  **Safety** (kill switch, dry-run, caps, warm-up schedule, cooldown, bounce limits,
  country rules, health, outbox recovery, audit log), **Goals** (`GoalsPanel.tsx`:
  create/list goals, levels L0–L3, advance/pause/resume/delete, stage history),
  **Schedules** (`SchedulerPanel.tsx`: recurring jobs, enable/pause, interval edit,
  saved-search create/delete, run due now) and **Setup & data** (`SetupPanel.tsx`:
  setup checklist, SPF/DKIM/DMARC check, API daily budgets, retention preview/delete).
  `CampaignDetail.tsx` contact panel shows relevance score + components, verified
  badge, email checks (syntax/MX/source age) and reply class/confidence.
  Platform/ops scaffolding: `deploy/Dockerfile`, `deploy/docker-compose.yml` (API,
  worker, scheduler, Postgres, nginx HTTPS), `.github/workflows/ci.yml` (Linux + Windows
  tests, Docker build). Tests: `test_autonomy_core.py` (9), `test_autonomy_safety.py`
  (9), `test_autonomy_quality.py` (9), `test_autonomy_flow.py` (8),
  `test_autonomy_e2e.py` (6, fake SMTP + mocked mailbox, network loss, auth failure,
  429 Retry-After, malformed PDF), `test_autonomy_api.py` (4), and
  `test_pipeline_checkpoint.py` (resume without re-harvest); 252 tests pass and
  `npm run build` passes. Not built/tested: Windows tray/Service/Credential Manager,
  Linux systemd/Secret Service, full multi-user tenancy, signed auto-update, real
  Postgres/Docker run, live OAuth/SMTP; desktop installers were not rebuilt.

- **2026-12-17 — client-outreach tools: opt-out detection, do-not-contact list, contact import, reply composer.**
  (1) **Unsubscribe detection + global suppression**: new SQLite `suppressions` table
  (`email` PK, name, reason, source_campaign_id, created_at) with `campaigns.suppress_email`/
  `remove_suppression`/`is_suppressed`/`list_suppressions`. `core.mailer.detect_opt_out(body)`
  reads only the person's own new text (quoted lines and quoted originals are dropped) and
  matches conservative phrases (`unsubscribe`, `remove me`, `stop emailing`, `do not contact`,
  etc.). In `_apply_incoming` such a reply marks the contact `opted_out`, cancels pending drafts,
  adds the address to the suppression list and logs an `opted_out` event (no handoff).
  `add_contacts` skips suppressed addresses (`suppressed` count); the send loop also skips them.
  Marking a contact `opted_out`/`do_not_contact`/`bounced` in `PATCH .../contacts/{id}` now adds
  them to the same list. Routes: `GET|POST /api/suppressions`, `DELETE /api/suppressions?email=`.
  New Settings tab **Do not contact** (`SuppressionsPanel.tsx`) to add/filter/remove addresses.
  (2) **Add contacts / CSV import**: `campaigns.parse_contacts_text` parses a CSV with an optional
  header (name/email/institution/country/topic, comma/tab/semicolon) or plain lines, drops bad
  emails and fills a blank name from the address local part. New route
  `POST /api/campaigns/{id}/contacts` with `{text}` or `{contacts}` reuses `add_contacts` and logs
  `contacts_added`; the Contacts tab has an **Add contacts** modal with file picker + paste box.
  (3) **Reply composer**: `campaign_copy.template_reply` / `reply_draft` (template, or LLM when a
  writer is active with template fallback) build a short reply thanking the person and offering
  guidelines/link; routes `POST .../contacts/{contact_id}/reply-draft` (never sends) and
  `POST .../contacts/{contact_id}/reply` (sends via `connectors.send_mail` with In-Reply-To /
  References to the last sent message, records a `kind='reply'` sent message via
  `campaigns.record_sent_reply`, logs `reply_sent`; refuses opted-out/bounced contacts). The
  contact panel shows an **Answer this reply** card for replied contacts with editable subject and
  body. `MessageKind` now includes `reply`; `EVENT_LABELS`/`EVENT_DOTS` cover the new events.
  Also made `campaigns_runner._spawn` tolerate a missing event loop (sync tests). 8 new tests in
  `tests/test_outreach_tools.py` (206 total) pass; `npm run build` passes. Live API flow checked
  (suppress → import skips → reply-draft template → send without transport returns 400), then the
  temp campaign and suppression were removed. The Do-not-contact tab was checked headlessly at
  1440×1000; the add-contacts modal and reply composer were not viewed in a browser (no campaign
  existed to open), and a real reply was not sent.

- **2026-12-17 — Claude-style left sidebar, original warm/navy theme restored.** `App.tsx` now
  uses a fixed 232px left sidebar (brand, **New search**, nav items **Search · Dashboard ·
  Outreach**, and pinned at the bottom **Settings**, the account/Sign in row, and provider
  dots). On small screens the sidebar becomes an off-canvas drawer behind a menu button; the
  top header bar is gone. The main content keeps the full remaining width and the full-screen
  drawers from the layout pass. `index.css` is back to the original paper `#faf9f6` / navy
  `#2c4a7c` theme, original 4px controls, and plain warm background, while keeping the semantic
  tint tokens (`good/warn/bad-soft/line`, `info-line`) so components need no hard-coded hex.
  `npm run build` passes; checked headlessly at 1440×1000 (home, results). The mobile drawer
  was not viewed.

- **2026-12-17 — full-screen layout + indigo/mist theme.** Removed every centered `max-w-[1440px]`
  shell limit (`App.tsx`, `ResultsView.tsx`, `RunView.tsx`, `ConnectorsPanel.tsx`,
  `BackupPanel.tsx`): the header, pages, tables, and footer now span the full width with
  `px-4 sm:px-6 lg:px-8` padding. The header has a pill tab nav and gradient brand tile. The
  three right-side drawers (`EvidenceDrawer`, `VenueDrawer`, and the `CampaignDetail` contact
  panel) are now full-screen sheets (no `max-w-[460/520/560px]`, no cut-off right edge) with
  wide two-column content grids on large screens. New palette in `index.css`: cool lavender
  paper `#f3f4fb`, white cards with soft shadows and 14px radius, indigo accent `#5546e8`,
  violet gradient primary buttons, and tinted semantic tokens (`good/warn/bad-soft/line`,
  `info-line`) replacing the hard-coded warm hex classes across components. `npm run build`
  passes; checked headlessly at 1440×1000 (home, results, researcher drawer, Backup and
  Connectors tabs).

- **2026-12-17 — backup & restore.** New `backend/app/backup.py` + `BackupPanel.tsx` (Settings →
  Backup tab): download one `.rsbackup` file with a consistent SQLite snapshot (searches,
  results, saved emails, campaigns, contacts, messages, encrypted connector tokens),
  `data/local.json` (account, writer keys, mail and connector setup), every CSV in
  `data/exports`, and `.env` if present; the HTTP cache is excluded. Optional passphrase
  encrypts the file with AES-256-GCM (PBKDF2-SHA256, 200k iterations); without one it is a
  plain zip. Restore validates the file and database before changing anything, saves a
  pre-restore copy to `data/backups/pre-restore-*.rsbackup` (0600), closes the SQLite
  connection (`store.close_db`), swaps the DB/local/`.env`/exports, and reopens the DB.
  Routes `POST /api/backup` and `POST /api/backup/restore` (base64 JSON); UI shows counts and
  a Reload app button. 4 new tests (`tests/test_backup.py`, 198 total) + `npm run build` pass;
  the Backup tab was not viewed in a browser.

- **2026-12-17 — optional Google login + Claude-style connectors list.** New
  `backend/app/account.py` + `frontend/src/components/LoginGate.tsx`: the app opens on a
  "Continue with Google" / "Skip for now" gate; skip is remembered in `data/local.json`,
  login stores a local account (`usr_…` id from the Google `sub`/email, name, picture) and
  the header shows the email/avatar + Sign out. Routes `GET /api/account`, `POST
  /api/account/skip`, `POST /api/account/logout`; `oauth.PROVIDERS` gained `google_login`
  (openid/email/profile) and `oauth.complete` signs in on login, and signs in from Gmail or
  Google Drive connect when no account exists. `campaign_send` now refuses Gmail sending
  unless an account is signed in. `ConnectorsPanel` is a flat Claude-style list: logo tile,
  "Connector · By <owner>", Active / Not active sections, Connect button, connected `⋯` menu
  (Reconnect / Test / Setup / Disconnect), toast, Setup hides OAuth client fields when the
  app's client is configured. 4 new tests (`tests/test_account.py`, 194 total) + `npm run
  build` pass; live Google consent and the new screens were not viewed in a browser.

- **2026-12-16 — OAuth 2.0 popup flow: Gmail, Google Drive, Notion.** New `backend/app/oauth.py`
  plus `/api/auth/{provider}/login|callback|disconnect` routes and a COOP middleware
  (`Cross-Origin-Opener-Policy: same-origin-allow-popups`, so `window.opener` survives the
  redirects). Login creates a single-use, 10-minute CSRF `state` bound to provider, redirect
  URI and opener origin; Google gets `access_type=offline`, `prompt=consent`, Gmail send/read
  scopes or the Drive scope; Notion uses its OAuth URL with owner=user. The callback
  validates/consumes state, exchanges the code, encrypts access + refresh tokens with
  `cryptography.fernet` (`TOKEN_ENCRYPTION_KEY`, or an auto-generated key in `local.json`
  when unset), stores them in the new SQLite `connector_tokens` table keyed by provider and
  `user_key` (the app's existing SQLite DB stands in for PostgreSQL — no Postgres server in
  web/desktop builds), and returns minimal HTML that posts `{type:'OAUTH_SUCCESS', provider}`
  to the opener origin and closes itself. `oauth.get_access_token` / `refresh_tokens` refresh
  expired Google tokens; `/api/auth/{provider}/disconnect` revokes the Google token and
  deletes the row (Notion has no revoke endpoint). Connectors panel: Google Drive + Notion
  cards; Connect synchronously opens a centred 500×650 popup at
  `/api/auth/{provider}/login?origin=…`; the message listener checks the origin and
  reloads state; Disconnect uses the new endpoint. `cryptography>=43` added to
  `pyproject.toml`, `.env.example` lists `NOTION_CLIENT_ID/SECRET` and
  `TOKEN_ENCRYPTION_KEY`. Tests: `tests/test_oauth_flow.py` (8) + existing connector tests
  pass (18); `npm run build` passes. Live Google/Notion consent and the browser UI were not
  tested (no client credentials on this host); desktop installers are not rebuilt.

- **2026-12-16 — connectors: Gmail, Google Sheets, Google Calendar, Outlook, Slack, webhook.**
  New `backend/app/connectors.py` + `ConnectorsPanel.tsx` (Settings → Connectors tab):
  connect external services once (Google OAuth shared by Gmail/Sheets/Calendar, Microsoft
  OAuth for Outlook, tokens/webhook URLs for Slack and a custom webhook), all credentials in
  `data/local.json` with masked hints only. Sending and reply reading now resolve through
  `connectors.send_mail` / `poll_mailbox` according to `mail_transport` (`auto` prefers a
  connected mailbox connector, else SMTP+IMAP), so campaigns, hand-off, ticker and
  Check replies work with Gmail/Outlook without SMTP/IMAP. Actions: push a run
  (researchers/leads/papers/venues) or a campaign contact tracker to Google Sheets
  (`Send to Sheets` button in ResultsView, `Sheet` button in CampaignDetail); create
  follow-up and review reminders in Google Calendar; post campaign summaries to Slack or
  a custom webhook. Drafts can be flagged for verification (`Mark for review`, optional
  note) — a flagged approval drops back to draft; `messages.needs_review`/`review_note`
  columns are migrated additively and shown in campaign stats, Sheets sync and review
  notices. 10 new tests (`test_connectors.py`, 182 total) + `npm run build` pass. OAuth
  completion was not exercised live against Google/Microsoft (no client credentials on
  this host); the redirect URI is shown on each card.
  **Follow-up (same day):** Settings now has two tabs — **AI writer** (plus Sender &
  journal identity) and **Connectors**; the SMTP/IMAP forms are gone from the UI (backend
  routes and env fallback stay). Connectors are shown Claude-style as a grid of cards:
  Connect opens a centred OAuth popup, the callback page posts a message and closes
  itself, and the panel polls until the account is connected. OAuth client ID/secret
  and the redirect URI sit under each card's **Setup** disclosure.

- **2026-12-12 — UX pass for large runs: say what a run will reach.** (1) `SearchForm` now
  shows, live under the controls, **what the chosen depth and size actually reach**
  ("up to ~6,200 works from 8 sources"), derived from a front-end mirror of
  `plan.DEPTH_LIMITS`; the depth hint is no longer hidden below `lg`, Maximum is flagged as
  the slowest run, the silent size bump to 2,000 is reported (and clears when the user
  picks their own number), and the form says that **Email mandatory** hides people with no
  published address — the trap where "Maximum" returns a short list. The misleading
  "Works per source" label became **Max works** with a hint explaining the OpenAlex 2× rule.
  (2) `ResultsView`: the table scrolls back to the top on page/batch/tab change (it used to
  keep the old scroll offset), and an empty table with the email filter on now explains
  that the run *did* find people who publish no address, with **Show all researchers** /
  **Reset filters** actions instead of a dead end. **Escape** closes the topmost drawer
  (previously mouse-only), and both drawers are `role="dialog" aria-modal` with a name.
  `npm run build` passes; the desktop bundles were rebuilt. The new layout was not viewed
  in a browser on this host — the copy/behaviour changes are type-checked only.

- **2026-12-12 — "maximum" depth: the whole person pool, and a keyless paging fix.**
  Depth 4 (`MAX_DEPTH`, `DEPTH_LIMITS[4] = (600, 30)`) asks 600 works per non-OpenAlex
  source and 30 OpenAlex pages, and when the caller gives no `max_works` it uses the new
  ceiling (`max_works_cap` 1000 → 8000) instead of the standard 200. The UI exposes it as
  **Maximum** and lifts the size select to 8000 (it snaps to 2000 when chosen), and the
  email passes get a depth-scaled wall-clock budget (`pipeline.EMAIL_BUDGET_BY_DEPTH`:
  120 / 240 / 480 / 1200s) instead of one fixed number that would cut a big run short.
  Found and fixed while measuring: **OpenAlex now refuses cursor paging past page 1
  without an API key** ("API key required for cursor paging"), which silently capped every
  deep run at ~200 works. `tools/openalex._page` now uses numbered `page=` paging when no
  key is configured (and falls back to it if a cursor request is refused), which works up
  to the 10,000th result — more than a maximum run asks for. Measured on "perovskite solar
  cell stability" (2022–2026): depth 2 → 190 works / 1,210 distinct authors; depth 4 →
  3,856 works / 29,926 author slots / **14,298 distinct authors** in 69s, no key. 1 new test
  (171 total), `npm run build` passes. A free `OPENALEX_KEY` still raises the rate to 30/s
  and unlocks cursor paging past 10,000.

- **2026-12-12 — email coverage push: more copies, more identifiers, memory across runs.**
  Four keyless, conservative changes. (1) **Every free PDF copy**: OpenAlex now requests
  `best_oa_location` + `locations` (`pdf_urls` on the work, unioned by dedupe) and
  `core/pdf.py` tries OpenAlex's copies, Europe PMC's links and Unpaywall's locations in
  turn — one dead publisher 403 no longer hides a readable repository copy. PDFs are read
  for 4 pages instead of 2–3, with a plain-then-`layout` extraction retry that rescues LaTeX
  PDFs where the default reader returns nothing; misses are cached against the URL set so a
  newly discovered copy is not blocked by an older miss (`pdf-emails:v2:` for arXiv).
  (2) **Europe PMC DOI → PMCID** (`core/pmc.lookup_doi`) before the PMC pass, which unlocks
  the existing JATS parser for works whose harvest record carried no PMCID, and adds their
  free PDF links. (3) **Cross-run email memory**: new `author_emails` table keyed by ORCID
  and by `doi|name-slug`; every pass files what it finds and every run reads it first
  (`memory` in the enrich event). (4) **Auto-scaled caps + a wall-clock budget**: a cap is a
  floor now, each pass stops *starting* lookups after `email_pass_budget_seconds` (240s;
  `--deep` ×2, `--all` off), and candidates are ordered by how many authors still lack an
  address rather than by citations. Measured: job `2d233b639b87` gained 91 researchers from
  120 works (508 → 599, orcid 87 / pmc 4); a 40-work sweep reused 4 addresses from memory
  and added 31 more in 4s; a fresh 2-source "perovskite" run reached 224/1399 (16%) with
  `pdf` 15 now contributing. Rejected after measuring, not guessing: Wikidata `P968` (only
  2,515 people worldwide carry P968+P496), bioRxiv/medRxiv PDFs (Cloudflare 403), Europe PMC
  `fullTextXML` (hangs). 14 new tests (`tests/test_email_coverage.py`, 170 total) pass twice
  in a row; `find_emails.py` write-back verified on a live job.

- **2026-12-12 — installable builds in `release/`.** `release/build-linux.sh` and
  `release/build-windows.ps1` wrap the existing desktop pipeline (no fork of `desktop/`):
  each run rebuilds frontend → PyInstaller → `tauri build` and copies the bundles into
  `release/linux` / `release/windows` with a `BUILD_INFO.txt` (utc time, commit, host).
  Linux asks for `appimage,deb` and adds `rpm` only when `rpmbuild` is installed; the
  AppImage is the portable option for both Ubuntu and Fedora. Generated errors stay out
  of git (`release/linux`, `release/windows` ignored). CI now also builds on every branch
  push (not just tags) and a tag run attaches the installers to a draft GitHub Release.
  Verified: full local rebuild produced a 145 MB AppImage + 41 MB `.deb`; the frozen
  backend staged into the bundle answers `/api/health` and serves the UI (200) from an
  isolated `RESEARCH_SCOUT_HOME`. The GUI itself was not launched (no display/xvfb here).
  Windows installers still need Windows or CI — Tauri does not cross-build MSI/NSIS.

- **2026-12-12 — desktop apps: AppImage (Linux) + installers (Windows), shell in Rust.**
  New `desktop/` Tauri v2 app wraps the existing stack instead of rewriting it: the React
  UI builds in a **desktop mode** (`npm run build:desktop`, `frontend/.env.desktop` sets
  `VITE_API_BASE=""` → every call is same-origin) and the FastAPI backend is frozen with
  PyInstaller **onedir** (one killable process, no `/tmp` extraction; `--collect-submodules
  uvicorn`, UI + `find_emails.py` as data). `backend/scripts/frozen_app.py` is the frozen
  entry — it serves on `RESEARCH_SCOUT_PORT` or re-runs the bundled sweep when invoked
  `--find-emails …` (`main.py` spawns that flag instead of the script when `FROZEN`).
  `app/config.py` gained frozen mode: `DATA_DIR`/`DIST_DIR`/`ENV_FILE`/`SCRIPTS_DIR`
  re-root to `~/.local/share/research-scout` (Windows `%APPDATA%\ResearchScout`, macOS
  `~/Library/Application Support/ResearchScout`; `RESEARCH_SCOUT_HOME` overrides), so a
  packaged run never touches the repo and can keep a `.env` in its data folder. The Rust
  shell (`desktop/src-tauri/src/main.rs`) picks a free loopback port, spawns the backend
  with its data dir (stdout/stderr → `backend.log`), gates the hidden window on
  `/api/health` (90s), then navigates to `http://127.0.0.1:<port>/`; closing the window
  kills the backend process group (`kill -TERM -pid` / `taskkill /T`) — and so does a
  signal (`ctrlc` handler: SIGTERM/SIGINT would otherwise orphan the backend, verified
  live) — and a startup failure lands on a readable error page. Build: `desktop/build.sh` (Linux) /
  `build.ps1` (Windows) = frontend → PyInstaller → stage into `src-tauri/resources/backend`
  → `tauri build`; icons from `make_icon.py` + `npx tauri icon`. CI
  `.github/workflows/desktop.yml` builds the AppImage (ubuntu-22.04) and `.msi` + NSIS
  `.exe` (windows-latest) on `v*` tags. Verified locally: 156 tests pass, frozen binary
  serves health + UI from an isolated data dir, `--find-emails` flag works, desktop bundle
  contains no baked `127.0.0.1:8000`, full `tauri build` produces the AppImage.

- **2026-12-11 — outreach: reviewed mail campaigns with reply tracking.** New top-level
  nav **Search · Dashboard · Outreach · Settings** (App.tsx), plus a **Start outreach**
  button on a finished run that opens the create form with that run preselected. Backend:
  `campaigns.py` (four new tables, contact state machine
  `pending→drafted→approved→sent→replied/bounced/opted_out/do_not_contact` with
  `handed_off_*` as separate columns, message state machine `draft→approved→sending→sent/failed/skipped`,
  `due_followups` on `followup_days=[3,7,14]`, `update_message` — a draft can be edited and an
  edited approval drops back to draft, but a **sent** message is immutable), `campaigns_runner.py`
  (draft worker with LLM→template fallback and concurrency 6, send queue with daily cap +
  delay + threading headers + permanent-bounce detection, IMAP reply matching
  In-Reply-To/References → sender address → DSN body for bounces, auto-replies counted
  separately and never as responses, hand-off emails quoting the thread),
  `core/mailer.py` (SMTP/IMAP transport, `classify()`, credentials in `data/local.json`
  mode 0600 — blank password means "unchanged", never "cleared"), and
  `agents/campaign_copy.py` (invitation/follow-up copy that never implies acceptance or
  review, always ends with an opt-out line). Routes: settings + SMTP/IMAP tests,
  `/api/writers` (LLM key save/test/remove), `/api/dashboard`, campaigns CRUD, contacts,
  draft/approve/send/followups/poll/handoff, activity, messages incl. `PATCH …/messages/{id}`,
  campaign export. Frontend: `DashboardView` (funnel + response rate + activity),
  `CampaignsView`, `CampaignDetail` (Contacts with filter/search/panel + thread, Review with
  editable subject/body → save → approve → regenerate, Activity), `SettingsView` (sender +
  journal, SMTP/IMAP forms with live tests, writer keys, readiness checklist). 40 new tests
  (156 total), `npm run build` passes. Two bugs found while wiring it up and fixed:
  every IMAP save used to wipe the UID cursor (replaying the whole mailbox as new replies —
  the cursor now resets only when host/user/folder/port/ssl actually change), and a blank
  writer key used to overwrite the stored one.

- **2026-12-09 — live activity feed: show what the run is visiting.** The run view now
  streams every resource a job reads, Claude-Code style. `core/activity.py` binds the job
  id in a contextvar (child harvest tasks inherit it) and `core/http.py::send` records
  each request as an `activity` event — `GET api.openalex.org/works?… · 200 · 184 ms`,
  `from cache`, or the error name — so harvesters, OpenAlex/ORCID/PMC/arXiv-PDF
  enrichment, Unpaywall and venue URL probes all appear without any harvester knowing
  about the feed; `post_json` and the Tavily/Serper calls go through `send` too, and
  `pipeline._progress` tags each visit with its stage (cap 4000 visits/job, never raises
  into a fetch). `RunView` splits `activity` events out of the stage log and renders a
  **Visiting resources** card: request count, top-host chips, stage dividers, a 40-line
  auto-scrolling tail coloured by status (2xx good / 4xx warn / 5xx bad / error red /
  cached faint), consecutive identical requests collapsed to `×N`, and the active stage's
  newest URL under its row; the event log keeps stage events only. 5 new tests
  (`tests/test_activity.py`, 116 total) + `npm run build` pass; verified headlessly on a
  live run (1,062 requests — eutils, ORCID, Unpaywall, arXiv PDFs, publisher sites with
  403s) at 1280px and 400px with no console errors.

- **2026-12-09 — email mandatory + email-first sets.** Email is now the default requirement:
  a prominent **Email mandatory** pill on `SearchForm` (default **on**, same state as the
  Advanced "Only published emails" checkbox) sends `email_only: true`, so a run keeps only
  researchers with a published address (clear failure message if none survive). Results side:
  an **Email-first** ordering (default on, `researcher-atlas:email-first`) puts everyone with
  an address ahead of everyone without, inside the chosen sort, so batches 1…N are contactable
  — verified on `44acb1aa342c`: batch 1 = 300/300 with email, contiguous prefix, toggling off
  changes the order. The batch bar now reports **`364 with email → 1 full set of 300 ·
  contactable first`** (full sets = `floor(filtered with email / batch size)`), batch size
  gained **500** (100/300/500/600/1000), and a second **Deep sweep (no caps)** button calls
  `POST …/find-emails?all=1` (new `all` query arg → `scripts/find_emails.py --all`, every
  per-pass cap removed) with the live log tail shown while it runs. 111 tests + `npm run
  build` pass; headless checks: sets summary, email-first prefix/toggle, `all=1` sweep exits 0,
  `email_only` in the job payload, zero console errors.

- **2026-12-09 — outreach batches, invitation brief, authorship fields.** Built for chasing
  ~3,000 invitations a day. (1) **Batches** on the Researchers tab: size 100/300/600/1000
  (default 300, persisted in localStorage), `‹ Batch 3 of 10 ›` jump, "601–900 of 2,669",
  per-batch "287/300 with email · 13 missing in run", **Copy emails (batch)**, **Batch CSV**
  (client-side, underscore fields excluded), and a **Find missing emails** button that
  `POST /api/jobs/{id}/find-emails` (spawns `scripts/find_emails.py`, `limit`/`deep` args,
  idempotent while running), polls `GET …/find-emails` every 2.5s for the parsed
  `before → after` gains and reloads rows when it finishes. A **Missing email** filter toggle
  (mutually exclusive with "With email") targets the gaps. (2) **Invitation brief** in
  `EvidenceDrawer`: the localStorage template rendered with this person's evidenced fields
  (new `lib/brief.ts` — `briefFields`/`renderTemplate`/`llmBrief`/`briefJson`), **Brief** and
  **JSON** copy buttons for piping straight into an LLM, a **Template** editor with
  placeholder chips + reset, and authorship stats. (3) **Authorship**: `authors.py` tracks each
  cluster's byline slot per paper → schema-3 columns `first_author_papers`,
  `last_author_papers`, `corresponding_papers`, `author_position_summary` on researchers.csv
  and leads.csv, plus API-only `_paper_positions` (position/total/corresponding/venue/DOI per
  paper, most-cited first); Papers table and the drawer show "1st author … 5th author" badges
  (`ordinal`/`authorSlot` in `format.ts`). 6 new tests (111 total) + frontend build pass;
  verified headlessly: live run `09e38d3efda5` (230 rows, all schema-3 fields, finder sweep
  exit 0) and old-schema run `44acb1aa342c` (2,669 researchers → 9×300 / 5×600 batches, no
  console errors).

- **2026-12-08 — Venues tab shows the people, not just the venue.** Clicking a venue row (or its
  researchers count) opens `VenueDrawer`: the venue's researchers with **names, public emails and
  provenance**, institution, country, paper and citation counts — filterable, with a "with email"
  toggle and a "copy N emails" button — plus every paper of that venue with each author and their
  email, the run stats (papers/authors in run, works, citations, h-index, APC) and the venue's
  topics. Clicking a researcher there opens their `EvidenceDrawer` on top. Join: `authors.py`
  now writes `_venue_ids` (all venue ids of a researcher's papers, API-only, not a CSV column),
  `ResultsView` inverts it into `venue_id → researchers`; artifacts written before it fall back to
  matching the venue's paper authors against researcher names (`lib/format.ts` `nameKey`).
  `EmailCell` moved from `ResultsView` into `ui.tsx` for reuse. 1 new test (105 total), frontend
  build passes; verified headlessly against a fresh run (`44acb1aa342c`: arXiv → 339 researchers,
  67 emails) and a pre-`_venue_ids` run (`93a8e058a549`: Heliyon → 4/4 matched).

- **2026-12-08 — email coverage fix: the arXiv pass was blind to most ML papers.**
  `dedupe` now derives `arxiv_id` from a `10.48550/arxiv.*` DOI (and `find_emails` does the
  same when rebuilding works from stored rows), so a work harvested with only the arXiv DOI
  reaches the arXiv PDF pass — the richest free source: on the 717-work LoRA job, 90 works
  were affected. Caps were raised (ORCID 900, PMC 250, arXiv 120, PDF 150, OpenAlex work
  cap `enrich_openalex_works_limit` 5000 instead of a hard-coded 400 works with no authors
  but DOI lookups), PDF downloads are bounded at `email_pdf_timeout` (12s) so a hanging
  publisher cannot stall a pass, and `find_emails.py --all` removes every cap. Measured on
  job `ea6334541edd` (717 works): 196 → 357 researchers with a public address in 163s
  (ORCID 104, arXiv 42, PDF 10, PMC 8). Live checks: ORCID's keyless `doi-self:` search
  returns the authors of a DOI (good for ORCID coverage, but their public emails are
  empty in practice); OpenReview `/profiles` is behind a challenge, arXiv HTML full text
  carries no addresses, bioRxiv JATS is Cloudflare-blocked, and Europe PMC's
  `fullTextXML` hangs from this host — all rejected.

- **2026-12-08 — email coverage: every free path, plus a finder tool.** Added
  `fill_orcids` (bulk OpenAlex author records → ORCID; 56/60 records carried one in a live
  check) so the ORCID pass sees authors whose papers omit the iD, a fifth free pass that
  reads the paper's own **open-access PDF** through Unpaywall (`core/pdf.emails_for_doi`,
  capped at 40 works / 3 concurrent / 25 MB / 4 failures, cached per DOI), and ORCID /
  OpenAlex-ID backfilling in `core/dedupe.py` so a losing source's identifiers are no longer
  thrown away. New `email_source` value `pdf`, config bounds
  (`email_openalex_orcid_limit`, `email_pdf_*`), `get_json(retries=)`, `fetch_bytes(max_bytes=)`,
  and `api.unpaywall.org` in `HOST_RATES`. New `scripts/find_emails.py` re-runs every pass on a
  finished run (rebuilds works from stored paper rows, looks up PMCID/arXiv/ORCID by DOI,
  refuses ambiguous namesakes, keeps the stronger provenance) and rewrites the artifact and
  CSVs. DOAJ author `email` and HAL `authEmail_s` were checked live and are empty in practice,
  so they stay out. 102 tests pass; frontend build passes; live dry run on the 8308-researcher
  job found 16 new researchers from 60 works, and a fresh 3-source run reached 15.8% coverage.

- **2026-12-08 — strict country scoping + outreach list.** A country selection now scopes the
  people, not just the works: `core/workfilter.scope_rows_to_countries` drops researchers and
  paper rows whose own institution is outside the selected countries (and counts rows with no
  country) after author clustering. New `email_only` job flag keeps only researchers with a
  published address. New `leads.csv` (`LEAD_COLUMNS`, `?view=leads`, `lead_rows`) and a Leads
  CSV button; `backend/scripts/outreach.py` turns a finished run into personalised
  journal-invitation `.eml` drafts and a CSV, with SMTP sending gated behind `--send --yes`
  and `SMTP_*` env vars. 2 new tests (95 total); frontend build passes; draft generation
  verified against an existing run. The publisher/indexing catalogue in the request was not
  wired in: it is not source data and its entries are not free/keyless APIs.

- **2026-12-07 — search filters and depth.** New pre-search options: **country** (multi-select
  picker over `GET /api/countries`, ISO-3166, pushed down to OpenAlex as
  `authorships.institutions.country_code` and enforced for every source) and **publication
  types** (articles, preprints, conference papers, reviews, book chapters). `core/workfilter.py`
  maps raw types to buckets, refines a generic "article" with the venue type (conference
  proceedings, preprint servers) and reads countries only from reported institutions, counting
  works with none as `unknown_country`. Added a three-level **depth** (Quick 50/source + 1
  OpenAlex page, Standard 100 + 2, Exhaustive 200 + 6 and 2× the OpenAlex ceiling) with `deep`
  kept as a legacy alias, and a `filtering` pipeline stage. Coverage gains a `filters` block
  (kept/dropped, type counts) and a Search-filters card; an empty post-filter set fails with a
  clear message. 11 new tests (93 total) + frontend build pass.

- **2026-12-07 — URL verification tuning.** HTTP 403 is now its own `blocked` status (a bot
  wall, kept and flagged) and is no longer retried with GET, which removes a wasted request
  per publisher. Verification concurrency is 8 and a run verifies at most 150 venues,
  highest-evidence first (`url_blocked` / `url_skipped` in coverage).
- **2026-12-07 — venue dimension, phases B–E.** Added `agents/venue_enrich.py` (bulk OpenAlex
  `/sources` by ID/ISSN, DOAJ `/search/journals` by ISSN, Diamond truth table, run-usage
  counts), `agents/venue_urls.py` (Wikidata P856, HEAD/GET verification with 5s timeout,
  concurrency 8, 403 = `blocked` and a 30-day URL-hash cache), the `venues:resolve/enrich/verify` pipeline
  stages, venue columns on researchers/papers, `venues.csv`, `GET .../venues`,
  `schema_version` 2 (old artifacts default to 1) and two provider dots. UI: Venues tab with
  type/Diamond/site filters, venue cells in both tables, a venue section in the evidence
  drawer and a venue coverage card. Venue enrichment is on by default and can be disabled
  per run (`venue_enrich`). 44 new tests (79 total); frontend build passes; live checks of
  OpenAlex sources, DOAJ journals and URL verification succeeded.

- **2026-12-07 — venue dimension, phase A (model + clustering).** New `core/venues.py`:
  `VenueSignal` extraction from each work's `venue_meta`, name/ISSN normalisation, the
  static preprint-server table (21 servers incl. arXiv, bioRxiv, medRxiv, SSRN, OSF),
  `VenueRecord` (35-column `venues.csv` contract in `export.py`) and ISSN-first clustering
  (`venue_id` hashed from the strongest identity). Harvesters now record `venue_meta`
  (ISSN-L/ISSNs/eISSN/publisher/OpenAlex source ID/type hints) and dedupe unions it;
  existing `venue` columns and author/country/email logic are untouched. Fuzzy name
  matches never finalise: they surface as `ambiguous` + `candidates`. 17 new tests
  (52 total at the time); phases B–E are recorded in the entry above.

- **2026-11-27 — results UI clarity pass.** Researchers and papers now sort by citations
  (highest first) by default, with a rank column and an explicit sort caption. Added a
  dedicated **Email** column with a mail icon and provenance badge, a "With email" filter,
  and a prominent email card in the evidence drawer. Removed the duplicate stats row and
  duplicate New search action, collapsed table columns responsively (email moves under the
  name on phones), darkened the `faint` token for readable small text, and fixed the drawer
  sitting behind the sticky header. 35 tests + frontend build pass.
- **2026-11-27 — free email enrichment.** Added `core/orcid.py` (public ORCID profiles),
  `core/pmc.py` (PMC full-text JATS via NCBI efetch), and `core/pdf.py` (arXiv PDF text via
  `pypdf`); `agents/email_enrich.py` runs all three in parallel and keeps the optional web
  search last. Captured `pmcid` across OpenAlex/PubMed/Europe PMC and through dedupe.
  Added `email_source` / `author_email_source` provenance columns (`affiliation`, `orcid`,
  `pmc`, `arxiv`, `web`), UI source badges, an email-evidence coverage card,
  `scripts/email_probe.py`, `docs/EMAIL_SOURCES.md`, and the `email-harvesting` skill.
  Live probes: "perovskite stability" 928 researchers, 6.6% → 14.4% (ORCID 38, PMC 35);
  "federated learning" 1918 researchers, 10.5% with email (ORCID 39, PMC 64, arXiv 36) in
  3 s warm. 14 new tests (35 total).
- **2026-11-27 — email harvesting.** `core/emails.py` + `attach_author_emails` in the
  pipeline; OpenAlex/PubMed collect `affiliations`; `author_email` in `papers.csv`,
  `email_public` in `researchers.csv`; mailto links + search in the UI; 3 email tests.
  Live 4-source run: 2518 researchers, 122 with email (4.8%).
- **2026-11-27 — web email enrichment agent.** `agents/email_search.py` searches
  Tavily/Serper by person name + institution and applies the same conservative
  attribution rules; wired into the pipeline as an optional stage (no key = skip);
  3 tests. `.env.example` updated.
- **2026-11-27 — `run.sh`.** One-command dev launcher: preflight, port checks,
  `API_PORT`/`WEB_PORT`, process-group teardown.
- **2026-11-27 — light "Researcher Atlas" restyle.** Full frontend retheme
  (`index.css`, all components, `index.html`): navy accent, serif brand, table-first.
- **2026-11-27 — three new sources.** PubMed, DOAJ, HAL wired through
  `ALL_SOURCES`, `HARVESTERS`, probes, host rates, quality weights, docs.
- **2026-11-27 — `store.delete_job` fix.** Deleted `jobs` by `id`, events/artifacts by
  `job_id`.
- No commit has been made; the tree is dirty on purpose.
