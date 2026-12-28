"""共享应用状态（P2 从 server.py 抽出）：路径解析、数据目录、会话目录、store。

所有路由器从这里拿 DATA / session_dir / PROJECT_STORE / SCENE_STORE，而不是
import server（避免循环依赖，也让单测可以只 patch 这一个模块）。
"""
import os
import re
import sys

from fastapi import HTTPException

_ROOT = (
    os.environ.get("CARTOON_ROOT")
    or (os.path.dirname(os.environ["CARTOON_FRONTEND_DIR"]) if os.environ.get("CARTOON_FRONTEND_DIR") else None)
)
if not _ROOT:
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = _ROOT
FRONTEND = os.environ.get("CARTOON_FRONTEND_DIR") or os.path.join(ROOT, "frontend")


def _resolve_data_dir() -> str:
    """Where sessions, exports and settings live.

    The packaged app installs under ``%LOCALAPPDATA%\\Programs`` (or Program
    Files) and must keep its data *outside* the install directory, otherwise an
    overwrite-install deletes every project the students made.  The shell always
    passes ``CARTOON_DATA_DIR``; this fallback covers the case where it does not
    -- a Program Files install is read-only for a normal user, so writing there
    would fail at the first save.

    Source mode keeps the historical behaviour (``<project>/data``).
    """
    explicit = (os.environ.get("CARTOON_DATA_DIR") or "").strip()
    if explicit:
        return explicit

    preferred = os.path.join(ROOT, "data")
    try:
        os.makedirs(preferred, exist_ok=True)
        probe = os.path.join(preferred, ".write-test")
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        os.remove(probe)
        return preferred
    except OSError:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        fallback = os.path.join(base, "YXZ", "data")
        os.makedirs(fallback, exist_ok=True)
        print(f"[startup] {preferred} 不可写，数据目录改用 {fallback}", flush=True)
        return fallback


DATA = _resolve_data_dir()
os.makedirs(DATA, exist_ok=True)

EXT_MIME = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".obj": "text/plain",
    ".stl": "model/stl",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    # The laser cut file is an SVG: the laser software and the browser both
    # need it to be served as an image, not as an opaque download.
    ".svg": "image/svg+xml",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".ply": "application/octet-stream",
    ".splat": "application/octet-stream",
    ".sog": "application/octet-stream",
    ".spz": "application/octet-stream",
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}


SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def session_dir(sid: str) -> str:
    """Resolve a session folder inside the data directory.

    The id comes from the client, so it is validated before it is joined to
    the data root: a session id may never point outside ``data/``.
    """
    if not SESSION_ID_RE.fullmatch(sid or ""):
        raise HTTPException(400, "无效的会话 ID")
    p = os.path.join(DATA, sid)
    if os.path.commonpath([os.path.abspath(p), os.path.abspath(DATA)]) != os.path.abspath(DATA):
        raise HTTPException(400, "无效的会话 ID")
    os.makedirs(p, exist_ok=True)
    return p


_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import project_store  # noqa: E402
import scene_jobs  # noqa: E402

SCENE_STORE = scene_jobs.SceneJobStore(DATA)
PROJECT_STORE = project_store.ProjectStore(DATA)


_PRESET_ROOT = None
# The desktop shell passes YXZ_PRESETS_DIR (resources/presets).  In a frozen
# build `__file__` points inside _internal/, so the two candidates below never
# resolve -- without this the packaged app silently offers zero preset models.
_preset_env = (os.environ.get("YXZ_PRESETS_DIR") or "").strip()
if _preset_env:
    _env_root = os.path.join(_preset_env, "models")
    if os.path.isdir(_env_root):
        _PRESET_ROOT = _env_root
if _PRESET_ROOT is None:
    for _candidate in (
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets", "models"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "presets", "models"),
    ):
        if os.path.isdir(_candidate):
            _PRESET_ROOT = _candidate
            break
if _PRESET_ROOT is None:
    _PRESET_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets", "models")
_PRESET_NAMES = {
    "pose_wave": ("招手打招呼", "白色宇航服宜小智 · 右手挥动打招呼 · 可 3D 打印摆件"),
    "pose_hip": ("双手叉腰", "白色宇航服宜小智 · 双手叉腰自信站姿 · 可 3D 打印摆件"),
    "pose_salute": ("举手敬礼", "白色宇航服宜小智 · 举手敬礼精神站姿 · 可 3D 打印摆件"),
    "pose_wave_hy": ("招手·混元3D", "宜小智招手打招呼 · 混元3D 云端生成 · 可 3D 打印摆件"),
}

# Which axis of the file is the height. The Tripo presets were printed with
# the Z axis scaled to 100 mm, the raw Hunyuan model kept its own Y-up
# orientation.
_PRESET_UP_AXIS = {
    "pose_wave": "z",
    "pose_hip": "z",
    "pose_salute": "z",
    "pose_wave_hy": "y",
}


#: 相对路径（如 presets/models/...）解析用的项目根：
#: backend/ 的上一级（cartoon-print-studio）与再上一级（pingdou-workstation-final）。
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOTS = (
    os.path.dirname(_BACKEND_DIR),
    os.path.dirname(os.path.dirname(_BACKEND_DIR)),
)


#: 可选资源包（本地语音识别模型）的安装位置：<DATA 的上一级>/voice-pack。
#: 与 main.js 里的 voicePackAsrDir 对应；之前打包版把 141 MB whisper 模型
#: 塞进安装包本体，现在改成菜单「安装语音包…」导入 zip。
VOICE_PACK_DIR = os.path.join(os.path.dirname(os.path.abspath(DATA)), "voice-pack")
