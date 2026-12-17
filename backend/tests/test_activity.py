"""Live activity feed: every visit a run makes must land in its own event stream."""

from __future__ import annotations

from app.core import activity
from app.store import delete_job, get_events


def _events(job_id: str) -> list[dict]:
    return [event for event in get_events(job_id) if event["stage"] == "activity"]


def test_record_writes_a_visit_for_the_bound_job() -> None:
    job_id = "test-activity-basic"
    delete_job(job_id)
    activity.bind(job_id)
    activity.set_stage("harvesting")
    try:
        activity.record(
            "https://api.openalex.org/works",
            params={"search": "perovskite stability", "page": 2},
            status=200,
            ms=184,
        )
    finally:
        activity.unbind()

    events = _events(job_id)
    delete_job(job_id)
    assert len(events) == 1
    assert "api.openalex.org/works?search=perovskite+stability&page=2" in events[0]["message"]
    assert "200 · 184 ms" in events[0]["message"]
    data = events[0]["data"]
    assert data["host"] == "api.openalex.org"
    assert data["stage"] == "harvesting"
    assert data["status"] == 200
    assert data["ms"] == 184


def test_record_is_silent_without_a_bound_job() -> None:
    activity.unbind()
    before = len(_events("test-activity-unbound"))
    activity.record("https://api.crossref.org/works", status=200, ms=12)
    assert len(_events("test-activity-unbound")) == before


def test_cached_and_failed_visits_are_labelled() -> None:
    job_id = "test-activity-labels"
    delete_job(job_id)
    activity.bind(job_id)
    try:
        activity.record("https://export.arxiv.org/api/query", params={"search_query": "llm"}, cached=True)
        activity.record("https://arxiv.org/pdf/2401.1", method="GET", error="ConnectError")
    finally:
        activity.unbind()

    messages = [event["message"] for event in _events(job_id)]
    delete_job(job_id)
    assert "from cache" in messages[0]
    assert "ConnectError" in messages[1]


def test_unbind_stops_recording() -> None:
    job_id = "test-activity-unbind"
    delete_job(job_id)
    activity.bind(job_id)
    activity.record("https://doaj.org/api/search/articles", status=200, ms=30)
    activity.unbind()
    activity.record("https://doaj.org/api/search/articles", status=200, ms=30)
    assert len(_events(job_id)) == 1
    delete_job(job_id)


def test_long_targets_are_truncated_for_the_feed() -> None:
    job_id = "test-activity-truncate"
    delete_job(job_id)
    activity.bind(job_id)
    try:
        activity.record("https://api.openalex.org/works", params={"filter": "x" * 400})
    finally:
        activity.unbind()

    events = _events(job_id)
    delete_job(job_id)
    assert len(events) == 1
    assert len(events[0]["data"]["path"]) <= activity.MAX_TARGET_CHARS
    assert events[0]["data"]["path"].endswith("…")
