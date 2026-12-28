"""P3-A：SQLite 会话/版本索引的测试。

覆盖：写入即记 DB、磁盘为准的双读（meta.json 丢了 DB 补）、开关回滚（YXZ_SESSION_DB=0）、
迁移前备份 + 幂等迁移、坏库回退纯文件。
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))

import model_versions  # noqa: E402
import session_store  # noqa: E402


def _make_model(root: Path, sid: str) -> Path:
    sd = root / sid
    (sd / "model").mkdir(parents=True, exist_ok=True)
    (sd / "model" / "mesh.glb").write_bytes(b"glTF" + b"0" * 32)
    (sd / "model" / "mesh.stl").write_bytes(b"solid" + b"0" * 16)
    return sd


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="yxz-session-db-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_archive_writes_a_db_row(self):
        sd = _make_model(self.root, "s1")
        vid = model_versions.archive_current(str(sd), {"engine": "tripo"})
        self.assertTrue(vid)
        rows = session_store.versions_for(str(self.root), "s1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], vid)
        self.assertEqual(rows[0]["params"], {"engine": "tripo"})
        self.assertTrue(rows[0]["has_stl"])
        self.assertGreater(rows[0]["size_bytes"], 0)

    def test_dual_read_uses_db_when_meta_json_is_missing(self):
        sd = _make_model(self.root, "s1")
        vid = model_versions.archive_current(str(sd), {"engine": "tripo"})
        meta = sd / "model" / "versions" / vid / "meta.json"
        self.assertTrue(meta.is_file())
        meta.unlink()  # 模拟 meta.json 损坏/丢失

        items = model_versions.list_versions(str(sd))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], vid)
        # DB 补回了元数据
        self.assertTrue(items[0]["created_at"])
        self.assertEqual(items[0]["params"], {"engine": "tripo"})

    def test_switch_off_falls_back_to_files_only(self):
        sd = _make_model(self.root, "s1")
        os.environ["YXZ_SESSION_DB"] = "0"
        try:
            vid = model_versions.archive_current(str(sd), {"engine": "tripo"})
            items = model_versions.list_versions(str(sd))
            self.assertTrue(vid)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["params"], {"engine": "tripo"})
            self.assertFalse((self.root / session_store.DB_FILENAME).exists())
        finally:
            os.environ.pop("YXZ_SESSION_DB", None)

    def test_migrate_backs_up_and_is_idempotent(self):
        # 手工造一个"旧版"会话：磁盘上已有版本，但还没有 DB
        sd = self.root / "s2" / "model" / "versions" / "v1700000000000"
        sd.mkdir(parents=True)
        (sd / "mesh.glb").write_bytes(b"glTF" + b"0" * 8)
        (sd / "mesh.stl").write_bytes(b"solid")
        (sd / "meta.json").write_text(json.dumps({
            "id": "v1700000000000", "created_at": "2026-12-15 10:00:00",
            "params": {"engine": "tripo"},
        }), encoding="utf-8")
        (self.root / "s2" / "prompt.txt").write_text("机器人", encoding="utf-8")

        first = session_store.migrate(str(self.root))
        self.assertTrue(first["enabled"])
        self.assertGreaterEqual(first["versions"], 1)
        # 迁移前的备份存在且包含 meta.json
        self.assertTrue(first["backup"] and os.path.isfile(first["backup"]))
        with zipfile.ZipFile(first["backup"]) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.endswith("meta.json") for n in names), names)

        rows = session_store.versions_for(str(self.root), "s2")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["params"]["engine"], "tripo")

        second = session_store.migrate(str(self.root))
        self.assertTrue(second.get("already"))

    def test_corrupt_db_falls_back_to_disk(self):
        sd = _make_model(self.root, "s1")
        vid = model_versions.archive_current(str(sd), {})
        (self.root / session_store.DB_FILENAME).write_bytes(b"not a sqlite file")
        items = model_versions.list_versions(str(sd))
        self.assertEqual([i["id"] for i in items], [vid])

    def test_drop_versions_removes_rows(self):
        session_store.record_version(str(self.root), "s9", {
            "id": "v1", "created_at": "", "params": {}, "size_bytes": 0, "has_stl": False})
        session_store.drop_versions(str(self.root), "s9", ["v1"])
        self.assertEqual(session_store.versions_for(str(self.root), "s9"), [])


if __name__ == "__main__":
    unittest.main()
