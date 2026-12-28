"""P3-C：可选语音包（whisper 模型不再随主安装包分发）的测试。

注意：本文件不在模块级 import backend（asr_api / routers.voice / app_state）。
后端在第一次被 import 时绑定数据目录；本文件排序在 test_provider_health.py 之前，
提前 import 会把数据目录挪走，让那边的 3D 引擎链测试 404（同 test_preview_never_fails.py
顶部的约定）。
"""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))


def _make_zip(path: Path, entries) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)


class VoicePackTests(unittest.TestCase):
    def setUp(self):
        import asr_api
        from routers import voice

        self.asr_api = asr_api
        self.voice = voice
        self.tmp = tempfile.TemporaryDirectory(prefix="yxz-voice-pack-")
        self.pack_dir = Path(self.tmp.name) / "voice-pack"
        self.pack_dir.mkdir(parents=True, exist_ok=True)
        self._orig_patch = patch.object(voice, "VOICE_PACK_DIR", str(self.pack_dir))
        self._orig_patch.start()
        self._orig_root = asr_api.MODEL_ROOT
        # 让 asr_api 的生效模型目录也指向临时目录（否则会看到源码树里的真模型）
        asr_api.reload_model_root(self.pack_dir / "asr")

    def tearDown(self):
        self.asr_api.reload_model_root(self._orig_root)
        self._orig_patch.stop()
        self.tmp.cleanup()

    def _install(self, path):
        return self.voice.asr_pack_install(self.voice.VoicePackInstallReq(path=str(path)))

    def test_status_reports_not_installed(self):
        body = self.voice.asr_pack_status()
        self.assertFalse(body["installed"])
        self.assertTrue(body["pack_root"].endswith("asr"))

    def test_install_extracts_model_and_repoints_engine(self):
        target = Path(self.tmp.name) / "pack.zip"
        _make_zip(target, [
            ("faster-whisper-base/model.bin", b"weights"),
            ("faster-whisper-base/config.json", b"{}"),
            ("faster-whisper-base/tokenizer.json", b"{}"),
        ])
        with patch.object(self.asr_api, "warm_up"):
            result = self._install(target)
        self.assertTrue(result["ok"])
        self.assertEqual(result["files"], 3)
        self.assertTrue((self.pack_dir / "asr" / "faster-whisper-base" / "model.bin").is_file())
        self.assertEqual(self.asr_api.MODEL_ROOT, self.pack_dir / "asr")

    def test_install_rejects_traversal(self):
        target = Path(self.tmp.name) / "evil.zip"
        _make_zip(target, [("faster-whisper-base/../../evil.txt", b"x")])
        with patch.object(self.asr_api, "warm_up"):
            with self.assertRaises(HTTPException) as ctx:
                self._install(target)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_install_rejects_foreign_structure(self):
        target = Path(self.tmp.name) / "other.zip"
        _make_zip(target, [("something/model.bin", b"weights")])
        with self.assertRaises(HTTPException) as ctx:
            self._install(target)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_install_rejects_non_zip(self):
        target = Path(self.tmp.name) / "notazip.zip"
        target.write_bytes(b"hello")
        with self.assertRaises(HTTPException) as ctx:
            self._install(target)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_install_rejects_zip_without_model_files(self):
        target = Path(self.tmp.name) / "missing.zip"
        _make_zip(target, [("faster-whisper-base/config.json", b"{}")])
        with patch.object(self.asr_api, "warm_up"):
            with self.assertRaises(HTTPException) as ctx:
                self._install(target)
        self.assertEqual(ctx.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
