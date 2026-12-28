"""其余系统路由：/api/health、/api/demo、/api/engines、/api/print、
/api/software/open、/api/presets/*。

P2 从 server.py 拆出（依赖闭包自动提取）。server.py 现在只做应用装配。
"""
import json
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import api_image
import bambu
import llm_client
import mesh_isolation
import mesh_postprocess
import provider_health
import software_integrations
import tripo_api
from app_state import (  # noqa: E402
    PROJECT_ROOTS,
    DATA, EXT_MIME, session_dir,
    _PRESET_NAMES,
    _PRESET_ROOT,
    _PRESET_UP_AXIS,
)
from routers.three_d import (
    _BALANCE_CACHE,
    _BALANCE_PROBE,
    _BALANCE_TTL,
    _refresh_balance_background,
)

router = APIRouter()


DEMO_UPGRADE_MAX_BYTES = 16 * 1024 * 1024


class PrintReq(BaseModel):
    session_id: str
    seed: Optional[int] = None   # when picking a candidate from /api/3d_multi


def _session_db_stats():
    try:
        import session_store
        return session_store.stats(DATA)
    except Exception:
        return {"enabled": False}


@router.get("/api/health")
def health():
    tripo_info = tripo_api.health()
    bal = _BALANCE_CACHE["value"]
    if bal is None or (time.time() - _BALANCE_CACHE["ts"]) > _BALANCE_TTL:
        _refresh_balance_background()
    return {"ok": True, "ts": time.time(),
            "jojo_key_loaded": api_image.JOJO_KEY != "",
            "jojo_total_keys": len(api_image.JOJO_KEYS),
            "jojo_dead_keys": len(api_image._JOJO_DEAD_KEYS),
            "jojo_alive_keys": max(0, len(api_image.JOJO_KEYS) - len(api_image._JOJO_DEAD_KEYS)),
            "llm_keys": sum(llm_client.key_counts().values()),
            "llm_detail": llm_client.key_counts(),
            "aixj_image_keys": len(api_image.AIXJ_IMAGE_KEYS),
            "minimax_image_keys": len(api_image.MINIMAX_IMAGE_KEYS),
            # A key whose plan ran out is taken out of the rotation for an
            # hour, so the visitor is not billed for a doomed call every
            # time a picture is requested.
            "minimax_dead_keys": len(api_image._MINIMAX_DEAD_KEYS),
            "minimax_alive_keys": max(
                0, len(api_image.MINIMAX_IMAGE_KEYS) - len(api_image._MINIMAX_DEAD_KEYS)),
            # Which MiniMax model the backup image route runs on
            # (MiniMax-H3-Image, with the older image-01 line behind it).
            "minimax_image_model": api_image.MINIMAX_H3_MODEL,
            # 免费通道用的模型（image-1）；失败会回落 AIXJ_IMAGE_FALLBACK_MODEL。
            "aixj_image_model": api_image.AIXJ_IMAGE_MODEL,
            # 映刻通道（¥0.05/张）的 key 数量与模型
            "yingke_image_keys": len(api_image.YINGKE_IMAGE_KEYS),
            "yingke_image_model": api_image.YINGKE_IMAGE_MODEL,
            "prefer_chain": (api_image.health() or {}).get("chain", "?"),
            "tripo3d_key_loaded": tripo_info.get("key_loaded", False),
            "tripo3d_balance": (bal or {}).get("balance"),
            "tripo3d_ok": (bal or {}).get("ok", False),
            # True while the first probe is still running: the UI shows
            # "checking" instead of wrongly reporting the provider as down.
            "tripo3d_checking": bool(_BALANCE_PROBE["running"]),
            # Which providers are currently usable.  This is the first
            # thing to look at when a build goes wrong: a provider in the
            # "open" state is the reason the visitor waited.
            "providers": provider_health.snapshot(),
            # P3：SQLite 会话/版本索引的状态（enabled / versions / sessions / migrated_at）
            "session_db": _session_db_stats()}


