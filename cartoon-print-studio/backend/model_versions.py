"""3D 模型版本历史。

为什么要它：重新生成会把 `model/mesh.*` 直接覆盖掉，用户点一次「再来一版」，
上一版就没了 —— 而「哪个更好」往往要放在一起比。这里把每次生成前的成品归档，
可以列出来、也可以切回去。

设计约束：
- 只动会话目录内的文件，路径一律用 basename 校验，避免路径穿越；
- 归档失败**不能**影响生成（顶多丢历史，不能丢这次的结果）；
- 版本 id 用时间戳目录名，天然可排序。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from typing import Any, Dict, List, Optional

MESH_FORMATS = ("glb", "stl", "obj")
VERSIONS_DIRNAME = "versions"
MAX_VERSIONS = 20


def _db(session_dir: str):
    """(session_store 模块, data_root, sid)；DB 关闭或不可用时返回 None。

    DB 只是索引：任何异常都必须静默退化到纯文件实现（P3 之前的行为）。
    """
    try:
        import session_store
        if not session_store.enabled():
            return None
        data_root = os.path.dirname(os.path.normpath(session_dir))
        sid = os.path.basename(os.path.normpath(session_dir))
        return session_store, data_root, sid
    except Exception:
        return None


def _model_dir(session_dir: str) -> str:
    return os.path.join(session_dir, "model")


def _versions_dir(session_dir: str) -> str:
    return os.path.join(_model_dir(session_dir), VERSIONS_DIRNAME)


def _safe_version_id(version_id: str) -> Optional[str]:
    """只接受 v<数字> 这种 id，别的一律拒绝。"""
    text = (version_id or "").strip()
    if not text.startswith("v") or not text[1:].isdigit():
        return None
    return text


def archive_current(session_dir: str, params: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """把当前成品挪进 `model/versions/v<ts>/`，返回版本 id。

    没有成品时返回 None（第一次生成，没有历史可留）。
    """
    model_dir = _model_dir(session_dir)
    if not os.path.isfile(os.path.join(model_dir, "mesh.glb")):
        return None

    versions_dir = _versions_dir(session_dir)
    os.makedirs(versions_dir, exist_ok=True)

    version_id = f"v{int(time.time() * 1000)}"
    target = os.path.join(versions_dir, version_id)
    os.makedirs(target, exist_ok=True)

    for fmt in MESH_FORMATS:
        source = os.path.join(model_dir, f"mesh.{fmt}")
        if os.path.isfile(source):
            shutil.move(source, os.path.join(target, f"mesh.{fmt}"))

    for extra in ("_build.json", "model_pbr.glb", "model.glb"):
        source = os.path.join(model_dir, extra)
        if os.path.isfile(source):
            shutil.move(source, os.path.join(target, extra))

    meta = {
        "id": version_id,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "params": params or {},
    }
    with open(os.path.join(target, "meta.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=2)

    db = _db(session_dir)
    if db is not None:
        store, data_root, sid = db
        store.record_version(data_root, sid, {
            "id": version_id,
            "created_at": meta["created_at"],
            "params": meta["params"],
            "size_bytes": (os.path.getsize(os.path.join(target, "mesh.glb"))
                           if os.path.isfile(os.path.join(target, "mesh.glb")) else 0),
            "has_stl": os.path.isfile(os.path.join(target, "mesh.stl")),
        })
        store.upsert_session(data_root, sid)

    removed = _prune(versions_dir)
    if db is not None and removed:
        db[0].drop_versions(db[1], db[2], removed)
    return version_id


def _prune(versions_dir: str) -> List[str]:
    """只保留最近 MAX_VERSIONS 个版本，别让磁盘无限长。返回删掉的 id。"""
    removed: List[str] = []
    try:
        entries = sorted(
            (name for name in os.listdir(versions_dir) if _safe_version_id(name)),
            reverse=True,
        )
        for name in entries[MAX_VERSIONS:]:
            shutil.rmtree(os.path.join(versions_dir, name), ignore_errors=True)
            removed.append(name)
    except OSError:
        pass
    return removed


def list_versions(session_dir: str) -> List[Dict[str, Any]]:
    """按新到旧列出历史版本。"""
    versions_dir = _versions_dir(session_dir)
    if not os.path.isdir(versions_dir):
        return []

    # 双读：磁盘目录是准绳；DB 只用来补磁盘上缺的元数据（例如 meta.json 损坏）。
    db_rows: Dict[str, Dict[str, Any]] = {}
    db = _db(session_dir)
    if db is not None:
        for row in db[0].versions_for(db[1], db[2]):
            db_rows[row["id"]] = row

    items: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(versions_dir), reverse=True):
        if not _safe_version_id(name):
            continue
        folder = os.path.join(versions_dir, name)
        if not os.path.isdir(folder):
            continue
        meta: Dict[str, Any] = {}
        try:
            with open(os.path.join(folder, "meta.json"), encoding="utf-8-sig") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            meta = {}
        glb = os.path.join(folder, "mesh.glb")
        item = {
            "id": name,
            "created_at": meta.get("created_at") or "",
            "params": meta.get("params") or {},
            "size_bytes": os.path.getsize(glb) if os.path.isfile(glb) else 0,
            "has_stl": os.path.isfile(os.path.join(folder, "mesh.stl")),
        }
        row = db_rows.get(name)
        if row:
            if not item["created_at"]:
                item["created_at"] = row.get("created_at") or ""
            if not item["params"]:
                item["params"] = row.get("params") or {}
            if not item["size_bytes"]:
                item["size_bytes"] = row.get("size_bytes") or 0
        items.append(item)
    return items


def activate(session_dir: str, version_id: str) -> bool:
    """把某个历史版本切回当前；原来的当前版本也会被归档，不会丢。"""
    safe = _safe_version_id(version_id)
    if not safe:
        return False
    source = os.path.join(_versions_dir(session_dir), safe)
    if not os.path.isdir(source):
        return False

    # 先把当前成品归档，再把这个版本拷回 model/。
    archive_current(session_dir, {"switched_back_to": safe})

    model_dir = _model_dir(session_dir)
    os.makedirs(model_dir, exist_ok=True)
    restored = False
    for fmt in MESH_FORMATS:
        candidate = os.path.join(source, f"mesh.{fmt}")
        if os.path.isfile(candidate):
            shutil.copy2(candidate, os.path.join(model_dir, f"mesh.{fmt}"))
            restored = restored or fmt == "glb"
    for extra in ("_build.json", "model_pbr.glb", "model.glb"):
        candidate = os.path.join(source, extra)
        if os.path.isfile(candidate):
            shutil.copy2(candidate, os.path.join(model_dir, extra))
    return restored
