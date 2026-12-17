"""Safety controls: kill switch, dry-run, caps, warm-up, auto-pause, cooldown,
country policy and the audit log.

Defaults are conservative: dry-run is on until the operator turns it off, Germany and
contacts with no country need human review, and every automated decision is audited.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .. import campaigns, store
from . import repo

TENANT = "local"
DEFAULTS: dict[str, Any] = {
    "kill_switch": False,
    "dry_run": True,
    "daily_cap": 100,
    "per_domain_cap": 5,
    "warmup_enabled": True,
    "warmup_schedule": [10, 20, 40, 80, 160, 320, 640],
    "bounce_rate_threshold": 0.03,
    "min_sends_for_bounce_rate": 50,
    "consecutive_bounce_limit": 3,
    "cooldown_days": 90,
    "manual_review_countries": ["DE"],
    "blocked_countries": [],
    "allowed_countries": [],
    "country_policy": {},
}
SECRET_KEYS = set()

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ------------------------------------------------------------------ settings


def get_policy(tenant_id: str = TENANT) -> dict[str, Any]:
    out = dict(DEFAULTS)
    rows = repo.fetchall(
        "SELECT key, value FROM autonomy_settings WHERE tenant_id=?", (tenant_id,)
    )
    for row in rows:
        try:
            out[row["key"]] = json.loads(row["value"])
        except (TypeError, ValueError):
            out[row["key"]] = row["value"]
    return out


def update_policy(*, actor: str = "operator", tenant_id: str = TENANT, **changes: Any) -> dict[str, Any]:
    now = time.time()
    allowed = set(DEFAULTS)
    applied: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in allowed and key not in ("auto_paused_reason",):
            if key.startswith("paused:") and isinstance(value, (dict, bool, str, type(None))):
                applied[key] = value
            continue
        applied[key] = value
    for key, value in applied.items():
        repo.execute(
            "INSERT INTO autonomy_settings (tenant_id, key, value, updated_at) VALUES (?,?,?,?)"
            " ON CONFLICT(tenant_id, key) DO UPDATE SET value=excluded.value,"
            " updated_at=excluded.updated_at",
            (tenant_id, key, json.dumps(value), now),
        )
    if applied:
        audit(
            action="policy.update", entity="settings", entity_id="global",
            decision="updated", reason="operator changed policy",
            inputs={key: value for key, value in applied.items() if key not in SECRET_KEYS},
            actor=actor, tenant_id=tenant_id,
        )
    return get_policy(tenant_id)


def kill_switch_on(tenant_id: str = TENANT) -> bool:
    return bool(get_policy(tenant_id).get("kill_switch"))


def set_kill_switch(on: bool, *, actor: str = "operator") -> dict[str, Any]:
    return update_policy(actor=actor, kill_switch=bool(on))


# ------------------------------------------------------------------ audit


def audit(
    *,
    action: str,
    entity: str = "",
    entity_id: str = "",
    decision: str = "",
    reason: str = "",
    inputs: Any = None,
    actor: str = "system",
    tenant_id: str = TENANT,
) -> None:
    """Append one automated or human decision with inputs and reason."""
    now = time.time()
    try:
        payload = json.dumps(inputs, default=str) if inputs is not None else None
    except (TypeError, ValueError):
        payload = json.dumps(str(inputs))
    repo.execute(
        "INSERT INTO audit_log (ts, tenant_id, actor, action, entity, entity_id,"
        " decision, reason, inputs) VALUES (?,?,?,?,?,?,?,?,?)",
        (now, tenant_id, actor, action, entity, entity_id, decision, reason, payload),
    )


def audit_log(
    *, limit: int = 100, action: str | None = None, entity_id: str | None = None,
    tenant_id: str = TENANT,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM audit_log WHERE tenant_id=?"
    params: list[Any] = [tenant_id]
    if action:
        sql += " AND action=?"
        params.append(action)
    if entity_id:
        sql += " AND entity_id=?"
        params.append(entity_id)
    sql += " ORDER BY seq DESC LIMIT ?"
    params.append(limit)
    rows = repo.fetchall(sql, params)
    for row in rows:
        if row.get("inputs"):
            try:
                row["inputs"] = json.loads(row["inputs"])
            except (TypeError, ValueError):
                pass
    return rows


# ------------------------------------------------------------------ campaign pause state

PAUSE_PREFIX = "paused:"


def pause_state(campaign_id: str, tenant_id: str = TENANT) -> dict[str, Any] | None:
    rows = repo.fetchall(
        "SELECT value FROM autonomy_settings WHERE tenant_id=? AND key=?",
        (tenant_id, PAUSE_PREFIX + campaign_id),
    )
    if not rows:
        return None
    try:
        data = json.loads(rows[0]["value"])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def auto_pause(
    campaign_id: str, reason: str, *, actor: str = "system", detail: Any = None,
) -> dict[str, Any]:
    now = time.time()
    state = {"paused": True, "reason": reason, "at": now, "detail": detail or {}}
    repo.execute(
        "INSERT INTO autonomy_settings (tenant_id, key, value, updated_at) VALUES (?,?,?,?)"
        " ON CONFLICT(tenant_id, key) DO UPDATE SET value=excluded.value,"
        " updated_at=excluded.updated_at",
        (TENANT, PAUSE_PREFIX + campaign_id, json.dumps(state), now),
    )
    try:
        campaign = campaigns.get_campaign(campaign_id)
        if campaign and campaign["status"] != "paused":
            campaigns.update_campaign(campaign_id, status="paused")
        campaigns.add_campaign_event(
            campaign_id, "auto_paused", f"Campaign auto-paused: {reason}", data=state
        )
    except Exception:  # noqa: BLE001 — pausing must be recorded even if the campaign is gone
        pass
    audit(
        action="campaign.auto_pause", entity="campaign", entity_id=campaign_id,
        decision="paused", reason=reason, inputs=detail or {}, actor=actor,
    )
    return state


def resume_campaign(campaign_id: str, *, actor: str = "operator") -> None:
    repo.execute(
        "DELETE FROM autonomy_settings WHERE tenant_id=? AND key=?",
        (TENANT, PAUSE_PREFIX + campaign_id),
    )
    campaign = campaigns.get_campaign(campaign_id)
    if campaign and campaign["status"] == "paused":
        campaigns.update_campaign(campaign_id, status="active")
    audit(
        action="campaign.resume", entity="campaign", entity_id=campaign_id,
        decision="allowed", reason="operator resumed campaign", actor=actor,
    )


def paused_reason(campaign_id: str) -> str:
    state = pause_state(campaign_id)
    return str((state or {}).get("reason") or "") if state and state.get("paused") else ""


# ------------------------------------------------------------------ caps


def day_start(now: float | None = None) -> float:
    now = time.time() if now is None else now
    import datetime as _dt

    d = _dt.datetime.fromtimestamp(now, _dt.timezone.utc)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def domain_of(email: str) -> str:
    return (email.split("@", 1)[1].lower().strip() if "@" in (email or "") else "")


def _contacts_for_campaign(campaign_id: str) -> list[dict[str, Any]]:
    with store.db_lock:
        rows = store.db().execute(
            "SELECT * FROM contacts WHERE campaign_id=?", (campaign_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def _sent_messages(campaign_id: str, since: float = 0.0) -> list[dict[str, Any]]:
    with store.db_lock:
        rows = store.db().execute(
            "SELECT m.id, m.contact_id, m.sent_at, c.email, c.status AS contact_status"
            " FROM messages m JOIN contacts c ON c.id=m.contact_id"
            " WHERE m.campaign_id=? AND m.status='sent' AND m.sent_at>=?",
            (campaign_id, since),
        ).fetchall()
    return [dict(row) for row in rows]


def warmup_cap(campaign: dict[str, Any], *, now: float | None = None) -> int:
    policy = get_policy()
    if not policy.get("warmup_enabled"):
        return 0
    schedule = [int(v) for v in policy.get("warmup_schedule") or [] if int(v) > 0]
    if not schedule:
        return 0
    now = time.time() if now is None else now
    created = float(campaign.get("created_at") or now)
    day_index = max(0, int((now - created) // 86400))
    return schedule[min(day_index, len(schedule) - 1)]


def effective_daily_cap(campaign: dict[str, Any], *, now: float | None = None) -> int:
    policy = get_policy()
    config = campaign.get("config") or {}
    caps = [int(v) for v in (
        config.get("daily_cap") or 0,
        policy.get("daily_cap") or 0,
    ) if int(v or 0) > 0]
    cap = min(caps) if caps else 0
    warm = warmup_cap(campaign, now=now)
    if warm:
        cap = min(cap, warm) if cap else warm
    return cap


def domain_sent_today(campaign_id: str, domain: str, *, now: float | None = None) -> int:
    start = day_start(now)
    return sum(
        1 for row in _sent_messages(campaign_id, start)
        if domain_of(row.get("email") or "") == domain
    )


# ------------------------------------------------------------------ country policy


def country_decision(
    country: str = "", country_code: str = "", *, policy: dict[str, Any] | None = None,
) -> str:
    """Return ``allow``, ``manual_review`` or ``block`` for a contact's country."""
    policy = policy or get_policy()
    code = (country_code or "").strip().upper()
    name = (country or "").strip().lower()
    overrides = policy.get("country_policy") or {}
    # Explicit per-country override first.
    for key in (code, name):
        if key and key in overrides:
            return _norm_decision(overrides[key])
    blocked = {str(c).upper() for c in policy.get("blocked_countries") or []}
    manual = {str(c).upper() for c in policy.get("manual_review_countries") or []}
    if code and code in blocked:
        return "block"
    if name and name in {str(c).lower() for c in policy.get("blocked_countries") or []}:
        return "block"
    if not code and not name:
        return "manual_review"  # unknown country
    if code in manual or name in {str(c).lower() for c in policy.get("manual_review_countries") or []}:
        return "manual_review"
    return "allow"


