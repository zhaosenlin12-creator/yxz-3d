"""End-to-end checks for the provider-key routes the settings page calls.

The important part is the last assertion of each save test: the key must be
usable by the running backend immediately, without a restart.  That is the whole
point of the settings page -- otherwise an operator edits a key, sees "saved",
and still gets 401s until someone restarts the service.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_DATA = tempfile.TemporaryDirectory(prefix="cartoon-keys-api-")
os.environ["CARTOON_ROOT"] = WORKTREE
os.environ["CARTOON_DATA_DIR"] = TEST_DATA.name
KEYS_FILE = os.path.join(TEST_DATA.name, "keys.txt")
os.environ["YXZ_KEYS_FILE"] = KEYS_FILE
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import api_image  # noqa: E402
import keys_store  # noqa: E402
import llm_client  # noqa: E402
import server  # noqa: E402

SECRET = "sk-cp-" + "a1b2c3d4" * 12


class ProviderKeyRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(server.app)

    def setUp(self):
        # The developer machine keeps a live aixj key in ~/.codex; it must not
        # leak into an assertion about what the *file* configures.
        self._codex = mock.patch.object(keys_store, "_codex_env_keys", return_value=([], []))
        self._codex.start()
        if os.path.isfile(KEYS_FILE):
            os.remove(KEYS_FILE)
        # P3：默认加密后密钥保存在 keys.dat，清状态时一并清掉
        if os.path.isfile(keys_store.encrypted_path()):
            os.remove(keys_store.encrypted_path())
        keys_store.reload_all()

    def tearDown(self):
        self._codex.stop()
        keys_store.reload_all()

    def test_status_lists_every_supported_provider(self):
        response = self.client.get("/api/providers/keys")
        self.assertEqual(response.status_code, 200)
        body = response.json()

        self.assertEqual(body["file"], KEYS_FILE)
        ids = {provider["id"] for provider in body["providers"]}
        core = {"minimax", "deepseek", "aixj-chat", "aixj-image", "minimax-image",
                "jojo", "tripo", "hunyuan-id", "hunyuan-key"}
        self.assertTrue(core.issubset(ids), f"missing core providers: {core - ids}")

        # Everything the catalogue offers as a key field must show up here too.
        import provider_catalog
        for provider in provider_catalog.providers():
            label = (provider.get("keyLabel") or "").strip()
            if not label:
                continue
            self.assertIn(label, {p["label"] for p in body["providers"]},
                          f"catalogue offers {label} but the status endpoint hides it")

        for provider in body["providers"]:
            self.assertFalse(provider["present"])
            self.assertEqual(provider["masked"], "")

    def test_saving_a_key_takes_effect_without_a_restart(self):
        response = self.client.post("/api/providers/keys", json={"entries": {"minimax-key": SECRET}})
        self.assertEqual(response.status_code, 200, response.text)

        body = response.json()
        self.assertEqual(body["counts"]["chat"], 1)
        self.assertEqual(body["reloaded"]["llm"]["minimax"], 1)
        self.assertEqual(llm_client.reload_keys()["minimax"], 1, "the live module must see it")

        # The response must never carry the secret back to the browser.
        self.assertNotIn(SECRET, response.text)
        minimax = next(p for p in body["providers"] if p["id"] == "minimax")
        self.assertTrue(minimax["present"])
        self.assertTrue(minimax["masked"].startswith("sk-cp"))

    def test_a_platform_key_serves_chat_and_image(self):
        self.client.post("/api/providers/keys", json={"entries": {"minimax-key": SECRET}})
        response = self.client.get("/api/providers/keys")
        body = response.json()

        self.assertEqual(body["counts"]["chat"], 1)
        self.assertEqual(body["counts"]["image"], 1, "one sk-cp- key unlocks both APIs")
        self.assertEqual(api_image.reload_keys()["minimax"], 1)

    def test_two_keys_can_be_saved_at_once(self):
        tripo = "tsk_1234567890abcdef"
        response = self.client.post(
            "/api/providers/keys",
            json={"entries": {"deepseek-key": "sk-f" + "9" * 30, "TRIPO": tripo}},
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(body["counts"]["tripo"], 1)
        self.assertEqual(body["reloaded"]["tripo"]["tripo"], 1)

        import keys_store
        with open(KEYS_FILE, "r", encoding="utf-8") as handle:
            text = handle.read()
        if keys_store.dpapi_available() and keys_store.default_encryption_enabled():
            # P3：默认 DPAPI 加密——明文文件里只留标签，密钥进加密库
            self.assertNotIn(tripo, text)
            self.assertTrue(os.path.isfile(keys_store.encrypted_path()))
        else:
            self.assertIn("TRIPO: " + tripo, text)

    def test_unknown_label_is_a_400_not_a_crash(self):
        response = self.client.post("/api/providers/keys", json={"entries": {"nope": "x"}})
        self.assertEqual(response.status_code, 400)
        self.assertIn("未知", response.json()["detail"])

    def test_clearing_a_key_removes_it_from_the_running_backend(self):
        self.client.post("/api/providers/keys", json={"entries": {"deepseek-key": "sk-f" + "1" * 30}})
        self.assertEqual(llm_client.reload_keys()["deepseek"], 1)

        response = self.client.post("/api/providers/keys", json={"entries": {"deepseek-key": ""}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(llm_client.reload_keys()["deepseek"], 0)

    def test_health_reports_the_circuit_breakers(self):
        response = self.client.get("/api/providers/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn("providers", body)
        self.assertIn("state", body)


if __name__ == "__main__":
    unittest.main()
