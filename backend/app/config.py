from __future__ import annotations

import os
import sys
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

APP_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = APP_ROOT.parents[1]

#: True inside a packaged build (PyInstaller): the code lives in a read-only
#: bundle, so user data and the bundled web UI are found elsewhere.
FROZEN = bool(getattr(sys, "frozen", False))


def _user_data_dir() -> Path:
    """Where a packaged build keeps the database, exports and credentials."""
    override = os.environ.get("RESEARCH_SCOUT_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "ResearchScout"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ResearchScout"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "research-scout"


if FROZEN:
    #: Read-write home for runs, caches, exports and data/local.json.
    DATA_DIR = _user_data_dir()
    #: The built web UI travels inside the bundle (sys._MEIPASS).
    DIST_DIR = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT)) / "frontend" / "dist"
    #: Bundled CLI scripts (the find-emails sweep is re-invoked as a flag).
    SCRIPTS_DIR = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT)) / "scripts"
    #: Optional .env lives next to the data so it survives upgrades.
    ENV_FILE = DATA_DIR / ".env"
else:
    DATA_DIR = PROJECT_ROOT / "data"
    DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
    SCRIPTS_DIR = PROJECT_ROOT / "backend" / "scripts"
    ENV_FILE = PROJECT_ROOT / ".env"

CACHE_DIR = DATA_DIR / "cache"
EXPORT_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "research_scout.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE), env_file_encoding="utf-8", extra="ignore"
    )

    # Polite-pool identity. Put your real address in .env — Crossref/OpenAlex ask for it.
    contact_email: str = "research-scout@users.noreply.github.com"

    # Optional free keys (everything works without them, just slower / more throttled)
    openalex_key: str = ""
    s2_api_key: str = ""
    ncbi_api_key: str = ""

    # Optional LLM providers (unused by the deterministic core so far)
    openrouter_api_key: str = ""
    nvidia_api_key: str = ""
    groq_api_key: str = ""

    # Optional web search
    tavily_api_key: str = ""
    serper_api_key: str = ""

    # Optional connector OAuth apps (can also be saved in Settings → Connectors)
    google_client_id: str = ""
    google_client_secret: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    notion_client_id: str = ""
    notion_client_secret: str = ""
    #: Fernet key that encrypts connector tokens at rest. Blank = a key is
    #: generated once and kept in data/local.json (mode 0600).
    token_encryption_key: str = ""

    default_max_works: int = 200
    #: A maximum-depth run is meant to reach every person a topic has, so the ceiling
    #: is high enough that "the pool" is limited by the sources, not by this number.
    max_works_cap: int = 8000
    cache_ttl_seconds: int = 7 * 24 * 3600
    #: How long an identical search reuses its saved result before a background
    #: refresh is started. 0 turns instant repeat search off.
    search_cache_ttl_seconds: int = 24 * 3600
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"

    # Free email enrichment (no keys required). Coverage is the point, so the caps
    # are generous: each pass runs in parallel and a cap only stops *this* source
    # from looking further, it never costs the sources already finished.
    email_orcid_limit: int = 900
    email_pmc_limit: int = 250
    email_pmc_concurrency: int = 4
    # Europe PMC answers "which PMCID does this DOI have", which unlocks the PMC
    # full-text parser for works whose harvest record carried no PMCID.
    email_pmc_lookup_concurrency: int = 6
    email_arxiv_limit: int = 120
    email_arxiv_concurrency: int = 3
    # OpenAlex author records often carry an ORCID the paper itself omits.
    email_openalex_orcid_limit: int = 12000
    # OpenAlex work lookup is 50 DOIs per request: this is the cap on works whose
    # authors get an OpenAlex iD (and therefore an ORCID lookup) at all.
    enrich_openalex_works_limit: int = 20000
    # The paper's own open-access PDF (OpenAlex + Unpaywall locations) prints
    # corresponding addresses. More candidate PDFs per work: try up to this many.
    email_pdf_limit: int = 150
    email_pdf_concurrency: int = 8
    email_pdf_max_bytes: int = 25_000_000
    email_pdf_candidates: int = 3
    # Pages read from each PDF: corresponding addresses usually sit in the page-2/3
    # footnote, and a few publishers bury them deeper.
    email_pdf_pages: int = 4
    # A hosting site that hangs must not hold the whole pass; 12s is enough for a
    # first-page download and bounds the worst case when a publisher throttles us.
    # A paywalled or redirecting URL usually shows itself within a couple of seconds;
    # 10s is enough for a real file and stops one slow host eating the pass budget.
    email_pdf_timeout: float = 10.0
    # Caps auto-scale to the run (every work with a missing address is examined), so
    # the guard against an endless run is wall-clock, not a count: each network-heavy
    # pass stops starting new lookups once it has spent this long. 0 = no limit
    # (`find_emails.py --all`).
    email_pass_budget_seconds: float = 240.0

    @property
    def user_agent(self) -> str:
        return f"ResearchScout/0.1 (mailto:{self.contact_email})"


settings = Settings()

for _dir in (DATA_DIR, CACHE_DIR, EXPORT_DIR):
    _dir.mkdir(parents=True, exist_ok=True)