def _norm_decision(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("allow", "allowed"):
        return "allow"
    if text in ("block", "blocked", "deny"):
        return "block"
    return "manual_review"


def requires_manual_review(contact: dict[str, Any]) -> bool:
    decision = country_decision(
        str(contact.get("country") or ""), str(contact.get("country_code") or "")
    )
    return decision != "allow"


# ------------------------------------------------------------------ contact eligibility


def _other_campaign_conflict(contact: dict[str, Any], campaign_id: str) -> tuple[str, str]:
    email = campaigns.normalize_email(str(contact.get("email") or ""))
    if not email:
        return "", ""
    policy = get_policy()
    cooldown_days = max(0, int(policy.get("cooldown_days") or 0))
    cutoff = time.time() - cooldown_days * 86400
    with store.db_lock:
        rows = store.db().execute(
            "SELECT c.campaign_id, c.status, c.last_sent_at, camp.status AS camp_status,"
            " camp.name AS camp_name FROM contacts c JOIN campaigns camp ON camp.id=c.campaign_id"
            " WHERE LOWER(c.email)=? AND c.campaign_id<>?",
            (email, campaign_id),
        ).fetchall()
    active = {"draft", "active", "paused"}
    for row in rows:
        item = dict(row)
        if item["camp_status"] in active and item["status"] in (
            "pending", "drafted", "approved", "sent", "replied"
        ):
            return "active_campaign", (
                f"{email} is already in campaign {item['camp_name']!r} ({item['camp_status']})"
            )
        if cooldown_days and item.get("last_sent_at") and float(item["last_sent_at"]) > cutoff:
            return "cooldown", (
                f"{email} was contacted in another campaign within the {cooldown_days}-day cooldown"
            )
    return "", ""


def policy_check(
    *,
    campaign: dict[str, Any],
    contact: dict[str, Any],
    message: dict[str, Any],
    config: dict[str, Any] | None = None,
    auto: bool = False,
    now: float | None = None,
    actor: str = "system",
    audit_it: bool = True,
) -> dict[str, Any]:
    """Decide whether this one send may proceed. Deny reasons are machine-readable."""
    now = time.time() if now is None else now
    policy = get_policy()
    campaign_id = campaign["id"]
    email = str(contact.get("email") or "").strip().lower()

    def deny(
        reason: str, decision: str = "deny", extra: dict[str, Any] | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        details = {**kw, **(extra or {})}
        result = {"allow": decision == "allow", "decision": decision, "reason": reason, **kw}
        if extra:
            result.update(extra)
        if audit_it:
            audit(
                action="send.decision", entity="contact", entity_id=str(contact.get("id") or ""),
                decision=decision, reason=reason,
                inputs={
                    "campaign_id": campaign_id, "email": email,
                    "message_id": message.get("id"), "auto": auto, **details,
                },
                actor=actor,
            )
        return result

    def allow(reason: str = "ok", **extra: Any) -> dict[str, Any]:
        result = {"allow": True, "decision": "allow", "reason": reason, **extra}
        if audit_it:
            audit(
                action="send.decision", entity="contact", entity_id=str(contact.get("id") or ""),
                decision="allow", reason=reason,
                inputs={"campaign_id": campaign_id, "email": email,
                        "message_id": message.get("id"), "auto": auto, **extra},
                actor=actor,
            )
        return result

    if policy.get("kill_switch"):
        return deny("kill_switch")
    if policy.get("dry_run"):
        return deny("dry_run", decision="dry_run")
    paused = paused_reason(campaign_id)
    if paused:
        return deny(f"auto_paused: {paused}")
    if campaign.get("status") in ("paused", "done"):
        return deny(f"campaign_not_active ({campaign.get('status')})")
    if not email or not _EMAIL_RE.match(email):
        return deny("invalid_email")
    if contact.get("status") in ("replied", "bounced", "opted_out", "do_not_contact"):
        return deny(f"contact_status_{contact.get('status')}")
    if campaigns.is_suppressed(email):
        return deny("suppressed")

    policy_country = country_decision(
        str(contact.get("country") or ""), str(contact.get("country_code") or ""),
        policy=policy,
    )
    if policy_country == "block":
        return deny("country_blocked", country_policy=policy_country)
    if policy_country == "manual_review" and auto:
        return deny("country_manual_review", country_policy=policy_country)

    body = str(message.get("body") or "").lower()
    if not any(marker in body for marker in (
        "unsubscribe", "opt out", "opt-out", "do not receive further", "stop receiving"
    )):
        return deny("missing_opt_out")

    kind, reason = _other_campaign_conflict(contact, campaign_id)
    if kind:
        return deny(kind, extra={"detail": reason})

    cap = effective_daily_cap(campaign, now=now)
    sent_today = sum(
        1 for row in _sent_messages(campaign_id, day_start(now))
    )
    if cap and sent_today >= cap:
        return deny("daily_cap", cap=cap, sent_today=sent_today)
    domain_cap = int(policy.get("per_domain_cap") or 0)
    if domain_cap:
        domain = domain_of(email)
        already = domain_sent_today(campaign_id, domain, now=now)
        if already >= domain_cap:
            return deny("domain_cap", domain=domain, domain_cap=domain_cap)

    return allow(country_policy=policy_country)


# ------------------------------------------------------------------ health auto-pause


def evaluate_health(campaign_id: str, *, now: float | None = None) -> dict[str, Any]:
    """Auto-pause on bounce rate > threshold (after enough sends) or 3 hard bounces."""
    policy = get_policy()
    contacts = _contacts_for_campaign(campaign_id)
    sent = [c for c in contacts if c.get("last_sent_at")]
    bounced = [c for c in contacts if c.get("bounced_at")]
    total_sent = len(sent)
    rate = (len(bounced) / total_sent) if total_sent else 0.0
    threshold = float(policy.get("bounce_rate_threshold") or 0.03)
    min_sends = int(policy.get("min_sends_for_bounce_rate") or 50)
    consecutive_limit = int(policy.get("consecutive_bounce_limit") or 3)
    recent = sorted(sent, key=lambda c: float(c.get("last_sent_at") or 0), reverse=True)[:consecutive_limit]
    consecutive = bool(recent) and len(recent) >= consecutive_limit and all(
        c.get("status") == "bounced" for c in recent
    )
    result = {
        "sent": total_sent, "bounced": len(bounced), "bounce_rate": round(rate, 4),
        "consecutive_bounces": consecutive, "paused": False, "reason": "",
    }
    reason = ""
    if total_sent >= min_sends and rate > threshold:
        reason = f"bounce rate {rate:.1%} is above {threshold:.1%} after {total_sent} sends"
    elif consecutive:
        reason = f"{consecutive_limit} consecutive hard bounces"
    if reason and not paused_reason(campaign_id):
        auto_pause(campaign_id, reason, detail=result)
        result.update(paused=True, reason=reason)
    elif paused_reason(campaign_id):
        result.update(paused=True, reason=paused_reason(campaign_id))
    return result


def pause_for_auth_failure(campaign_id: str, error: str = "") -> None:
    auto_pause(campaign_id, "mail authentication failure", detail={"error": str(error)[:300]})


def record_spam_complaint(email: str, *, campaign_id: str = "", reason: str = "spam complaint") -> None:
    """A complaint suppresses the address, pauses the campaign and is audited."""
    campaigns.suppress_email(email, reason=reason, campaign_id=campaign_id)
    if campaign_id:
        auto_pause(campaign_id, "spam complaint", detail={"email": email})
    audit(
        action="complaint", entity="contact", entity_id=email, decision="suppressed",
        reason=reason, inputs={"campaign_id": campaign_id},
    )


#: Errors that mean the mail credentials are wrong — pause instead of retrying.
AUTH_ERROR_MARKERS = (
    "authentication", "auth failed", "invalid credentials", "login failed",
    "535", "5.7.8", "401", "invalid_grant", "unauthorized",
)


def looks_like_auth_failure(error: str) -> bool:
    lowered = (error or "").lower()
    return any(marker in lowered for marker in AUTH_ERROR_MARKERS)
