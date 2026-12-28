"""本地 API 一次性 token 鉴权（P3 加固）：设置了 YXZ_API_TOKEN 才启用。

不在模块级 import server（同 test_preview_never_fails.py 的约定）。
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))


class ApiTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server

        cls.client = TestClient(server.app)

    def test_open_when_token_not_configured(self):
        with patch.dict(os.environ, {"YXZ_API_TOKEN": ""}, clear=False):
            r = self.client.get("/api/ping")
        self.assertEqual(r.status_code, 200)

    def test_rejects_missing_or_wrong_token(self):
        with patch.dict(os.environ, {"YXZ_API_TOKEN": "secret-token"}, clear=False):
            missing = self.client.get("/api/ping")
            wrong = self.client.get("/api/ping", headers={"X-YXZ-Token": "wrong"})
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(wrong.status_code, 401)

    def test_accepts_correct_token(self):
        with patch.dict(os.environ, {"YXZ_API_TOKEN": "secret-token"}, clear=False):
            r = self.client.get("/api/ping", headers={"X-YXZ-Token": "secret-token"})
        self.assertEqual(r.status_code, 200)

    def test_cors_preflight_is_not_blocked_by_token(self):
        with patch.dict(os.environ, {"YXZ_API_TOKEN": "secret-token"}, clear=False):
            r = self.client.options(
                "/api/ping",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "POST",
                },
            )
        self.assertNotEqual(r.status_code, 401)

    def test_non_api_paths_are_not_token_gated(self):
        with patch.dict(os.environ, {"YXZ_API_TOKEN": "secret-token"}, clear=False):
            r = self.client.get("/openapi.json")
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
