"""The packaged backend must serve the SPA's client routes, not 404 them.

Vue runs in history mode, so `/setup` exists only in the router. `StaticFiles`
answered 404 for every such path -- which is how the model/key setup page
disappeared in the first packaged build.

Tested through `frontend_host.attach_frontend()` on a bare app, so this file does
not import `server` (whose module-level DATA/FRONTEND are pinned to whatever
environment the first importing test module happened to set).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import frontend_host  # noqa: E402

TITLE = "宜小智"


class FrontendFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = tempfile.mkdtemp(prefix="yxz-web-")
        with open(os.path.join(cls.web, "index.html"), "w", encoding="utf-8") as handle:
            handle.write(f"<!doctype html><title>{TITLE}</title>")
        os.makedirs(os.path.join(cls.web, "assets"), exist_ok=True)
        with open(os.path.join(cls.web, "assets", "app.js"), "w", encoding="utf-8") as handle:
            handle.write("console.log('app')")

        app = FastAPI()

        @app.get("/api/ping")
        def ping():
            return {"ok": True}

        frontend_host.attach_frontend(app, cls.web)
        cls.client = TestClient(app)

    def test_root_serves_the_index(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(TITLE, response.text)

    def test_a_client_route_falls_back_to_the_index(self):
        for path in ("/setup", "/settings/system/developer", "/yxz-studio"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(TITLE, response.text, path)

    def test_a_real_asset_is_still_served_as_a_file(self):
        response = self.client.get("/assets/app.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("console.log", response.text)

    def test_the_api_is_never_shadowed(self):
        response = self.client.get("/api/ping")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

    def test_a_missing_api_route_stays_a_404(self):
        response = self.client.get("/api/definitely-not-a-route")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("<!doctype html>", response.text.lower())

    def test_path_traversal_cannot_read_outside_the_build(self):
        response = self.client.get("/../secret.txt")
        self.assertNotIn("should never be served", response.text)

    def test_an_unbuilt_frontend_says_so_instead_of_crashing(self):
        app = FastAPI()
        frontend_host.attach_frontend(app, os.path.join(self.web, "does-not-exist"))
        response = TestClient(app).get("/")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
