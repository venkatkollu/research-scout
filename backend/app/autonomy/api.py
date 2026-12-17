"""HTTP API for autonomy: policy, goals, scheduler, audit, health, outbox,
unsubscribe, setup and retention."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import campaigns, connectors
from . import (
    goals, health, outbox, policy, queue, repo, scheduler, unsubscribe,
)

router = APIRouter()


class PolicyPayload(BaseModel):
    kill_switch: bool | None = None
    dry_run: bool | None = None
    daily_cap: int | None = None
    per_domain_cap: int | None = None
    warmup_enabled: bool | None = None
    warmup_schedule: list[int] | None = None
    bounce_rate_threshold: float | None = None
    min_sends_for_bounce_rate: int | None = None
    consecutive_bounce_limit: int | None = None
    cooldown_days: int | None = None
    manual_review_countries: list[str] | None = None
    blocked_countries: list[str] | None = None
    country_policy: dict[str, str] | None = None


class KillSwitchRequest(BaseModel):
    on: bool


class GoalCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    topic: str = Field(min_length=3, max_length=300)
    journal_name: str = ""
    countries: list[str] = []
    target_invitations: int = 50
    daily_cap: int = 20
    stop_date: str = ""
    relevance_threshold: float = 0.80
    autonomy_level: str = "L1"
    contact_limit: int = 0
    search: dict[str, Any] = {}
    sender: dict[str, Any] = {}


class SavedSearchRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    topic: str = Field(min_length=3, max_length=300)
    search: dict[str, Any] = {}
    schedule_seconds: int = 7 * 86400
    new_only: bool = True


class ScheduleUpdateRequest(BaseModel):
    enabled: bool | None = None
    schedule_seconds: int | None = None
    payload: dict[str, Any] | None = None


class ComplaintRequest(BaseModel):
    email: str


class RetentionRequest(BaseModel):
    days: int = 365
    dry_run: bool = True


class BudgetRequest(BaseModel):
    source: str
    limit_per_day: int


# ------------------------------------------------------------------ policy / audit


@router.get("/api/autonomy/settings")
async def autonomy_settings() -> dict[str, Any]:
    data = policy.get_policy()
    data["paused_campaigns"] = [
        {"campaign_id": c["id"], "name": c["name"], "reason": policy.paused_reason(c["id"])}
        for c in campaigns.list_campaigns(limit=200)
        if policy.paused_reason(c["id"])
    ]
    return data


@router.put("/api/autonomy/settings")
async def autonomy_settings_update(payload: PolicyPayload) -> dict[str, Any]:
    changes = {key: value for key, value in payload.model_dump().items() if value is not None}
    if "warmup_schedule" in changes:
        changes["warmup_schedule"] = [max(1, int(v)) for v in changes["warmup_schedule"]]
    return policy.update_policy(**changes)


@router.post("/api/autonomy/kill-switch")
async def autonomy_kill_switch(payload: KillSwitchRequest) -> dict[str, Any]:
    data = policy.set_kill_switch(payload.on)
    return {"kill_switch": data["kill_switch"]}


@router.get("/api/autonomy/audit")
async def autonomy_audit(
    limit: int = 100, action: str | None = None, entity_id: str | None = None,
) -> dict[str, Any]:
    return {
        "entries": policy.audit_log(
            limit=max(1, min(limit, 500)), action=action, entity_id=entity_id
        )
    }


# ------------------------------------------------------------------ health / setup


@router.get("/api/autonomy/health")
async def autonomy_health() -> dict[str, Any]:
    return health.health_snapshot()


@router.get("/api/setup/status")
async def setup_status() -> dict[str, Any]:
    return health.setup_status()


@router.get("/api/autonomy/budgets")
async def budgets_list() -> dict[str, Any]:
    return {"budgets": health.list_budgets()}


@router.put("/api/autonomy/budgets")
async def budgets_set(payload: BudgetRequest) -> dict[str, Any]:
    return health.set_budget(payload.source.strip(), payload.limit_per_day)


@router.post("/api/maintenance/retention")
async def maintenance_retention(payload: RetentionRequest) -> dict[str, Any]:
    return health.apply_retention(payload.days, dry_run=payload.dry_run)


# ------------------------------------------------------------------ goals


@router.get("/api/goals")
async def goals_list() -> dict[str, Any]:
    return {"goals": goals.list_goals()}


@router.post("/api/goals", status_code=201)
async def goals_create(payload: GoalCreateRequest) -> dict[str, Any]:
    config = payload.model_dump(exclude={"name", "autonomy_level"})
    try:
        return goals.create_goal(payload.name, config, autonomy_level=payload.autonomy_level)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/goals/{goal_id}")
async def goal_detail(goal_id: str) -> dict[str, Any]:
    goal = goals.get_goal(goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    return {**goal, "events": goals.goal_events(goal_id, limit=100)}


@router.patch("/api/goals/{goal_id}")
async def goal_update(goal_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    goal = goals.get_goal(goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    changes: dict[str, Any] = {}
    if "name" in payload:
        changes["name"] = str(payload["name"])[:200]
    if "autonomy_level" in payload:
        changes["autonomy_level"] = goals.normalize_level(payload["autonomy_level"])
    if "config" in payload and isinstance(payload["config"], dict):
        changes["config"] = {**goal["config"], **payload["config"]}
    return goals.update_goal(goal_id, **changes) or goal


@router.delete("/api/goals/{goal_id}")
async def goal_delete(goal_id: str) -> dict[str, Any]:
    if not goals.delete_goal(goal_id):
        raise HTTPException(status_code=404, detail="Goal not found")
    return {"deleted": True}


@router.post("/api/goals/{goal_id}/advance")
async def goal_advance(goal_id: str, steps: int = 1) -> dict[str, Any]:
    goal = goals.get_goal(goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    result: dict[str, Any] = {"goal": goal, "action": "skip", "message": ""}
    for _ in range(max(1, min(steps, 12))):
        result = await goals.advance_goal(goal_id)
        if result["action"] in ("waiting", "awaiting_review", "done", "failed", "paused", "idle"):
            break
        goal = goals.get_goal(goal_id)
        if goal and goal["state"] in ("done", "failed", "paused"):
            break
    return {**result, "goal": goals.get_goal(goal_id)}


@router.post("/api/goals/{goal_id}/resume")
async def goal_resume(goal_id: str) -> dict[str, Any]:
    updated = goals.resume_goal(goal_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Goal not found")
    return updated


@router.post("/api/goals/{goal_id}/pause")
async def goal_pause(goal_id: str) -> dict[str, Any]:
    updated = goals.pause_goal(goal_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Goal not found")
    return updated


@router.get("/api/goals/{goal_id}/events")
async def goal_events_route(goal_id: str) -> dict[str, Any]:
    if not goals.get_goal(goal_id):
        raise HTTPException(status_code=404, detail="Goal not found")
    return {"events": goals.goal_events(goal_id)}


# ------------------------------------------------------------------ scheduler


@router.get("/api/scheduler")
async def scheduler_list() -> dict[str, Any]:
    return {"jobs": scheduler.list_jobs()}


@router.post("/api/scheduler/saved-searches", status_code=201)
async def saved_search_create(payload: SavedSearchRequest) -> dict[str, Any]:
    search = dict(payload.search)
    search["topic"] = payload.topic
    return scheduler.create_saved_search(
        payload.name, search, schedule_seconds=max(60, payload.schedule_seconds),
        new_only=payload.new_only,
    )


@router.post("/api/scheduler/tick")
async def scheduler_tick() -> dict[str, Any]:
    return {"ran": await scheduler.tick()}


@router.patch("/api/scheduler/{job_id}")
async def scheduler_update(job_id: str, payload: ScheduleUpdateRequest) -> dict[str, Any]:
    job = scheduler.update_job(
        job_id, **{key: value for key, value in payload.model_dump().items() if value is not None}
    )
    if not job:
        raise HTTPException(status_code=404, detail="Recurring job not found")
    return job


@router.delete("/api/scheduler/{job_id}")
async def scheduler_delete(job_id: str) -> dict[str, Any]:
    if not scheduler.delete_job(job_id):
        raise HTTPException(status_code=404, detail="Recurring job not found")
    return {"deleted": True}


# ------------------------------------------------------------------ queue / outbox


@router.get("/api/autonomy/jobs")
async def queue_jobs(state: str | None = None, limit: int = 100) -> dict[str, Any]:
    return {"jobs": queue.list_jobs(state=state, limit=max(1, min(limit, 500)))}


@router.get("/api/outbox")
async def outbox_list(state: str | None = None, limit: int = 100) -> dict[str, Any]:
    return {"rows": outbox.list_rows(state=state, limit=max(1, min(limit, 500)))}


@router.post("/api/outbox/recover")
async def outbox_recover() -> dict[str, Any]:
    summary = await outbox.recover(connectors.check_sent_message)
    policy.audit(
        action="outbox.recover", entity="outbox", entity_id="all", decision="checked",
        reason="manual recovery request", inputs=summary,
    )
    return summary


@router.post("/api/campaigns/{campaign_id}/complaint")
async def campaign_complaint(campaign_id: str, payload: ComplaintRequest) -> dict[str, Any]:
    if not campaigns.get_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    policy.record_spam_complaint(payload.email, campaign_id=campaign_id)
    return {"suppressed": True, "campaign_paused": True}


# ------------------------------------------------------------------ unsubscribe (public)


def _unsubscribe_page(title: str, message: str, status: int = 200) -> HTMLResponse:
    body = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title></head>
<body style="font-family:system-ui,sans-serif;max-width:38rem;margin:4rem auto;padding:0 1rem">
<h1>{title}</h1><p>{message}</p></body></html>"""
    return HTMLResponse(body, status_code=status)


@router.get("/api/unsubscribe")
async def unsubscribe_get(email: str = "", token: str = "") -> HTMLResponse:
    address = email.strip().lower()
    if not unsubscribe.verify(address, token):
        return _unsubscribe_page("Link not valid", "This unsubscribe link is not valid.", 400)
    campaigns.suppress_email(address, reason="one-click unsubscribe link")
    policy.audit(
        action="unsubscribe.one_click", entity="contact", entity_id=address,
        decision="suppressed", reason="unsubscribe link", inputs={},
    )
    return _unsubscribe_page(
        "You are unsubscribed", f"{address} will not receive further emails from Research Scout."
    )


@router.post("/api/unsubscribe")
async def unsubscribe_post(email: str = "", token: str = "") -> HTMLResponse:
    return await unsubscribe_get(email=email, token=token)
