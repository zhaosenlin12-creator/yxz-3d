"""P0 硬化项的单测（不联网）。

覆盖：
1. `_provider_chain` —— 显式 prefer / 配置链 / 空配置 / 未知值。
2. `reload_keys` —— 映刻 key 走「目录通用标签桶」by_label。
3. `_open_http` —— 连接/读取超时分离、跟随 302、多 A 记录逐个尝试。
4. `_download_with_retry` —— 本地 HTTP 服务器上的成功用例。
5. `_provider_reachable` —— 探测失败返回 False 且结果被缓存。
6. 链上不可达的 provider 直接被跳过，不调用它的生成函数。
"""
import http.server
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))

import api_image  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静音
        pass

    def do_GET(self):
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/final")
            self.end_headers()
        elif self.path == "/final":
            body = b"hello"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/slow":
            time.sleep(2.0)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(404)
            self.end_headers()


class _LocalServer:
    def __enter__(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        return False


class ProviderChainOrderTests(unittest.TestCase):
    def tearDown(self):
        pass

    def test_explicit_prefer_goes_first(self):
        with patch("provider_config.chain_for", return_value=[]):
            chain = api_image._provider_chain("yingke")
        self.assertEqual(chain[0], "yingke")
        self.assertIn("minimax", chain)
        self.assertEqual(chain[-1], "local")

    def test_configured_chain_wins_for_auto(self):
        with patch("provider_config.chain_for", return_value=["yingke", "minimax"]):
            chain = api_image._provider_chain("auto")
        self.assertEqual(chain[:2], ["yingke", "minimax"])
        self.assertIn("aixj", chain)
        self.assertEqual(chain[-1], "local")

    def test_unknown_prefer_falls_back_to_primary(self):
        with patch("provider_config.chain_for", return_value=[]):
            chain = api_image._provider_chain("nonsense")
        self.assertEqual(chain[0], "minimax")

    def test_no_duplicates_in_chain(self):
        with patch("provider_config.chain_for", return_value=["minimax", "minimax", "yingke"]):
            chain = api_image._provider_chain("auto")
        self.assertEqual(len(chain), len(set(chain)))


class ReloadKeysTests(unittest.TestCase):
    def test_yingke_key_comes_from_by_label_bucket(self):
        class _Snap:
            image_aixj = ["sk-aixj"]
            image_jojo = []
            image_minimax = ["sk-mm"]
            by_label = {"yingke-image-key": ["yk-sk-abc"]}

        with patch.object(api_image.keys_store, "load", return_value=_Snap()):
            api_image.reload_keys()
            self.assertEqual(list(api_image.YINGKE_IMAGE_KEYS), ["yk-sk-abc"])
            self.assertTrue(api_image._provider_has_live_key("yingke"))

    def tearDown(self):
        with patch.object(api_image.keys_store, "load", return_value=type("S", (), {
            "image_aixj": [], "image_jojo": [], "image_minimax": [], "by_label": {}})()):
            api_image.reload_keys()


class OpenHttpTests(unittest.TestCase):
    def test_follows_redirect(self):
        with _LocalServer() as srv:
            status, _, body = api_image._open_http(
                "GET", f"http://127.0.0.1:{srv.port}/redir",
                connect_timeout=2.0, read_timeout=2.0)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"hello")

    def test_download_with_retry_works(self):
        with _LocalServer() as srv:
            blob = api_image._download_with_retry(
                f"http://127.0.0.1:{srv.port}/final", ua="test", attempts=2, timeout=2.0)
        self.assertEqual(blob, b"hello")

    def test_read_timeout_is_respected(self):
        started = time.monotonic()
        with _LocalServer() as srv:
            with self.assertRaises(Exception):
                api_image._open_http(
                    "GET", f"http://127.0.0.1:{srv.port}/slow",
                    connect_timeout=1.0, read_timeout=0.4)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.8, "读取超时应约 0.4s，而不是等到 2s 的响应")

    def test_every_resolved_address_is_tried(self):
        # 第一个地址是坏的（connect 立即拒绝），第二个是好地址
        calls = []
        real_create = socket.create_connection

        def fake_create(sockaddr, *args, **kwargs):
            calls.append(sockaddr)
            if len(calls) == 1:
                raise ConnectionRefusedError("dead address")
            return real_create(sockaddr, *args, **kwargs)

        with _LocalServer() as srv:
            fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.2", srv.port)),
                          (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", srv.port))]
            with patch("socket.getaddrinfo", return_value=fake_infos), \
                 patch("socket.create_connection", side_effect=fake_create):
                status, _, body = api_image._open_http(
                    "GET", f"http://example.invalid:{srv.port}/final", read_timeout=2.0)
        self.assertEqual(status, 200)
        self.assertEqual(len(calls), 2, "必须尝试第二个地址")


class ReachabilityTests(unittest.TestCase):
    def setUp(self):
        api_image._REACH_CACHE.clear()

    def tearDown(self):
        api_image._REACH_CACHE.clear()

    def test_unreachable_provider_is_cached(self):
        calls = {"n": 0}

        def _getaddrinfo(*args, **kwargs):
            calls["n"] += 1
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 9))]

        with patch("socket.getaddrinfo", side_effect=_getaddrinfo), \
             patch("socket.create_connection", side_effect=OSError("refused")):
            self.assertFalse(api_image._provider_reachable("aixj", connect_timeout=0.2))
            self.assertFalse(api_image._provider_reachable("aixj", connect_timeout=0.2))
        self.assertEqual(calls["n"], 1, "第二次应命中缓存，不再探测")

    def test_chain_skips_unreachable_provider(self):
        called = []

        def _aixj(*args, **kwargs):
            called.append("aixj")
            return None

        def _minimax(*args, **kwargs):
            called.append("minimax")
            return [(PNG, "minimax#1"), (PNG, "minimax#2")]

        with patch.object(api_image, "_provider_is_open", return_value=False), \
             patch.object(api_image, "_provider_has_live_key", return_value=True), \
             patch.object(api_image, "_provider_reachable", side_effect=lambda name, **kw: name != "aixj"), \
             patch.object(api_image, "_report_provider"), \
             patch.object(api_image, "_try_aixj_image", _aixj), \
             patch.object(api_image, "_try_minimax_image", _minimax), \
             patch("provider_config.chain_for", return_value=[]):
            source, items = api_image.generate_previews(["p"] * 2, prefer="aixj")
        self.assertNotIn("aixj", called)
        self.assertIn("minimax", called)
        self.assertEqual(source, "minimax-image")
        self.assertEqual(len(items), 2)


if __name__ == "__main__":
    unittest.main()
