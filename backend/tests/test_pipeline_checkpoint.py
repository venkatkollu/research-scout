"""Pipeline checkpoints: a restarted run skips stages that already completed."""

from __future__ import annotations

import sqlite3

import pytest

import app.pipeline as pipeline
import app.store as store
from app.autonomy import checkpoint, repo
from app.tools.base import FetchResult


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "pipeline.db"
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(store, "_conn", conn)
    monkeypatch.setattr(pipeline, "EXPORT_DIR", tmp_path / "exports")
    (tmp_path / "exports").mkdir()
    repo.reset_for_tests()
    yield conn
    repo.reset_for_tests()
    conn.close()
    monkeypatch.setattr(store, "_conn", None)


def author_row():
    return {
        "researcher_id": "r1", "full_name": "Ada Okonkwo",
        "email_public": "ada@example.edu", "email_source": "orcid",
        "country": "United States", "country_code": "US",
        "country_source": "institution", "institution": "Example University",
        "paper_count": 1, "citation_count": 5, "primary_topic": "Perovskite",
        "topics": "Perovskite", "papers": "W1", "paper_titles": "T",
    }


def make_patches(monkeypatch, harvest_calls):
    work = {
        "id": "w1", "doi": "10.1000/x", "arxiv_id": "", "pmcid": "", "title": "T",
        "year": 2024, "date": "2024-01-01", "venue": "V", "venue_meta": {},
        "publisher": "", "type": "article", "is_oa": True, "citations": 5,
        "abstract": "", "url": "", "pdf_urls": [], "primary_topic": "",
        "topics": [], "sources": ["openalex"], "source": "openalex", "merged_from": 1,
        "authors": [{"name": "Ada Okonkwo", "email": "ada@example.edu",
                     "email_source": "orcid", "position": 1, "corresponding": True}],
    }

    async def harvest_all(plan):
        harvest_calls.append(plan.topic)
        return [FetchResult(source="openalex", works=[dict(work)])]

    monkeypatch.setattr(pipeline, "_harvest_all", harvest_all)

    def dedupe_fake(all_works):
        return [dict(work) for _ in all_works], {"unique": 1, "duplicates_removed": 0}

    monkeypatch.setattr(pipeline, "dedupe", dedupe_fake)

    async def enrich_openalex(works):
        return 0

    monkeypatch.setattr(pipeline, "_enrich_with_openalex", enrich_openalex)

    async def emails(works, budget_seconds=0):
        return {}

    monkeypatch.setattr(pipeline, "enrich_emails", emails)

    def filter_fake(works, countries=None, work_types=None):
        return works, {
            "works_in": 1, "works_out": 1, "dropped_type": 0, "dropped_country": 0,
            "unknown_country": 0, "email_only": False,
        }

    monkeypatch.setattr(pipeline, "filter_works", filter_fake)

    class Clustering:
        venues: list = []

        def venue_for(self, signal):
            return None

    async def resolve_venues(job_id, works, plan):
        return Clustering(), {"openalex": 0, "doaj": 0, "diamond": 0}, {
            "resolved": 0, "verified": 0, "blocked": 0, "unreachable": 0,
            "failed": 0, "skipped": 0,
        }

    monkeypatch.setattr(pipeline, "_resolve_venues", resolve_venues)
    monkeypatch.setattr(pipeline, "build_author_rows", lambda works, **kw: [author_row()])
    monkeypatch.setattr(pipeline, "build_paper_rows", lambda works, **kw: [])
    monkeypatch.setattr(
        pipeline, "scope_rows_to_countries",
        lambda authors, papers, countries: (authors, papers, {"authors_in": len(authors), "authors_out": len(authors)}),
    )


def payload():
    return {
        "topic": "perovskite solar cells", "year_from": 2020, "year_to": 2026,
        "max_works": 10, "min_papers": 1, "sources": ["openalex"], "deep": False,
        "venue_enrich": False, "countries": None, "work_types": None,
        "email_only": False, "depth": 1,
    }


async def test_pipeline_checkpoints_and_resume_without_harvest(fresh_db, monkeypatch):
    harvest_calls: list[str] = []
    make_patches(monkeypatch, harvest_calls)

    store.create_job("job1", "perovskite solar cells", payload())
    await pipeline.run_job("job1", payload())
    job1 = store.get_job("job1")
    assert job1["status"] == "done", job1
    assert harvest_calls == ["perovskite solar cells"]
    stages = checkpoint.all_for("job1")
    for stage in ("plan", "harvest", "merge", "enrich", "filter", "venues", "people", "export"):
        assert stage in stages, stage
    assert store.get_artifact("job1") is not None

    # Simulate a process crash after the completed stages: a new job with the same
    # saved checkpoints must resume and must not call the harvesters again.
    stages = checkpoint.all_for("job1")
    for stage, data in stages.items():
        checkpoint.save("job2", stage, data)
    harvest_calls.clear()
    store.create_job("job2", "perovskite solar cells", payload())

    async def must_not_harvest(plan):
        raise AssertionError("harvest ran despite the saved checkpoint")

    monkeypatch.setattr(pipeline, "_harvest_all", must_not_harvest)
    await pipeline.run_job("job2", payload())
    job2 = store.get_job("job2")
    assert job2["status"] == "done", job2
    assert harvest_calls == []
    artifact = store.get_artifact("job2")
    assert artifact and len(artifact["authors"]) == 1
    assert artifact["authors"][0]["email_public"] == "ada@example.edu"
    events = [event["message"] for event in store.get_events("job2")]
    assert any("saved harvest checkpoint" in message for message in events)
