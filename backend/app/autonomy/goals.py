"""Campaign goal state machine.

Stages: search -> score -> enrich -> draft -> verify -> approve -> send -> triage.

Levels:
  L0  draft only
  L1  human approves batches (default)
  L2  auto-send first emails above the relevance threshold
  L3  L2 plus auto follow-ups; replies escalate to a human

The LLM is never in the control path: every stage transition is deterministic.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import inspect
import json
import time
import uuid
from typing import Any, Callable

from .. import campaigns, campaigns_runner, store
from ..agents.plan import build_plan
from . import email_checks, policy, queue, repo, scoring, verify as draft_verify

STAGES = ("search", "score", "enrich", "draft", "verify", "approve", "send", "triage")
LEVELS = ("L0", "L1", "L2", "L3")
DEFAULT_RELEVANCE_THRESHOLD = 0.80

DEFAULT_CONFIG: dict[str, Any] = {
    "topic": "",
    "journal_name": "",
    "countries": [],
    "target_invitations": 50,
    "daily_cap": 20,
    "stop_date": "",
    "relevance_threshold": DEFAULT_RELEVANCE_THRESHOLD,
    "contact_limit": 0,
    "search": {},
    "sender": {},
    "draft_batch": 0,
}


def new_goal_id() -> str:
    return "goal_" + uuid.uuid4().hex[:10]


def normalize_level(value: Any, default: str = "L1") -> str:
    text = str(value or default).strip().upper()
    if text in ("0", "1", "2", "3"):
        text = "L" + text
    return text if text in LEVELS else default


def merge_config(stored: dict[str, Any] | None, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    config = dict(DEFAULT_CONFIG)
    for source in (stored or {}, overrides or {}):
        for key, value in source.items():
            if key in config and value is not None:
                config[key] = value
    try:
        config["target_invitations"] = max(0, int(config["target_invitations"]))
        config["daily_cap"] = max(0, int(config["daily_cap"]))
        config["relevance_threshold"] = float(config["relevance_threshold"])
        config["draft_batch"] = max(0, int(config["draft_batch"]))
        config["contact_limit"] = max(0, int(config["contact_limit"]))
    except (TypeError, ValueError):
        config["relevance_threshold"] = DEFAULT_RELEVANCE_THRESHOLD
    return config


def _goal_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    item = dict(row)
    try:
        item["config"] = merge_config(json.loads(item.get("config") or "{}"))
    except (TypeError, ValueError):
        item["config"] = merge_config({})
    return item


def create_goal(
    name: str, config: dict[str, Any] | None = None, *,
    autonomy_level: str | None = None, now: float | None = None,
    tenant_id: str = "local",
) -> dict[str, Any]:
    now = time.time() if now is None else now
    merged = merge_config(config)
    level = normalize_level(autonomy_level or (config or {}).get("autonomy_level") or "L1")
    if level not in LEVELS:
        raise ValueError(f"unknown autonomy level: {level}")
    topic = str(merged.get("topic") or "").strip()
    if len(topic) < 3:
        raise ValueError("A goal needs a topic of at least 3 characters.")
    goal_id = new_goal_id()
    repo.execute(
        "INSERT INTO goals (id, tenant_id, name, config, stage, state, autonomy_level,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (goal_id, tenant_id, name.strip() or topic, json.dumps(merged), "search", "active",
         level, now, now),
    )
    add_goal_event(goal_id, "search", f"Goal created ({level}) — topic: {topic}")
    policy.audit(
        action="goal.create", entity="goal", entity_id=goal_id, decision="created",
        reason=f"autonomy {level}", inputs={"topic": topic, "level": level}, tenant_id=tenant_id,
    )
    return get_goal(goal_id)  # type: ignore[return-value]


def get_goal(goal_id: str) -> dict[str, Any] | None:
    return _goal_row(repo.fetchone("SELECT * FROM goals WHERE id=?", (goal_id,)))


def list_goals(limit: int = 50) -> list[dict[str, Any]]:
    rows = repo.fetchall("SELECT * FROM goals ORDER BY created_at DESC LIMIT ?", (limit,))
    return [_goal_row(row) for row in rows]  # type: ignore[misc]


def update_goal(goal_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {"name", "config", "stage", "state", "autonomy_level", "job_id", "campaign_id",
               "last_error", "finished_at"}
    changes = {key: value for key, value in fields.items() if key in allowed}
    if not changes:
        return get_goal(goal_id)
    if "config" in changes:
        changes["config"] = json.dumps(merge_config(changes["config"]))
    changes["updated_at"] = time.time()
    sets = ", ".join(f"{key}=?" for key in changes)
    repo.execute(f"UPDATE goals SET {sets} WHERE id=?", (*changes.values(), goal_id))
    return get_goal(goal_id)


def delete_goal(goal_id: str) -> bool:
    repo.execute("DELETE FROM goal_events WHERE goal_id=?", (goal_id,))
    cursor = repo.execute("DELETE FROM goals WHERE id=?", (goal_id,))
    return bool(getattr(cursor, "rowcount", 0))


def add_goal_event(goal_id: str, stage: str, message: str, data: Any = None) -> None:
    repo.execute(
        "INSERT INTO goal_events (goal_id, ts, stage, message, data) VALUES (?,?,?,?,?)",
        (goal_id, time.time(), stage, message,
         json.dumps(data, default=str) if data is not None else None),
    )


def goal_events(goal_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = repo.fetchall(
        "SELECT * FROM goal_events WHERE goal_id=? ORDER BY seq DESC LIMIT ?", (goal_id, limit)
    )
    rows.reverse()
    for row in rows:
        if row.get("data"):
            try:
                row["data"] = json.loads(row["data"])
            except (TypeError, ValueError):
                pass
    return rows


# ------------------------------------------------------------------ default ops


def _count_sent(campaign_id: str) -> int:
    with store.db_lock:
        row = store.db().execute(
            "SELECT COUNT(*) AS n FROM contacts WHERE campaign_id=? AND last_sent_at IS NOT NULL",
            (campaign_id,),
        ).fetchone()
    return int(row["n"])


def _default_start_search(config: dict[str, Any]) -> str:
    topic = str(config.get("topic") or "").strip()
    raw: dict[str, Any] = {
        "topic": topic, "year_from": 2019, "year_to": 2026, "max_works": 200,
        "min_papers": 1, "sources": None, "deep": False, "venue_enrich": True,
        "countries": config.get("countries") or [], "work_types": None,
        "email_only": True, "depth": 2,
    }
    raw.update(config.get("search") or {})
    raw["topic"] = topic
    build_plan(raw)  # validates before persisting
    job_id = store.new_id()
    store.create_job(job_id, topic, raw)
    store.add_event(job_id, "queued", "Goal started a search")
    queue.enqueue(
        "search.run", {"job_id": job_id, "params": raw},
        idempotency_key=f"search.run:{job_id}",
    )
    return job_id


def _default_search_status(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        return {"state": "failed", "error": "search job not found"}
    return {"state": job["status"], "error": job.get("error")}


def _default_create_campaign(goal: dict[str, Any], config: dict[str, Any]) -> str:
    job_id = str(goal.get("job_id") or "")
    artifact = store.get_artifact(job_id)
    if not artifact:
        raise ValueError("search run has no artifact yet")
    rows = campaigns.lead_rows_for_campaign(artifact["authors"])
    countries = {str(code).upper() for code in (config.get("countries") or [])}
    if countries:
        rows = [row for row in rows if str(row.get("country_code") or "").upper() in countries]
    limit = int(config.get("contact_limit") or 0)
    if limit:
        rows = rows[:limit]
    if not rows:
        raise ValueError("no researchers with a published email matched the goal filters")
    sender = config.get("sender") or {}
    campaign_config = {
        "sender_name": sender.get("sender_name") or "",
        "sender_title": sender.get("sender_title") or "Editorial Office",
        "sender_email": sender.get("sender_email") or "",
        "reply_to": sender.get("reply_to") or "",
        "journal_name": config.get("journal_name") or sender.get("journal_name") or "",
        "journal_scope": sender.get("journal_scope") or "",
        "journal_url": sender.get("journal_url") or "",
        "daily_cap": int(config.get("daily_cap") or 20),
        "auto_draft_followups": normalize_level(goal.get("autonomy_level")) == "L3",
    }
    campaign = campaigns.create_campaign(
        job_id, f"{goal['name']} — {config.get('topic', '')}", campaign_config,
        status="active",
    )
    campaigns.add_contacts(campaign["id"], rows)
    campaigns.add_campaign_event(
        campaign["id"], "created",
        f"Campaign created by goal {goal['id']} with {len(rows)} contacts",
    )
    return campaign["id"]


def _resolved_config(campaign_id: str) -> dict[str, Any]:
    campaign = campaigns.get_campaign(campaign_id)
    if not campaign:
        return {}
    return campaigns_runner._resolved_config(campaign)


def _default_score_contacts(campaign_id: str, config: dict[str, Any]) -> int:
    topic = str(config.get("topic") or "")
    count = 0
    for contact in campaigns.all_contacts(campaign_id):
        result = scoring.score_contact(
            contact, topic, checks=contact.get("email_checks") or None,
        )
        campaigns.update_contact(
            contact["id"], relevance_score=result["score"],
            relevance_components=result["components"],
        )
        count += 1
    return count


def _default_enrich_contacts(campaign_id: str, config: dict[str, Any]) -> int:
    topic = str(config.get("topic") or "")
    count = 0
    for contact in campaigns.all_contacts(campaign_id):
        checks = email_checks.check_email(contact)
        result = scoring.score_contact(contact, topic, checks=checks)
        campaigns.update_contact(
            contact["id"], email_checks=checks, relevance_score=result["score"],
            relevance_components=result["components"],
        )
        count += 1
    return count


def _default_draft(campaign_id: str, config: dict[str, Any], kind: str) -> dict[str, Any]:
    limit = int(config.get("draft_batch") or 0)
    return campaigns_runner.start_drafting(campaign_id, kind=kind, limit=limit)


def _default_draft_status(campaign_id: str) -> dict[str, Any]:
    return campaigns_runner.state("draft", campaign_id)


def _default_verify_drafts(campaign_id: str, config: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolved_config(campaign_id)
    checked = blocked = 0
    for message in campaigns.list_messages(campaign_id, statuses=["draft"], limit=5000):
        if message.get("needs_review"):
            continue
        contact = campaigns.get_contact(campaign_id, message["contact_id"])
        if not contact:
            continue
        result = draft_verify.verify_message_for_contact(message, contact, resolved)
        checked += 1
        if result["ok"]:
            campaigns.update_contact(contact["id"], verified=1)
        else:
            blocked += 1
            campaigns.set_message_review(
                message["id"], True,
                "Draft blocked: " + "; ".join(result["issues"][:6]),
            )
            campaigns.update_contact(contact["id"], verified=0)
    return {"checked": checked, "blocked": blocked}


def _default_send(campaign_id: str, config: dict[str, Any]) -> dict[str, Any]:
    target = int(config.get("target_invitations") or 0)
    remaining = (target - _count_sent(campaign_id)) if target else 0
    if target and remaining <= 0:
        return {"running": False, "sent": 0, "total": 0}
    return campaigns_runner.start_sending(campaign_id, limit=remaining or 0)


def _default_send_status(campaign_id: str) -> dict[str, Any]:
    return campaigns_runner.state("send", campaign_id)


async def _default_triage(goal_id: str, campaign_id: str, config: dict[str, Any]) -> dict[str, Any]:
    result = await campaigns_runner.poll_replies(force=True)
    return result.get("last") or result


def default_ops() -> dict[str, Callable[..., Any]]:
    return {
        "start_search": _default_start_search,
        "search_status": _default_search_status,
        "create_campaign": _default_create_campaign,
        "score_contacts": _default_score_contacts,
        "enrich_contacts": _default_enrich_contacts,
        "draft": _default_draft,
        "draft_status": _default_draft_status,
        "verify_drafts": _default_verify_drafts,
        "send": _default_send,
        "send_status": _default_send_status,
        "triage": _default_triage,
    }


# ------------------------------------------------------------------ state machine


async def _call(func: Callable[..., Any] | None, *args: Any, **kwargs: Any) -> Any:
    if func is None:
        return None
    value = func(*args, **kwargs)
    if inspect.isawaitable(value):
        value = await value
    return value


def _stop_date_passed(config: dict[str, Any], now: float) -> bool:
    raw = str(config.get("stop_date") or "").strip()
    if not raw:
        return False
    try:
        if raw.replace(".", "", 1).isdigit():
            return now >= float(raw)
        date = _dt.datetime.fromisoformat(raw).replace(
            hour=23, minute=59, second=59, tzinfo=_dt.timezone.utc
        )
        return now > date.timestamp()
    except ValueError:
        return False


def _target_reached(campaign_id: str, config: dict[str, Any]) -> bool:
    target = int(config.get("target_invitations") or 0)
    return bool(target and _count_sent(campaign_id) >= target)


def _finish(goal: dict[str, Any], reason: str, now: float) -> dict[str, Any]:
    updated = update_goal(
        goal["id"], state="done", finished_at=now, last_error=None
    )
    add_goal_event(goal["id"], goal.get("stage") or "triage", f"Goal done: {reason}")
    policy.audit(
        action="goal.done", entity="goal", entity_id=goal["id"], decision="done",
        reason=reason, inputs={"sent": _count_sent(goal.get("campaign_id") or "")},
    )
    return updated  # type: ignore[return-value]


def _wait(goal: dict[str, Any], action: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"goal": goal, "action": action, "message": message, **extra}


def _eligible_for_auto_approve(
    message: dict[str, Any], contact: dict[str, Any], config: dict[str, Any], level: str,
) -> tuple[bool, str]:
    if message.get("needs_review"):
        return False, "needs_review"
    if level == "L2" and message.get("kind") != "initial":
        return False, "followup_requires_L3"
    if contact.get("status") in ("replied", "bounced", "opted_out", "do_not_contact"):
        return False, f"contact_{contact.get('status')}"
    if campaigns.is_suppressed(contact.get("email") or ""):
        return False, "suppressed"
    threshold = float(config.get("relevance_threshold") or DEFAULT_RELEVANCE_THRESHOLD)
    score = float(contact.get("relevance_score") or 0)
    if score < threshold:
        return False, f"below_threshold ({score:.2f} < {threshold:.2f})"
    if not int(contact.get("verified") or 0):
        return False, "draft_not_verified"
    country = policy.country_decision(
        str(contact.get("country") or ""), str(contact.get("country_code") or "")
    )
    if country != "allow":
        return False, f"country_{country}"
    return True, "ok"


async def advance_goal(
    goal_id: str, *, ops: dict[str, Callable[..., Any]] | None = None,
    now: float | None = None, actor: str = "system",
) -> dict[str, Any]:
    """Run exactly one deterministic step of the goal."""
    now = time.time() if now is None else now
    ops = {**default_ops(), **(ops or {})}
    goal = get_goal(goal_id)
    if not goal:
        return {"goal": None, "action": "missing", "message": "goal not found"}
    if goal["state"] in ("done", "failed", "paused", "cancelled"):
        return _wait(goal, "skip", f"goal is {goal['state']}")
    if goal["state"] == "awaiting_review":
        approved_exists = bool(campaigns.list_messages(
            goal.get("campaign_id") or "", statuses=["approved"], limit=1
        ))
        # L0 never advances past human review; others wait until a human approves.
        if goal["autonomy_level"] == "L0" or goal["stage"] != "approve" or not approved_exists:
            return _wait(goal, "awaiting_review", "waiting for a human")

    config = goal["config"]
    level = normalize_level(goal["autonomy_level"])
    stage = goal["stage"]
    campaign_id = goal.get("campaign_id") or ""

    async def step() -> dict[str, Any]:
        nonlocal goal, campaign_id
        if stage == "search":
            if not goal.get("job_id"):
                job_id = await _call(ops["start_search"], config)
                if not job_id:
                    add_goal_event(goal_id, "search", "Search could not start")
                    return _wait(goal, "waiting", "search did not start")
                goal = update_goal(
                    goal_id, job_id=str(job_id), state="active", last_error=None
                )  # type: ignore[assignment]
                add_goal_event(goal_id, "search", f"Search queued as run {job_id}")
                return _wait(goal, "waiting", "search queued", job_id=str(job_id))
            status = await _call(ops["search_status"], goal["job_id"]) or {}
            state = str(status.get("state") or "")
            if state == "failed":
                update_goal(goal_id, state="failed", last_error=str(status.get("error") or "search failed"))
                add_goal_event(goal_id, "search", f"Search failed: {status.get('error')}")
                return _wait(get_goal(goal_id), "failed", str(status.get("error") or "search failed"))  # type: ignore[arg-type]
            if state in ("done", "partial"):
                if not campaign_id:
                    campaign_id = str(await _call(ops["create_campaign"], goal, config) or "")
                if not campaign_id:
                    raise ValueError("campaign could not be created")
                goal = update_goal(goal_id, campaign_id=campaign_id, stage="score", state="active")
                add_goal_event(goal_id, "search", f"Search finished ({state}); campaign {campaign_id} ready")
                return {"goal": goal, "action": "advanced", "message": "search complete"}

        if stage in ("score", "enrich", "draft") and not campaign_id:
            raise ValueError("goal has no campaign")

        if stage == "score":
            count = await _call(ops["score_contacts"], campaign_id, config)
            goal = update_goal(goal_id, stage="enrich")
            add_goal_event(goal_id, "score", f"Scored {count} contact(s) for relevance")
            return {"goal": goal, "action": "advanced", "message": "scored"}

        if stage == "enrich":
            count = await _call(ops["enrich_contacts"], campaign_id, config)
            goal = update_goal(goal_id, stage="draft")
            add_goal_event(goal_id, "enrich", f"Checked email quality for {count} contact(s)")
            return {"goal": goal, "action": "advanced", "message": "enriched"}

        if stage == "draft":
            state = await _call(ops["draft_status"], campaign_id) or {}
            if state.get("running"):
                return _wait(goal, "waiting", "drafting in progress")
            initial = campaigns_runner.draft_targets(campaign_id, "initial")
            followups: list[dict[str, Any]] = []
            if level == "L3":
                followups = campaigns_runner.draft_targets(campaign_id, "followup")
            if level == "L0" and initial:
                initial = initial[:1]  # L0: draft one for preview only
            if initial:
                kind = "initial"
                chosen = initial
            elif followups:
                kind = "followup"
                chosen = followups
            else:
                goal = update_goal(goal_id, stage="verify")
                add_goal_event(goal_id, "draft", "No contacts left to draft")
                return {"goal": goal, "action": "advanced", "message": "nothing to draft"}
            started = await _call(ops["draft"], campaign_id, config, kind) or {}
            add_goal_event(
                goal_id, "draft",
                f"Drafting {len(chosen)} {kind} message(s)"
                + (f" ({started.get('done', 0)} written)" if started.get("done") is not None else ""),
            )
            if started.get("running"):
                return _wait(goal, "waiting", "drafting in progress")
            return _wait(goal, "drafting", "draft pass finished")

        if stage == "verify":
            result = await _call(ops["verify_drafts"], campaign_id, config) or {}
            goal = update_goal(goal_id, stage="approve")
            add_goal_event(
                goal_id, "verify",
                f"Verified {result.get('checked', 0)} draft(s); "
                f"{result.get('blocked', 0)} blocked for human review",
                result,
            )
            return {"goal": goal, "action": "advanced", "message": "verified"}

        if stage == "approve":
            # The goal may have been created before the campaign state was refreshed.
            approved_now = campaigns.list_messages(campaign_id, statuses=["approved"], limit=2000)
            if approved_now:
                goal = update_goal(goal_id, stage="send", state="active")
                add_goal_event(goal_id, "approve", f"{len(approved_now)} message(s) already approved")
                return {"goal": goal, "action": "advanced", "message": "approved"}

            drafts = campaigns.list_messages(campaign_id, statuses=["draft"], limit=5000)
            if level == "L0":
                if drafts:
                    goal = update_goal(goal_id, state="awaiting_review")
                    add_goal_event(goal_id, "approve", f"L0: {len(drafts)} draft(s) ready for human review")
                    return _wait(goal, "awaiting_review", "drafts ready for human review")
                goal = update_goal(goal_id, stage="triage", state="active")
                return {"goal": goal, "action": "advanced", "message": "no drafts"}

            if level == "L1":
                if drafts:
                    goal = update_goal(goal_id, state="awaiting_review")
                    add_goal_event(goal_id, "approve", f"{len(drafts)} draft(s) waiting for human approval")
                    return _wait(goal, "awaiting_review", "waiting for batch approval")
                if campaigns_runner.draft_targets(campaign_id, "initial"):
                    goal = update_goal(goal_id, stage="draft", state="active")
                    return {"goal": goal, "action": "advanced", "message": "no drafts left"}
                goal = update_goal(goal_id, stage="triage", state="active")
                return {"goal": goal, "action": "advanced", "message": "nothing to approve"}

            # L2 / L3: auto-approve drafts above threshold with verified evidence.
            eligible: list[str] = []
            reasons: dict[str, int] = {}
            details: list[dict[str, Any]] = []
            for message in drafts:
                contact = campaigns.get_contact(campaign_id, message["contact_id"])
                if not contact:
                    continue
                ok, reason = _eligible_for_auto_approve(message, contact, config, level)
                if ok:
                    eligible.append(message["id"])
                    details.append({"message_id": message["id"], "contact": contact["email"]})
                else:
                    reasons[reason] = reasons.get(reason, 0) + 1
            approved_count = 0
            if eligible:
                approved_count = campaigns.approve_messages(campaign_id, eligible)
                if approved_count:
                    campaigns.add_campaign_event(
                        campaign_id, "approved",
                        f"{approved_count} message(s) auto-approved by goal {goal_id} ({level})",
                        data={"goal_id": goal_id, "level": level},
                    )
            policy.audit(
                action="goal.auto_approve", entity="campaign", entity_id=campaign_id,
                decision="approved" if approved_count else "none",
                reason=f"{approved_count} draft(s) met threshold {config.get('relevance_threshold')}",
                inputs={"goal_id": goal_id, "level": level, "eligible": details, "skipped": reasons},
                actor=actor,
            )
            if approved_count:
                goal = update_goal(goal_id, stage="send", state="active")
                add_goal_event(goal_id, "approve", f"Auto-approved {approved_count} message(s)")
                return {"goal": goal, "action": "advanced", "message": "auto-approved"}
            # Nothing met the bar: hand the batch to a human, or draft the next batch.
            if drafts:
                goal = update_goal(goal_id, state="awaiting_review")
                add_goal_event(goal_id, "approve", "No drafts met the auto-send policy; waiting for a human",
                               reasons)
                return _wait(goal, "awaiting_review", "no auto-approved drafts", reasons=reasons)
            if campaigns_runner.draft_targets(campaign_id, "initial"):
                goal = update_goal(goal_id, stage="draft", state="active")
                return {"goal": goal, "action": "advanced", "message": "no drafts yet"}
            goal = update_goal(goal_id, stage="triage", state="active")
            return {"goal": goal, "action": "advanced", "message": "nothing to approve"}

        if stage == "send":
            running = await _call(ops["send_status"], campaign_id) or {}
            if running.get("running"):
                return _wait(goal, "waiting", "send pass in progress")
            approved = campaigns.list_messages(campaign_id, statuses=["approved"], limit=2000)
            if not approved:
                # The previous pass finished; inspect its outcome.
                if running.get("dry_run"):
                    goal = update_goal(goal_id, state="awaiting_review")
                    add_goal_event(
                        goal_id, "send",
                        f"Dry-run: {running.get('dry_run')} message(s) not sent. "
                        "Turn off dry-run to send.",
                    )
                    return _wait(goal, "awaiting_review", "dry-run blocked sending")
                if running.get("stopped_at") in ("auth_failure",) or policy.paused_reason(campaign_id):
                    goal = update_goal(goal_id, state="paused", last_error=str(running.get("error") or "campaign auto-paused"))
                    add_goal_event(goal_id, "send", "Sending paused — check campaign health and credentials")
                    return _wait(get_goal(goal_id), "paused", "sending paused")  # type: ignore[arg-type]
                goal = update_goal(goal_id, stage="triage", state="active")
                return {"goal": goal, "action": "advanced", "message": "send pass finished"}
            if policy.kill_switch_on():
                goal = update_goal(goal_id, state="paused", last_error="kill switch is on")
                add_goal_event(goal_id, "send", "Kill switch is on — sending paused")
                return _wait(goal, "paused", "kill switch is on")
            started = await _call(ops["send"], campaign_id, config) or {}
            add_goal_event(
                goal_id, "send",
                f"Send pass started for {len(approved)} approved message(s)",
                {"returned": {k: v for k, v in started.items() if k in ("total", "running", "error")}},
            )
            if started.get("error"):
                goal = update_goal(goal_id, state="paused", last_error=str(started["error"]))
                return _wait(goal, "paused", str(started["error"]))
            if started.get("running"):
                return _wait(goal, "waiting", "send pass started")
            if started.get("dry_run") or started.get("skipped"):
                goal = update_goal(goal_id, state="awaiting_review")
                return _wait(goal, "awaiting_review", "send was blocked by policy (dry-run?)")
            return _wait(goal, "sent", "send pass finished")

        if stage == "triage":
            result = await _call(ops["triage"], goal_id, campaign_id, config)
            add_goal_event(goal_id, "triage", "Polled replies and bounces", result if isinstance(result, dict) else None)
            if policy.kill_switch_on():
                goal = update_goal(goal_id, state="paused", last_error="kill switch is on")
                return _wait(goal, "paused", "kill switch is on")
            if _target_reached(campaign_id, config):
                updated = _finish(goal, "target invitations reached", now)
                return _wait(updated, "done", "target reached")
            if _stop_date_passed(config, now):
                updated = _finish(goal, "stop date reached", now)
                return _wait(updated, "done", "stop date reached")

            approved = campaigns.list_messages(campaign_id, statuses=["approved"], limit=1)
            if approved:
                goal = update_goal(goal_id, stage="send", state="active")
                return {"goal": goal, "action": "advanced", "message": "new approvals found"}
            drafts = campaigns.list_messages(campaign_id, statuses=["draft"], limit=1)
            if drafts and level in ("L1", "L2", "L3"):
                goal = update_goal(goal_id, stage="approve", state="active")
                return {"goal": goal, "action": "advanced", "message": "new drafts found"}
            initial = campaigns_runner.draft_targets(campaign_id, "initial")
            followups = campaigns_runner.draft_targets(campaign_id, "followup") if level == "L3" else []
            if initial or followups:
                goal = update_goal(goal_id, stage="draft", state="active")
                return {"goal": goal, "action": "advanced", "message": "more contacts to draft"}
            return _wait(goal, "idle", "waiting for replies; no further contacts ready")

        raise ValueError(f"unknown goal stage: {stage}")

    try:
        return await step()
    except Exception as exc:  # noqa: BLE001 — a failing step pauses/fails the goal cleanly
        message = f"{type(exc).__name__}: {exc}"
        failed = update_goal(goal_id, state="failed", last_error=message)
        add_goal_event(goal_id, goal["stage"], f"Goal failed: {message}")
        policy.audit(
            action="goal.step", entity="goal", entity_id=goal_id, decision="failed",
            reason=message, inputs={"stage": goal["stage"]}, actor=actor,
        )
        return {"goal": failed, "action": "failed", "message": message}


def resume_goal(goal_id: str, *, now: float | None = None, actor: str = "operator") -> dict[str, Any] | None:
    now = time.time() if now is None else now
    goal = get_goal(goal_id)
    if not goal:
        return None
    if goal["campaign_id"]:
        policy.resume_campaign(goal["campaign_id"], actor=actor)
    updated = update_goal(goal_id, state="active", last_error=None)
    add_goal_event(goal_id, goal.get("stage") or "triage", f"Goal resumed by {actor}")
    policy.audit(
        action="goal.resume", entity="goal", entity_id=goal_id, decision="resumed",
        reason="operator action", actor=actor,
    )
    return updated


def pause_goal(goal_id: str, reason: str = "operator paused", *, actor: str = "operator") -> dict[str, Any] | None:
    goal = get_goal(goal_id)
    if not goal:
        return None
    updated = update_goal(goal_id, state="paused", last_error=reason)
    add_goal_event(goal_id, goal.get("stage") or "triage", f"Goal paused: {reason}")
    policy.audit(
        action="goal.pause", entity="goal", entity_id=goal_id, decision="paused",
        reason=reason, actor=actor,
    )
    return updated
