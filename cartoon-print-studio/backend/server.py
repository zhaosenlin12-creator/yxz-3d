"""FastAPI backend for Cartoon Print Studio (AI 思考模式)."""
import os, time, uuid, base64, traceback, threading, json, re, io
import shutil
from pathlib import Path
from urllib.parse import quote
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
# Resolve paths: env override (packaged mode) > sibling of backend/ (source mode)
import sys

_HERE_DIR = os.path.dirname(os.path.abspath(__file__))
if _HERE_DIR not in sys.path:
    sys.path.insert(0, _HERE_DIR)

from app_state import (  # noqa: E402
    DATA, EXT_MIME, FRONTEND, PROJECT_STORE, ROOT, SCENE_STORE, SESSION_ID_RE,
    _PRESET_NAMES, _PRESET_ROOT, _PRESET_UP_AXIS,
    _resolve_data_dir, session_dir,
)





_BACKEND = os.path.join(ROOT, "backend")
import sys
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
import provider_health
import keys_store
import provider_catalog
import provider_config
import yxz_sheet


# The 3D engine chain runs several engines one after another.  Only the
# first one may clear the progress log: an engine that comes after a
# failure has to keep the events of the engine before it, otherwise the
# progress bar the visitor is watching jumps back to zero mid-build.





# ---- crash forensics -------------------------------------------------
# The backend used to vanish with exit code 1 and nobody could tell why:
# the supervisor reopens the stderr file on every restart, which truncates
# the previous run's log and throws the traceback away.  Everything fatal
# is therefore also appended to a file that is never truncated.
import faulthandler
import atexit

_CRASH_DIR = os.path.join(DATA, "logs")
try:
    os.makedirs(_CRASH_DIR, exist_ok=True)
except Exception:
    _CRASH_DIR = DATA
_CRASH_FILE = os.path.join(_CRASH_DIR, "backend-crash.log")


def _crash_log(message: str) -> None:
    """Append a crash breadcrumb; never raise from here."""
    try:
        with open(_CRASH_FILE, "a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
            fh.flush()
    except Exception:
        pass


try:
    faulthandler.enable(file=open(_CRASH_FILE, "a", encoding="utf-8"), all_threads=True)
except Exception:
    pass


def _fatal_excepthook(exc_type, exc_value, exc_tb):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return
    _crash_log("=== uncaught exception ===\n" + "".join(
        traceback.format_exception(exc_type, exc_value, exc_tb)))
    sys.__excepthook__(exc_type, exc_value, exc_tb)


sys.excepthook = _fatal_excepthook


def _fatal_threadhook(args):
    if args.exc_type is SystemExit:
        return
    _crash_log("=== uncaught exception in thread %s ===\n" % args.thread.name + "".join(
        traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))


threading.excepthook = _fatal_threadhook


def _log_normal_exit():
    _crash_log("=== backend exiting %s ===" % time.strftime("%Y-%m-%d %H:%M:%S"))


atexit.register(_log_normal_exit)

import sd_client, triposr_runner, bambu, llm_client, api_image, hunyuan_runner, mesh_postprocess, tripo_api, scene_jobs
import local_preview
from upload_utils import save_uploaded_file as _save_uploaded_file
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

# Cloud image calls can hang for a minute when a key is out of quota.  The chat
# card must appear promptly, so we give the cloud chain a short budget and fall
# back to the local concept board instead of letting the turn time out.
#
# 这个池子限制的是「同时有多少个会话在出图」。原来是 2，而单次出图内部已经
# 4 张并发，所以池子成了单机工作台的瓶颈：第二个设计要排队等第一个跑完。
# 单机场景（一个人用）没必要排队，默认放到 4，可用 BLUEAI_PREVIEW_WORKERS 调。
import mesh_isolation
import model_versions
import software_integrations
import progress
import project_store
import laser_card
import edge_tts_api
import asr_api
app = FastAPI(title="Cartoon Print Studio API")


@app.middleware("http")
async def _require_api_token(request, call_next):
    """本地 API 一次性 token 鉴权（P3 加固）。

    Electron 壳每次启动生成随机 token，经环境变量 YXZ_API_TOKEN 传给后端，
    并通过 webRequest.onBeforeSendHeaders 给渲染进程的每个请求加上
    X-YXZ-Token（fetch / EventSource / <img> 都走这条路）。
    - 未设置 YXZ_API_TOKEN（源码模式 / 测试 / 手工启动）：不启用，保持兼容；
    - 设置了：/api/* 必须带正确的 X-YXZ-Token；OPTIONS 预检交给 CORS 处理。
    """
    token = (os.environ.get("YXZ_API_TOKEN") or "").strip()
    if token and request.url.path.startswith("/api/") and request.method != "OPTIONS":
        import secrets
        supplied = request.headers.get("x-yxz-token") or ""
        if not secrets.compare_digest(supplied, token):
            return JSONResponse({"detail": "unauthorized: missing or invalid API token"}, status_code=401)
    return await call_next(request)
# 本机网页（file:// 之外的 http 页面）只能来自自己的 127.0.0.1/localhost。
# 以前 allow_origins=["*"]：同一台机器上任何网页都能读本后端响应（出图、会话列表、
# 打开本地软件）。Electron 页面是同源加载（http://127.0.0.1:<port>/），跨源访问
# 只剩开发时 Vite dev server（localhost:<port>）这一种，收窄到本地来源即可。
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"^http://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
)


