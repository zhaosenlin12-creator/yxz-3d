"""P3-B：密钥默认 DPAPI 加密 + 明文迁移。

覆盖：默认加密（DPAPI 可用时）、YXZ_KEYS_ENCRYPT=0 回退、显式 encrypt=True 但不可用时报错、
已有明文 keys.txt 的一次性迁移与幂等。
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(WORKTREE, "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import keys_store  # noqa: E402


class KeysEncryptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="yxz-keys-enc-")
        self.path = os.path.join(self.tmp.name, "keys.txt")
        self._env = mock.patch.dict(os.environ, {"YXZ_KEYS_FILE": self.path}, clear=False)
        self._env.start()
        os.environ.pop("YXZ_KEYS_ENCRYPT", None)

    def tearDown(self):
        os.environ.pop("YXZ_KEYS_ENCRYPT", None)
        self._env.stop()
        self.tmp.cleanup()

    @unittest.skipUnless(keys_store.dpapi_available(), "DPAPI unavailable")
    def test_default_save_is_encrypted(self):
        secret = "sk-cp-" + "e" * 40
        keys_store.save({"minimax-key": secret})  # 不传 encrypt → 默认

        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn(secret, text, "明文 keys.txt 不应再含有密钥")
        self.assertIn("minimax-key", text, "标签保留，方便界面显示有哪些 key")
        self.assertTrue(os.path.isfile(keys_store.encrypted_path()))
        self.assertEqual(keys_store.load().chat_minimax, [secret])

    @unittest.skipUnless(keys_store.dpapi_available(), "DPAPI unavailable")
    def test_env_can_disable_default_encryption(self):
        os.environ["YXZ_KEYS_ENCRYPT"] = "0"
        secret = "sk-cp-" + "p" * 40
        keys_store.save({"minimax-key": secret})
        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn(secret, text)
        self.assertFalse(os.path.isfile(keys_store.encrypted_path()))

    def test_explicit_encrypt_without_dpapi_raises(self):
        with mock.patch.object(keys_store, "dpapi_available", return_value=False):
            with self.assertRaises(ValueError):
                keys_store.save({"minimax-key": "sk-cp-" + "x" * 20}, encrypt=True)

    @unittest.skipUnless(keys_store.dpapi_available(), "DPAPI unavailable")
    def test_existing_plaintext_is_migrated(self):
        secret = "sk-cp-" + "m" * 40
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("# comments\nminimax-key: " + secret + "\n")

        result = keys_store.encrypt_existing_plaintext()
        self.assertTrue(result["migrated"], result)
        self.assertGreaterEqual(result["count"], 1)

        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn(secret, text)
        self.assertTrue(os.path.isfile(keys_store.encrypted_path()))
        self.assertEqual(keys_store.load().chat_minimax, [secret])

        again = keys_store.encrypt_existing_plaintext()
        self.assertFalse(again["migrated"])

    def test_migration_is_noop_when_disabled(self):
        with mock.patch.dict(os.environ, {"YXZ_KEYS_ENCRYPT": "0"}, clear=False):
            result = keys_store.encrypt_existing_plaintext()
        self.assertFalse(result["migrated"])


if __name__ == "__main__":
    unittest.main()
