"""Provider choices: presets must be honest, picks must be validated.

The settings page shows three buttons ("最省钱", "只配一把 key", "国内最快").  A
preset is only useful if it says up front which keys are still missing, and a
pick is only safe if a provider that cannot do the capability is refused before
it is written.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

import keys_store  # noqa: E402
import provider_catalog  # noqa: E402
import provider_config  # noqa: E402


class ProviderConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.keys_file = os.path.join(self.tmp.name, "keys.txt")
        self._env = mock.patch.dict(os.environ, {"YXZ_KEYS_FILE": self.keys_file}, clear=False)
        self._env.start()
        # The developer machine has a live aixj key outside the project.
        self._codex = mock.patch.object(keys_store, "_codex_env_keys", return_value=([], []))
        self._codex.start()
        self._cfg = os.path.join(self.tmp.name, "providers.json")

    def tearDown(self):
        self._codex.stop()
        self._env.stop()
        self.tmp.cleanup()

    def test_apply_preset_writes_every_capability_it_promises(self):
        result = provider_config.apply_preset("cheapest")

        self.assertEqual(result["preset"], "cheapest")
        for capability in ("chat", "image", "3d", "tts", "asr"):
            self.assertIn(capability, result["picks"])
            self.assertTrue(result["resolved"][capability]["model"])

    def test_a_preset_never_picks_a_provider_that_cannot_do_the_job(self):
        for preset in provider_catalog.presets():
            for capability, provider_id in preset["picks"].items():
                provider = provider_catalog.get(provider_id)
                self.assertIn(capability, provider["capabilities"],
                              f"{preset['id']} asks {provider_id} to do {capability}")

    def test_preset_reports_the_keys_it_still_needs(self):
        presets = {item["id"]: item for item in provider_config.presets()}
        self.assertFalse(presets["cheapest"]["ready"])
        self.assertIn("deepseek-key", presets["cheapest"]["missingKeys"])
        # The free channels never count as missing.
        self.assertNotIn("edge-tts", "".join(presets["cheapest"]["missingKeys"]))

    def test_preset_becomes_ready_once_its_keys_exist(self):
        keys_store.save({
            "deepseek-key": "sk-f" + "1" * 30,
            "minimax-key": "sk-cp-" + "2" * 40,
            "TRIPO": "tsk_1234567890",
        })
        presets = {item["id"]: item for item in provider_config.presets()}
        self.assertTrue(presets["cheapest"]["ready"])
        self.assertEqual(presets["cheapest"]["missingKeys"], [])

    def test_a_provider_that_cannot_do_the_capability_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            provider_config.set_pick("3d", "deepseek")
        self.assertIn("不支持", str(caught.exception))

    def test_an_unknown_model_is_refused(self):
        with self.assertRaises(ValueError):
            provider_config.set_pick("chat", "deepseek", model="gpt-9")

    def test_a_known_model_is_stored_and_resolved(self):
        provider_config.set_pick("chat", "deepseek", model="deepseek-reasoner")
        resolved = provider_config.current()["resolved"]["chat"]

        self.assertEqual(resolved["provider"], "deepseek")
        self.assertEqual(resolved["model"], "deepseek-reasoner")
        self.assertTrue(resolved["modelAvailable"])
        self.assertTrue(resolved["baseUrl"].startswith("https://api.deepseek.com"))

    def test_choosing_by_hand_clears_the_preset_name(self):
        provider_config.apply_preset("cheapest")
        provider_config.set_pick("chat", "zhipu")

        current = provider_config.current()
        self.assertEqual(current["preset"], "")
        self.assertEqual(current["resolved"]["chat"]["provider"], "zhipu")

    def test_clearing_a_pick_leaves_the_others_alone(self):
        provider_config.apply_preset("cheapest")
        provider_config.clear_pick("chat")

        current = provider_config.current()
        self.assertNotIn("chat", current["picks"])
        self.assertIn("image", current["picks"])

    def test_pick_for_returns_what_the_request_path_needs(self):
        provider_config.apply_preset("cheapest")
        chat = provider_config.pick_for("chat")

        self.assertEqual(chat["provider"], "deepseek")
        self.assertEqual(chat["baseUrl"], "https://api.deepseek.com/")
        self.assertEqual(chat["keyLabel"], "deepseek-key")

    def test_a_choice_survives_a_restart(self):
        provider_config.apply_preset("one-key")
        # A fresh read from disk, as a restarted backend would do.
        reopened = provider_config.current()
        self.assertEqual(reopened["preset"], "one-key")
        self.assertEqual(reopened["resolved"]["image"]["provider"], "minimax")

    def test_a_corrupt_config_file_falls_back_to_empty(self):
        with open(self._cfg, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with mock.patch.object(provider_config, "config_path", return_value=self._cfg):
            self.assertEqual(provider_config.current()["picks"], {})

    def test_a_provider_removed_from_the_catalog_is_reported_not_crashed(self):
        provider_config.apply_preset("cheapest")
        with open(provider_config.config_path(), "r", encoding="utf-8") as handle:
            import json as _json
            data = _json.load(handle)
        data["picks"]["chat"] = {"provider": "removed-provider", "model": "x"}
        with open(provider_config.config_path(), "w", encoding="utf-8") as handle:
            _json.dump(data, handle)

        resolved = provider_config.current()["resolved"]["chat"]
        self.assertTrue(resolved.get("missing"))


if __name__ == "__main__":
    unittest.main()
