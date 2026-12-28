"""P2：SSE 进度端点（/api/progress/{sid}/stream）契约测试。

旧轮询端点 /api/progress/{sid} 必须继续工作（前端在 SSE 不可用时回退）。

注意：本文件**不在模块级 import server，也不在模块级设置 CARTOON_DATA_DIR**。
后端在第一次被 import 时绑定数据目录；本文件排序在 test_provider_health.py 之前，
提前 import 会把数据目录挪走、让那边写进 fixture 的会话找不到（404）。
（同样的约定见 test_preview_never_fails.py 顶部注释。）

这里也直接驱动 StreamingResponse 的生成器，而不是用 TestClient.stream：
TestClient 的流式读取在 is_disconnected 的语义与真实服务器不同。
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))


class _ConnectedRequest:
    """stream_progress 只用到 request.is_disconnected()。"""

    async def is_disconnected(self):
        return False


def _read_sse_chunks(response):
    """把 StreamingResponse 的 body_iterator 读成 SSE data 对象列表。"""

    async def collect():
        out = []
        async for chunk in response.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for line in text.splitlines():
                if line.startswith("data: "):
                    out.append(json.loads(line[6:]))
        return out

    return asyncio.run(collect())


class ProgressStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import progress
        import server
        from routers import progress_routes

        cls.progress = progress
        cls.server = server
        cls.progress_routes = progress_routes
        cls.client = TestClient(server.app)
        cls.sid = "sse-session-01"
        cls.temp = tempfile.TemporaryDirectory(prefix="cartoon-progress-sse-")
        cls._data = patch.object(progress, "DATA", cls.temp.name)
        cls._data.start()

    @classmethod
    def tearDownClass(cls):
        cls._data.stop()
        cls.temp.cleanup()

    def _write_events(self, done=True):
        p = self.progress.Progress(self.sid, "previews", reset=True)
        p.emit("previews-1/1", 50, "生成第 1 张")
        if done:
            p.done("完成")
        return p

    def test_stream_emits_events_and_ends_on_terminal(self):
        self._write_events(done=True)
        response = asyncio.run(self.progress_routes.stream_progress(self.sid, _ConnectedRequest(), since=0.0))
        events = _read_sse_chunks(response)

        self.assertEqual(response.media_type, "text/event-stream")
        self.assertGreaterEqual(len(events), 3)
        self.assertEqual(events[0]["step"], "start")
        self.assertEqual(events[-1]["step"], "done")

    def test_since_skips_old_events(self):
        self._write_events(done=True)
        first = self.progress.read(self.sid)
        since = first[0]["ts"]
        response = asyncio.run(self.progress_routes.stream_progress(self.sid, _ConnectedRequest(), since=since))
        events = _read_sse_chunks(response)

        self.assertTrue(events)
        self.assertTrue(all(e["ts"] > since for e in events))
        self.assertNotIn("start", [e["step"] for e in events])

    def test_polling_endpoint_still_works(self):
        self._write_events(done=True)
        response = self.client.get(f"/api/progress/{self.sid}?since=0")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["sid"], self.sid)
        self.assertTrue(any(e["step"] == "done" for e in body["events"]))
        self.assertEqual(body["latest"]["step"], "done")

    def test_event_timestamps_are_strictly_increasing(self):
        """同一毫秒里连发的事件也必须能按 ts 顺序读到（否则会永久漏事件）。"""
        p = self.progress.Progress(self.sid, "previews", reset=True)
        for i in range(20):
            p.emit(f"burst-{i}", i * 5, f"第 {i} 个")
        events = self.progress.read(self.sid)
        stamps = [e["ts"] for e in events]
        self.assertEqual(len(stamps), 21)
        self.assertTrue(all(b > a for a, b in zip(stamps, stamps[1:])),
                        "时间戳必须严格递增")


if __name__ == "__main__":
    unittest.main()