# The one-time Y-up -> Z-up migration in /api/demo only ever applied to the
# old local Hunyuan demos. Fresh high-resolution exports are far bigger and
# need no migration, so cap the size we are willing to re-export.












































# --- Thinking routes moved to routers/thinking.py (P2) ------------------------
from routers.thinking import router as _thinking_router

app.include_router(_thinking_router)


























# --- System route moved to routers/system.py (P2) ----------------------------
from routers.system import router as _system_router

app.include_router(_system_router)


# --- Voice routes moved to routers/voice.py (P2) -----------------------------
from routers.voice import router as _voice_router

app.include_router(_voice_router)



# --- Provider routes moved to routers/providers.py (P2) ----------------------
# 路径与行为保持不变；见 backend/routers/providers.py。
from routers.providers import router as _providers_router

app.include_router(_providers_router)


# --- Remaining routes moved to routers/misc.py (P2) ---------------------------
from routers.misc import router as _misc_router  # noqa: E402
from routers.misc import (  # noqa: F401,E402
    DEMO_UPGRADE_MAX_BYTES, PrintReq, SoftwareOpenReq, _detect_vram_mb, _engine_note, demo_model, engines, health, list_preset_models, serve_preset_file, software_open, to_print,
)

app.include_router(_misc_router)




# --- Data/upload routes moved to routers/data.py (P2) --------------------------
from routers.data import router as _data_router  # noqa: E402
from routers.data import (  # noqa: F401,E402
    SessionForkReq, _inspect_image_file, _normalise_image_file, _safe_session_path, _validate_edited_mesh, fork_session, save_edited_model, serve_data, upload_image, upload_project_media,
)

app.include_router(_data_router)




# --- 3D routes moved to routers/three_d.py (P2) -------------------------------
from routers.three_d import router as _three_d_router  # noqa: E402
from routers.three_d import (  # noqa: F401,E402
    ENGINE_RETRY_WAIT_S, SOURCE_NAME_RE, ThreeDBuildReq, ThreeDCartoonReq, ThreeDHYCloudReq, ThreeDHYReq, ThreeDMultiReq, ThreeDReq, ThreeDTripoReq, ThreeDV2Req, _BALANCE_CACHE, _BALANCE_PROBE, _BALANCE_PROBE_LOCK, _BALANCE_TTL, _BUILD_ENGINES, _PROGRESS_RESET, _cached_tripo_balance, _engine_failure_kind, _is_sheet_crop, _new_progress, _progress_should_reset, _record_model_source, _refresh_balance_background, _run_build_engine, _single_subject_png, _view_prompts, _wait_for_tripo_balance, resolve_source_png, store_edited_preview, to_3d, to_3d_build, to_3d_cartoon, to_3d_hy, to_3d_hycloud, to_3d_multi, to_3d_tripo, to_3d_v2,
)

app.include_router(_three_d_router)




# --- Preview routes moved to routers/previews.py (P2) -------------------------
from routers.previews import router as _previews_router  # noqa: E402
from routers.previews import (  # noqa: F401,E402
    FromImageReq, PreviewsFromImageReq, PreviewsReq, PreviewsV2Req, RefineReq, _PREVIEW_POOL, _PREVIEW_WORKERS, _TINY_PNG_B64, _clean_english_prompt, _decode_data_url_image, _english_render_prompt, _placeholder_previews, _previews_v2_worker, _save_preview_early, _save_preview_items, previews, previews_from_image, previews_v2, refine_preview_endpoint, session_from_image,
)

app.include_router(_previews_router)




# --- Laser routes moved to routers/laser.py (P2) ------------------------------
from routers.laser import router as _laser_router

app.include_router(_laser_router)




# --- Project routes moved to routers/projects.py (P2) -------------------------
from routers.projects import router as _projects_router

app.include_router(_projects_router)




# --- Session artifact routes moved to routers/sessions.py (P2) ----------------
from routers.sessions import router as _sessions_router

app.include_router(_sessions_router)









# --- Progress routes moved to routers/progress_routes.py (P2) ----------------
from routers.progress_routes import router as _progress_router

app.include_router(_progress_router)






# A 1x1 light-grey PNG.  It is the very last resort of the very last
# resort: if even Pillow is broken there still has to be an image.










# ---------------------------------------------------------------------------
# AI 思考模式路由
# ---------------------------------------------------------------------------










# The 3D engines, best first.  "provider" is the name the shared circuit
# breaker knows the engine by: a provider that is known to be down is
# skipped straight away instead of costing the visitor a timeout.

# A cloud engine that fails on the network is worth one more try: a DNS
# answer that did not come back usually clears within seconds, and a retry
# keeps the visitor on the good engine instead of dropping them to the
# relief model.









# --- Bambu routes moved to routers/bambu.py (P2) ------------------------------
from routers.bambu import router as _bambu_router

