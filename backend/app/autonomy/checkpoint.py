"""Stage checkpoints so a crashed or restarted run resumes where it stopped."""

from __future__ import annotations

import json
import time
from typing import Any

from . import repo

STAGES = ("plan", "harvest", "merge", "enrich", "filter", "venues", "people", "export")


def save(job_id: str, stage: str, data: Any, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    repo.execute(
        "INSERT INTO stage_checkpoints (job_id, stage, data, updated_at) VALUES (?,?,?,?)"
        " ON CONFLICT(job_id, stage) DO UPDATE SET data=excluded.data,"
        " updated_at=excluded.updated_at",
        (job_id, stage, json.dumps(data), now),
    )


def load(job_id: str, stage: str) -> Any | None:
    row = repo.fetchone(
        "SELECT data FROM stage_checkpoints WHERE job_id=? AND stage=?", (job_id, stage)
    )
    return json.loads(row["data"]) if row else None


def completed(job_id: str, stage: str) -> bool:
    return load(job_id, stage) is not None


def all_for(job_id: str) -> dict[str, Any]:
    rows = repo.fetchall(
        "SELECT stage, data, updated_at FROM stage_checkpoints WHERE job_id=?", (job_id,)
    )
    return {row["stage"]: json.loads(row["data"]) for row in rows}


def clear(job_id: str) -> None:
    repo.execute("DELETE FROM stage_checkpoints WHERE job_id=?", (job_id,))
