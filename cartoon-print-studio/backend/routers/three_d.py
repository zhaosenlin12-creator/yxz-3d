"""3D 生成路由（/api/3d、3d_cartoon、3d_multi、3d_v2、3d_hy、3d_tripo、3d_hycloud、
3d_build）与服务端引擎链/私有 helper。

P2 从 server.py 拆出（依赖闭包自动提取）。
"""
import base64
import io
import json
import os
import re
import threading
import time
import traceback
import uuid
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

import api_image
import bambu
import hunyuan_runner
import llm_client
import local_preview
import mesh_isolation
import mesh_postprocess
import model_versions
import progress
import provider_health
import sd_client
import tripo_api
import triposr_runner
import yxz_sheet
from app_state import DATA, PROJECT_STORE, SCENE_STORE, SESSION_ID_RE, session_dir

router = APIRouter()


_PROGRESS_RESET = threading.local()


def _progress_should_reset() -> bool:
    """True when this engine may start a fresh progress log."""
    return bool(getattr(_PROGRESS_RESET, "reset", True))


def _new_progress(sid: str, phase: str, reset: bool = False):
    """Create a progress logger that honours the chain's reset rule."""
    return progress.Progress(sid, phase, reset=(reset and _progress_should_reset()))


SOURCE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


def resolve_source_png(session_id: str, image_index: int, source_png: Optional[str]) -> str:
    """Pick the picture a 3D engine has to work from.

    The visitor can edit the preview in the canvas before the build starts.
    That edit used to reach only the local relief engine, so the cloud
    engines silently rebuilt the *original* drawing -- the edit looked like
    it had been thrown away.  Every engine now reads the same source file.

    ``source_png`` is a file name inside the session's own preview folder,
    never a path: the client must not be able to point the builder at an
    arbitrary file on this machine.
    """
    sd = session_dir(session_id)
    previews = os.path.join(sd, "previews")
    if source_png:
        name = str(source_png).strip()
        if not SOURCE_NAME_RE.fullmatch(name):
            raise HTTPException(400, "无效的图片来源")
        candidate = os.path.join(previews, name)
        if os.path.commonpath([os.path.abspath(candidate), os.path.abspath(previews)]) != os.path.abspath(previews):
            raise HTTPException(400, "无效的图片来源")
        if not os.path.isfile(candidate):
            raise HTTPException(404, "preview not found")
        return candidate
    src = os.path.join(previews, f"img_{int(image_index)}.png")
    if not os.path.isfile(src):
        raise HTTPException(404, "preview not found")
    return _single_subject_png(src) or src


def _single_subject_png(src: str) -> Optional[str]:
    """Cut a pose sheet down to the single figure the visitor picked.

    The image providers sometimes answer "four views of this character"
    with a contact sheet: nine poses of the same figure in one picture.  A
    3D builder copies the whole grid, so the visitor gets a model of nine
    robots.  When the picture really is a sheet, the build works from the
    biggest figure in it instead -- that is the design they chose.

    The cropped copy is kept next to the original so the next build of the
    same design does not have to do the work again.
    """
    folder = os.path.dirname(src)
    stem = os.path.splitext(os.path.basename(src))[0]
    cropped = os.path.join(folder, f"subject_{stem}.png")
    try:
        if (os.path.isfile(cropped) and os.path.getsize(cropped) > 0
                and os.path.getmtime(cropped) >= os.path.getmtime(src)):
            return cropped
    except OSError:
        pass
    try:
        result = yxz_sheet.crop_to_subject(src, cropped)
    except Exception as exc:
        print(f"[3d_source] sheet check failed for {src}: {exc}", flush=True)
        return None
    if not result:
        return None
    print(f"[3d_source] {os.path.basename(src)} is a pose sheet, "
          f"building from the single figure instead", flush=True)
    return result


def _record_model_source(session_id: str, image_index: int, source_path: str) -> None:
    """Remember which picture the finished model was built from.

    The workbench opens straight from a chat, so it often finds a model
    from an earlier design.  Without this note the visitor would look at
    that model and think it belongs to the design they just picked.
    """
    try:
        model_dir = os.path.join(session_dir(session_id), "model")
        os.makedirs(model_dir, exist_ok=True)
        with open(os.path.join(model_dir, "_build.json"), "w", encoding="utf-8") as handle:
            json.dump({
                "image_index": int(image_index),
                "source": os.path.basename(source_path),
            }, handle)
    except Exception as exc:
        print(f"[3d_build] could not record the source picture: {exc}", flush=True)


def _is_sheet_crop(source_path: str) -> bool:
    """True when the build worked from the figure cut out of a pose sheet."""
    return os.path.basename(source_path).startswith("subject_")


def store_edited_preview(session_id: str, image_index: int, custom_image: Optional[str]) -> Optional[str]:
    """Save the visitor's edited preview and return its file name.

    The edited picture is kept next to the original one so the build has a
    stable file to read, and so a second edit replaces the first instead of
    piling up.
    """
    if not custom_image:
        return None
    if not str(custom_image).startswith("data:image/") or "," not in str(custom_image):
        raise HTTPException(400, "custom_image 必须是图片 data URL")
    _, encoded = str(custom_image).split(",", 1)
    if len(encoded) > 40 * 1024 * 1024:
        raise HTTPException(413, "custom_image 过大")
    try:
        import base64 as _b64
        blob = _b64.b64decode(encoded, validate=False)
    except Exception:
        raise HTTPException(400, "custom_image 不是有效的图片")
    if len(blob) < 32:
        raise HTTPException(400, "custom_image 不是有效的图片")
    sd = session_dir(session_id)
    previews = os.path.join(sd, "previews")
    os.makedirs(previews, exist_ok=True)
    name = f"edit_{int(image_index)}.png"
    with open(os.path.join(previews, name), "wb") as handle:
        handle.write(blob)
    return name


class ThreeDReq(BaseModel):
    session_id: str
    image_index: int = 0
    # File name of the picture to rebuild, inside the session's preview
    # folder.  Set when the visitor edited the preview in the canvas.
    source_png: Optional[str] = None


