"""PyInstaller entry point for the packaged desktop app.

Two modes, chosen by argv:

* no flag — serve the API (and the bundled web UI) on 127.0.0.1 at the port the
  desktop shell picked, writing the database, exports and ``data/local.json``
  into the per-user data directory (see ``app.config``).
* ``--find-emails …`` — run the bundled ``scripts/find_emails.py`` sweep, which
  the API re-invokes as a subprocess when a user asks for missing addresses.

Kept free of imports at module scope: the flag path must not pay for starting
uvicorn, and startup errors should surface before anything is imported twice.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


def _bundle_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def run_find_emails(argv: list[str]) -> int:
    script = _bundle_dir() / "scripts" / "find_emails.py"
    if not script.exists():
        print(f"find_emails script missing from the bundle: {script}", file=sys.stderr)
        return 2
    sys.argv = ["find_emails.py", *argv]
    runpy.run_path(str(script), run_name="__main__")
    return 0


def serve() -> int:
    import uvicorn

    from app.main import app

    port = int(os.environ.get("RESEARCH_SCOUT_PORT") or 8000)
    host = os.environ.get("RESEARCH_SCOUT_HOST") or "127.0.0.1"
    # The shell owns the window; this process is a local daemon on loopback only.
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "--find-emails":
        return run_find_emails(args[1:])
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
