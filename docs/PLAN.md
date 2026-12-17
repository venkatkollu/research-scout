# Autonomy plan — Research Scout

Date: 2026-12-17

## 1. Current architecture

- **Backend** (`backend/app`): FastAPI app (`main.py`) with SQLite persistence
  (`store.py`, WAL mode, one shared connection). Search runs are started in-process by
  `main.py` (`asyncio.create_task(run_job(...))`) and write progress to `events`,
  results to `artifacts`, CSVs to `data/exports/`.
- **Pipeline** (`pipeline.py`): plan → harvest (8 free sources) → dedupe → enrich
  (OpenAlex IDs, free email passes) → filter → venues → authors → export. Stages are
  in one function; nothing is checkpointed, and a crash loses the whole run.
- **Outreach** (`campaigns.py`, `campaigns_runner.py`): SQLite tables `campaigns`,
  `contacts`, `messages`, `campaign_events`, `suppressions`. Sending happens in an
  asyncio task created by the API process. A message is marked `sending` before the
  transport call; a crash while `sending` leaves it stuck and the transport result is
  unknown. There is no outbox, no retry queue, no scheduler.
- **Mail** (`core/mailer.py`, `connectors.py`): SMTP/IMAP and Gmail/Outlook OAuth.
  `_build_message` creates a random Message-ID inside the send call. Replies are
  classified only as reply/bounce/auto; opt-out detection exists. No reply classes,
  no draft verification, no relevance score.
- **Safety**: global do-not-contact list (`suppressions`), opt-out detection,
  per-campaign daily cap and delay. No kill switch, dry-run default, bounce-rate
  auto-pause, cross-campaign cooldown, domain cap, warm-up, country policy or audit log.
- **Platforms**: Tauri desktop app starts a frozen FastAPI backend; web dev uses Vite.
  No CLI, no separate worker, no Docker, no scheduler process, no recurring jobs.
- **AI**: optional writer keys; templates always work without a key.

## 2. Gaps against the autonomy brief

1. No durable job queue, leases, retries/backoff, dead-letter, circuit breakers.
2. No checkpoint/resume for search stages.
3. No send outbox; Message-ID is not persisted before send; crash recovery is missing.
4. No scheduler or recurring jobs (saved searches, reply polling, follow-ups, backup).
5. No campaign-goal state machine or autonomy levels L0–L3.
6. Safety gaps: kill switch, dry-run default, warm-up, caps per domain, bounce-rate
   auto-pause, cooldown, one active campaign per person, country policy, audit log.
7. Quality gaps: relevance score, email checks (syntax/MX/source age), draft claim
   verification, reply classification, prompt-injection isolation.
8. Platform gaps: CLI, Windows tray/Service + Credential Manager, systemd + Secret
   Service, Docker Compose with Postgres, web accounts/roles/tenant isolation, CSRF,
   rate limiting, unsubscribe endpoint, offline/autopilot UI notice.
9. Operations gaps: setup wizard, API budgets, expired-token surfacing, health page,
   structured logs, failure notifications, retention/delete-on-request, CI for tests.

## 3. Files to add / change

### New (`backend/app/autonomy/`)

- `repo.py` — repository layer: SQLite (default) and optional Postgres
  (`RESEARCH_SCOUT_DATABASE_URL`), versioned migrations, pre-migration backup.
- `queue.py` — `autonomy_jobs` table, enqueue/claim/heartbeat/complete/fail, backoff
  with jitter, `Retry-After`, dead-letter, worker loop.
- `checkpoint.py` — per-run stage checkpoints.
- `breaker.py` — per-source circuit breaker (persisted).
- `outbox.py` — persist message + Message-ID before send; recovery policy.
- `policy.py` — kill switch, dry-run, caps, warm-up, auto-pause, cooldown, country
  policy, audit log.
- `scoring.py` — relevance score with stored components.
- `email_checks.py` — syntax, MX, source age.
- `verify.py` — draft verification (claims map to evidence, opt-out line, banned claims).
- `classify.py` — rule-based reply classes; optional LLM hook; low confidence → human.
- `goals.py` — campaign goal state machine and autonomy levels.
- `scheduler.py` — recurring jobs and tick loop.
- `unsubscribe.py` — signed one-click tokens, List-Unsubscribe header builder.
- `health.py` — health snapshot, structured log helper, budgets.
- `cli.py` — headless CLI (`serve`, `worker`, `scheduler`, `run`, `health`).

### Changed

- `store.py` — additive columns on `contacts` (`reply_class`, `reply_confidence`,
  `relevance_score`, `relevance_components`), migration entries.
- `pipeline.py` — stage checkpoints; resume from last completed stage.
- `campaigns_runner.py` — send loop uses policy checks, outbox, unsubscribe header;
  reply handling uses classifier; auto-pause checks.
- `core/mailer.py` — accept a precomputed Message-ID; `List-Unsubscribe` header.
- `connectors.py` — pass Message-ID and List-Unsubscribe through Gmail/Outlook/SMTP;
  sent-folder lookup for outbox recovery.
- `core/http.py` — `Retry-After` header parsing retained; circuit breaker around fetch.
- `main.py` — autonomy/goals/scheduler/kill-switch/audit/health/unsubscribe routes;
  start scheduler and job worker in lifespan; default dry-run on first launch.
- `frontend` — Settings → Autonomy panel (kill switch, dry-run, levels, audit).
- `.github/workflows` — test workflow Windows + Linux; Docker image build.

## 4. Migration risks

- Additive tables/columns only. Existing `jobs`, `artifacts`, `campaigns` data stays
  readable. `schema_migrations` records applied versions; a copy of the SQLite file is
  written to `data/backups/` before any new migration runs.
- The outbox addition changes the send path. Existing message rows without outbox
  rows keep working: the send loop creates an outbox row on first attempt.
- A `needs_review` outbox row stops automatic resend; the operator decides.
- Postgres support is implemented in the repository layer for the new autonomy tables;
  the legacy tables still use SQLite. Full web multi-tenancy and Postgres for legacy
  tables remain a follow-up (see §6).
- Fake SMTP/IMAP and mocked APIs are used in tests. No real mail is sent in tests.

## 5. Phase order

1. Job engine, checkpoints, breaker, outbox, crash recovery.
2. Scheduler, recurring jobs, campaign goal state machine.
3. Safety policy, auto-pause, cooldown, country policy, audit log.
4. Relevance scoring, email checks, draft verification, reply classification.
5. Platforms: CLI, unsubscribe, Docker scaffolding. Windows tray/service, systemd,
   full web accounts/tenancy are documented as remaining.
6. Operations: health, budgets, setup DNS check, retention, CI.

## 6. Explicitly deferred / partial (reported in final report)

- Native Windows tray/autostart/Service/Credential Manager and Linux systemd/Secret
  Service integration are not built in this pass.
- Multi-user web accounts, roles and per-tenant isolation across all legacy tables are
  not complete; new autonomy tables carry `tenant_id`, default `local`.
- Signed auto-update and installer signing require keys and were not built.
- Live Gmail/Outlook OAuth and real SMTP were not exercised on this host.
