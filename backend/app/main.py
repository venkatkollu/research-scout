"""FastAPI surface: jobs, SSE progress, results, exports, provider health."""

from __future__ import annotations

import asyncio
import base64
import html as html_lib
import json
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agents import campaign_copy
from .agents.plan import ALL_SOURCES, build_plan
from . import account
from . import backup
from . import campaigns as campaigns_store
from . import campaigns_runner
from . import connectors
from . import oauth
from .config import DATA_DIR, DIST_DIR, EXPORT_DIR, FROZEN, PROJECT_ROOT, settings
from .autonomy import api as autonomy_api
from .autonomy import goals as autonomy_goals
from .autonomy import health as autonomy_health
from .autonomy import outbox as autonomy_outbox
from .autonomy import queue as autonomy_queue
from .autonomy import repo as autonomy_repo
from .autonomy import scheduler as autonomy_scheduler
from .core.countries import country_options
from .core.http import FetchError, close_client, fetch, post_json
from .core import mailer, local as local_store
from .core.local import (
    PRESETS,
    active_writer,
    delete_key,
    get_prefs,
    set_key,
    set_prefs,
    stored_keys,
)
from .pipeline import regenerate_csv, run_job
from .store import (
    add_event,
    cache_clear,
    cache_stats,
    create_job,
    db,
    delete_job,
    find_active_job_for_key,
    find_cached_job,
    get_artifact,
    get_artifact_sections,
    get_events,
    get_job,
    jobs_missing_search_key,
    list_jobs,
    new_id,
    set_job_search_key,
)
from .tools import openalex

TASKS: set[asyncio.Task] = set()


async def _autonomy_search_handler(payload: dict[str, Any]) -> dict[str, Any]:
    await run_job(payload["job_id"], payload["params"])
    return {"job_id": payload["job_id"]}


async def _autonomy_queue_loop(stop: asyncio.Event) -> None:
    await autonomy_queue.worker_loop(
        {"search.run": _autonomy_search_handler}, worker="api", stop=stop,
    )


async def _autonomy_scheduler_loop(stop: asyncio.Event) -> None:
    await autonomy_scheduler.scheduler_loop(stop)


async def _autonomy_goal_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            for goal in autonomy_goals.list_goals(200):
                if goal["state"] == "active":
                    await autonomy_goals.advance_goal(goal["id"])
        except Exception as exc:  # noqa: BLE001 — one bad goal must not stop the loop
            autonomy_health.log_event("error", "goal.loop", error=f"{type(exc).__name__}: {exc}")
        try:
            await asyncio.wait_for(stop.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            pass


def _backfill_search_keys() -> None:
    """Give older saved runs a cache key so repeat searches can reuse them."""
    for row in jobs_missing_search_key():
        try:
            key = build_plan(row["params"]).cache_key()
        except Exception:  # noqa: BLE001 — an old or invalid row must not block startup
            continue
        set_job_search_key(row["id"], key)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db()
    _backfill_search_keys()
    autonomy_repo.connection()  # apply autonomy migrations (backs up first)
    autonomy_scheduler.register_defaults()
    try:
        summary = await autonomy_outbox.recover(connectors.check_sent_message)
        if summary.get("checked"):
            autonomy_health.log_event("info", "outbox.recover", **summary)
    except Exception as exc:  # noqa: BLE001 — recovery must never block startup
        autonomy_health.log_event("error", "outbox.recover", error=f"{type(exc).__name__}: {exc}")
    stop = asyncio.Event()
    workers = campaigns_runner.start_workers()
    for coro in (
        _autonomy_queue_loop(stop),
        _autonomy_scheduler_loop(stop),
        _autonomy_goal_loop(stop),
    ):
        task = asyncio.create_task(coro)
        TASKS.add(task)
        task.add_done_callback(TASKS.discard)
    yield
    stop.set()
    for task in list(TASKS):
        task.cancel()
    await campaigns_runner.stop_workers()
    if not workers.done():
        workers.cancel()
    await close_client()


app = FastAPI(title="Research Scout", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def cross_origin_opener_policy(request: Request, call_next):
    """Keep window.opener across the OAuth redirects so the popup can post back."""
    response = await call_next(request)
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
    return response


class JobRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=300)
    year_from: int = 2019
    year_to: int = 2026
    max_works: int = 200
    min_papers: int = 1
    sources: list[str] | None = None
    deep: bool = False
    venue_enrich: bool = True
    #: ISO-3166 alpha-2 codes, or country names; empty means worldwide.
    countries: list[str] | None = None
    #: article / preprint / conference / review / book; empty means every type.
    work_types: list[str] | None = None
    #: Keep only researchers with a published email (outreach-ready runs).
    email_only: bool = False
    depth: int = 2


@app.post("/api/jobs", status_code=202)
async def create(payload: JobRequest) -> dict[str, Any]:
    raw = payload.model_dump()
    try:
        plan = build_plan(raw)  # validate before persisting
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    search_key = plan.cache_key()
    ttl = settings.search_cache_ttl_seconds
    if ttl > 0:
        cached = find_cached_job(search_key)
        if cached:
            finished = float(cached.get("finished_at") or cached.get("created_at") or time.time())
            stale = time.time() - finished >= ttl
            refresh_id: str | None = None
            if stale:
                active = find_active_job_for_key(search_key)
                if active:
                    refresh_id = str(active["id"])
                else:
                    refresh_id = new_id()
                    create_job(refresh_id, payload.topic.strip(), raw, search_key=search_key)
                    add_event(refresh_id, "queued", "Background refresh queued")
                    task = asyncio.create_task(run_job(refresh_id, raw))
                    TASKS.add(task)
                    task.add_done_callback(TASKS.discard)
            return {
                "id": cached["id"],
                "status": cached["status"],
                "cached": True,
                "stale": stale,
                "finished_at": finished,
                "refresh_id": refresh_id,
            }

    job_id = new_id()
    create_job(job_id, payload.topic.strip(), raw, search_key=search_key)
    add_event(job_id, "queued", "Job queued")
    task = asyncio.create_task(run_job(job_id, raw))
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)
    return {"id": job_id, "status": "queued", "cached": False}


@app.get("/api/countries")
async def countries_index() -> dict[str, Any]:
    """Every ISO-3166 country, for the search form's country picker."""
    return {"countries": list(country_options())}


@app.get("/api/jobs")
async def history(limit: int = Query(default=15, ge=1, le=100)) -> dict[str, Any]:
    return {"jobs": list_jobs(limit)}


