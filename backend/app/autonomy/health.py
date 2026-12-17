"""Operations helpers: health snapshot, structured logs, API budgets, setup checks,
retention.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import sys
import time
from typing import Any

from .. import campaigns, store
from ..config import DATA_DIR, EXPORT_DIR, FROZEN
from . import outbox, policy, queue, repo, scheduler

log = logging.getLogger("research_scout.autonomy")


# ------------------------------------------------------------------ structured logs


def log_event(level: str, event: str, **fields: Any) -> None:
    """One JSON line per event. Never pass secrets in ``fields``."""
    record = {
        "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "level": level.upper(),
        "event": event,
        **{key: value for key, value in fields.items() if "secret" not in key.lower()
           and "password" not in key.lower() and "token" not in key.lower()},
    }
    try:
        print(json.dumps(record, default=str), file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ budgets


def _today(now: float | None = None) -> str:
    now = time.time() if now is None else now
    return _dt.datetime.fromtimestamp(now, _dt.timezone.utc).strftime("%Y-%m-%d")


def _next_day(now: float | None = None) -> float:
    now = time.time() if now is None else now
    day = _dt.datetime.fromtimestamp(now, _dt.timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return (day + _dt.timedelta(days=1)).timestamp()


def set_budget(source: str, limit_per_day: int) -> dict[str, Any]:
    now = time.time()
    repo.execute(
        "INSERT INTO api_budgets (source, limit_per_day, used_today, day, blocked_until, updated_at)"
        " VALUES (?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET limit_per_day=excluded.limit_per_day,"
        " updated_at=excluded.updated_at",
        (source, max(0, int(limit_per_day)), 0, _today(now), 0.0, now),
    )
    return get_budget(source) or {}


def get_budget(source: str) -> dict[str, Any] | None:
    return repo.fetchone("SELECT * FROM api_budgets WHERE source=?", (source,))


def list_budgets(now: float | None = None) -> list[dict[str, Any]]:
    now = time.time() if now is None else now
    rows = repo.fetchall("SELECT * FROM api_budgets ORDER BY source")
    out = []
    for row in rows:
        item = dict(row)
        if item["day"] != _today(now):
            item["used_today"] = 0
            item["blocked_until"] = 0.0
        item["remaining"] = max(0, int(item["limit_per_day"]) - int(item["used_today"])) \
            if int(item["limit_per_day"]) else None
        out.append(item)
    return out


def budget_allow(source: str, *, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    row = get_budget(source)
    if not row:
        return True
    if row["day"] != _today(now):
        return True
    if float(row.get("blocked_until") or 0) > now:
        return False
    limit = int(row.get("limit_per_day") or 0)
    return not limit or int(row.get("used_today") or 0) < limit


def budget_use(source: str, *, count: int = 1, now: float | None = None) -> None:
    now = time.time() if now is None else now
    row = get_budget(source)
    if not row:
        return
    used = 0 if row["day"] != _today(now) else int(row.get("used_today") or 0)
    used += count
    limit = int(row.get("limit_per_day") or 0)
    blocked_until = float(row.get("blocked_until") or 0)
    if limit and used >= limit:
        blocked_until = _next_day(now)
    repo.execute(
        "UPDATE api_budgets SET used_today=?, day=?, blocked_until=?, updated_at=? WHERE source=?",
        (used, _today(now), blocked_until, now, source),
    )


# ------------------------------------------------------------------ setup checks


def _txt_records(name: str) -> list[str]:
    try:
        import dns.resolver  # optional dependency

        answers = dns.resolver.resolve(name, "TXT", lifetime=4.0)
        return [b"".join(r.strings).decode("utf-8", errors="replace") if hasattr(r, "strings")
                else str(r) for r in answers]
    except Exception:  # noqa: BLE001 — DNS unavailable is unknown, not a failure
        return []


def email_auth_check(domain: str) -> dict[str, Any]:
    """Report SPF / DMARC / common DKIM selector presence via public DNS TXT."""
    domain = (domain or "").strip().lower()
    if not domain:
        return {"domain": "", "spf": None, "dmarc": None, "dkim": None,
                "note": "no sender domain configured"}
    txt = _txt_records(domain)
    spf = next((record for record in txt if record.lower().startswith("v=spf1")), None)
    dmarc_records = _txt_records(f"_dmarc.{domain}")
    dmarc = next((record for record in dmarc_records if record.lower().startswith("v=dmarc1")), None)
    dkim_selector = ""
    for selector in ("default", "google", "selector1", "selector2", "k1", "s1", "dkim"):
        records = _txt_records(f"{selector}._domainkey.{domain}")
        if any("v=dkim1" in record.lower() or "k=rsa" in record.lower() for record in records):
            dkim_selector = selector
            break
    return {
        "domain": domain,
        "spf": spf,
        "dmarc": dmarc,
        "dkim": {"selector": dkim_selector, "found": bool(dkim_selector)},
        "spf_ok": bool(spf),
        "dmarc_ok": bool(dmarc),
        "dkim_ok": bool(dkim_selector),
        "note": "DKIM selectors vary by provider; a missing common selector does not always mean DKIM is off.",
    }


def setup_status() -> dict[str, Any]:
    from ..core import local
    from ..core.local import get_prefs

    prefs = get_prefs()
    sender = str(prefs.get("sender_email") or "")
    domain = sender.split("@", 1)[1] if "@" in sender else ""
    data = local.read_local()
    return {
        "sender_email": sender,
        "sender_identity_set": bool(sender and prefs.get("sender_name")),
        "journal_set": bool(prefs.get("journal_name")),
        "smtp_configured": bool(data.get("smtp")),
        "imap_configured": bool(data.get("imap")),
        "writer_configured": bool(local.active_writer()),
        "openalex_key": bool(os.environ.get("OPENALEX_KEY")),
        "email_auth": email_auth_check(domain) if domain else None,
        "dry_run": bool(policy.get_policy().get("dry_run", True)),
        "kill_switch": policy.kill_switch_on(),
        "note": "Use Settings -> email tests to send a test message to yourself.",
    }


# ------------------------------------------------------------------ health


def health_snapshot() -> dict[str, Any]:
    now = time.time()
    def count(sql: str, params: tuple[Any, ...] = ()) -> int:
        row = repo.fetchone(sql, params)
        return int(next(iter(row.values()))) if row else 0

    queue_counts = {
        state: count("SELECT COUNT(*) AS n FROM autonomy_jobs WHERE state=?", (state,))
        for state in ("queued", "running", "done", "dead_letter")
    }
    outbox_counts = {
        state: count("SELECT COUNT(*) AS n FROM outbox WHERE state=?", (state,))
        for state in ("prepared", "sending", "sent", "failed", "needs_review")
    }
    paused = [
        {"campaign_id": campaign["id"], "name": campaign["name"],
         "reason": policy.paused_reason(campaign["id"])}
        for campaign in campaigns.list_campaigns(limit=200)
        if campaign["status"] == "paused"
    ]
    goals = repo.fetchall("SELECT state, COUNT(*) AS n FROM goals GROUP BY state")
    return {
        "ok": True,
        "time": now,
        "backend": repo.backend(),
        "frozen": FROZEN,
        "policy": {key: value for key, value in policy.get_policy().items()
                   if key in ("kill_switch", "dry_run", "daily_cap", "per_domain_cap",
                              "warmup_enabled", "cooldown_days")},
        "queue": queue_counts,
        "outbox": outbox_counts,
        "auto_paused_campaigns": paused,
        "goals": {row["state"]: int(row["n"]) for row in goals},
        "scheduler": [
            {"id": job["id"], "kind": job["kind"], "enabled": bool(job["enabled"]),
             "next_run_at": job["next_run_at"], "last_run_at": job["last_run_at"]}
            for job in scheduler.list_jobs()
        ],
        "budgets": list_budgets(now),
        "exports_dir": str(EXPORT_DIR),
        "data_dir": str(DATA_DIR),
    }


# ------------------------------------------------------------------ retention


def apply_retention(days: int, *, dry_run: bool = True, now: float | None = None) -> dict[str, Any]:
    """Delete finished search runs older than ``days`` (and their campaigns/exports)
    and audit rows older than ``days``. Never runs automatically."""
    now = time.time() if now is None else now
    days = max(1, int(days))
    cutoff = now - days * 86400
    rows = store.db().execute(
        "SELECT id, topic FROM jobs WHERE status IN ('done','partial','failed') AND created_at<?",
        (cutoff,),
    ).fetchall()
    job_ids = [row["id"] for row in rows]
    exports: list[str] = []
    for job_id in job_ids:
        for suffix in ("researchers", "papers", "venues"):
            path = EXPORT_DIR / f"{job_id}_{suffix}.csv"
            if path.exists():
                exports.append(str(path))
    audit_count = repo.fetchone(
        "SELECT COUNT(*) AS n FROM audit_log WHERE ts<?", (cutoff,)
    )
    result = {
        "dry_run": dry_run,
        "days": days,
        "cutoff": cutoff,
        "jobs": job_ids,
        "exports": exports,
        "audit_rows": int(audit_count["n"]) if audit_count else 0,
    }
    if dry_run:
        return result
    for job_id in job_ids:
        store.delete_job(job_id)
    for path in exports:
        try:
            os.remove(path)
        except OSError:
            pass
    repo.execute("DELETE FROM audit_log WHERE ts<?", (cutoff,))
    policy.audit(
        action="retention.apply", entity="data", entity_id="retention", decision="deleted",
        reason=f"older than {days} days", inputs={"jobs": len(job_ids), "exports": len(exports)},
    )
    return result
