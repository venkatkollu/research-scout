import asyncio, sys, json, time
from app.pipeline import run_job
from app.store import create_job, get_job, get_events, new_id, get_artifact

async def main():
    topic = sys.argv[1] if len(sys.argv) > 1 else "perovskite stability"
    max_works = int(sys.argv[2]) if len(sys.argv) > 2 else 120
    params = {"topic": topic, "year_from": 2019, "year_to": 2026, "max_works": max_works,
              "min_papers": 1, "sources": None, "deep": False}
    jid = new_id()
    create_job(jid, topic, params)
    t0 = time.time()
    await run_job(jid, params)
    job = get_job(jid)
    print(f"\nJOB {jid} status={job['status']} in {time.time()-t0:.1f}s")
    print("STATS", json.dumps(job["stats"]))
    if job["error"]: print("ERROR", job["error"])
    for e in get_events(jid):
        print(f"  [{e['stage']}] {e['message']}")
    art = get_artifact(jid)
    if art:
        print("\nCOVERAGE", json.dumps(art["coverage"]["country_sources"]))
        print("WARNINGS", art["coverage"]["warnings"])
        print("\nTOP AUTHORS:")
        for a in art["authors"][:5]:
            print(f"  {a['full_name'][:28]:28s} {a['institution'][:34]:34s} {a['country'] or '-':14s} p={a['paper_count']} conf={a['country_confidence']} src={a['country_source']}")
        print("\nSAMPLE CSV ROW:", json.dumps(art["authors"][0], indent=1)[:700])
asyncio.run(main())
