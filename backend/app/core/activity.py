"""Live activity: the resources a run visits, recorded as it visits them.

The run view streams these like a terminal — ``GET api.openalex.org/works?search=…
· 200 · 184 ms`` — so the user can watch which sources and publisher sites are being
read while the stage list ticks over.

Recording is bound to a job with :func:`bind` (a contextvar, so concurrent runs never
mix, and child tasks inherit it) and is strictly best-effort: an event that cannot be
written must never break the fetch that produced it.
"""

from __future__ import annotations

import contextvars
import threading
from typing import Any
from urllib.parse import urlencode, urlsplit

from ..store import add_event

_job: contextvars.ContextVar[str | None] = contextvars.ContextVar("activity_job", default=None)
_stage: contextvars.ContextVar[str | None] = contextvars.ContextVar("activity_stage", default=None)

_lock = threading.Lock()
_written: dict[str, int] = {}

# Safety valve: a pathological run (thousands of PDF downloads) must not grow the
# events table without bound. 4000 visits is far past what a normal run emits, and the
# feed stops being interesting long before that.
MAX_EVENTS = 4000
MAX_TARGET_CHARS = 130


def bind(job_id: str) -> None:
    """Start recording visits for this job. Call once, at the top of the run."""
    _job.set(job_id)
    _stage.set(None)
    with _lock:
        _written[job_id] = 0


def unbind() -> None:
    job_id = _job.get()
    _job.set(None)
    _stage.set(None)
    if job_id:
        with _lock:
            _written.pop(job_id, None)


def set_stage(stage: str) -> None:
    """Tag every following visit with the pipeline stage that asked for it."""
    _stage.set(stage)


def _target(url: str, params: dict[str, Any] | None) -> tuple[str, str]:
    """(host, path?query) for display. Never raises: the feed must not break a fetch."""
    try:
        parts = urlsplit(url)
        query = parts.query
        if params:
            extra = urlencode(params, doseq=True)
            query = f"{query}&{extra}" if query else extra
        path = parts.path or "/"
        if query:
            path = f"{path}?{query}"
        if len(path) > MAX_TARGET_CHARS:
            path = path[: MAX_TARGET_CHARS - 1] + "…"
        return parts.netloc, path
    except Exception:  # noqa: BLE001 — display only
        return "", url[:MAX_TARGET_CHARS]


def record(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    status: int | None = None,
    ms: int | None = None,
    cached: bool = False,
    error: str | None = None,
) -> None:
    """Write one ``activity`` event. A no-op outside a bound job."""
    job_id = _job.get()
    if not job_id:
        return
    with _lock:
        count = _written.get(job_id, 0)
        if count >= MAX_EVENTS:
            return
        _written[job_id] = count + 1

    try:
        host, path = _target(url, params)
        if cached:
            tail = "from cache"
        elif error:
            tail = error
        elif status is not None:
            tail = f"{status}" + (f" · {ms} ms" if ms is not None else "")
        else:
            tail = ""
        message = f"{method} {host}{path}" + (f" · {tail}" if tail else "")

        data: dict[str, Any] = {"method": method, "host": host, "path": path}
        if status is not None:
            data["status"] = status
        if ms is not None:
            data["ms"] = ms
        if cached:
            data["cached"] = True
        if error:
            data["error"] = error
        stage = _stage.get()
        if stage:
            data["stage"] = stage
        add_event(job_id, "activity", message, data)
    except Exception:  # noqa: BLE001 — activity is decoration, never a failure
        return
