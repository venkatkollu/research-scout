import asyncio, sys, time
from app.tools import openalex, arxiv, crossref, semantic_scholar, europepmc

async def main():
    topic = sys.argv[1] if len(sys.argv) > 1 else "perovskite stability"
    t0 = time.time()
    coros = [
        openalex.harvest(topic, year_from=2019, year_to=2026, limit=60),
        arxiv.harvest(topic, year_from=2019, year_to=2026, limit=40),
        crossref.harvest(topic, year_from=2019, year_to=2026, limit=40),
        semantic_scholar.harvest(topic, year_from=2019, year_to=2026, limit=40),
        europepmc.harvest(topic, year_from=2019, year_to=2026, limit=40),
    ]
    results = await asyncio.gather(*coros, return_exceptions=True)
    for r in results:
        if isinstance(r, Exception):
            print("EXC", type(r).__name__, r); continue
        print(f"{r.source:18s} works={len(r.works):3d} req={r.requests} {r.ms:5d}ms err={r.error}")
    total = sum(len(r.works) for r in results if not isinstance(r, Exception))
    resolved = 0
    for r in results:
        if isinstance(r, Exception): continue
        for w in r.works:
            if any(i.get("country_code") for a in w["authors"] for i in a["institutions"]): resolved += 1
    print(f"total={total} works_with_country={resolved} elapsed={time.time()-t0:.1f}s")
    sample = next((r.works[0] for r in results if not isinstance(r, Exception) and r.works), None)
    if sample:
        print("SAMPLE:", sample["title"][:70], "|", sample["year"], "|", sample["doi"], "| authors:", len(sample["authors"]))
        if sample["authors"]:
            a = sample["authors"][0]
            print("  author:", a["name"], "| inst:", [i["name"] for i in a["institutions"]][:2], "| country:", [i["country_code"] for i in a["institutions"]][:2])
asyncio.run(main())
