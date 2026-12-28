"""Serve the built SPA from the backend, with a history-mode fallback.

Why this is its own module: the packaged app serves the frontend from the same
origin as the API (no Vite proxy in production), and `StaticFiles(html=True)`
answers 404 for every client route -- `/setup`, `/settings/...`, `/yxz-studio`.
That is how the model/key setup page vanished in the first packaged build.

Keeping it separate also means it can be tested without importing `server.py`,
whose module-level `DATA` / `FRONTEND` are pinned to whatever environment the
first importing test module happened to set.
"""
from __future__ import annotations

import os

from fastapi import HTTPException
from fastapi.responses import FileResponse


def attach_frontend(target_app, frontend_dir: str) -> None:
    """Add a catch-all that serves real files, and index.html for anything else."""
    index_html = os.path.join(frontend_dir, "index.html")
    root = os.path.abspath(frontend_dir)

    @target_app.get("/{full_path:path}", include_in_schema=False)
    def frontend(full_path: str):
        # An unknown API path is a bug in the caller, not a page: answering it
        # with index.html would turn "endpoint missing" into "empty data".
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(404, "not found")

        if full_path and os.path.isdir(frontend_dir):
            candidate = os.path.abspath(os.path.join(frontend_dir, full_path))
            if candidate.startswith(root) and os.path.isfile(candidate):
                return FileResponse(candidate)

        if os.path.isfile(index_html):
            return FileResponse(index_html)
        raise HTTPException(404, "frontend not built")
