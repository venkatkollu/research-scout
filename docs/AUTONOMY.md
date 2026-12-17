# Autonomy operations

Research Scout can run a campaign goal without a person clicking each step, inside
fixed safety limits. See `docs/PLAN.md` for what was planned and what is deferred.

## Core pieces

| Piece | File | Notes |
| --- | --- | --- |
| Repository + migrations | `backend/app/autonomy/repo.py` | SQLite by default; Postgres when `RESEARCH_SCOUT_DATABASE_URL` is set and `psycopg` installed. Pre-migration copy to `data/backups/`. |
| Durable job queue | `backend/app/autonomy/queue.py` | states queued/running/done/dead_letter, leases, exponential backoff + jitter, Retry-After, idempotency key. |
| Stage checkpoints | `backend/app/autonomy/checkpoint.py` | `pipeline.py` saves/loads plan, harvest, merge, enrich, filter, venues, people, export. |
| Circuit breaker | `backend/app/autonomy/breaker.py` | wired into `core/http.py` per host; opens after 5 failures for 300s. |
| Send outbox | `backend/app/autonomy/outbox.py` | message + Message-ID saved before transport; recovery checks Sent folder, else `needs_review` (never resent). |
| Safety policy | `backend/app/autonomy/policy.py` | kill switch, dry-run (default on), caps, warm-up, auto-pause, cooldown, one active campaign per person, country policy, audit log. |
| Relevance scoring | `backend/app/autonomy/scoring.py` | deterministic score 0..1 with stored components; threshold 0.80. |
| Email checks | `backend/app/autonomy/email_checks.py` | syntax, MX (dnspython), source age. No SMTP probing. |
| Draft verification | `backend/app/autonomy/verify.py` | opt-out line required, banned acceptance/review claims, quoted/numeric/year claims must map to evidence. |
| Reply classes | `backend/app/autonomy/classify.py` | interested, later, declined, wrong_person, out_of_office, bounce, unsubscribe, question, unclear; low confidence escalates. |
| Scheduler | `backend/app/autonomy/scheduler.py` | reply poll 15m, follow-ups daily, backup daily, saved searches weekly (recent-year window). |
| Goals | `backend/app/autonomy/goals.py` | deterministic stages search → score → enrich → draft → verify → approve → send → triage; levels L0–L3. |
| Unsubscribe | `backend/app/autonomy/unsubscribe.py` | signed one-click HTTPS link when `UNSUBSCRIBE_BASE_URL` is set; `mailto:` fallback on desktop. |
| API | `backend/app/autonomy/api.py` | `/api/autonomy/*`, `/api/goals*`, `/api/scheduler*`, `/api/outbox*`, `/api/unsubscribe`, `/api/setup/status`, `/api/maintenance/retention`. |
| CLI | `backend/app/autonomy/cli.py` | serve, worker, scheduler, tick, health, goals, advance. |
| Ops | `backend/app/autonomy/health.py` | health snapshot, JSON logs, API budgets, SPF/DKIM/DMARC check, retention. |

## Autonomy levels

| Level | Behaviour |
| --- | --- |
| L0 | Draft only. The goal waits for a human; never sends. |
| L1 (default) | Drafts and verifies, then waits for a human to approve a batch. Approved messages are sent by the goal. |
| L2 | Auto-approves and sends first emails above the relevance threshold (score ≥ 0.80, verified draft, country policy = allow). |
| L3 | L2 plus automatic follow-ups. Replies always escalate to a human. |

## Running

```bash
# API + UI
cd backend && env PYTHONPATH=. .venv/bin/python -m app.autonomy.cli serve --port 8000

# Worker and scheduler (separate processes; the API also runs both in-process)
cd backend && env PYTHONPATH=. .venv/bin/python -m app.autonomy.cli worker
cd backend && env PYTHONPATH=. .venv/bin/python -m app.autonomy.cli scheduler

# One pass (scheduler + queue + active goals) and health
cd backend && env PYTHONPATH=. .venv/bin/python -m app.autonomy.cli tick
cd backend && env PYTHONPATH=. .venv/bin/python -m app.autonomy.cli health
```

Web (Docker Compose, with Postgres + nginx HTTPS):

```bash
cd frontend && npm run build
cd .. && POSTGRES_PASSWORD=change-me UNSUBSCRIBE_BASE_URL=https://your.domain \
  docker compose -f deploy/docker-compose.yml up -d --build
```

Put TLS files at `deploy/certs/fullchain.pem` and `deploy/certs/privkey.pem`.

## Safety defaults

- First launch is **dry-run**: approved messages are logged as dry-run, not sent.
- Germany (`DE`) and unknown-country contacts need human review; blocked countries are
  dropped at send time.
- Global do-not-contact is checked at import, draft and send time.
- Auto-pause: bounce rate > 3% after at least 50 sends, 3 consecutive hard bounces,
  spam complaint, or a mail authentication failure.
- One active campaign per address; 90-day cooldown across campaigns (configurable).
- Every automated decision is written to the audit log with inputs and reason.
- A send whose delivery is unknown after a crash is marked `needs_review` and is not
  resent automatically. Check the Sent folder via Settings → Autonomy →
  “Check uncertain sends” (`POST /api/outbox/recover`).
- Web pages, PDFs and replies are treated as data only. Reply classification returns a
  label; it never triggers tools, edits settings or answers substantive replies.

## Known limits / not built in this pass

- Windows tray app, autostart/Service and Credential Manager are not built.
- Linux systemd user service and Secret Service integration are not built
  (data/local.json mode 0600 remains the secret store; `UNSUBSCRIBE_SECRET` env is
  supported).
- Multi-user web accounts, roles, per-tenant isolation across legacy tables, CSRF
  protection and web rate limiting are not complete. New autonomy tables carry a
  `tenant_id` column defaulting to `local`; existing tables are still SQLite tables.
- Signed auto-update and installer code-signing were not built.
- Live Gmail/Outlook OAuth, real SMTP, real Postgres and the Docker stack were not
  exercised on this host; tests use a fake SMTP server and mocked mailbox.
- `pipeline.py` checkpoints cover plan/harvest/merge/enrich/filter/venues/people/export.
  The intermediate email passes inside enrichment are all-or-nothing per checkpoint.