@router.get("/api/demo")
def demo_model():
    """Return a bundled local model for the zero-wait first experience.

    The demo is discovered from the local data directory so packaged installs
    do not need to hard-code a session id. It never calls an external provider.
    """
    candidates = []
    bundled_demo = os.path.join(DATA, "demo")
    if os.path.isfile(os.path.join(bundled_demo, "model", "mesh.glb")):
        bundled_prompt = "一个蓝色卡通小英雄，橙色披风，圆润可爱"
        try:
            with open(os.path.join(bundled_demo, "demo.json"), "r", encoding="utf-8-sig") as handle:
                bundled_prompt = json.load(handle).get("prompt") or bundled_prompt
        except (OSError, ValueError, AttributeError):
            pass
        candidates.append({
            "session_id": "demo",
            "model_url": "/api/data/demo/model/mesh.glb",
            "preview_url": "/api/data/demo/previews/img_0.png"
            if os.path.isfile(os.path.join(bundled_demo, "previews", "img_0.png")) else None,
            "prompt": bundled_prompt,
            "updated_at": 1e100,
            "bundled": True,
        })
    try:
        for sid in os.listdir(DATA):
            # Scratch directories (leading "_") hold throw-away verification
            # files, never user work. Offering one as "the demo model" is
            # both wrong and, for the big test meshes, extremely slow.
            if sid.startswith("_"):
                continue
            model_path = os.path.join(DATA, sid, "model", "mesh.glb")
            if not os.path.isfile(model_path):
                continue
            preview_dir = os.path.join(DATA, sid, "previews")
            previews = sorted(
                name for name in os.listdir(preview_dir)
                if name.lower().endswith((".png", ".jpg", ".jpeg"))
            ) if os.path.isdir(preview_dir) else []
            candidates.append({
                "session_id": sid,
                "model_url": f"/api/data/{sid}/model/mesh.glb",
                "preview_url": f"/api/data/{sid}/previews/{previews[0]}" if previews else None,
                "prompt": "一个蓝色卡通小英雄，橙色披风，圆润可爱",
                "updated_at": os.path.getmtime(model_path),
            })
    except OSError as exc:
        raise HTTPException(500, f"demo discovery failed: {exc}")
    if not candidates:
        raise HTTPException(404, "no local demo model")
    candidates.sort(key=lambda item: item["updated_at"], reverse=True)
    result = candidates[0]
    # Older local Hunyuan demos were stored Y-up while the print base was
    # generated Z-up. Upgrade once so the browser no longer shows that base
    # as a tall board behind the character, and keep the STL/OBJ in sync.
    if result.pop("bundled", False):
        result.pop("updated_at", None)
        return result
    model_path = os.path.join(DATA, result["session_id"], "model", "mesh.glb")
    marker_path = os.path.join(os.path.dirname(model_path), "demo_ready.json")
    try:
        # Re-exporting a 500k-triangle mesh takes seconds. Remember that the
        # upgrade already ran so the "try a model now" button stays instant.
        signature = {"size": os.path.getsize(model_path), "mtime": os.path.getmtime(model_path)}
        already_prepared = False
        if os.path.isfile(marker_path):
            try:
                with open(marker_path, "r", encoding="utf-8") as handle:
                    already_prepared = json.load(handle) == signature
            except Exception:
                already_prepared = False
        # The Y-up migration exists for the old local Hunyuan demos (a few MB).
        # A fresh high-resolution export is tens of megabytes and needs no
        # migration: the web viewer already auto-detects the up axis. Running
        # trimesh over such a mesh turned this endpoint into a 30s+ hang, so
        # oversized models are served as-is.
        upgrade_allowed = signature["size"] <= DEMO_UPGRADE_MAX_BYTES
        if not already_prepared and upgrade_allowed:
            # 升级（trimesh 读模型 + 重新导出）对大模型要几十秒，不能卡在请求里。
            # 本次先把现有文件原样返回（web 查看器能自己识别 up 轴），升级在后台做。
            import threading

            def _upgrade_demo_asset(path_for_upgrade=model_path, marker=marker_path):
                try:
                    import trimesh
                    legacy_mesh = trimesh.load(path_for_upgrade, force="mesh")
                    if mesh_postprocess.has_legacy_y_up_base(legacy_mesh):
                        cleaned = mesh_postprocess.upgrade_legacy_y_up_mesh(legacy_mesh)
                        model_dir = os.path.dirname(path_for_upgrade)
                        mesh_postprocess.export_view_glb(cleaned, path_for_upgrade)
                        cleaned.export(os.path.join(model_dir, "mesh.obj"))
                        cleaned.export(os.path.join(model_dir, "mesh.stl"))
                    elif mesh_postprocess.component_count(legacy_mesh) > 1:
                        # Keep old bundled demos compatible with the explode-view UI.
                        mesh_postprocess.export_view_glb(legacy_mesh, path_for_upgrade)
                    sig = {"size": os.path.getsize(path_for_upgrade), "mtime": os.path.getmtime(path_for_upgrade)}
                    try:
                        with open(marker, "w", encoding="utf-8") as handle:
                            json.dump(sig, handle)
                    except OSError:
                        pass
                except Exception as exc:  # noqa: BLE001
                    print(f"[demo] orientation upgrade skipped: {exc}", flush=True)

            threading.Thread(target=_upgrade_demo_asset, name="demo-upgrade", daemon=True).start()
    except Exception as exc:
        print(f"[demo] orientation upgrade skipped: {exc}", flush=True)
    result.pop("updated_at", None)
    return result