app.include_router(_bambu_router)


















# --- Software discovery routes moved to routers/software.py (P2) --------------
from routers.software import router as _software_router

app.include_router(_software_router)

















































# --- Scene routes moved to routers/scenes.py (P2) -----------------------------
from routers.scenes import router as _scenes_router

app.include_router(_scenes_router)

























@app.on_event("startup")
def _startup():
    # Mirror the packaged laser-card back templates into the runtime data dir
    # so a fresh clone can cut a card right away.
    try:
        laser_card.ensure_templates(DATA)
    except Exception:
        traceback.print_exc()

    # P3：把已有的版本元数据灌进 SQLite 索引（幂等；迁移前自动打包备份）。
    # DB 只是索引：失败不影响服务启动，读路径会自动回退到纯文件。
    try:
        import session_store
        print("[startup] session db:", session_store.migrate(DATA), flush=True)
    except Exception:
        traceback.print_exc()

    # P3：把明文 keys.txt 里已有的 key 迁进 DPAPI 加密库（幂等；可用 YXZ_KEYS_ENCRYPT=0 关闭）
    try:
        print("[startup] keys encryption:", keys_store.encrypt_existing_plaintext(), flush=True)
    except Exception:
        traceback.print_exc()

    # The local speech recognition model is loaded in the background: it
    # takes a few seconds to read the weights off the disk, and doing that
    # while the first student is already talking makes the button feel
    # broken.
    # 桌面发布包默认跳过语音模型预热：首次启动要下载几百 MB，
    # 会把本地对话和预览的首屏拖慢；用户真点麦克风时再按需加载。
    if os.environ.get("BLUEAI_SKIP_ASR", "").lower() not in ("1", "true", "yes"):
        try:
            asr_api.warm_up()
        except Exception:
            traceback.print_exc()

    # The local diffusion stacks (SD 1.5, TripoSR, Hunyuan3D-2 mini) are
    # several GB of VRAM/RAM each and they are only fallback engines: the
    # default path is the cloud image + cloud 3D chain.  Preloading them on
    # every start made the app slow to boot and could starve the machine of
    # memory, so we only report what is installed and let each engine load
    # itself the first time a request actually needs it.
    def report_engines():
        try:
            if sd_client.is_available():
                print("[startup] SD 1.5 available (loads on first use)", flush=True)
            else:
                print("[startup] SD 1.5 unavailable - using cloud image chain "
                      "(local checkpoint or torch missing)", flush=True)
            if mesh_isolation.probe_local_mesh("triposr").get("available"):
                print("[startup] TripoSR available (loads on first use)", flush=True)
            else:
                print("[startup] TripoSR unavailable - using cloud/cartoon chain "
                      "(model weights or torch missing)", flush=True)
            hy_status = mesh_isolation.probe_local_mesh("hunyuan")
            if hy_status.get("available"):
                print("[startup] Hunyuan3D-2 mini available (loads on first use)", flush=True)
            else:
                # 打印真实原因（模型权重缺失 / 无 CUDA / torch 缺失），
                # 原来的 "torch missing" 文案会误导排查方向。
                print(f"[startup] Hunyuan3D-2 mini unavailable "
                      f"({hy_status.get('reason', 'unknown')}) "
                      f"- using Tripo3D/cartoon chain", flush=True)
            print(f"[startup] jojo-image key loaded: {bool(api_image.JOJO_KEY)}", flush=True)
            print(f"[startup] AIXJ image keys: {len(api_image.AIXJ_IMAGE_KEYS)}", flush=True)
            print(f"[startup] LLM keys: {llm_client.key_counts()}", flush=True)
        except Exception:
            traceback.print_exc()
    threading.Thread(target=report_engines, daemon=True).start()

    # The registry/shortcut lookup behind "检测本机软件" costs about ten
    # seconds.  Doing it here means the first visitor who opens the 3D
    # preview gets an instant answer instead of watching a button that
    # looks like it is missing.
    threading.Thread(target=software_integrations.warm_discovery_cache, daemon=True).start()
# Frontend: serve the built SPA, with a history-mode fallback (see
# frontend_host.py for why StaticFiles alone is not enough).
import frontend_host
frontend_host.attach_frontend(app, FRONTEND)


def _pick_port() -> int:
    """Honour ``YXZ_PORT``; ``0`` means "give me any free port".

    The packaged app must not assume 8000 is free -- another copy of the app, a
    dev server or an unrelated tool may hold it.  With ``YXZ_PORT=0`` the OS
    assigns one, and the launcher reads it back from the ``YXZ_BACKEND_PORT``
    line printed below.
    """
    import socket

    raw = (os.environ.get("YXZ_PORT") or "8000").strip()
    try:
        requested = int(raw)
    except ValueError:
        requested = 8000
    if requested > 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", requested))
                return requested
            except OSError:
                print(f"[startup] 端口 {requested} 被占用，改用系统分配", flush=True)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


if __name__ == "__main__":
    import uvicorn

    _port = _pick_port()
    # The launcher parses this exact line; keep the format stable.
    print(f"YXZ_BACKEND_PORT={_port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=_port, log_level="info")

