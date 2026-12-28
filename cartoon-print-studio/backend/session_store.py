"""P3：会话 / 模型版本的 SQLite 索引（文件仍是本体，DB 是索引）。

设计：
- 真相仍在会话目录里的文件（`model/versions/v*/mesh.*` + `meta.json`）——DB 只是
  一份可检索的索引，**丢了可以重建**；
- 读取走“双读”：以磁盘目录为准，DB 只补充磁盘上缺的元数据；DB 坏了/被关掉时
  回退到纯文件（与 P3 之前行为一致）；
- 开关：环境变量 ``YXZ_SESSION_DB=0`` 关闭 DB（回滚路径）；
- 迁移：``migrate(data_root)`` 一次性把已有会话的版本元数据灌进 DB，迁移前先把
  所有 meta.json 打包备份到 ``_backup/``；
- 写入走 WAL，尽量减少并发写冲突。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional

DB_FILENAME = "sessions.db"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY,
    prompt TEXT,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS model_versions (
    sid TEXT NOT NULL,
    version_id TEXT NOT NULL,
    created_at TEXT,
    params TEXT,
    size_bytes INTEGER DEFAULT 0,
    has_stl INTEGER DEFAULT 0,
    PRIMARY KEY (sid, version_id)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def enabled() -> bool:
    """DB 开关：默认开启；``YXZ_SESSION_DB=0/false/no`` 关闭（回退旧行为）。"""
    raw = (os.environ.get("YXZ_SESSION_DB") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def db_path(data_root: str) -> str:
    return os.path.join(data_root, DB_FILENAME)


def connect(data_root: str) -> sqlite3.Connection:
    """Open (and create) the DB under ``data_root``."""
    path = db_path(data_root)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, timeout=2.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(_SCHEMA)
    except Exception:
        # 坏库 / 非数据库文件：句柄必须关掉，否则 Windows 上文件一直被锁
        conn.close()
        raise
    return conn


@contextmanager
def _conn(data_root: str):
    """Open + commit + **close**.

    sqlite3 的连接上下文只负责 commit/rollback，不会关闭连接；在 Windows 上
    连接不关会把 sessions.db 锁住（临时目录删不掉、装新版本也覆盖不了）。
    """
    conn = connect(data_root)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _sid_of(session_dir: str) -> str:
    return os.path.basename(os.path.normpath(session_dir))


def record_version(data_root: str, sid: str, version: Dict[str, Any]) -> bool:
    """Upsert one version row. Returns False (without raising) when DB is off/unavailable."""
    if not enabled():
        return False
    try:
        with _conn(data_root) as conn:
            conn.execute(
                "INSERT INTO model_versions (sid, version_id, created_at, params, size_bytes, has_stl) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(sid, version_id) DO UPDATE SET created_at=excluded.created_at, "
                "params=excluded.params, size_bytes=excluded.size_bytes, has_stl=excluded.has_stl",
                (
                    sid,
                    str(version.get("id") or ""),
                    str(version.get("created_at") or ""),
                    json.dumps(version.get("params") or {}, ensure_ascii=False),
                    int(version.get("size_bytes") or 0),
                    1 if version.get("has_stl") else 0,
                ),
            )
        return True
    except Exception as exc:  # noqa: BLE001 - DB 只是索引，坏了不能影响出图
        print(f"[session_store] record_version failed: {exc}", flush=True)
        return False


def drop_versions(data_root: str, sid: str, version_ids: Iterable[str]) -> None:
    if not enabled():
        return
    ids = [str(v) for v in version_ids]
    if not ids:
        return
    try:
        with _conn(data_root) as conn:
            conn.executemany(
                "DELETE FROM model_versions WHERE sid = ? AND version_id = ?",
                [(sid, v) for v in ids],
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[session_store] drop_versions failed: {exc}", flush=True)


def versions_for(data_root: str, sid: str) -> List[Dict[str, Any]]:
    """Rows for one session (newest first). Empty list when DB is off / broken."""
    if not enabled():
        return []
    try:
        with _conn(data_root) as conn:
            rows = conn.execute(
                "SELECT version_id, created_at, params, size_bytes, has_stl FROM model_versions "
                "WHERE sid = ? ORDER BY version_id DESC",
                (sid,),
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        print(f"[session_store] read failed: {exc}", flush=True)
        return []
    out = []
    for vid, created_at, params, size_bytes, has_stl in rows:
        try:
            parsed = json.loads(params) if params else {}
        except ValueError:
            parsed = {}
        out.append({
            "id": vid,
            "created_at": created_at or "",
            "params": parsed,
            "size_bytes": int(size_bytes or 0),
            "has_stl": bool(has_stl),
        })
    return out


def upsert_session(data_root: str, sid: str, prompt: Optional[str] = None) -> bool:
    if not enabled():
        return False
    try:
        with _conn(data_root) as conn:
            conn.execute(
                "INSERT INTO sessions (sid, prompt, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(sid) DO UPDATE SET prompt=COALESCE(excluded.prompt, sessions.prompt), "
                "updated_at=excluded.updated_at",
                (sid, prompt, time.time()),
            )
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[session_store] upsert_session failed: {exc}", flush=True)
        return False


def backup_metadata(data_root: str) -> Optional[str]:
    """把所有会话的 ``model/versions/*/meta.json`` 打包到 ``_backup/``。

    迁移（或重建）前调用。没有可备份的内容时返回 None。
    """
    entries = []
    for entry in sorted(os.listdir(data_root)):
        versions_dir = os.path.join(data_root, entry, "model", "versions")
        if not os.path.isdir(versions_dir):
            continue
        for vid in sorted(os.listdir(versions_dir)):
            meta = os.path.join(versions_dir, vid, "meta.json")
            if os.path.isfile(meta):
                entries.append((meta, f"{entry}/model/versions/{vid}/meta.json"))
    if not entries:
        return None
    backup_dir = os.path.join(data_root, "_backup")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = os.path.join(backup_dir, f"version-meta-{stamp}.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for source, arcname in entries:
            zf.write(source, arcname)
    return target


def migrate(data_root: str) -> Dict[str, Any]:
    """一次性把磁盘上的版本元数据灌进 DB；迁移前先备份。幂等。"""
    if not enabled():
        return {"enabled": False, "versions": 0}
    try:
        with _conn(data_root) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key='migrated_at'").fetchone()
        if row and row[0]:
            return {"enabled": True, "already": True, "migrated_at": row[0]}
    except Exception:  # noqa: BLE001 - 新库/坏库都继续走迁移
        pass
    backup = backup_metadata(data_root)
    count = 0
    sessions = 0
    for entry in sorted(os.listdir(data_root)):
        session_dir = os.path.join(data_root, entry)
        if not os.path.isdir(session_dir) or entry.startswith("_"):
            continue
        prompt = None
        prompt_file = os.path.join(session_dir, "prompt.txt")
        if os.path.isfile(prompt_file):
            try:
                prompt = open(prompt_file, encoding="utf-8", errors="ignore").read()[:4000]
            except OSError:
                prompt = None
        versions_dir = os.path.join(session_dir, "model", "versions")
        if not os.path.isdir(versions_dir):
            continue
        sessions += 1
        upsert_session(data_root, entry, prompt)
        for vid in sorted(os.listdir(versions_dir)):
            folder = os.path.join(versions_dir, vid)
            if not os.path.isdir(folder):
                continue
            meta_ok = False
            try:
                with open(os.path.join(folder, "meta.json"), encoding="utf-8-sig") as handle:
                    json.load(handle)
                meta_ok = True
            except (OSError, ValueError):
                meta_ok = False
            if not meta_ok:
                continue
            size = 0
            glb = os.path.join(folder, "mesh.glb")
            if os.path.isfile(glb):
                size = os.path.getsize(glb)
            if record_version(data_root, entry, {
                "id": vid,
                "created_at": _meta_created_at(os.path.join(folder, "meta.json")),
                "params": _meta_params(os.path.join(folder, "meta.json")),
                "size_bytes": size,
                "has_stl": os.path.isfile(os.path.join(folder, "mesh.stl")),
            }):
                count += 1
    try:
        with _conn(data_root) as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('migrated_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (time.strftime("%Y-%m-%d %H:%M:%S"),),
            )
    except Exception:  # noqa: BLE001
        pass
    return {"enabled": True, "versions": count, "sessions": sessions, "backup": backup}


def _meta_created_at(path: str) -> str:
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return str(json.load(handle).get("created_at") or "")
    except Exception:
        return ""


def _meta_params(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8-sig") as handle:
            value = json.load(handle).get("params") or {}
            return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def stats(data_root: str) -> Dict[str, Any]:
    try:
        with _conn(data_root) as conn:
            versions = conn.execute("SELECT COUNT(*) FROM model_versions").fetchone()[0]
            sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            migrated = conn.execute("SELECT value FROM meta WHERE key='migrated_at'").fetchone()
        return {"enabled": True, "versions": versions, "sessions": sessions,
                "migrated_at": migrated[0] if migrated else None}
    except Exception as exc:  # noqa: BLE001
        return {"enabled": False, "error": str(exc)}