@router.get("/api/engines")
def engines():
    """Report local/cloud model availability so the UI can choose safely."""
    try:
        import torch
        cuda = bool(torch.cuda.is_available())
        gpu = torch.cuda.get_device_name(0) if cuda else None
    except Exception:
        cuda, gpu = False, None
    vram_mb = _detect_vram_mb()
    # The probe runs in a child process: importing torch and touching CUDA
    # here would hold a GPU context in the API server and take memory away
    # from the worker that actually builds the mesh.
    hunyuan_status = mesh_isolation.probe_local_mesh("hunyuan", log_dir=os.path.join(DATA, "logs"))
    return {
        "cuda": cuda,
        "gpu": gpu,
        "vramMb": vram_mb,
        "engines": [
            {
                "id": "hunyuan",
                "available": bool(hunyuan_status.get("available")),
                "ready": bool(hunyuan_status.get("ready")),
                "local": True,
                "label": "Hunyuan3D-2 mini",
                "quality": "高",
                "cost": "本地免费",
                "note": "首次加载较慢，后续复用模型" if hunyuan_status.get("available") else hunyuan_status.get("reason", "当前不可用"),
            },
            {
                "id": "multi",
                "available": bool(
                    mesh_isolation.probe_local_mesh("triposr", log_dir=os.path.join(DATA, "logs"))
                    .get("available")
                ),
                "local": True,
                "label": "TripoSR 多视角",
                "quality": "中高",
                "cost": "本地免费",
                "note": "适合快速试错，卡通形状稳定性一般",
            },
            {
                "id": "cartoon",
                "available": True,
                "local": True,
                "label": "卡通浮雕",
                "quality": "打印稳定",
                "cost": "本地免费",
                "note": "最快的离线兜底路径",
            },
            {
                # Stable Fast 3D reconstructs a whole object in about a
                # second, but it only fits on a card with enough memory.
                "id": "sf3d",
                "available": False,
                "local": True,
                "label": "Stable Fast 3D",
                "quality": "很高（带贴图）",
                "cost": "本地免费",
                "requiresVramMb": 10_000,
                "note": _engine_note(
                    "Stable Fast 3D",
                    vram_mb,
                    10_000,
                    "权重未安装，或显存不足 10 GB",
                ),
            },
            {
                # Hunyuan3D-2.1 is the high-resolution sibling of the mini
                # model that already runs here.
                "id": "hunyuan21",
                "available": False,
                "local": True,
                "label": "Hunyuan3D-2.1",
                "quality": "最高（高模）",
                "cost": "本地免费",
                "requiresVramMb": 12_000,
                "note": _engine_note(
                    "Hunyuan3D-2.1",
                    vram_mb,
                    12_000,
                    "权重未安装，或显存不足 12 GB",
                ),
            },
            {
                "id": "tripo3d",
                "available": bool(tripo_api.health().get("key_loaded")),
                "local": False,
                "label": "Tripo",
                "quality": "高（PBR）",
                "cost": "按额度",
                "note": "云端贴图质量最好",
            },
        ],
    }


