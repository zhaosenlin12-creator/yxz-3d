"""验收修复的回归测试：CORS 只放行本机来源 + /api/demo 不再因 trimesh 升级阻塞。

注意：同 test_preview_never_fails.py 的约定，不在模块级 import backend
（否则会把 server 的数据目录提前绑定到别的测试模块的临时目录）。
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))


class CorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server

        cls.client = TestClient(server.app)

    def test_foreign_origin_is_not_echoed(self):
        r = self.client.get("/api/ping", headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("access-control-allow-origin", {k.lower() for k in r.headers})

    def test_loopback_origin_is_allowed(self):
        for origin in ("http://127.0.0.1:51234", "http://localhost:5173"):
            r = self.client.get("/api/ping", headers={"Origin": origin})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers.get("access-control-allow-origin"), origin, origin)

    def test_preflight_from_foreign_origin_gets_no_allow_header(self):
        r = self.client.options(
            "/api/ping",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertNotIn("access-control-allow-origin", {k.lower() for k in r.headers})


class DemoNotBlockingTests(unittest.TestCase):
    def test_demo_endpoint_returns_immediately_even_if_upgrade_is_slow(self):
        import mesh_postprocess
        import server

        client = TestClient(server.app)
        sid = "demo-slow-upgrade-test"
        model_dir = os.path.join(server.DATA, sid, "model")
        os.makedirs(model_dir, exist_ok=True)
        glb = os.path.join(model_dir, "mesh.glb")
        try:
            import trimesh

            trimesh.creation.box(extents=(1, 1, 1)).export(glb)
            # 让这个会话成为最新的候选（/api/demo 按 mtime 选）
            future = time.time() + 3600
            os.utime(glb, (future, future))

            def slow(*args, **kwargs):
                time.sleep(2.0)
                return False

            with patch.object(mesh_postprocess, "has_legacy_y_up_base", side_effect=slow):
                t0 = time.time()
                r = client.get("/api/demo")
                elapsed = time.time() - t0
            self.assertEqual(r.status_code, 200, r.text[:200])
            self.assertEqual(r.json()["session_id"], sid)
            self.assertLess(elapsed, 1.5, f"/api/demo 被后台升级卡住了 {elapsed:.1f}s")

            # 等后台升级线程跑完（写 demo_ready.json 是最后一步）再删目录，
            # 否则在线程还开着文件时 rmtree 在 Windows 上会失败，残留会话会影响后续 /api/demo 测试。
            marker = os.path.join(model_dir, "demo_ready.json")
            deadline = time.time() + 8
            while time.time() < deadline and not os.path.exists(marker):
                time.sleep(0.05)
        finally:
            import shutil

            target = os.path.join(server.DATA, sid)
            for _ in range(30):
                shutil.rmtree(target, ignore_errors=True)
                if not os.path.exists(target):
                    break
                time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