class ThreeDMultiReq(BaseModel):
    session_id: str
    image_index: int = 0
    seeds: List[int] = [42, 137, 2024]


_BALANCE_CACHE = {"value": None, "ts": 0.0}


_BALANCE_TTL = 60.0  # cache for 60s


_BALANCE_PROBE = {"running": False}


_BALANCE_PROBE_LOCK = threading.Lock()


def _refresh_balance_background() -> None:
    """Probe the Tripo balance off the request path.

    The UI polls /api/health on every page load. Waiting for an unreachable
    provider here would add seconds to every first paint, so the probe runs
    in the background and the cached answer is served immediately.
    """
    with _BALANCE_PROBE_LOCK:
        if _BALANCE_PROBE["running"]:
            return
        _BALANCE_PROBE["running"] = True

    def worker():
        try:
            bal = tripo_api.get_balance(timeout=4.0, retries=0)
        except Exception as exc:
            bal = {"ok": False, "error": str(exc)}
        finally:
            _BALANCE_CACHE["value"] = bal
            _BALANCE_CACHE["ts"] = time.time()
            with _BALANCE_PROBE_LOCK:
                _BALANCE_PROBE["running"] = False

    threading.Thread(target=worker, daemon=True).start()


def _cached_tripo_balance():
    """Return only a fresh cached balance and refresh stale data in background."""
    if time.time() - _BALANCE_CACHE["ts"] > _BALANCE_TTL:
        _refresh_balance_background()
        return None
    return _BALANCE_CACHE["value"]