@app.get("/api/jobs/{job_id}")
async def job_detail(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.delete("/api/jobs/{job_id}")
async def remove(job_id: str) -> dict[str, bool]:
    if not get_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    delete_job(job_id)
    for suffix in ("researchers", "papers", "venues", "leads"):
        path = EXPORT_DIR / f"{job_id}_{suffix}.csv"
        if path.exists():
            path.unlink()
    return {"deleted": True}


@app.get("/api/jobs/{job_id}/events")
async def events(job_id: str, request: Request) -> StreamingResponse:
    if not get_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")

    async def stream() -> AsyncIterator[str]:
        last_seq = 0
        started = time.monotonic()
        while True:
            if await request.is_disconnected():
                break
            batch = get_events(job_id, last_seq)
            for event in batch:
                last_seq = event["seq"]
                yield f"data: {json.dumps(event)}\n\n"

            job = get_job(job_id)
            if job is None:
                break
            if job["status"] in ("done", "failed", "partial") and not batch:
                yield f"event: end\ndata: {json.dumps({'status': job['status']})}\n\n"
                break
            if time.monotonic() - started > 600:
                break
            await asyncio.sleep(0.3)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/jobs/{job_id}/results")
async def results(
    job_id: str,
    view: str = Query(default="researchers", pattern="^(researchers|papers)$"),
    q: str = "",
    country: list[str] = Query(default=[]),
    min_papers: int = 0,
    min_citations: int = 0,
    confident_only: bool = False,
) -> dict[str, Any]:
    artifact = get_artifact_sections(
        job_id,
        "authors" if view == "researchers" else "papers",
        *(('coverage',) if view == "researchers" else ()),
    )
    if not artifact:
        job = get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return {"rows": [], "total": 0, "ready": False, "status": job["status"]}

    rows = artifact["authors"] if view == "researchers" else artifact["papers"]

    if view == "researchers":
        needle = q.strip().lower()
        if needle:
            rows = [
                row for row in rows
                if needle in row["full_name"].lower()
                or needle in row["institution"].lower()
                or needle in row["topics"].lower()
                or needle in row["country"].lower()
                or needle in (row.get("primary_venue") or "").lower()
            ]
        if country:
            wanted = {c.upper() for c in country}
            rows = [row for row in rows if row["country_code"] in wanted]
        if min_papers:
            rows = [row for row in rows if row["paper_count"] >= min_papers]
        if min_citations:
            rows = [row for row in rows if row["citation_count"] >= min_citations]
        if confident_only:
            rows = [row for row in rows if (row["country_confidence"] or 0) >= 0.8]
    else:
        needle = q.strip().lower()
        if needle:
            rows = [
                row for row in rows
                if needle in row["title"].lower()
                or needle in row["author_name"].lower()
                or needle in row["venue"].lower()
                or needle in (row.get("venue_type") or "").lower()
            ]
        if country:
            wanted = {c.upper() for c in country}
            rows = [row for row in rows if row["author_country_code"] in wanted]

    return {
        "rows": rows,
        "total": len(rows),
        "ready": True,
        "schema_version": artifact.get("schema_version", 1),
        "coverage": artifact["coverage"] if view == "researchers" else None,
    }


@app.get("/api/jobs/{job_id}/researchers/{researcher_id}/profile")
async def researcher_profile(job_id: str, researcher_id: str) -> dict[str, Any]:
    """Fetch a researcher's additional public metrics when their drawer is opened."""
    artifact = get_artifact_sections(job_id, "authors")
    if not artifact:
        if not get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        raise HTTPException(status_code=409, detail="Search results are not ready")
    row = next(
        (item for item in artifact["authors"] if item.get("researcher_id") == researcher_id),
        None,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Researcher not found in this search")

    profile_url = str(row.get("profile_url") or "")
    author_id = profile_url.rsplit("/", 1)[-1] if profile_url.startswith("https://openalex.org/") else ""
    try:
        profile = await openalex.author_profile(author_id, str(row.get("orcid") or ""))
    except FetchError as exc:
        raise HTTPException(status_code=502, detail="OpenAlex profile is temporarily unavailable") from exc
    if not profile:
        return {"available": False, "source": "OpenAlex"}
    return {"available": True, "source": "OpenAlex", **profile}


@app.get("/api/jobs/{job_id}/venues")
async def venues(
    job_id: str,
    q: str = "",
    venue_type: list[str] = Query(default=[], alias="type"),
    is_diamond: bool | None = None,
    oa_status: str = "",
    publisher: str = "",
    has_url: bool | None = None,
    ambiguous: bool | None = None,
    min_h_index: int = 0,
    sort: str = Query(default="papers", pattern="^(papers|works|citations|h_index|name)$"),
) -> dict[str, Any]:
    artifact = get_artifact_sections(job_id, "venues")
    if not artifact:
        job = get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return {"rows": [], "total": 0, "ready": False, "status": job["status"]}

    rows = artifact.get("venues") or []
    needle = q.strip().lower()
    if needle:
        rows = [
            row for row in rows
            if needle in (row.get("display_name") or "").lower()
            or needle in (row.get("aliases") or "").lower()
            or needle in (row.get("publisher") or "").lower()
            or needle in (row.get("topics") or "").lower()
        ]
    if venue_type:
        wanted = {value.lower() for value in venue_type}
        rows = [row for row in rows if (row.get("venue_type") or "unknown").lower() in wanted]
    if is_diamond is not None:
        rows = [row for row in rows if row.get("is_diamond") is is_diamond]
    if oa_status:
        rows = [row for row in rows if (row.get("oa_status") or "unknown") == oa_status]
    if publisher:
        rows = [row for row in rows if publisher.lower() in (row.get("publisher") or "").lower()]
    if has_url is not None:
        rows = [row for row in rows if bool(row.get("homepage_url")) is has_url]
    if ambiguous is not None:
        rows = [row for row in rows if bool(row.get("ambiguous")) is ambiguous]
    if min_h_index:
        rows = [row for row in rows if (row.get("h_index") or 0) >= min_h_index]

    sorters = {
        "papers": lambda row: (-(row.get("papers_in_run") or 0), -(row.get("works_count") or 0), row.get("display_name") or ""),
        "works": lambda row: (-(row.get("works_count") or 0), row.get("display_name") or ""),
        "citations": lambda row: (-(row.get("cited_by_count") or 0), row.get("display_name") or ""),
        "h_index": lambda row: (-(row.get("h_index") or 0), row.get("display_name") or ""),
        "name": lambda row: ((row.get("display_name") or "").casefold(),),
    }
    rows = sorted(rows, key=sorters[sort])
    return {
        "rows": rows,
        "total": len(rows),
        "ready": True,
        "schema_version": artifact.get("schema_version", 1),
    }


@app.get("/api/jobs/{job_id}/coverage")
async def coverage(job_id: str) -> dict[str, Any]:
    artifact = get_artifact(job_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="Results not ready")
    return artifact["coverage"]


@app.get("/api/jobs/{job_id}/export")
async def export(
    job_id: str,
    view: str = Query(default="researchers", pattern="^(researchers|papers|venues|leads)$"),
    kind: str | None = Query(default=None, pattern="^(researchers|papers|venues|leads)$"),
) -> Response:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    view = kind or view
    path = EXPORT_DIR / f"{job_id}_{view}.csv"
    if path.exists():
        body = path.read_bytes()
    else:
        generated = regenerate_csv(job_id, view)
        if generated is None:
            raise HTTPException(status_code=409, detail="Results are not ready yet")
        body = generated

    slug = "".join(c if c.isalnum() else "-" for c in job["topic"].lower()).strip("-")[:40]
    filename = f"{slug or 'research'}-{view}.csv"
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_EMAIL_FINDERS: dict[str, dict[str, Any]] = {}
_EMAIL_GAIN_RE = re.compile(r"total with email:\s*(\d+)\s*->\s*(\d+)")
_EMAIL_COUNT_RE = re.compile(r"Found addresses for \d+ paper rows and (\d+) researchers")


def _finder_state(job_id: str) -> dict[str, Any]:
    state = _EMAIL_FINDERS.get(job_id)
    if not state:
        return {"running": False, "log": []}
    tail = state["log"][-40:]
    gained = (state.get("after") or 0) - (state.get("before") or 0)
    return {
        "running": state["running"],
        "started": state["started"],
        "before": state.get("before"),
        "after": state.get("after"),
        "gained": gained if state.get("after") is not None else 0,
        "exit": state.get("exit"),
        "log": tail,
    }


@app.post("/api/jobs/{job_id}/find-emails", status_code=202)
async def start_find_emails(
    job_id: str,
    limit: int | None = Query(default=None, ge=1, le=20000),
    deep: bool = False,
    all: bool = False,
) -> dict[str, Any]:
    """Re-run every free email source on a finished run (scripts/find_emails.py).

    `deep` doubles the per-pass caps; `all` removes them entirely (no-caps sweep).
    Idempotent: a second call while one is running returns the live state.
    """
    if not get_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    if not get_artifact(job_id):
        raise HTTPException(status_code=409, detail="Results are not ready yet")
    state = _EMAIL_FINDERS.get(job_id)
    if state and state["running"]:
        return _finder_state(job_id)

    # A packaged build has no source tree to spawn: the frozen binary re-invokes
    # itself with a flag and runs the bundled script instead.
    if FROZEN:
        cmd = [sys.executable, "--find-emails", "--job", job_id]
        if limit:
            cmd += ["--limit", str(limit)]
        if deep:
            cmd += ["--deep"]
        if all:
            cmd += ["--all"]
        cwd = str(DATA_DIR)
        env = dict(os.environ)
    else:
        cmd = [sys.executable, "scripts/find_emails.py", "--job", job_id]
        if limit:
            cmd += ["--limit", str(limit)]
        if deep:
            cmd += ["--deep"]
        if all:
            cmd += ["--all"]
        cwd = str(PROJECT_ROOT / "backend")
        env = dict(os.environ, PYTHONPATH=".")
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    state = {"running": True, "started": time.time(), "log": [], "before": None, "after": None}
    _EMAIL_FINDERS[job_id] = state

    async def pump() -> None:
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                state["log"].append(text)
                if match := _EMAIL_GAIN_RE.search(text):
                    state["before"], state["after"] = int(match.group(1)), int(match.group(2))
                elif match := _EMAIL_COUNT_RE.search(text):
                    state.setdefault("gained_rows", int(match.group(1)))
            state["exit"] = await proc.wait()
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.kill()
            raise
        finally:
            state["running"] = False

    task = asyncio.create_task(pump())
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)
    return _finder_state(job_id)


@app.get("/api/jobs/{job_id}/find-emails")
async def find_emails_status(job_id: str) -> dict[str, Any]:
    return _finder_state(job_id)


@app.get("/api/cache")
async def cache_info() -> dict[str, Any]:
    return cache_stats()


@app.delete("/api/cache")
async def clear_cache() -> dict[str, bool]:
    cache_clear()
    return {"cleared": True}


_provider_cache: dict[str, Any] = {"at": 0.0, "payload": None}


async def _probe(name: str) -> dict[str, Any]:
    started = time.monotonic()
    probes = {
        "openalex": "https://api.openalex.org/works?per-page=1&mailto=" + settings.contact_email,
        "crossref": "https://api.crossref.org/works?rows=0&mailto=" + settings.contact_email,
        "arxiv": "http://export.arxiv.org/api/query?max_results=1",
        "europepmc": "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=perovskite&format=json&pageSize=1",
        "semantic_scholar": "https://api.semanticscholar.org/graph/v1/paper/search?query=perovskite&limit=1",
        "pubmed": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=perovskite&retmax=1&retmode=json",
        "doaj": "https://doaj.org/api/search/articles/perovskite?pageSize=1",
        "hal": "https://api.archives-ouvertes.fr/search/?q=perovskite&rows=1&wt=json&fl=title_s",
        "doaj_journals": "https://doaj.org/api/search/journals/issn:1874-9496?pageSize=1",
        "url_verifier": "https://arxiv.org",
    }
    url = probes.get(name)
    if not url:
        return {"name": name, "ok": False, "note": "unknown provider"}
    try:
        await asyncio.wait_for(fetch(url, ttl=0, retries=0), timeout=8)
        return {"name": name, "ok": True, "latency_ms": int((time.monotonic() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001 — a probe failure is data, not an error
        return {"name": name, "ok": False, "note": str(exc)[:160],
                "latency_ms": int((time.monotonic() - started) * 1000)}


@app.get("/api/providers")
async def providers(live: bool = False) -> dict[str, Any]:
    global _provider_cache
    keys = {
        "openalex": bool(settings.openalex_key),
        "semantic_scholar": bool(settings.s2_api_key),
        "crossref": True,
        "arxiv": True,
        "europepmc": True,
        "pubmed": True,
        "doaj": True,
        "hal": True,
        "doaj_journals": True,
        "url_verifier": True,
    }
    notes = {
        "openalex": "cc0 metadata, institution countries" if keys["openalex"] else "anonymous pool (10 req/s)",
        "semantic_scholar": "key configured" if keys["semantic_scholar"] else "no key — often rate limited",
        "crossref": "polite pool",
        "arxiv": "1 request / 3s, as required",
        "europepmc": "bio & life sciences",
        "pubmed": "3 req/s keyless" if not settings.ncbi_api_key else "key configured (10 req/s)",
        "doaj": "open access journals, no key",
        "hal": "French open archive, no key",
        "doaj_journals": "journal APC/licence records, no key",
        "url_verifier": "HEAD/GET check, 30-day cache",
    }
    payload = {
        "providers": [
            {"name": name, "configured": keys[name], "note": notes[name]}
            for name in (*ALL_SOURCES, "doaj_journals", "url_verifier")
        ],
        "llm": {
            "openrouter": bool(settings.openrouter_api_key),
            "nvidia": bool(settings.nvidia_api_key),
            "groq": bool(settings.groq_api_key),
        },
        "web_search": {"tavily": bool(settings.tavily_api_key), "serper": bool(settings.serper_api_key)},
    }

    if live:
        if time.time() - _provider_cache["at"] > 120 or not _provider_cache["payload"]:
            checks = await asyncio.gather(
                *[_probe(name) for name in (*ALL_SOURCES, "doaj_journals", "url_verifier")]
            )
            _provider_cache = {"at": time.time(), "payload": {c["name"]: c for c in checks}}
        for provider in payload["providers"]:
            probe = _provider_cache["payload"].get(provider["name"]) or {}
            provider["ok"] = probe.get("ok")
            provider["latency_ms"] = probe.get("latency_ms")
            if probe.get("note"):
                provider["note"] = probe["note"]

    return payload


@app.get("/api/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok", "sources": list(ALL_SOURCES)})


# ---------------------------------------------------------------- settings


class SettingsRequest(BaseModel):
    sender_name: str | None = None
    sender_title: str | None = None
    sender_email: str | None = None
    handoff_email: str | None = None
    journal_name: str | None = None
    journal_scope: str | None = None
    journal_url: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_reply_to: str | None = None
    smtp_starttls: bool | None = None
    smtp_ssl: bool | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_user: str | None = None
    imap_password: str | None = None
    imap_folder: str | None = None
    imap_ssl: bool | None = None
    #: auto (connector first, else SMTP/IMAP), smtp, gmail, outlook
    mail_transport: str | None = None


def _llm_state() -> dict[str, str] | None:
    writer = active_writer()
    if not writer:
        return None
    return {"label": writer["label"], "model": writer["model"],
            "base_url": writer["base_url"]}


def _settings_payload() -> dict[str, Any]:
    prefs = get_prefs()
    return {
        **mailer.settings_state(),
        "identity": {key: prefs.get(key, "") for key in prefs},
        "llm": _llm_state(),
    }


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return _settings_payload()


@app.put("/api/settings")
async def put_settings(payload: SettingsRequest) -> dict[str, Any]:
    """Save identity, journal and mail credentials in one pass.

    An empty password field means "keep what is stored" — the UI never echoes a
    secret back, so a save must not accidentally wipe it.
    """
    fields = payload.model_dump(exclude_none=True)

    identity: dict[str, str] = {}
    for key in ("sender_name", "sender_title", "sender_email", "handoff_email",
                "journal_name", "journal_scope", "journal_url", "mail_transport"):
        if key in fields:
            value = str(fields.pop(key))
            if key == "mail_transport" and value not in ("auto", "smtp", "gmail", "outlook"):
                raise HTTPException(status_code=400, detail="unknown mail transport")
            identity[key] = value
    if identity:
        set_prefs(**identity)

    smtp_fields = {key[5:]: fields.pop(key) for key in list(fields)
                   if key.startswith("smtp_")}
    if smtp_fields:
        if smtp_fields.get("password") == "":
            smtp_fields.pop("password")  # blank means "unchanged", never "cleared"
        if "from" in smtp_fields:
            smtp_fields["from_addr"] = smtp_fields.pop("from")
        mailer.set_smtp(**smtp_fields)

    imap_fields = {key[5:]: fields.pop(key) for key in list(fields)
                   if key.startswith("imap_")}
    if imap_fields:
        if imap_fields.get("password") == "":
            imap_fields.pop("password")
        mailer.set_imap(**imap_fields)

    return _settings_payload()


@app.post("/api/settings/smtp/test")
async def smtp_test(send_to: str = Query(default="")) -> dict[str, Any]:
    try:
        return await mailer.test_smtp(send_to.strip())
    except mailer.MailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/settings/imap/test")
async def imap_test() -> dict[str, Any]:
    try:
        return await mailer.test_imap()
    except mailer.MailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/mail/status")
async def mail_status() -> dict[str, Any]:
    state = mailer.settings_state()
    return {
        **state,
        "llm": _llm_state(),
        "handoff_email": get_prefs().get("handoff_email", ""),
        "polling": campaigns_runner.state("poll"),
        "transport": connectors.transport_state(),
    }


# ------------------------------------------------------------ LLM writer


class WriterRequest(BaseModel):
    id: str
    #: Blank on a re-save: the stored key is kept unless a new one is pasted.
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    label: str = ""


def _writers_payload() -> dict[str, Any]:
    return {"writers": stored_keys(), "active": _llm_state()}


@app.get("/api/writers")
async def writers_index() -> dict[str, Any]:
    """Which providers know a key — hints only, never the key itself."""
    return _writers_payload()


@app.put("/api/writers")
async def writers_put(payload: WriterRequest) -> dict[str, Any]:
    if payload.id not in PRESETS:
        raise HTTPException(status_code=400, detail="Unknown provider")
    key = payload.api_key.strip()
    if not key and payload.id != "ollama":
        # A blank key keeps whatever is stored (or read from .env); refuse only
        # when this provider would end up with nothing to call with.
        known = next((row for row in stored_keys() if row["id"] == payload.id), None)
        if not (known and known["configured"]):
            raise HTTPException(status_code=400, detail="An API key is required")
    try:
        set_key(
            payload.id, key,
            base_url=payload.base_url.strip(),
            model=payload.model.strip(),
            label=payload.label.strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _writers_payload()


@app.delete("/api/writers/{provider_id}")
async def writers_delete(provider_id: str) -> dict[str, Any]:
    if provider_id not in PRESETS:
        raise HTTPException(status_code=400, detail="Unknown provider")
    delete_key(provider_id)
    return _writers_payload()


@app.post("/api/writers/test")
async def writers_test() -> dict[str, Any]:
    """One-token completion so a saved key can be verified before a run uses it."""
    writer = active_writer()
    if not writer:
        raise HTTPException(
            status_code=409, detail="No writer configured — save a key first"
        )
    headers = {"Content-Type": "application/json"}
    if writer["api_key"]:
        headers["Authorization"] = f"Bearer {writer['api_key']}"
    started = time.time()
    try:
        reply = await post_json(
            f"{writer['base_url']}/chat/completions",
            body={"model": writer["model"],
                  "messages": [{"role": "user", "content": "Reply with the word ok."}],
                  "max_tokens": 5},
            headers=headers, timeout=25.0, retries=0,
        )
    except Exception as exc:  # noqa: BLE001 — surfaced verbatim so setup can be fixed
        raise HTTPException(status_code=400, detail=str(exc)[:300]) from exc
    if reply.get("error"):
        raise HTTPException(
            status_code=400,
            detail=str(reply["error"]).replace("\n", " ")[:300],
        )
    return {
        "ok": True,
        "label": writer["label"],
        "model": writer["model"],
        "ms": int((time.time() - started) * 1000),
    }


# ---------------------------------------------------------------- dashboard


@app.get("/api/dashboard")
async def dashboard() -> dict[str, Any]:
    return campaigns_store.dashboard_stats()


# ---------------------------------------------------------------- campaigns


class TemplatesRequest(BaseModel):
    subject_template: str = Field(max_length=300)
    body_template: str = Field(max_length=20000)
    followup_subject: str = Field(max_length=300)
    followup_body: str = Field(max_length=20000)


class TemplateImproveRequest(TemplatesRequest):
    instruction: str = Field(default="", max_length=2000)


def _saved_templates() -> dict[str, str]:
    from .campaigns import DEFAULT_CONFIG
    with local_store.local_lock:
        data = local_store.read_local()
    saved = data.get("email_templates") if isinstance(data.get("email_templates"), dict) else {}
    keys = ("subject_template", "body_template", "followup_subject", "followup_body")
    return {key: str(saved.get(key) or DEFAULT_CONFIG[key]) for key in keys}


@app.get("/api/templates")
async def get_email_templates() -> dict[str, str]:
    return _saved_templates()


@app.put("/api/templates")
async def put_email_templates(payload: TemplatesRequest) -> dict[str, str]:
    values = payload.model_dump()
    with local_store.local_lock:
        data = local_store.read_local()
        data["email_templates"] = values
        local_store.write_local(data)
    return values


#: Placeholders `campaign_copy.values_for` actually fills. Anything else the model
#: invents would reach a real inbox as literal text, so it is both prompted and reported.
_TEMPLATE_PLACEHOLDERS = (
    "first_name name institution department country topic personalization_line journal top_paper last_paper "
    "paper_count citation_count primary_venue position orcid email invite scope url "
    "sender_name sender_title sender_email signature subject"
)

_IMPROVE_SYSTEM = (
    "You rewrite scholarly outreach email templates for a journal editorial office. "
    "Return ONLY a JSON object with exactly these keys: subject_template, body_template, "
    "followup_subject, followup_body — no prose, no code fences. "
    f"You may use only these placeholders, which are filled in per researcher: {{{_TEMPLATE_PLACEHOLDERS}}}. "
    "Never invent a placeholder: a tag outside that list reaches a real inbox as literal text. "
    "Keep every placeholder the user already used unless their instruction says to remove it. "
    "Do not invent facts, and never claim acceptance, review status, journal indexing, impact "
    "factor, fees or open access. The invitation must be optional and say that submissions go "
    "through the journal's normal editorial process. Keep an opt-out line mentioning "
    "\"unsubscribe\" at the end of both bodies. Keep the subject under 120 characters."
)


def _json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object out of a completion, tolerating code fences and prose."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[A-Za-z]*\s*|\s*```$", "", stripped).strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        start, end = stripped.find("{"), stripped.rfind("}")
        if start < 0 or end <= start:
            raise
        parsed = json.loads(stripped[start:end + 1])
    return parsed if isinstance(parsed, dict) else {}


def _unknown_placeholders(values: dict[str, str]) -> str:
    known = set(_TEMPLATE_PLACEHOLDERS.split())
    unknown = sorted({
        tag
        for key, value in values.items()
        for tag in re.findall(r"\{(\w+)\}", str(value))
        if tag not in known
    })
    if not unknown:
        return ""
    return ("The AI used placeholders nothing will fill in: "
            + ", ".join(f"{{{tag}}}" for tag in unknown) + ".")


@app.post("/api/templates/improve")
async def improve_email_templates(payload: TemplateImproveRequest) -> dict[str, str]:
    writer = active_writer()
    if not writer:
        raise HTTPException(status_code=409, detail="Configure an AI writer in Settings first.")
    instruction = payload.instruction.strip() or "Make the templates clearer, warmer, concise, and professional."
    messages = [
        {"role": "system", "content": _IMPROVE_SYSTEM},
        {"role": "user", "content": json.dumps({"instruction": instruction, "templates": payload.model_dump(exclude={"instruction"})})},
    ]
    headers = {"Content-Type": "application/json"}
    if writer["api_key"]:
        headers["Authorization"] = f"Bearer {writer['api_key']}"
    try:
        completion = await post_json(
            f"{writer['base_url']}/chat/completions",
            body={"model": writer["model"], "messages": messages, "temperature": 0.35},
            headers=headers, timeout=45.0, retries=1,
        )
        content = str((completion.get("choices") or [{}])[0].get("message", {}).get("content") or "")
        result = _json_object(content)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"AI template improvement failed: {exc}") from exc
    keys = ("subject_template", "body_template", "followup_subject", "followup_body")
    if any(not str(result.get(key) or "").strip() for key in keys):
        raise HTTPException(status_code=502, detail="The AI did not return all four templates.")
    values = {key: str(result[key]) for key in keys}
    values["warnings"] = _unknown_placeholders(values)
    return values


class CampaignCreateRequest(BaseModel):
    job_id: str
    name: str = Field(min_length=1, max_length=120)
    #: Restrict the import to these ISO-3166 codes; empty means every country.
    countries: list[str] = Field(default_factory=list)
    min_citations: int = 0
    #: 0 imports every contactable researcher in the run.
    limit: int = 0
    config: dict[str, Any] | None = None


class CampaignPatchRequest(BaseModel):
    name: str | None = None
    status: str | None = None
    config: dict[str, Any] | None = None


class DraftRequest(BaseModel):
    kind: str = Field(default="initial", pattern="^(initial|followup)$")
    contact_ids: list[str] | None = None
    limit: int = 0


class ApproveRequest(BaseModel):
    message_ids: list[str] | None = None


class SendRequest(BaseModel):
    limit: int = 0


class HandoffRequest(BaseModel):
    email: str = ""


class ContactStatusRequest(BaseModel):
    status: str
    note: str = ""


class ContactsImportRequest(BaseModel):
    text: str = ""
    contacts: list[dict[str, Any]] = Field(default_factory=list)


class ReplyRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)


class SuppressionRequest(BaseModel):
    email: str
    name: str = ""
    reason: str = "added by hand"


@app.get("/api/campaigns")
async def campaigns_index(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    rows = campaigns_store.list_campaigns(limit)
    for row in rows:
        row["stats"] = campaigns_store.campaign_stats(row["id"])
        job = get_job(row["job_id"])
        row["topic"] = job["topic"] if job else ""
        row["job_status"] = job["status"] if job else "missing"
    return {"campaigns": rows}


@app.post("/api/campaigns", status_code=201)
async def create_campaign(payload: CampaignCreateRequest) -> dict[str, Any]:
    job = get_job(payload.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Search not found")
    artifact = get_artifact(payload.job_id)
    if not artifact:
        raise HTTPException(status_code=409, detail="That search has no results yet")

    rows = campaigns_store.lead_rows_for_campaign(artifact["authors"])
    if payload.countries:
        wanted = {code.upper() for code in payload.countries}
        rows = [row for row in rows if str(row.get("country_code") or "").upper() in wanted]
    if payload.min_citations:
        rows = [row for row in rows
                if int(row.get("citation_count") or 0) >= payload.min_citations]
    rows.sort(key=lambda row: int(row.get("citation_count") or 0), reverse=True)
    if payload.limit:
        rows = rows[: payload.limit]

    if not rows:
        raise HTTPException(
            status_code=409,
            detail="No researchers with a published email match these filters. "
                   "Widen the country or citation filter, or run a deeper search.",
        )

    config = {**_saved_templates(), **(payload.config or {})}
    campaign = campaigns_store.create_campaign(
        payload.job_id, payload.name, config, status="draft"
    )
    added = campaigns_store.add_contacts(campaign["id"], rows)
    campaigns_store.add_campaign_event(
        campaign["id"], "created",
        f"Campaign created from “{job['topic']}” with {added['added']} contacts "
        f"({added['skipped']} skipped)",
        data=added,
    )
    campaign = campaigns_store.get_campaign(campaign["id"])
    return {**campaign, "job_topic": job["topic"], "imported": added}


@app.get("/api/campaigns/{campaign_id}")
async def campaign_detail(campaign_id: str) -> dict[str, Any]:
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    job = get_job(campaign["job_id"])
    return {
        **campaign,
        "job_topic": job["topic"] if job else "",
        "job_status": job["status"] if job else "missing",
        "stats": campaigns_store.campaign_stats(campaign_id),
        "draft_state": campaigns_runner.state("draft", campaign_id),
        "send_state": campaigns_runner.state("send", campaign_id),
    }


@app.patch("/api/campaigns/{campaign_id}")
async def patch_campaign(campaign_id: str, payload: CampaignPatchRequest) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    try:
        campaigns_store.update_campaign(
            campaign_id, name=payload.name, status=payload.status, config=payload.config
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.config is not None:
        campaigns_store.add_campaign_event(
            campaign_id, "updated", "Campaign settings changed"
        )
    return await campaign_detail(campaign_id)


@app.delete("/api/campaigns/{campaign_id}")
async def delete_campaign_route(campaign_id: str) -> dict[str, bool]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaigns_store.remove_campaign(campaign_id)
    return {"deleted": True}


@app.get("/api/campaigns/{campaign_id}/contacts")
async def campaign_contacts(
    campaign_id: str,
    status: list[str] = Query(default=[]),
    q: str = "",
    country: str = "",
    sort: str = "created_at",
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    rows, total = campaigns_store.list_contacts(
        campaign_id, statuses=status, query=q, country=country,
        sort=sort, descending=order == "desc", limit=limit, offset=offset,
    )
    return {"rows": rows, "total": total, "stats": campaigns_store.campaign_stats(campaign_id)}


@app.post("/api/campaigns/{campaign_id}/contacts")
async def campaign_add_contacts(
    campaign_id: str, payload: ContactsImportRequest
) -> dict[str, Any]:
    """Add leads to an existing campaign from pasted rows, a CSV, or JSON records."""
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    rows = campaigns_store.parse_contacts_text(payload.text)
    for item in payload.contacts:
        if not isinstance(item, dict):
            continue
        address = campaigns_store.normalize_email(str(item.get("email") or ""))
        name = str(item.get("name") or "").strip()
        if "@" not in address or not name:
            continue
        rows.append({
            "full_name": name,
            "email_public": address,
            "institution": str(item.get("institution") or "").strip(),
            "country": str(item.get("country") or "").strip(),
            "primary_topic": str(item.get("topic") or "").strip(),
        })
    if not rows:
        raise HTTPException(
            status_code=400,
            detail="No rows with a name and a valid email were found.",
        )
    added = campaigns_store.add_contacts(campaign_id, rows)
    campaigns_store.add_campaign_event(
        campaign_id, "contacts_added",
        f"Added {added['added']} contact(s) by hand "
        f"({added['skipped']} skipped, {added['suppressed']} on the do-not-contact list)",
        data=added,
    )
    return {**added, "stats": campaigns_store.campaign_stats(campaign_id)}


@app.patch("/api/campaigns/{campaign_id}/contacts/{contact_id}")
async def patch_contact(
    campaign_id: str, contact_id: str, payload: ContactStatusRequest
) -> dict[str, Any]:
    contact = campaigns_store.get_contact(campaign_id, contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    if payload.status not in campaigns_store.CONTACT_STATUSES:
        raise HTTPException(status_code=400, detail=f"unknown status {payload.status}")

    fields: dict[str, Any] = {"status": payload.status}
    try:
        campaigns_store.update_contact(contact_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.status in ("opted_out", "do_not_contact", "bounced"):
        campaigns_store.cancel_pending_drafts(
            campaign_id, contact_id, payload.status
        )
        campaigns_store.suppress_email(
            contact["email"], name=contact["name"],
            reason=payload.status if payload.status != "bounced" else "address bounced",
            campaign_id=campaign_id,
        )
    if payload.status == "replied" and not contact.get("reply_at"):
        campaigns_store.update_contact(contact_id, reply_at=time.time())

    campaigns_store.add_campaign_event(
        campaign_id, "status",
        f"{contact['name']} marked {payload.status}"
        + (f" — {payload.note}" if payload.note else ""),
        contact_id=contact_id,
        data={"status": payload.status, "note": payload.note},
    )
    return campaigns_store.get_contact(campaign_id, contact_id)


@app.post("/api/campaigns/{campaign_id}/contacts/{contact_id}/reply-draft")
async def contact_reply_draft(campaign_id: str, contact_id: str) -> dict[str, Any]:
    """Suggested subject and body for a personal reply. Never sends anything."""
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    contact = campaigns_store.get_contact(campaign_id, contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    sent = campaigns_store.list_messages(
        campaign_id, contact_id=contact_id, statuses=["sent"], limit=10
    )
    original = next((m["subject"] for m in sent if m["kind"] == "initial"), "")
    if not original and sent:
        original = next((m["subject"] for m in sent if m["kind"] != "reply"), "")
    row = {
        **(contact.get("payload") or {}),
        "full_name": contact["name"],
        "institution": contact.get("institution") or "",
        "country": contact.get("country") or "",
        "primary_topic": contact.get("topic") or "",
        "email_public": contact["email"],
    }
    job = get_job(campaign["job_id"])
    config = campaigns_runner._resolved_config(campaign)
    draft = await campaign_copy.reply_draft(
        row, config, job["topic"] if job else "",
        contact.get("reply_snippet") or "", original,
    )
    return draft


@app.post("/api/campaigns/{campaign_id}/contacts/{contact_id}/reply")
async def contact_reply_send(
    campaign_id: str, contact_id: str, payload: ReplyRequest
) -> dict[str, Any]:
    """Send a personal reply in the same thread and record it on the contact."""
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    contact = campaigns_store.get_contact(campaign_id, contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    if contact["status"] in ("opted_out", "do_not_contact", "bounced"):
        raise HTTPException(
            status_code=409,
            detail=f"This contact is marked {contact['status']} — do not send mail.",
        )
    sent = campaigns_store.list_messages(
        campaign_id, contact_id=contact_id, statuses=["sent"], limit=10
    )
    ids = [m["rfc_message_id"] for m in sent if m.get("rfc_message_id")]
    config = campaigns_runner._resolved_config(campaign)
    subject = payload.subject.strip()
    body = payload.body
    try:
        rfc_id = await connectors.send_mail(
            to_email=contact["email"],
            to_name=contact["name"],
            subject=subject,
            body=body,
            sender_name=config.get("sender_name") or "",
            sender_email=config.get("sender_email") or "",
            reply_to=config.get("reply_to") or "",
            in_reply_to=ids[0] if ids else "",
            references=" ".join(ids),
        )
    except mailer.MailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    message = campaigns_store.record_sent_reply(
        campaign_id, contact_id, subject=subject, body=body, rfc_message_id=rfc_id,
        generated_by="manual",
    )
    campaigns_store.add_campaign_event(
        campaign_id, "reply_sent",
        f"Reply sent to {contact['name']} <{contact['email']}>",
        contact_id=contact_id,
        data={"subject": subject, "message_id": message["id"]},
    )
    return {"ok": True, "message": message}


@app.get("/api/suppressions")
async def suppressions_index() -> dict[str, Any]:
    return {"suppressions": campaigns_store.list_suppressions()}


@app.post("/api/suppressions")
async def suppressions_add(payload: SuppressionRequest) -> dict[str, Any]:
    address = campaigns_store.normalize_email(payload.email)
    if not campaigns_store.suppress_email(
        address, name=payload.name, reason=payload.reason or "added by hand"
    ):
        raise HTTPException(status_code=400, detail="A valid email address is required.")
    return {"suppressions": campaigns_store.list_suppressions()}


@app.delete("/api/suppressions")
async def suppressions_remove(email: str = Query(min_length=3)) -> dict[str, Any]:
    removed = campaigns_store.remove_suppression(email)
    return {"removed": removed, "suppressions": campaigns_store.list_suppressions()}


@app.post("/api/campaigns/{campaign_id}/draft")
async def campaign_draft(campaign_id: str, payload: DraftRequest) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    state = campaigns_runner.start_drafting(
        campaign_id, kind=payload.kind, contact_ids=payload.contact_ids,
        limit=payload.limit,
    )
    return state


@app.get("/api/campaigns/{campaign_id}/draft-status")
async def campaign_draft_status(campaign_id: str) -> dict[str, Any]:
    return campaigns_runner.state("draft", campaign_id)


@app.post("/api/campaigns/{campaign_id}/approve")
async def campaign_approve(campaign_id: str, payload: ApproveRequest) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    count = campaigns_store.approve_messages(campaign_id, payload.message_ids)
    if count:
        campaigns_store.add_campaign_event(
            campaign_id, "approved", f"{count} message(s) approved for sending"
        )
    return {"approved": count}


@app.post("/api/campaigns/{campaign_id}/send")
async def campaign_send(campaign_id: str, payload: SendRequest) -> dict[str, Any]:
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if campaign["status"] == "paused":
        raise HTTPException(status_code=409, detail="This campaign is paused — resume it first")
    if not connectors.mail_send_ready()["ready"]:
        raise HTTPException(
            status_code=409,
            detail="No mail transport is configured — connect Gmail or Outlook in Connectors, "
                   "or add SMTP in Settings before sending",
        )
    if connectors.transport_state().get("send") == "gmail" and not account.is_signed_in():
        raise HTTPException(
            status_code=409,
            detail="Sign in with Google and connect Gmail in Settings → Connectors before sending",
        )
    running = campaigns_runner.state("send", campaign_id)
    if not running.get("running") and not campaigns_store.list_messages(
        campaign_id, statuses=["approved"], limit=1
    ):
        raise HTTPException(status_code=409, detail="Nothing is approved to send yet")
    return campaigns_runner.start_sending(campaign_id, limit=payload.limit)


@app.get("/api/campaigns/{campaign_id}/send-status")
async def campaign_send_status(campaign_id: str) -> dict[str, Any]:
    return campaigns_runner.state("send", campaign_id)


@app.post("/api/campaigns/{campaign_id}/followups")
async def campaign_followups(campaign_id: str, payload: DraftRequest) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    due = campaigns_store.due_followups(campaign_id)
    if not due:
        return {"running": False, "total": 0, "done": 0,
                "note": "No follow-ups are due yet."}
    return campaigns_runner.start_drafting(
        campaign_id, kind="followup", contact_ids=payload.contact_ids,
        limit=payload.limit,
    )


@app.post("/api/campaigns/{campaign_id}/handoff")
async def campaign_handoff(campaign_id: str, payload: HandoffRequest) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    try:
        return await campaigns_runner.handoff_replies(campaign_id, payload.email.strip() or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except mailer.MailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/campaigns/{campaign_id}/poll")
async def campaign_poll(campaign_id: str) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    state = await campaigns_runner.poll_replies()
    if state.get("error"):
        raise HTTPException(status_code=400, detail=state["error"])
    return state


@app.get("/api/campaigns/{campaign_id}/activity")
async def campaign_activity(
    campaign_id: str, limit: int = Query(default=100, ge=1, le=500),
    after: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {"events": campaigns_store.campaign_events(campaign_id, limit, after)}


@app.get("/api/campaigns/{campaign_id}/messages")
async def campaign_messages(
    campaign_id: str,
    contact_id: str = "",
    status: list[str] = Query(default=[]),
    kind: str = "",
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {
        "messages": campaigns_store.list_messages(
            campaign_id, contact_id=contact_id, statuses=status, kind=kind, limit=limit
        )
    }


class MessagePatchRequest(BaseModel):
    subject: str | None = None
    body: str | None = None


@app.patch("/api/campaigns/{campaign_id}/messages/{message_id}")
async def patch_message(
    campaign_id: str, message_id: str, payload: MessagePatchRequest
) -> dict[str, Any]:
    """Hand-edit a draft before approval; sent mail is never rewritten."""
    message = campaigns_store.get_message(message_id)
    if not message or message["campaign_id"] != campaign_id:
        raise HTTPException(status_code=404, detail="Message not found")
    if payload.subject is None and payload.body is None:
        raise HTTPException(status_code=400, detail="Nothing to update")
    changed = (
        (payload.subject is not None and payload.subject.strip() != message["subject"])
        or (payload.body is not None and payload.body != message["body"])
    )
    try:
        updated = campaigns_store.update_message(
            message_id, subject=payload.subject, body=payload.body
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if changed and updated:
        contact = campaigns_store.get_contact(campaign_id, message["contact_id"])
        campaigns_store.add_campaign_event(
            campaign_id, "updated",
            f"Draft for {contact['name'] if contact else 'a contact'} edited by hand",
            contact_id=message["contact_id"],
        )
    return updated or message


@app.get("/api/campaigns/{campaign_id}/export")
async def campaign_export(campaign_id: str) -> Response:
    campaign = campaigns_store.get_campaign(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    columns = [
        "name", "email", "status", "institution", "country", "country_code", "topic",
        "orcid", "citation_count", "paper_count", "followups_sent", "last_sent_at",
        "reply_at", "reply_snippet", "handed_off_to", "researcher_id",
    ]
    rows = []
    for contact in campaigns_store.all_contacts(campaign_id):
        rows.append({column: contact.get(column, "") for column in columns})

    from .export import to_csv

    body = to_csv(rows, columns)
    slug = "".join(c if c.isalnum() else "-" for c in campaign["name"].lower()).strip("-")[:40]
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug or "campaign"}-contacts.csv"'},
    )


# ---------------------------------------------------------------- connectors


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _redirect_uri(request: Request, connector_id: str) -> str:
    return f"{_base_url(request)}/api/connectors/{connector_id}/callback"


_LOCAL_ORIGIN_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$")


def _oauth_origin(request: Request, requested: str = "") -> str:
    """Opener origin the popup may post to: our own origin, CORS origins or localhost."""
    base_origin = f"{request.url.scheme}://{request.url.netloc}"
    allowed = {base_origin}
    for item in settings.cors_origins.split(","):
        item = item.strip().rstrip("/")
        if item:
            allowed.add(item)
    candidate = (requested or "").strip().rstrip("/")
    if candidate and (candidate in allowed or _LOCAL_ORIGIN_RE.match(candidate)):
        return candidate
    return base_origin


def _oauth_page(
    provider: str,
    ok: bool,
    origin: str,
    label: str,
    detail: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    """Tiny popup page: tell the opener window the result, then close."""
    message = {
        "type": "OAUTH_SUCCESS" if ok else "OAUTH_ERROR",
        "provider": provider,
    }
    if not ok:
        message["error"] = detail
    title = (
        f"{label} {'signed in' if provider == 'google_login' else 'connected'}"
        if ok
        else f"Could not {'sign in with' if provider == 'google_login' else 'connect'} {label}"
    )
    note = (
        "You can close this window."
        if ok
        else html_lib.escape(detail or "The sign-in did not finish.")
    )
    page = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{html_lib.escape(title)}</title></head>
<body style="font-family:system-ui,sans-serif;padding:2rem;text-align:center">
<h2>{html_lib.escape(title)}</h2><p>{note}</p>
<script>
(function () {{
  var message = {json.dumps(message)};
  var origin = {json.dumps(origin)};
  try {{
    if (window.opener && !window.opener.closed) {{
      window.opener.postMessage(message, origin);
    }}
  }} catch (err) {{}}
  window.setTimeout(function () {{ window.close(); }}, {400 if ok else 2500});
}})();
</script>
</body></html>"""
    return HTMLResponse(page, status_code=status_code)


@app.get("/api/auth/{provider}/login")
async def oauth_login(provider: str, request: Request, origin: str = "") -> Response:
    """Create a CSRF state token and redirect the popup to the provider."""
    label = oauth.PROVIDERS.get(provider, {}).get("label", provider)
    target_origin = _oauth_origin(request, origin)
    redirect_uri = f"{_base_url(request)}/api/auth/{provider}/callback"
    try:
        url = oauth.login_url(provider, redirect_uri, target_origin)
    except oauth.OAuthError as exc:
        return _oauth_page(provider, False, target_origin, label, str(exc), status_code=400)
    return RedirectResponse(url, status_code=302)


@app.get("/api/auth/{provider}/callback")
async def oauth_callback(
    provider: str,
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
) -> HTMLResponse:
    """Validate state, exchange the code, encrypt and store tokens, notify opener."""
    label = oauth.PROVIDERS.get(provider, {}).get("label", provider)
    origin = _oauth_origin(request, oauth.peek_origin(state, provider))
    if error:
        try:
            oauth.consume_state(state, provider)
        except oauth.OAuthError:
            pass
        detail = error_description or error
        return _oauth_page(
            provider, False, origin, label, f"Access was not granted: {detail}", status_code=400
        )
    try:
        result = await oauth.complete(provider, code, state)
    except oauth.OAuthError as exc:
        return _oauth_page(provider, False, origin, label, str(exc), status_code=400)
    target = _oauth_origin(request, result.get("origin") or origin)
    return _oauth_page(provider, True, target, label, result.get("account") or "")


@app.post("/api/auth/{provider}/disconnect")
@app.delete("/api/auth/{provider}/disconnect")
async def oauth_disconnect(provider: str, request: Request) -> dict[str, Any]:
    """Revoke the provider token where supported and delete stored tokens."""
    try:
        result = await oauth.disconnect(provider)
    except oauth.OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if provider == "gmail":
        connectors._mutate("gmail", remove=("cursor",))
    return {
        **result,
        "connectors": connectors.connector_rows(_base_url(request)),
        "transport": connectors.transport_state(),
    }


class BackupRequest(BaseModel):
    #: Optional passphrase. With one, the backup file is encrypted (AES-GCM).
    passphrase: str = ""


class RestoreRequest(BaseModel):
    #: Backup file bytes as base64.
    data: str
    passphrase: str = ""


@app.post("/api/backup")
async def backup_download(payload: BackupRequest) -> Response:
    """Download one file with the database, settings, secrets, exports and .env."""
    try:
        blob = await asyncio.to_thread(backup.create_backup, payload.passphrase.strip())
    except backup.BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return Response(
        content=blob,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition":
                f'attachment; filename="research-scout-backup-{stamp}.rsbackup"',
            "X-Backup-Encrypted": "1" if payload.passphrase.strip() else "0",
        },
    )


@app.post("/api/backup/restore")
async def backup_restore(payload: RestoreRequest) -> dict[str, Any]:
    """Replace local data with a backup file after validating it."""
    raw = payload.data.strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        blob = base64.b64decode(raw, validate=True)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="The backup file could not be read.") from exc
    try:
        result = await asyncio.to_thread(
            backup.restore_backup, blob, payload.passphrase.strip()
        )
    except backup.BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    oauth._STATES.clear()
    return result


class ConnectorConfigRequest(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/account")
async def account_state() -> dict[str, Any]:
    """Local account created by Google sign-in (optional; never required to search)."""
    return account.state()


@app.post("/api/account/skip")
async def account_skip() -> dict[str, Any]:
    """Continue without signing in; remembered in data/local.json."""
    return account.skip()


@app.post("/api/account/logout")
async def account_logout() -> dict[str, Any]:
    """Forget the account and its Google sign-in tokens."""
    oauth.delete_tokens("google_login")
    return account.sign_out()



class ConnectorConnectRequest(BaseModel):
    redirect_uri: str = ""


class ConnectorCompleteRequest(BaseModel):
    code: str
    redirect_uri: str = ""
    state: str = ""


class SheetsPushRequest(BaseModel):
    view: str = Field(default="researchers", pattern="^(researchers|papers|venues|leads)$")
    spreadsheet_id: str = ""
    sheet_name: str = ""
    title: str = ""


class CampaignSheetsRequest(BaseModel):
    spreadsheet_id: str = ""
    sheet_name: str = ""


class NotifyRequest(BaseModel):
    connector: str = Field(default="slack", pattern="^(slack|webhook)$")


class MessageReviewRequest(BaseModel):
    needs_review: bool = True
    note: str = ""


@app.get("/api/connectors")
async def connectors_index(request: Request) -> dict[str, Any]:
    return {
        "connectors": connectors.connector_rows(_base_url(request)),
        "transport": connectors.transport_state(),
    }


@app.put("/api/connectors/{connector_id}")
async def connector_save(
    connector_id: str, payload: ConnectorConfigRequest, request: Request
) -> dict[str, Any]:
    try:
        connectors.save_config(connector_id, payload.config)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "connectors": connectors.connector_rows(_base_url(request)),
        "transport": connectors.transport_state(),
    }


@app.delete("/api/connectors/{connector_id}")
async def connector_disconnect(connector_id: str, request: Request) -> dict[str, Any]:
    try:
        connectors.disconnect(connector_id)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "connectors": connectors.connector_rows(_base_url(request)),
        "transport": connectors.transport_state(),
    }


@app.post("/api/connectors/{connector_id}/reset")
async def connector_reset(connector_id: str, request: Request) -> dict[str, Any]:
    try:
        connectors.reset_oauth_config(connector_id)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "connectors": connectors.connector_rows(_base_url(request)),
        "transport": connectors.transport_state(),
    }


@app.post("/api/connectors/{connector_id}/connect")
async def connector_connect(
    connector_id: str, request: Request, payload: ConnectorConnectRequest | None = None
) -> dict[str, Any]:
    redirect = (payload.redirect_uri.strip() if payload else "") or _redirect_uri(request, connector_id)
    try:
        return connectors.auth_url(connector_id, redirect)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _finish_oauth(
    connector_id: str, code: str, redirect_uri: str, state: str
) -> dict[str, Any]:
    try:
        return await connectors.complete_oauth(connector_id, code, redirect_uri, state)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/connectors/{connector_id}/callback")
async def connector_callback(
    connector_id: str,
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
) -> HTMLResponse:
    """OAuth redirect target: exchanges the code, then tells the user to close the tab."""
    if error:
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;padding:2rem'>"
            f"<h2>Connection cancelled</h2><p>{error[:300]}</p></body></html>",
            status_code=400,
        )
    if not code:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:2rem'>"
            "<h2>Missing authorization code</h2></body></html>",
            status_code=400,
        )
    try:
        state_row = await connectors.complete_oauth(
            connector_id, code, _redirect_uri(request, connector_id), state
        )
    except connectors.ConnectorError as exc:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:2rem'>"
            f"<h2>Could not connect</h2><p>{str(exc)[:400]}</p></body></html>",
            status_code=400,
        )
    label = state_row.get("label") or connector_id
    account = state_row.get("account") or ""
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;padding:2rem;text-align:center'>"
        f"<h2>{label} connected</h2><p>{account}</p>"
        "<p>You can close this window and return to Research Scout.</p>"
        "<script>"
        f"try{{window.opener&&window.opener.postMessage({{type:'rs-connector',id:'{connector_id}',ok:true}},'*')}}catch(e){{}}"
        "setTimeout(function(){window.close()}, 700)"
        "</script></body></html>"
    )


@app.post("/api/connectors/{connector_id}/complete")
async def connector_complete(
    connector_id: str, payload: ConnectorCompleteRequest, request: Request
) -> dict[str, Any]:
    redirect = payload.redirect_uri.strip() or _redirect_uri(request, connector_id)
    state_row = await _finish_oauth(connector_id, payload.code.strip(), redirect, payload.state)
    return {
        "connector": state_row,
        "connectors": connectors.connector_rows(_base_url(request)),
        "transport": connectors.transport_state(),
    }


@app.post("/api/connectors/{connector_id}/test")
async def connector_test(connector_id: str) -> dict[str, Any]:
    try:
        return await connectors.test_connector(connector_id)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/jobs/{job_id}/connectors/sheets")
async def job_to_sheets(job_id: str, payload: SheetsPushRequest) -> dict[str, Any]:
    try:
        return await connectors.push_job_to_sheets(
            job_id, payload.view, payload.spreadsheet_id, payload.sheet_name, payload.title
        )
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/campaigns/{campaign_id}/connectors/sheets")
async def campaign_to_sheets(
    campaign_id: str, payload: CampaignSheetsRequest
) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    try:
        result = await connectors.push_campaign_to_sheets(
            campaign_id, payload.spreadsheet_id, payload.sheet_name
        )
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    campaigns_store.add_campaign_event(
        campaign_id, "connector",
        f"Contacts synced to Google Sheets ({result.get('rows', 0)} rows)",
        data={"url": result.get("url")},
    )
    return result


@app.post("/api/campaigns/{campaign_id}/connectors/calendar")
async def campaign_to_calendar(campaign_id: str) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    try:
        result = await connectors.calendar_reminders(campaign_id)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    campaigns_store.add_campaign_event(
        campaign_id, "connector",
        f"{result.get('created', 0)} reminder(s) added to Google Calendar",
        data={"created": result.get("created")},
    )
    return result


@app.post("/api/campaigns/{campaign_id}/connectors/notify")
async def campaign_notify_route(
    campaign_id: str, payload: NotifyRequest
) -> dict[str, Any]:
    if not campaigns_store.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    try:
        return await connectors.notify_campaign(campaign_id, payload.connector)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/campaigns/{campaign_id}/messages/{message_id}/review")
async def message_review(
    campaign_id: str, message_id: str, payload: MessageReviewRequest
) -> dict[str, Any]:
    message = campaigns_store.get_message(message_id)
    if not message or message["campaign_id"] != campaign_id:
        raise HTTPException(status_code=404, detail="Message not found")
    updated = campaigns_store.set_message_review(
        message_id, payload.needs_review, payload.note
    )
    contact = campaigns_store.get_contact(campaign_id, message["contact_id"])
    campaigns_store.add_campaign_event(
        campaign_id, "review",
        (f"{contact['name'] if contact else 'A draft'} marked for review"
         if payload.needs_review else
         f"{contact['name'] if contact else 'A draft'} review flag cleared")
        + (f" — {payload.note}" if payload.note else ""),
        contact_id=message["contact_id"],
        data={"needs_review": payload.needs_review, "note": payload.note},
    )
    return updated or message


app.include_router(autonomy_api.router)


if DIST_DIR.exists():
    app.mount("/", StaticFiles(directory=str(DIST_DIR), html=True), name="static")
