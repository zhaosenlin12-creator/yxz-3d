"""对话通道运行配置接口（/api/providers/chat-runtime）的回归测试。

背景：浏览器侧的对话（AIRI provider store）是直连供应商的，而重启后端口变化会让
localStorage 的 origin 分桶换掉 —— 浏览器 store 是空的，配置页却显示「使用中」。
前端启动时需要这个接口把后端已保存的对话配置（含原始 key）同步回浏览器 store。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))


class ChatRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server

        cls.client = TestClient(server.app)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="yxz-chat-runtime-")
        self.env = patch.dict(os.environ, {
            "YXZ_KEYS_FILE": os.path.join(self.tmp.name, "keys.txt"),
            "YXZ_KEYS_ENCRYPT": "0",
        }, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_reports_not_ready_without_a_chat_pick(self):
        r = self.client.get("/api/providers/chat-runtime")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertFalse(body["ready"])
        self.assertNotIn("providerId", body)

    def test_reports_ready_with_pick_and_key(self):
        import keys_store
        import provider_config

        keys_store.save({"deepseek-key": "sk-test-" + "z" * 32}, encrypt=False)
        provider_config.set_pick("chat", "deepseek", "deepseek-chat", "")

        r = self.client.get("/api/providers/chat-runtime")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ready"])
        self.assertEqual(body["providerId"], "deepseek")
        self.assertEqual(body["model"], "deepseek-chat")
        self.assertEqual(body["baseUrl"], "https://api.deepseek.com/")
        self.assertEqual(body["apiKey"], "sk-test-" + "z" * 32)

    def test_pick_without_key_is_not_ready(self):
        import provider_config

        provider_config.set_pick("chat", "deepseek", "deepseek-chat", "")

        body = self.client.get("/api/providers/chat-runtime").json()
        self.assertFalse(body["ready"])
        self.assertEqual(body["apiKey"], "")
        self.assertEqual(body["providerId"], "deepseek")

    def test_custom_base_url_is_returned(self):
        import keys_store
        import provider_config

        keys_store.save({"zhipu-key": "abc.def"}, encrypt=False)
        provider_config.set_pick("chat", "zhipu", "glm-4.6", "https://my-proxy.example/v1")

        body = self.client.get("/api/providers/chat-runtime").json()
        self.assertTrue(body["ready"])
        self.assertEqual(body["baseUrl"], "https://my-proxy.example/v1/")
        self.assertEqual(body["apiKey"], "abc.def")


if __name__ == "__main__":
    unittest.main()