def _detect_vram_mb() -> Optional[int]:
    """Total VRAM of the first NVIDIA card, in megabytes.

    ``nvidia-smi`` is queried directly so the number is available even when
    the Python environment has no torch: the VRAM decides whether the
    high-end engines can run at all.
    """
    try:
        import subprocess
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return None
        first = result.stdout.strip().splitlines()[0].strip()
        return int(first) if first.isdigit() else None
    except Exception:
        return None


def _engine_note(label: str, vram_mb: Optional[int], required_mb: int, fallback: str) -> str:
    """Explain honestly why a high-end engine is (not) available here."""
    if vram_mb is None:
        return f"未检测到 NVIDIA 显卡，{label} 无法运行"
    if vram_mb < required_mb:
        return f"当前显卡显存 {vram_mb // 1024} GB，{label} 需要 {required_mb // 1024} GB 以上"
    return f"显存满足（{vram_mb // 1024} GB），但权重尚未安装"


@router.post("/api/print")
def to_print(req: PrintReq):
    sd = session_dir(req.session_id)
    candidates_dir = os.path.join(sd, "models_multi")
    if req.seed is not None:
        stl = os.path.join(candidates_dir, f"seed_{req.seed}", "mesh.stl")
    else:
        stl = os.path.join(sd, "model", "mesh.stl")
    if not os.path.isfile(stl):
        # back-compat fallback
        legacy = os.path.join(sd, "model", "mesh.stl")
        if os.path.isfile(legacy):
            stl = legacy
        else:
            raise HTTPException(404, f"no mesh at {stl}")
    return bambu.open_in_bambu(stl)


class SoftwareOpenReq(BaseModel):
    relief: bool = False
    software_id: str
    session_id: str = ""
    fmt: str = "stl"
    image_index: int = 0
    # An explicit file inside the project (a preset model, for example).
    # It is validated against the allowed roots before anything is opened.
    path: str = ""


