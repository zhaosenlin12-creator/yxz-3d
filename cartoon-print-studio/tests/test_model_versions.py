"""模型版本历史：归档 / 列表 / 切回。"""

import json
import os
import sys
import tempfile

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

import model_versions  # noqa: E402


def _make_session(root, sid="s1", with_model=True):
    session = os.path.join(root, sid)
    model = os.path.join(session, "model")
    os.makedirs(model, exist_ok=True)
    if with_model:
        for fmt in ("glb", "stl", "obj"):
            with open(os.path.join(model, f"mesh.{fmt}"), "wb") as handle:
                handle.write(b"glTF" if fmt == "glb" else b"solid")
        with open(os.path.join(model, "_build.json"), "w", encoding="utf-8") as handle:
            json.dump({"image_index": 1}, handle)
    return session


def test_first_build_has_nothing_to_archive():
    with tempfile.TemporaryDirectory() as root:
        session = _make_session(root, with_model=False)
        assert model_versions.archive_current(session, {}) is None
        assert model_versions.list_versions(session) == []


def test_archive_moves_files_and_records_params():
    with tempfile.TemporaryDirectory() as root:
        session = _make_session(root)
        version_id = model_versions.archive_current(session, {"face_limit": 20000})

        assert version_id and version_id.startswith("v")
        assert not os.path.isfile(os.path.join(session, "model", "mesh.glb")), "归档后当前应清空"

        versions = model_versions.list_versions(session)
        assert len(versions) == 1
        assert versions[0]["id"] == version_id
        assert versions[0]["params"]["face_limit"] == 20000
        assert versions[0]["size_bytes"] > 0
        assert versions[0]["has_stl"] is True


def test_activate_restores_and_archives_the_current_one():
    with tempfile.TemporaryDirectory() as root:
        session = _make_session(root)
        first = model_versions.archive_current(session, {"round": 1})

        # 第二代成品
        model = os.path.join(session, "model")
        with open(os.path.join(model, "mesh.glb"), "wb") as handle:
            handle.write(b"glTF-second")

        assert model_versions.activate(session, first) is True

        with open(os.path.join(model, "mesh.glb"), "rb") as handle:
            assert handle.read() == b"glTF", "切回后当前模型应是第一版"

        versions = model_versions.list_versions(session)
        assert len(versions) == 2, "被换下来的第二版也要留档"


def test_rejects_path_traversal_version_ids():
    with tempfile.TemporaryDirectory() as root:
        session = _make_session(root)
        assert model_versions.activate(session, "../../etc") is False
        assert model_versions.activate(session, "v1/../../x") is False


def test_keeps_only_recent_versions(monkeypatch):
    monkeypatch.setattr(model_versions, "MAX_VERSIONS", 3)
    with tempfile.TemporaryDirectory() as root:
        session = _make_session(root)
        for index in range(6):
            model = os.path.join(session, "model")
            with open(os.path.join(model, "mesh.glb"), "wb") as handle:
                handle.write(b"glTF")
            model_versions.archive_current(session, {"round": index})
            # 时间戳目录名要能区分，稍微等一下
            import time
            time.sleep(0.002)

        assert len(model_versions.list_versions(session)) <= 3
