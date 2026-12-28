"""Tests for the single key parser/writer used by the self-service setup.

These encode the rules the three old parsers implemented separately, plus the
two invariants that actually matter:

* an image key must never be handed to a chat endpoint (it only ever 401s);
* a line that is not a secret (`aixj-site: https://…`, `username: …`) must
  never be read as one.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

BACKEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import keys_store  # noqa: E402


SAMPLE = f"""\
# 宜小智 key 文件
minimax-key: sk-cp-{'a' * 36}
minimax-key-2: sk-cp-{'b' * 36}
deepseek-key: sk-f{'d' * 36}
aixj-image-key: sk-{'0' * 36}
minimax-image-key: sk-cp-{'c' * 36}
jojo-image-key: sk-{'j' * 36}
aixj-site: https://aixj.vip/v1
aixj-llm-key: sk-{'e' * 36}
TRIPO: 3D模型生成 tsk_90abcdefXYZ
hunyuan3d-secret-id: AKIDSyxxxxxxxxxxxx
hunyuan3d-secret-key: lLgmnfxxxxxxxxxxx
username: someone
password: Pa55w0rd
"""


class ParseTests(unittest.TestCase):
    def test_labels_land_in_the_right_bucket(self):
        buckets = keys_store.parse_text(SAMPLE)

        self.assertEqual(len(buckets.chat_minimax), 2)
        self.assertEqual(len(buckets.chat_deepseek), 1)
        self.assertEqual(len(buckets.chat_aixj), 1, "aixj-llm-key is a chat key")
        self.assertEqual(len(buckets.image_aixj), 1)
        self.assertEqual(len(buckets.image_jojo), 1)
        self.assertEqual(len(buckets.image_minimax), 3, "two labelled + one sk-cp- rescan")
        self.assertEqual(buckets.hunyuan_id, "AKIDSyxxxxxxxxxxxx")
        self.assertEqual(buckets.hunyuan_secret, "lLgmnfxxxxxxxxxxx")

    def test_image_keys_never_reach_a_chat_endpoint(self):
        buckets = keys_store.parse_text(SAMPLE)
        chat_keys = set(buckets.chat_minimax) | set(buckets.chat_deepseek) | set(buckets.chat_aixj)

        for image_key in buckets.image_aixj:
            self.assertNotIn(image_key, chat_keys)
        for image_key in buckets.image_jojo:
            self.assertNotIn(image_key, chat_keys)

    def test_non_secret_lines_are_ignored(self):
        buckets = keys_store.parse_text(SAMPLE)

        everything = (
            buckets.chat_minimax + buckets.chat_deepseek + buckets.chat_aixj
            + buckets.image_aixj + buckets.image_minimax + buckets.image_jojo + buckets.tripo
        )
        self.assertNotIn("https://aixj.vip/v1", everything)
        self.assertNotIn("someone", everything)
        self.assertNotIn("Pa55w0rd", everything)

    def test_tripo_token_is_matched_inside_a_description(self):
        buckets = keys_store.parse_text(SAMPLE)
        self.assertIn("tsk_90abcdefXYZ", buckets.tripo)

    def test_platform_key_serves_chat_and_image(self):
        buckets = keys_store.parse_text("minimax-key: sk-cp-" + "d" * 40 + "\n")
        self.assertEqual(len(buckets.chat_minimax), 1)
        self.assertEqual(len(buckets.image_minimax), 1)

    def test_bare_and_quoted_values(self):
        bare = keys_store.parse_text("sk-cp-" + "e" * 40 + "\n")
        self.assertEqual(len(bare.chat_minimax), 1)

        quoted = keys_store.parse_text('deepseek-key: "sk-f' + "f" * 20 + '"\n')
        self.assertEqual(quoted.chat_deepseek, ["sk-f" + "f" * 20])

    def test_empty_template_values_count_as_unset(self):
        buckets = keys_store.parse_text("minimax-key:\ndeepseek-key:   \n")
        self.assertEqual(buckets.chat_total(), 0)


class PathTests(unittest.TestCase):
    def test_explicit_file_wins(self):
        with mock.patch.dict(os.environ, {"YXZ_KEYS_FILE": r"C:\tmp\a.txt"}, clear=False):
            self.assertEqual(keys_store.keys_path(), r"C:\tmp\a.txt")

    def test_data_dir_wins_when_it_already_has_a_key_file(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            candidate = os.path.join(tmp, "keys.txt")
            open(candidate, "w", encoding="utf-8").close()
            env = {k: v for k, v in os.environ.items() if k != "YXZ_KEYS_FILE"}
            env["CARTOON_DATA_DIR"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(keys_store.keys_path(), candidate)

    def test_install_root_keys_survive_a_data_dir_without_one(self):
        """Existing machines keep their keys when CARTOON_DATA_DIR is introduced."""
        import tempfile

        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as data:
            legacy = os.path.join(root, "keys.txt")
            open(legacy, "w", encoding="utf-8").close()
            env = {k: v for k, v in os.environ.items() if k != "YXZ_KEYS_FILE"}
            env["CARTOON_DATA_DIR"] = data
            env["CARTOON_ROOT"] = root
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(keys_store.keys_path(), legacy)

    def test_a_fresh_install_creates_it_in_the_data_dir(self):
        import tempfile

        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as data:
            env = {k: v for k, v in os.environ.items() if k != "YXZ_KEYS_FILE"}
            env["CARTOON_DATA_DIR"] = data
            env["CARTOON_ROOT"] = root
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(keys_store, "_codex_env_keys", return_value=([], [])), \
                    mock.patch("os.path.isfile", side_effect=lambda p: False):
                self.assertEqual(
                    keys_store.keys_path(), os.path.join(data, "keys.txt")
                )


class SaveTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "keys.txt")
        self._env = mock.patch.dict(os.environ, {"YXZ_KEYS_FILE": self.path}, clear=False)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self.tmp.cleanup()

    def test_write_preserves_comments_and_updates_in_place(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("# 头部注释\nminimax-key:\ndeepseek-key: sk-fold\n# 尾注释\n")

        keys_store.save({"minimax-key": "sk-cp-" + "z" * 40}, encrypt=False)

        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("# 头部注释", text)
        self.assertIn("# 尾注释", text)
        self.assertIn("sk-cp-" + "z" * 40, text)
        self.assertIn("sk-fold", text, "an untouched key must survive")

        buckets = keys_store.load()
        self.assertEqual(len(buckets.chat_minimax), 1)
        self.assertEqual(len(buckets.chat_deepseek), 1)

    def test_empty_value_clears_but_keeps_the_label(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("minimax-key: sk-cp-" + "q" * 40 + "\n")

        keys_store.save({"minimax-key": ""})

        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("minimax-key:", text)
        self.assertNotIn("sk-cp-", text)
        # Only this bucket: another provider's key may still arrive from the
        # environment or the codex safety net, which is by design.
        self.assertEqual(keys_store.load().chat_minimax, [])

    def test_unknown_label_is_rejected(self):
        with self.assertRaises(ValueError):
            keys_store.save({"not-a-key": "value"})

    def test_newline_in_value_is_rejected(self):
        with self.assertRaises(ValueError):
            keys_store.save({"minimax-key": "sk-cp-x\nother: y"})

    def test_status_never_returns_the_secret(self):
        secret = "sk-cp-" + "s" * 60
        keys_store.save({"minimax-key": secret})
        status = keys_store.status()

        import json
        blob = json.dumps(status)
        self.assertNotIn(secret, blob)
        minimax = next(p for p in status["providers"] if p["id"] == "minimax")
        self.assertTrue(minimax["present"])
        self.assertTrue(minimax["masked"].startswith("sk-cp"))
        self.assertNotIn("s" * 20, minimax["masked"])

    @unittest.skipUnless(keys_store.dpapi_available(), "DPAPI unavailable")
    def test_encrypted_save_blanks_the_plain_file(self):
        secret = "sk-cp-" + "k" * 40
        keys_store.save({"minimax-key": secret}, encrypt=True)

        with open(self.path, "r", encoding="utf-8") as handle:
            self.assertNotIn(secret, handle.read())
        self.assertTrue(os.path.isfile(keys_store.encrypted_path()))
        self.assertEqual(keys_store.load().chat_minimax, [secret])

        # Writing in plain text again must drop the stale encrypted copy,
        # otherwise the old secret would keep winning on the next load.
        keys_store.save({"minimax-key": "sk-cp-" + "n" * 40}, encrypt=False)
        self.assertFalse(os.path.isfile(keys_store.encrypted_path()))


class ReloadTests(unittest.TestCase):
    def test_reload_picks_up_a_new_key_without_restart(self):
        import llm_client
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "keys.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("minimax-key: sk-cp-" + "r" * 40 + "\n")
            with mock.patch.dict(os.environ, {"YXZ_KEYS_FILE": path}, clear=False):
                counts = llm_client.reload_keys()
                self.assertEqual(counts["minimax"], 1)
                self.assertEqual(counts["deepseek"], 0)

        # Restore the real configuration for whatever runs next.
        llm_client.reload_keys()


if __name__ == "__main__":
    unittest.main()