@router.post("/api/software/open")
def software_open(req: SoftwareOpenReq):
    """Open an existing 宜小智 export in an installed tool.

    This endpoint deliberately does not invoke a print/cut command.  It only
    hands the file to the selected desktop application for the user to inspect
    and confirm there.
    """
    fmt = (req.fmt or "stl").lower().lstrip(".")
    if fmt not in {"stl", "obj", "glb", "png", "svg"}:
        raise HTTPException(400, "当前只支持 STL、OBJ、GLB、PNG 或 SVG 导入")
    sid = (req.session_id or "").strip()
    explicit_path = (req.path or "").strip()
    if explicit_path:
        # A preset model or another file that already lives in the project.
        # Only files under the project's own roots may be opened.  A
        # relative path is resolved against the project folder so the
        # browser never has to know where the project sits on disk.
        raw_path = os.path.expandvars(os.path.expanduser(explicit_path))
        if not os.path.isabs(raw_path):
            # The presets live next to cartoon-print-studio while the
            # session data lives inside it, so both folders are tried.
            project_roots = list(PROJECT_ROOTS)
            candidates = [
                os.path.join(root, raw_path.replace("/", os.sep))
                for root in project_roots
            ]
            raw_path = next((c for c in candidates if os.path.isfile(c)), candidates[0])
        candidate = os.path.abspath(raw_path)
        allowed_roots = [os.path.abspath(DATA)]
        if _PRESET_ROOT:
            allowed_roots.append(os.path.abspath(_PRESET_ROOT))
        if not any(os.path.commonpath([candidate, root]) == root for root in allowed_roots):
            raise HTTPException(400, "文件不在宜小智项目目录内")
        if not os.path.isfile(candidate):
            raise HTTPException(404, "文件不存在")
    elif not sid or any(part in sid for part in ("..", "\\", "/")):
        raise HTTPException(400, "无效的模型会话")
    elif fmt in {"png", "svg"}:
        # Laser card sessions store their cut files under data/laser/<sid>/.
        laser_file = os.path.join(DATA, "laser", sid, "card.svg" if fmt == "svg" else "card.png")
        if os.path.isfile(laser_file):
            candidate = os.path.abspath(laser_file)
        else:
            safe_index = max(0, min(9, int(req.image_index)))
            preview_root = session_dir(sid)
            if fmt == "svg":
                original = os.path.join(preview_root, "previews", f"img_{safe_index}.svg")
                candidate = os.path.abspath(original)
            else:
                edited = os.path.join(preview_root, "previews", "custom_edit.png")
                original = os.path.join(preview_root, "previews", f"img_{safe_index}.png")
                candidate = os.path.abspath(edited if os.path.isfile(edited) else original)
    elif not explicit_path:
        candidate = os.path.abspath(os.path.join(session_dir(sid), "model_relief" if req.relief else "model", f"mesh.{fmt}"))
    if not explicit_path:
        data_root = os.path.abspath(DATA)
        if os.path.commonpath([candidate, data_root]) != data_root:
            raise HTTPException(400, "模型路径不在宜小智数据目录内")
    try:
        tool = next((item for item in software_integrations.detect_software() if item["id"] == req.software_id), None)
        if not tool or not tool.get("available") or not tool.get("path"):
            if tool and tool.get("overrideMissing"):
                raise FileNotFoundError(
                    f"{tool['name']} 的自定义路径已失效，请在交付面板里修正路径或恢复自动检测"
                )
            raise FileNotFoundError("所选软件未检测到，请在交付面板里确认安装路径")
        result = software_integrations.open_export(tool["path"], candidate, tool["id"])
        return {"message": result.get("message", f"已在 {tool['name']} 中打开"), "tool": tool, **result}
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc


@router.get("/api/presets/models")
def list_preset_models():
    if not os.path.isdir(_PRESET_ROOT):
        return {"items": []}
    items = []
    for name in sorted(os.listdir(_PRESET_ROOT)):
        d = os.path.join(_PRESET_ROOT, name)
        if not os.path.isdir(d):
            continue
        glb = os.path.join(d, "model.glb")
        if not os.path.isfile(glb):
            continue
        stl = os.path.join(d, "model.stl")
        thumb = os.path.join(d, "thumb.png")
        label, desc = _PRESET_NAMES.get(name, (name, "宜小智 3D 预制模型"))
        items.append({
            "id": name,
            "name": label,
            "desc": desc,
            "thumbUrl": f"/api/presets/{name}/thumb.png" if os.path.isfile(thumb) else None,
            "glbUrl": f"/api/presets/{name}/model.glb",
            "stlUrl": f"/api/presets/{name}/model.stl" if os.path.isfile(stl) else None,
            "upAxis": _PRESET_UP_AXIS.get(name, "z"),
        })
    return {"items": items}


@router.get("/api/presets/{name}/{rest:path}")
def serve_preset_file(name: str, rest: str):
    base = os.path.realpath(_PRESET_ROOT)
    p = os.path.realpath(os.path.join(base, name, rest))
    if not p.startswith(base) or not os.path.isfile(p):
        raise HTTPException(404)
    ext = os.path.splitext(p)[1].lower()
    mt = EXT_MIME.get(ext, "application/octet-stream")
    return FileResponse(p, media_type=mt)