def _wait_for_tripo_balance(seconds: float = 0.3) -> Optional[Dict[str, Any]]:
    """Give the background probe a short moment to answer.

    The balance only decides whether the model gets its colours.  It must
    never hold the request hostage: when the provider is slow the answer
    is "unknown", and an unknown balance asks for the textured model
    anyway (Tripo refuses the job itself when it cannot pay).
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = _BALANCE_CACHE["value"]
        if value is not None and (time.time() - _BALANCE_CACHE["ts"]) <= _BALANCE_TTL:
            return value
        time.sleep(0.02)
    return None


@router.post("/api/3d")
def to_3d(req: ThreeDReq):
    """Legacy entry point -- same engine chain as /api/3d_build.

    It used to drive the local TripoSR worker only, so on a machine
    without torch it answered "no usable engine" even though Tripo and
    Hunyuan were sitting there with working keys.  Now it walks the very
    same chain, so every caller gets the automatic switch-over.
    """
    result = to_3d_build(ThreeDBuildReq(
        session_id=req.session_id,
        image_index=req.image_index,
        source_png=req.source_png,
    ))
    out = dict(result)
    # Keep the old key names working for callers that still read them.
    out.setdefault("stl", result.get("stl_url"))
    out.setdefault("obj", result.get("obj_url"))
    out.setdefault("glb", result.get("model_url"))
    out["model_url"] = result.get("model_url")
    return out


class ThreeDCartoonReq(BaseModel):
    session_id: str
    image_index: int = 0
    # Optional data URL produced by the 宜小智 canvas editor.  When present,
    # the edited image becomes the exact source for the printable relief.
    custom_image: Optional[str] = None
    layers: int = 6
    layer_step_mm: float = 4.0
    base_mm: float = 3.0
    target_side: int = 512
    back_scale: float = 0.25
    back_thickness_mm: float = 3.0
    keychain_hole: bool = False
    keychain_diameter_mm: float = 5.0
    thickness_mm: float = 6.0
    max_depth_mm: float = 8.0
    smooth_sigma: float = 2.4
    dome_sigma: float = 4.5
    base_disk_mm: float = 2.5
    base_disk_scale: float = 1.05
    edge_falloff_mm: float = 4.0


@router.post("/api/3d_cartoon")
def to_3d_cartoon(req: ThreeDCartoonReq):
    """Cartoon-optimized 3D path.
    Builds a multi-layer 3D relief from the alpha mask of the chosen preview.
    Always succeeds, always looks like the cartoon, always prints cleanly.
    This is the recommended default for cute cartoon characters.
    """
    pg = _new_progress(req.session_id, "3d-cartoon", reset=True)
    pg.emit("preprocess", 10, "正在读取你的设计稿…", "queued")
    sd = session_dir(req.session_id)
    # The same source the cloud engines use: a picture that came back as a
    # pose sheet is cut down to the single figure first, so the fallback
    # engine cannot rebuild the whole grid of nine robots.
    src = resolve_source_png(req.session_id, req.image_index, None)
    if req.custom_image:
        try:
            from io import BytesIO
            from PIL import Image as _PILImage

            if not req.custom_image.startswith("data:image/") or "," not in req.custom_image:
                raise ValueError("custom_image 必须是图片 data URL")
            _, encoded = req.custom_image.split(",", 1)
            if len(encoded) > 12_000_000:
                raise ValueError("custom_image 过大")
            blob = base64.b64decode(encoded, validate=True)
            edited_path = os.path.join(sd, "previews", "custom_edit.png")
            _PILImage.open(BytesIO(blob)).convert("RGBA").save(edited_path, "PNG")
            src = edited_path
        except Exception as exc:
            pg.fail("这次没能读取你的画布，请再试一次")
            raise HTTPException(400, f"无法读取画布编辑结果: {exc}") from exc
    if not os.path.isfile(src):
        pg.fail("这次没能找到预览图，请再试一次")
        raise HTTPException(404, "preview not found")
    # Keep the AI-reconstructed and relief meshes apart: the relief is a
    # fallback and must never overwrite a real Tripo model in the same session.
    out = os.path.join(sd, "model_relief")
    os.makedirs(out, exist_ok=True)
    # Emit only after the small GLB is complete. The detailed mesh is built
    # independently, so a draft failure cannot block the print export.
    pg.emit("layer", 24, "正在提取轮廓，搭建浮雕…", "geometry")
    try:
        mesh_postprocess.cartoon_3d_figurine(
            src, os.path.join(out, "draft"), target_side=96,
            base_mm=req.base_mm, thickness_mm=req.thickness_mm,
            max_depth_mm=req.max_depth_mm, base_disk_mm=req.base_disk_mm,
            back_thickness_mm=req.back_thickness_mm, back_scale=req.back_scale,
        )
        pg.emit("relief-draft", 46, "草模完成，可以先转一转。正在细化表面…", "geometry")
    except Exception as exc:
        print(f"[relief] draft unavailable: {exc}", flush=True)
    try:
        info = mesh_postprocess.cartoon_3d_figurine(
            src, out,
            base_mm=req.base_mm,
            thickness_mm=req.thickness_mm,
            back_thickness_mm=req.back_thickness_mm,
            back_scale=req.back_scale,
            max_depth_mm=req.max_depth_mm,
            target_side=req.target_side,
            smooth_sigma=req.smooth_sigma,
            dome_sigma=req.dome_sigma,
            base_disk_mm=req.base_disk_mm,
            base_disk_scale=req.base_disk_scale,
            edge_falloff_mm=req.edge_falloff_mm,
        )
    except Exception as e:
        traceback.print_exc()
        pg.fail("这次没能生成出模型，请再试一次")
        raise HTTPException(500, f"cartoon relief error: {e}")
    with open(os.path.join(out, "_build.json"), "w", encoding="utf-8") as handle:
        json.dump({"image_index": req.image_index}, handle)
    pg.done("立体模型已经做好啦")
    return {
        "session_id": req.session_id,
        **info,
        "stl_url": f"/api/data/{req.session_id}/model_relief/mesh.stl",
        "model_url": f"/api/data/{req.session_id}/model_relief/mesh.glb",
    }


@router.post("/api/3d_multi")
def to_3d_multi(req: ThreeDMultiReq):
    """Stage 3: 用多种子跑 TripoSR，返回 K 个候选 glb/stl 让用户挑。"""
    sd = session_dir(req.session_id)
    # Same source as the cloud engines, so a pose sheet is cut down to the
    # one figure the visitor picked before the seeds are rendered.
    src = resolve_source_png(req.session_id, req.image_index, None)
    out_dir = os.path.join(sd, "models_multi")
    os.makedirs(out_dir, exist_ok=True)
    seeds = req.seeds[:4] or [42, 137, 2024]
    items: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    # Pre-load source image once
    from PIL import Image as _PILImage
    try:
        import numpy as np
        _rng = np.random.default_rng(0)
    except Exception:
        _rng = None
    src_img = _PILImage.open(src).convert("RGB")
    aug_dir = os.path.join(out_dir, "_aug")
    os.makedirs(aug_dir, exist_ok=True)
    for idx, s in enumerate(seeds):
        # Per-seed deterministic augmentation so the 3D outputs differ.
        import math
        rs = int(s) & 0xFFFF
        angle = ((rs % 13) - 6) * 0.7   # -4.2 .. +4.2 deg
        scale = 1.0 + (((rs >> 3) % 9) - 4) * 0.02  # 0.92 .. 1.08
        tx = (((rs >> 5) % 7) - 3) * 0.03  # -0.09 .. +0.09
        ty = (((rs >> 8) % 7) - 3) * 0.03
        aug_path = os.path.join(aug_dir, f"seed_{s}.png")
        if not os.path.isfile(aug_path):
            img = src_img.rotate(angle, resample=_PILImage.BICUBIC, fillcolor=(255, 255, 255))
            new_w = int(img.size[0] * scale)
            new_h = int(img.size[1] * scale)
            img = img.resize((new_w, new_h), _PILImage.BICUBIC)
            canvas = _PILImage.new("RGB", src_img.size, (255, 255, 255))
            ox = (src_img.size[0] - new_w) // 2 + int(tx * new_w)
            oy = (src_img.size[1] - new_h) // 2 + int(ty * new_h)
            canvas.paste(img, (ox, oy))
            canvas.save(aug_path)
        target = os.path.join(out_dir, f"seed_{s}")
        try:
            info = mesh_isolation.run_local_mesh(
                "triposr", aug_path, target, log_dir=os.path.join(DATA, "logs")
            )
            items.append({
                "seed": int(s),
                "aug_path": aug_path,
                "glb_url": f"/api/data/{req.session_id}/models_multi/seed_{s}/mesh.glb",
                "stl_url": f"/api/data/{req.session_id}/models_multi/seed_{s}/mesh.stl",
                "extents_mm": info.get("extents_mm") or info.get("extents"),
            })
        except Exception as e:
            errors.append({"seed": int(s), "error": str(e)[:200]})










    return {
        "session_id": req.session_id,
        "candidates": items,
        "errors": errors,
    }


class ThreeDV2Req(BaseModel):
    session_id: str
    image_index: int = 0
    views: int = 1  # 1 supplement view (front + 1 alternate) - keeps TripoSR within 6GB VRAM
    # File name of the picture to rebuild, inside the session's preview
    # folder.  Set when the visitor edited the preview in the canvas.
    source_png: Optional[str] = None


def _view_prompts(base_prompt: str, n: int) -> List[str]:
    """Generate n distinct view prompts to supplement the front view."""
    style_suffix = ", soft pastel cel-shaded cartoon, simple shapes, full body, kid-friendly, white background, no text, single object, clean silhouette, 3d printable figurine"
    # single best supplement view = 3/4 angle (front legibility + side contour)
    templates = [
        "shown from three-quarter angle facing camera right, both character sides visible",
        "shown from the right side, profile view facing camera right",
    ]
    out = []
    for i in range(min(n, len(templates))):
        out.append(f"{base_prompt}, {templates[i]}{style_suffix}")
    return out


@router.post("/api/3d_v2")
def to_3d_v2(req: ThreeDV2Req):
    """Multi-view reconstruction.
    1) Use the user-selected preview as the front view.
    2) Generate `views` supplementary views via jojo-image API using different angle prompts.
    3) Preprocess all views (background removal, foreground resize).
    4) Feed all views into TripoSR for fused reconstruction.
    5) Save mesh.glb / mesh.obj / mesh.stl and return single mesh.
    """
    sd = session_dir(req.session_id)
    pdir = os.path.join(sd, "previews")
    previews_meta = os.path.join(sd, "specs.json")
    src = resolve_source_png(req.session_id, req.image_index, req.source_png)
    pg = _new_progress(req.session_id, "3d-v2", reset=True)
    if not os.path.isfile(src):
        pg.fail(f"预览图不存在: {src}")
        raise HTTPException(404, "preview not found")
    # The local builder needs torch and the model weights.  When they are
    # not installed this engine can never answer, and the chain in front
    # of it has to hear that straight away: generating the supplementary
    # views first would spend twenty seconds and a few image credits on a
    # model that is never going to be built.  501 means "this engine is
    # not installed", and the caller moves on to the next one.
    probe = mesh_isolation.probe_local_mesh("triposr")
    if not probe.get("available"):
        reason = str(probe.get("reason") or "本地建模引擎未安装")
        print(f"[3d_v2] local engine unavailable, skipping: {reason}", flush=True)
        pg.fail("本地建模引擎不可用")
        raise HTTPException(501, f"local_engine_unavailable: {reason}")
    # Load the user's original prompt + sub-prompt for this index to keep viewpoint consistent
    try:
        with open(previews_meta, "r", encoding="utf-8") as f:
            specs = json.load(f)
        base_prompt = specs[req.image_index]["sub_prompt"] if specs and req.image_index < len(specs) else "cute cartoon character"
    except Exception:
        base_prompt = "cute cartoon character, simple shape, kid friendly"
    t_total = time.time()
    print(f"[3d_v2] generating {req.views} supplementary views for preview {req.image_index}")
    view_prompts = _view_prompts(base_prompt, req.views)
    img_source, raw_items = api_image.generate_previews(
        view_prompts, prefer="minimax", size="1024x1024"
    )
    # Skip None entries (provider had partial outage) but keep the chain
    # going if we got at least one usable view.
    valid_items = [(b, t) for b, t in (raw_items or []) if b is not None]
    if not valid_items:
        # The supplementary views only make the reconstruction nicer.  When
        # the image service is unreachable the front view alone still gives
        # a usable model, so the build must not die here -- the visitor is
        # watching a progress bar and expects a model, not an error.
        print("[3d_v2] supplementary views unavailable, continuing with the "
              "front view only")
        pg.emit("views-fallback", 40, "补充视角暂时取不到，先用主视角继续…", "geometry")
        valid_items = []
    views_dir = os.path.join(sd, "models_v2_views")
    os.makedirs(views_dir, exist_ok=True)
    view_paths: List[str] = [src]
    for i, (blob, tag) in enumerate(valid_items):
        p = os.path.join(views_dir, f"view_{i}.png")
        with open(p, "wb") as f:
            f.write(blob)
        view_paths.append(p)
    print(f"[3d_v2] {len(view_paths)} total views prepared in {time.time()-t_total:.1f}s")
    pg.emit("build", 60, "正在组合多个视角，让模型更完整…", "geometry")
    out = os.path.join(sd, "model")
    os.makedirs(out, exist_ok=True)
    try:
        info = mesh_isolation.run_local_mesh(
            "triposr", view_paths, out,
            log_dir=os.path.join(DATA, "logs"),
            mc_res=128, threshold=15.0,
        )
    except Exception as e:
        traceback.print_exc()
        pg.fail("这次没能生成出模型，请再试一次")
        raise HTTPException(500, "这次没能生成出模型，请再试一次")
    try:
        _faces = int(info.get("faces", 0))
    except Exception:
        _faces = 0
    pg.done("3D 模型已经做好啦")
    return {
        "session_id": req.session_id,
        "image_index": req.image_index,
        "view_count": len(view_paths),
        "view_paths": [f"/api/data/{req.session_id}/models_v2_views/view_{i}.png" for i in range(req.views)],
        "supplementary_source": img_source,
        "elapsed_s": int((time.time() - t_total) * 1000) / 1000,
        **info,
        "model_url": f"/api/data/{req.session_id}/model/mesh.glb",
    }


class ThreeDTripoReq(BaseModel):
    model_config = {"protected_namespaces": ()}
    session_id: str
    image_index: int = 0
    target_height_mm: float = 70.0
    model_version: str = "v3.1-20260211"
    texture_quality: str = "detailed"
    face_limit: Optional[int] = None
    # 是否上色：False = 无贴图（Tripo 便宜 10-20 credits）。None = 按余额自动决定。
    texture: Optional[bool] = None
    # File name of the picture to rebuild, inside the session's preview
    # folder.  Set when the visitor edited the preview in the canvas.
    source_png: Optional[str] = None


class ThreeDHYReq(BaseModel):
    session_id: str
    image_index: int = 0
    steps: int = 5
    octree: int = 96


@router.post("/api/3d_hy")
def to_3d_hy(req: ThreeDHYReq):
    pg = _new_progress(req.session_id, "3d-hunyuan", reset=True)
    pg.emit("warmup", 5, "正在准备 3D 模型…", "queued")
    os.environ["PROGRESS_SID"] = req.session_id
    """High-quality 3D using Hunyuan3D-2 mini (Tencent 3.5B image-to-3D model).
    First call loads the model (~3 min). Subsequent calls reuse GPU weights.
    Per-mesh latency: ~90s with steps=5 octree=96.
    """
    sd = session_dir(req.session_id)
    # The same source the cloud engines use, so a pose sheet is cut down to
    # the single figure the visitor picked.
    src = resolve_source_png(req.session_id, req.image_index, None)
    out = os.path.join(sd, "model")
    os.makedirs(out, exist_ok=True)
    try:
        info = mesh_isolation.run_local_mesh(
            "hunyuan",
            src, out,
            log_dir=os.path.join(DATA, "logs"),
            num_inference_steps=req.steps,
            octree_resolution=req.octree,
        )
    except Exception as e:
        traceback.print_exc()
        raw = str(e)
        if "torch" in raw.lower():
            msg = "本机混元 3D 模型未安装（缺少 PyTorch）；可继续用本地浮雕，或配置腾讯云混元 3D"
        elif "显存" in raw or "vram" in raw.lower():
            msg = "本机显存不足，混元 3D 模型未加载；可继续用本地浮雕，或配置腾讯云混元 3D"
        else:
            msg = "混元 3D 这次没有生成出模型，可继续用本地浮雕，或检查模型/密钥配置"
        raise HTTPException(503, msg)
    # Re-export cleaned mesh: drop debris, keep largest body, sit on z=0, add base.
    try:
        import trimesh
        cleaned = trimesh.load(info["mesh_stl"], force="mesh")
        # Hunyuan's native object axis is Y-up; convert it before making a
        # slicer-ready Z-up base plate.
        cleaned = mesh_postprocess.clean_for_print(cleaned, add_base=True, source_up="y")
        cleaned.export(info["mesh_stl"])
        cleaned.export(info["mesh_obj"])
        mesh_postprocess.export_view_glb(cleaned, info["mesh_glb"])
        info["faces"] = len(cleaned.faces)
        info["extents_mm"] = cleaned.extents.tolist()
    except Exception as e:
        print(f"[postprocess] hunyuan clean skipped: {e}", flush=True)
    return {
        "session_id": req.session_id,
        "engine": "hunyuan3d-2mini",
        **info,
        "model_url": f"/api/data/{req.session_id}/model/mesh.glb",
    }


@router.post("/api/3d_tripo")
def to_3d_tripo(req: ThreeDTripoReq):
    """Tripo3D cloud image-to-3D (v3.1, PBR textured).

    Pipeline: upload preview -> POST /task -> poll -> download PBR GLB ->
    convert to STL/OBJ/GLB for printing + viewing.
    """
    if not tripo_api.API_KEY and not getattr(tripo_api, "API_KEYS", []):
        raise HTTPException(503, "3D 生成服务暂时不可用，请检查服务端密钥配置")
    pg = _new_progress(req.session_id, "3d-tripo", reset=True)
    # Only the cached balance is read here.  The probe itself runs in the
    # background: asking for the balance on the request path would stall the
    # visitor for seconds whenever the provider is slow, which is exactly
    # the "卡住" the workbench must never show.
    bal = _cached_tripo_balance()
    if bal is None:
        # The cache was cold: the balance is UNKNOWN, not zero.  Asking
        # for it here would put a network round trip on the request path
        # and stall the visitor for seconds whenever Tripo is slow --
        # that is exactly the "卡住" the workbench must never show.  The
        # background probe is already on its way, so give it a moment and
        # then move on: an unknown balance asks for the textured model
        # anyway, and Tripo refuses the job itself when the account
        # cannot pay for the texture.
        bal = _wait_for_tripo_balance()
    # 额度可能暂时查不到（后台探针还没跑完）。这时它是「未知」，不是 0，
    # 更不能是「没定义」—— 之前这里没给默认值，模型生成成功之后组装
    # 响应时直接抛 UnboundLocalError，整个请求变成 500，前端只好换到
    # 低质量的本地兜底通道，用户看到的就是「明明有 Tripo 的 key，
    # 做出来的东西却很糙」。
    credits: int | None = None
    if isinstance(bal, dict) and bal.get("ok"):
        credits = int(bal.get("balance", 0))
        if credits < 5:
            pg.fail("生成额度暂时用完了，请稍后再试一次")
            raise HTTPException(402, "3D 生成额度暂时用完了，请稍后再试一次")
    # A cold cache means the balance is simply unknown, not zero.  The
    # background probe is already on its way; if the credits really are gone
    # Tripo answers with an error and the engine chain moves on to the next
    # provider, so there is nothing to wait for here.
    pg.emit("upload", 5, "正在上传你的设计稿…", "queued")
    sd = session_dir(req.session_id)
    src = resolve_source_png(req.session_id, req.image_index, req.source_png)
    out = os.path.join(sd, "model")
    os.makedirs(out, exist_ok=True)

    # Tripo charges extra for texture/PBR and refuses the task when the
    # balance cannot cover it.  Geometry alone is what a 3D print needs,
    # but an unpainted shell is not what the visitor asked for, so the
    # textured model is the default.
    #
    # Unknown balance -> ask for the textured model anyway.  Tripo refuses
    # the job itself when the account cannot pay for the texture, and the
    # engine chain then moves on to the next provider.  Guessing "no
    # credits" instead produced the cheap grey shell everybody saw.
    want_texture = credits is None or credits >= 30
    if req.texture is not None:
        # 用户主动要求不上色时，即使余额充足也按无贴图算（省钱）。
        want_texture = bool(req.texture) and want_texture
    if not want_texture:
        pg.emit("no-texture", 8, "正在制作不带颜色的模型…", "queued")

    def on_poll(t):
        try:
            pct = int(t.get("progress", 0))
        except Exception:
            pct = 0
        status = (t.get("status") or "running").upper()
        message = "云端正在制作完整的模型…"
        if status == "SUCCESS":
            message = "云端制作完成，正在下载模型…"
        pg.emit(f"tripo-{status}", max(10, min(95, pct)), message, "geometry")

    def on_net_fail(fail_count, last_err):
        pg.emit("tripo-net-flicker", 80, "网络有点慢，正在继续等待…", "geometry")

    t0 = time.time()
    try:
        result = tripo_api.image_to_model(
            src, out,
            model_version=req.model_version,
            texture=want_texture, pbr=want_texture,
            texture_quality=req.texture_quality,
            face_limit=req.face_limit,
            max_wait=300.0,
            on_poll=on_poll, on_persistent_failure=on_net_fail,
        )
    except Exception as e:
        traceback.print_exc()
        recovered = None
        try:
            state_file = os.path.join(out, "_tripo_state.json")
            if os.path.isfile(state_file):
                import json as _json
                with open(state_file, "r", encoding="utf-8") as _f:
                    recovered = _json.load(_f)
        except Exception:
            pass
        if recovered and recovered.get("task_id"):
            # The task id only helps the operator; it must not reach the
            # visitor, who should just see a friendly retry hint.
            print(f"[tripo3d] recoverable task_id={recovered['task_id']}", flush=True)
        pg.fail("这次没能生成出模型，请再试一次")
        raw_err = str(e)
        auth_err = "401" in raw_err or "Invalid API key" in raw_err
        hint = (
            "Tripo 国产平台返回 Invalid API key：当前 tsk_ 密钥只适用原全球平台，"
            "请换国产 v3 密钥；在此之前可点「生成 2.5D 浮雕」"
            if auth_err else
            "网络/SSL 抖动,或 Tripo 服务端暂不可用；可点「生成 2.5D 浮雕」"
        )
        raise HTTPException(
            status_code=503 if auth_err else 500,
            detail={
                "error": f"tripo3d error: {e}",
                "engine": "tripo3d",
                "fallback_suggested": "3d_multi or 3d_cartoon",
                "task_id": (recovered or {}).get("task_id"),
                "image_token": (recovered or {}).get("image_token"),
                "hint": hint,
            },
        )

    pbr_glb = result["files"].get("model_pbr.glb") or result["files"].get("model.glb")
    if not pbr_glb or not os.path.isfile(pbr_glb):
        pg.fail("这次没能生成出模型，请再试一次")
        raise HTTPException(500, "这次没能生成出模型，请再试一次")
    raw_step = "preview-pbr" if os.path.basename(pbr_glb) == "model_pbr.glb" else "preview-raw"
    pg.emit(raw_step, 96, "原始模型已到，正在整理打印文件…", "optimizing")
    try:
        printable = tripo_api.process_for_print(
            pbr_glb, out,
            target_height_mm=req.target_height_mm,
            keep_visual=True,
        )
    except Exception as e:
        traceback.print_exc()
        pg.fail(f"模型整理时出了点问题，请再试一次（{e}）")
        raise HTTPException(500, f"postprocess error: {e}")

    faces = int(printable.get("faces", 0))
    vertices = int(printable.get("vertices", 0))
    ext = printable.get("extents_mm", "0,0,0").split(",")
    extents_mm = [float(x) for x in ext] + [0.0] * (3 - len(ext))
    # The model stands on the print bed, so its height is the Z extent.
    pg.done(f"3D 模型已经做好啦（高 {extents_mm[2]:.0f}mm）")
    return {
        "session_id": req.session_id,
        "engine": "tripo3d",
        "task_id": result["task_id"],
        "model_version": result["model_version"],
        "model_url": f"/api/data/{req.session_id}/model/mesh.glb",
        "stl_url": f"/api/data/{req.session_id}/model/mesh.stl",
        "obj_url": f"/api/data/{req.session_id}/model/mesh.obj",
        "faces": faces,
        "vertices": vertices,
        "extents_mm": extents_mm,
        "elapsed_s": round(time.time() - t0, 1),
        "credits_remaining": credits,
        "textured": bool(want_texture),
        "tripo_result": {k: v for k, v in result.items() if k not in ("raw",)},
    }


class ThreeDHYCloudReq(BaseModel):
    model_config = {"protected_namespaces": ()}
    session_id: str
    image_index: int = 0
    target_height_mm: float = 70.0
    model: str = "3.1"
    enable_pbr: bool = True
    face_count: int = 500000
    # File name of the picture to rebuild, inside the session's preview
    # folder.  Set when the visitor edited the preview in the canvas.
    source_png: Optional[str] = None


@router.post("/api/3d_hycloud")
def to_3d_hycloud(req: ThreeDHYCloudReq):
    """Tencent Cloud Hunyuan3D 专业版 (fallback between Tripo3D and local).

    Pipeline: submit image job -> poll until DONE -> download COS zip ->
    pick .glb -> clean/scale for print.
    """
    import hunyuan_cloud_api as hyc
    keys = hyc.health()
    if not keys["key_loaded"]:
        raise HTTPException(503, "3D 生成服务暂时不可用，请检查服务端密钥配置")
    pg = _new_progress(req.session_id, "3d-hunyuan-cloud", reset=True)
    sd = session_dir(req.session_id)
    src = resolve_source_png(req.session_id, req.image_index, req.source_png)
    out = os.path.join(sd, "model")
    os.makedirs(out, exist_ok=True)

    t0 = time.time()

    def on_poll(resp):
        try:
            status = str(resp.get("Status", "")).upper()
            # Ramp the bar while the cloud job renders so the visitor sees the
            # model actually progressing instead of a frozen 0%.
            elapsed = time.time() - t0
            pct = 15 + min(70, int(elapsed * 70.0 / 300.0))
            pg.emit(f"hunyuan3d-{status.lower()}", pct, "正在生成立体结构…", "geometry")
        except Exception:
            pass

    try:
        result = hyc.image_to_model(
            src, out,
            model=req.model,
            enable_pbr=req.enable_pbr,
            face_count=req.face_count,
            max_wait=420.0,
            target_height_mm=req.target_height_mm,
            on_poll=on_poll,
        )
    except Exception as e:
        traceback.print_exc()
        raw = str(e)
        # An account that ran out of money is a quota problem, not a
        # broken provider.  Saying so lets the shared breaker park this
        # engine for a while instead of letting every visitor wait for
        # the same failing call.
        if ("InArrears" in raw or "ResourceUnavailable" in raw
                or "余额" in raw or "欠费" in raw
                or "quota" in raw.lower() or "arrears" in raw.lower()):
            pg.fail("混元3D 云端额度暂时用完了，正在换一条通道")
            print(f"[3d_build] hunyuan3d is out of credits: {raw[:160]}", flush=True)
            raise HTTPException(402, {"error": "混元3D 云端额度暂时用完了",
                                      "engine": "hunyuan3d-cloud"})
        pg.fail(f"这次没能生成出模型，请再试一次（{e}）")
        raise HTTPException(500, {"error": "这次没能生成出模型，请再试一次"})
    faces = int(result.get("faces", 0))
    ext = result.get("extents_mm", "0,0,0")
    if isinstance(ext, list):
        ext_str = ",".join(str(x) for x in ext[:3])
    else:
        ext_str = str(ext)
    pg.emit("texturing", 92, "正在整理颜色与材质…", "texturing")
    pg.done("3D 模型已经做好啦")
    return {
        "session_id": req.session_id,
        "engine": "hunyuan3d-cloud",
        "job_id": result.get("job_id"),
        "credits_consumed": result.get("credits_consumed"),
        "model_url": f"/api/data/{req.session_id}/model/mesh.glb",
        "stl_url": f"/api/data/{req.session_id}/model/mesh.stl",
        "obj_url": f"/api/data/{req.session_id}/model/mesh.obj",
        "faces": faces,
        "vertices": result.get("vertices", 0),
        "extents_mm": ext_str,
        "elapsed_s": round(time.time() - t0, 1),
    }


class ThreeDBuildReq(BaseModel):
    local_relief: bool = False
    model_config = {"protected_namespaces": ()}
    session_id: str
    image_index: int = 0
    # The visitor's edited preview, as a data URL.  It is stored next to
    # the original preview and every engine builds from that file.
    custom_image: Optional[str] = None
    # A file name inside the session's preview folder.  Used by the
    # legacy /api/3d entry point, which has no data URL to hand over.
    source_png: Optional[str] = None
    target_height_mm: float = 70.0
    # 「属性」面板可调的三个参数：直接落到 Tripo 的任务参数里。
    # 不传就是原来的默认值，老前端调用行为不变。
    face_limit: Optional[int] = None
    texture_quality: str = "detailed"
    # 上色开关：False = 不上色（便宜），None = 按余额决定。
    texture: Optional[bool] = None


_BUILD_ENGINES = [
    {"key": "tripo", "provider": "tripo3d", "label": "Tripo3D 高清"},
    # NOTICE: 混元 3D 云端已从引擎链里移除（按使用方要求：只用 Tripo）。
    # 保留代码与 /api/3d_hycloud 接口，需要时把这一行加回来即可。
    {"key": "v2", "provider": "local-triposr", "label": "本地彩色 3D"},
    {"key": "cartoon", "provider": "local-relief", "label": "立体浮雕"},
]


ENGINE_RETRY_WAIT_S = 4.0


def _run_build_engine(key: str, req: ThreeDBuildReq, source_name: Optional[str]) -> Dict[str, Any]:
    """Run one 3D engine and return its payload."""
    if key == "tripo":
        return to_3d_tripo(ThreeDTripoReq(
            session_id=req.session_id,
            image_index=req.image_index,
            target_height_mm=req.target_height_mm,
            model_version="v3.1-20260211",
            texture_quality=req.texture_quality or "detailed",
            face_limit=req.face_limit,
            texture=req.texture,
            source_png=source_name,
        ))
    if key == "hycloud":
        return to_3d_hycloud(ThreeDHYCloudReq(
            session_id=req.session_id,
            image_index=req.image_index,
            target_height_mm=req.target_height_mm,
            model="3.1",
            enable_pbr=True,
            face_count=500000,
            source_png=source_name,
        ))
    if key == "v2":
        return to_3d_v2(ThreeDV2Req(
            session_id=req.session_id,
            image_index=req.image_index,
            views=1,
            source_png=source_name,
        ))
    return to_3d_cartoon(ThreeDCartoonReq(
        session_id=req.session_id,
        image_index=req.image_index,
        custom_image=req.custom_image,
    ))


def _engine_failure_kind(status: int) -> str:
    """How the shared breaker should remember a failed engine."""
    if status == 402:
        return "quota"
    if status in (401, 403):
        return "auth"
    if status >= 500:
        return "server"
    return "unknown"


@router.post("/api/3d_build")
def to_3d_build(req: ThreeDBuildReq):
    """Build the 3D model, walking the engine chain on the server.

    Why this lives here and not in the browser: the chain can take five
    minutes, and a browser-driven chain dies with the tab.  A refresh, a
    sleeping laptop, a lost wifi or the chat watchdog all used to cancel a
    build that the provider was still working on -- the visitor came back
    to "生成失败" while the model was already being made.  On the server
    the build keeps running; the page can be reloaded and the finished
    model is picked up from the session.

    The chain also uses the shared circuit breaker, so a provider that is
    known to be down is skipped immediately instead of every visitor
    waiting for the same timeout.
    """
    session_dir(req.session_id)
    if req.local_relief:
        return to_3d_cartoon(ThreeDCartoonReq(
            session_id=req.session_id, image_index=req.image_index,
            custom_image=req.custom_image, target_side=384,
        ))
    source_name = store_edited_preview(req.session_id, req.image_index, req.custom_image)
    if not source_name:
        source_name = req.source_png
    # Every engine needs the picture: without it the whole chain would
    # fail one after another with a confusing error.
    source_path = resolve_source_png(req.session_id, req.image_index, source_name)
    # 生成前先把上一版归档：否则「再来一版」会把上一版直接覆盖掉，
    # 用户没法把两版放在一起比。归档失败不影响本次生成。
    try:
        archived = model_versions.archive_current(
            session_dir(req.session_id),
            {
                "face_limit": req.face_limit,
                "texture_quality": req.texture_quality,
                "target_height_mm": req.target_height_mm,
                "image_index": req.image_index,
            },
        )
        if archived:
            print(f"[3d_build] archived previous model as {archived}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[3d_build] archive failed: {exc}", flush=True)
    # Which picture the build really works from.  When a visitor picked a
    # design out of a gallery, a wrong number here quietly builds the
    # wrong thing, so the file name is written down every time.
    print(f"[3d_build] session={req.session_id} image_index={req.image_index} "
          f"source=img_{req.image_index}.png"
          + (" (a pose sheet: built from the single figure in it)"
             if os.path.basename(source_path) != f"img_{req.image_index}.png" else ""),
          flush=True)

    attempts: List[Dict[str, Any]] = []
    last_error: Optional[str] = None
    last_status = 500
    # A model without colour is kept aside instead of being returned
    # right away: if a painted engine can still run, it should.
    untextured_fallback: Optional[Dict[str, Any]] = None
    pg = _new_progress(req.session_id, "3d-build", reset=True)
    pg.emit("queued", 2, "正在把你的设计图变成立体草稿…", "queued")
    # Give the student an immediate, rotatable outline while the cloud builds
    # the back and sides. It is a local relief only, never a final export.
    try:
        draft_dir = os.path.join(session_dir(req.session_id), "draft")
        mesh_postprocess.cartoon_3d_figurine(source_path, draft_dir, target_side=176)
        pg.emit("outline-ready", 4, "可以先转转本地草模，云端正在制作完整的模型", "geometry")
    except Exception as exc:
        print(f"[3d_build] optional draft unavailable: {type(exc).__name__}", flush=True)

    try:
        for index, engine in enumerate(_BUILD_ENGINES):
            key = engine["key"]
            provider = engine["provider"]
            # The chain already cleared the log when it started, so every
            # engine appends to it: the events of the engine that failed
            # stay visible and the progress bar never jumps back to zero.
            _PROGRESS_RESET.reset = False

            if not provider.startswith("local-"):
                left = provider_health.remaining(provider)
                if left > 0:
                    print(f"[3d_build] {key}: {provider} is cooling down "
                          f"({left:.0f}s left), skipping", flush=True)
                    attempts.append({"engine": key, "skipped": True,
                                     "reason": f"cooling_down_{int(left)}s"})
                    continue

            for attempt in range(2):
                try:
                    payload = _run_build_engine(key, req, source_name)
                except HTTPException as exc:
                    status = int(exc.status_code)
                    detail = exc.detail
                    if isinstance(detail, dict):
                        detail = detail.get("error") or detail.get("hint") or ""
                    last_status = status
                    last_error = str(detail or f"HTTP {status}")
                    print(f"[3d_build] {key} failed: HTTP {status} {last_error[:200]}",
                          flush=True)

                    if status == 404:
                        # The picture is missing -- no other engine will do
                        # better, so stop here instead of failing four times.
                        attempts.append({"engine": key, "error": last_error, "status": status})
                        raise
                    if status == 501:
                        # The engine is not installed on this machine.
                        attempts.append({"engine": key, "skipped": True,
                                         "reason": "not_installed"})
                        break
                    if not provider.startswith("local-"):
                        provider_health.report_failure(
                            provider, _engine_failure_kind(status), last_error)
                    if status in (402, 401, 403):
                        # The key is spent or rejected: trying again in a
                        # second would only cost time.
                        attempts.append({"engine": key, "error": last_error, "status": status})
                        break
                    if attempt == 0:
                        # A provider that blinks gets one more go before
                        # the chain moves on.
                        pg.emit(f"{key}-retry", 8,
                                "这一条生成通道刚刚出了点状况，正在继续…", "queued")
                        time.sleep(ENGINE_RETRY_WAIT_S)
                        continue
                    attempts.append({"engine": key, "error": last_error, "status": status})
                    break
                except Exception as exc:
                    traceback.print_exc()
                    last_status = 500
                    last_error = str(exc)
                    if not provider.startswith("local-"):
                        provider_health.report_failure(provider, "unknown", last_error)
                    if attempt == 0:
                        pg.emit(f"{key}-retry", 8,
                                "这一条生成通道刚刚出了点状况，正在继续…", "queued")
                        time.sleep(ENGINE_RETRY_WAIT_S)
                        continue
                    attempts.append({"engine": key, "error": last_error, "status": 500})
                    break
                else:
                    if not provider.startswith("local-"):
                        provider_health.report_success(provider)
                    result = dict(payload)
                    # An untextured model is a fallback, not a finished
                    # product: a grey shell is what the visitor complained
                    # about.  Keep it as a safety net, but keep walking the
                    # chain so a painted engine (Hunyuan) can still win.
                    if result.get("textured") is False and req.texture is not False and index + 1 < len(_BUILD_ENGINES):
                        attempts.append({"engine": key, "ok": True,
                                         "note": "untextured, trying a painted engine"})
                        print(f"[3d_build] {key} came back untextured, "
                              f"trying the next engine", flush=True)
                        untextured_fallback = result
                        break
                    result["engine_chain"] = attempts + [{"engine": key, "ok": True}]
                    result["source_picture"] = os.path.basename(source_path)
                    result["sheet_cropped"] = _is_sheet_crop(source_path)
                    print(f"[3d_build] done with {key} in "
                          f"{result.get('elapsed_s', 0)}s", flush=True)
                    if key != "cartoon":
                        _record_model_source(req.session_id, req.image_index, source_path)
                    return result
    finally:
        _PROGRESS_RESET.reset = True

    if untextured_fallback is not None:
        # Every painted engine was out of reach, but a printable model
        # does exist.  Hand it over instead of failing outright.
        result = dict(untextured_fallback)
        result["engine_chain"] = attempts + [{"engine": result.get("engine", "?"),
                                              "ok": True, "note": "untextured"}]
        result["source_picture"] = os.path.basename(source_path)
        result["sheet_cropped"] = _is_sheet_crop(source_path)
        print(f"[3d_build] falling back to the untextured model from "
              f"{result.get('engine')}", flush=True)
        pg.done("3D 模型已经做好啦")
        _record_model_source(req.session_id, req.image_index, source_path)
        return result

    pg.fail("这次没能生成出模型，请再试一次")
    raise HTTPException(last_status if last_status >= 400 else 500,
                        {"error": last_error or "3D 生成失败", "attempts": attempts})
