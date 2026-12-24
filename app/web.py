"""Serves the built web UI, when there is one."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import ROOT

WEB_DIST = ROOT / "web" / "dist"


def add_web(app: FastAPI, dist: Path = WEB_DIST) -> None:
    """Serve / and /assets, or do nothing if the UI has not been built.

    There is deliberately no catch-all route. The UI keeps its page in the URL's #hash,
    so it needs no other paths, and unknown /api, /mcp and /health paths behave as before.
    """
    index = dist / "index.html"
    assets = dist / "assets"
    if not index.is_file() or not assets.is_dir():
        return

    @app.get("/", include_in_schema=False)
    def web() -> FileResponse:
        # Asset names change with every build, so the page naming them must be fresh.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    app.mount("/assets", StaticFiles(directory=assets), name="assets")
