"""数据静态服务 / 上传 / 会话写入路由。

P2 从 server.py 拆出：/api/data/{sid}/{rest}、/api/upload-image、
/api/projects/{project_id}/media、/api/session/{sid}/fork、/api/session/{sid}/edited-model。
"""
import base64
import io
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import llm_client
import mesh_postprocess
import project_store
from app_state import DATA, EXT_MIME, PROJECT_STORE, SESSION_ID_RE, session_dir
from upload_utils import save_uploaded_file as _save_uploaded_file

router = APIRouter()


def _normalise_image_file(img_path: str, max_side: int = 4096) -> tuple:
    """Decode / re-encode an uploaded picture and return (width, height).

    This runs in a worker thread (see ``upload_image``): PIL is a blocking
    C extension, and doing it inline would freeze the whole event loop.
    """
    from PIL import Image as PILImage, ImageOps

    with PILImage.open(img_path) as decoded:
        if decoded.width * decoded.height > 36_000_000:
            raise ValueError("照片超过 3600 万像素，请裁剪后再试")
        decoded.thumbnail((max_side, max_side))
        decoded = ImageOps.exif_transpose(decoded)
        if decoded.mode not in ("RGBA", "RGB"):
            decoded = decoded.convert("RGBA")
        decoded.save(img_path, "PNG")
        return decoded.size


def _vision_input(path: str) -> str:
    # Keep the full resolution for modelling. A small copy reduces vision
    # request latency and contains no camera metadata.
    from PIL import Image
    with Image.open(path) as picture:
        picture.thumbnail((832, 832))
        data = io.BytesIO()
        picture.convert("RGB").save(data, "PNG")
        return base64.b64encode(data.getvalue()).decode("ascii")


def _inspect_image_file(path: str) -> tuple:
    """Return (format, width, height) for an uploaded picture (thread worker)."""
    from PIL import Image

    with Image.open(path) as decoded:
        image_format = (decoded.format or "").upper()
        width, height = decoded.size
        decoded.verify()
    return image_format, width, height


def _validate_edited_mesh(stl_path: str) -> tuple:
    """Load and sanity-check an edited STL (thread worker).

    trimesh parsing a big mesh takes seconds; running it inline would block
    the event loop exactly like the picture path did.
    """
    import trimesh

    mesh = trimesh.load(stl_path, force="mesh")
    if not len(mesh.faces) or not len(mesh.vertices) or not all(
        map(lambda value: value == value and abs(value) < 1e7, mesh.extents)
    ):
        raise ValueError("STL 网格为空或尺寸无效")
    return mesh


@router.post("/api/upload-image", status_code=201)
async def upload_image(image: UploadFile = File(...), source: str = Form("camera"),
                       prompt: str = Form(""), describe: bool = Form(True)):
    """Accept a camera / picker image, keep it as the session preview and describe it.

    The picture is stored as ``previews/img_0.png`` inside a fresh session so
    the existing preview -> 3D pipeline can reuse it directly. The returned
    description pre-fills the chat input; when no vision provider answers the
    caller still gets a usable factual description.

    ``prompt`` is what the visitor already typed.  When it is there the
    description is written against that wish ("this photo but as a robot
    lamp") instead of a generic caption, so the picture and the request are
    understood together.
    """
    if not image.content_type or not image.content_type.startswith("image/"):
        raise HTTPException(415, "只支持上传图片文件")

    sid = uuid.uuid4().hex[:12]
    previews = os.path.join(session_dir(sid), "previews")
    os.makedirs(previews, exist_ok=True)

    img_path = os.path.join(previews, "img_0.png")
    size = await _save_uploaded_file(image, img_path, 15 * 1024 * 1024)

    # 图像解码和后面的「看图说话」都是阻塞调用，必须丢到线程池里跑。
    # 之前直接写在 async 函数里，一次上传能把整个事件循环冻住三四十秒，
    # 守护进程探不到 /api/ping 就把后端杀掉重启 —— 表现出来就是
    # 「对话/生成到一半突然断掉」。
    try:
        width, height = await run_in_threadpool(_normalise_image_file, img_path)
    except ValueError as exc:
        raise HTTPException(413, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(400, f"图片无法读取：{exc}") from exc

    description = ""
    if describe:
        try:
            img_base64 = await run_in_threadpool(_vision_input, img_path)
            wish = (prompt or "").strip()
            if wish:
                vision_prompt = (
                    "用户上传了一张图片，并希望："
                    + wish[:600]
                    + "。请用一句话说明这张图片的内容，以及它适合怎么改造成用户想要的作品，"
                    "控制在30字以内，不要输出多余解释。"
                )
            else:
                vision_prompt = (
                    "请用一句话描述这张图片的主要内容，重点说明适合制作什么样的创意作品，控制在20字以内。"
                )
            reply = await run_in_threadpool(
                llm_client.vision_chat, vision_prompt, img_base64, deadline=time.time() + 40,
            )
            if reply:
                description = reply.strip()
        except Exception as vision_err:
            print(f"[upload-image] vision analysis failed: {vision_err}")
    if not description:
        description = f"一张 {width}x{height} 的照片"

    with open(os.path.join(DATA, sid, "_source.json"), "w", encoding="utf-8") as handle:
        json.dump({
            "source": source,
            "created_at": int(time.time()),
            "width": width,
            "height": height,
            "size_bytes": size,
        }, handle, ensure_ascii=False)

    return {
        "session_id": sid,
        "image_path": f"/api/data/{sid}/previews/img_0.png",
        "description": description,
        "width": width,
        "height": height,
        "message": "照片已上传成功",
    }


class SessionForkReq(BaseModel):
    image_index: int = Field(default=0, ge=0, le=9)


@router.post("/api/projects/{project_id}/media", status_code=201)
async def upload_project_media(project_id: str, image: UploadFile = File(...)):
    try:
        project_path = PROJECT_STORE._path(project_id)
    except project_store.ProjectValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not project_path.is_file():
        raise HTTPException(404, "project not found")
    media_dir = PROJECT_STORE.root / project_id / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    temporary = media_dir / f".upload-{uuid.uuid4().hex}.tmp"
    try:
        await _save_uploaded_file(image, str(temporary), 15 * 1024 * 1024)
        image_format, width, height = await run_in_threadpool(_inspect_image_file, str(temporary))
        if image_format not in {"PNG", "JPEG", "WEBP"} or width > 12000 or height > 12000:
            raise HTTPException(415, "仅支持小于 12000 × 12000 的 PNG、JPEG 或 WebP 图片")
        extension = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[image_format]
        filename = f"{uuid.uuid4().hex}.{extension}"
        os.replace(temporary, media_dir / filename)
        return {"path": f"/api/projects/{project_id}/media/{filename}", "width": width, "height": height}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(415, f"图片无法读取：{exc}") from exc
    finally:
        if temporary.exists():
            temporary.unlink()
        await image.close()


def _safe_session_path(sid: str) -> Path:
    if not sid or not sid.isascii() or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in sid):
        raise HTTPException(400, "invalid session id")
    path = (Path(DATA) / sid).resolve()
    if not path.is_relative_to(Path(DATA).resolve()):
        raise HTTPException(400, "invalid session id")
    return path


@router.post("/api/session/{sid}/fork", status_code=201)
def fork_session(sid: str, req: SessionForkReq):
    source = _safe_session_path(sid)
    if not source.is_dir():
        raise HTTPException(404, "source session not found")
    source_previews = source / "previews"
    if not source_previews.is_dir():
        raise HTTPException(404, "source previews are not ready")
    available = [
        item for item in source_previews.glob(f"img_{req.image_index}.*")
        if item.is_file() and item.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    ]
    if not available:
        raise HTTPException(404, "selected preview is not ready")

    new_sid = uuid.uuid4().hex[:12]
    target = Path(DATA) / new_sid
    (target / "previews").mkdir(parents=True, exist_ok=False)
    try:
        for preview in source_previews.iterdir():
            if preview.is_file() and preview.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                shutil.copy2(preview, target / "previews" / preview.name)
        for name in ("prompt.txt", "specs.json"):
            artifact = source / name
            if artifact.is_file():
                shutil.copy2(artifact, target / name)
        (target / "_source.json").write_text(json.dumps({
            "source_session_id": sid,
            "image_index": req.image_index,
            "created_at": int(time.time()),
        }, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        shutil.rmtree(target, ignore_errors=True)
        raise HTTPException(500, f"could not create model version: {exc}") from exc
    return {
        "session_id": new_sid,
        "source_session_id": sid,
        "image_index": req.image_index,
        "preview_url": f"/api/data/{new_sid}/previews/{available[0].name}",
    }


@router.put("/api/session/{sid}/edited-model")
async def save_edited_model(
    sid: str,
    stl: UploadFile = File(...),
    obj: UploadFile = File(...),
    glb: UploadFile = File(...),
):
    session = _safe_session_path(sid)
    model_dir = session / "model"
    model_dir.mkdir(parents=True, exist_ok=True)
    temporary_dir = model_dir / f".edited-{uuid.uuid4().hex}"
    temporary_dir.mkdir()
    targets = {"stl": temporary_dir / "mesh.stl", "obj": temporary_dir / "mesh.obj", "glb": temporary_dir / "mesh.glb"}
    try:
        await _save_uploaded_file(stl, str(targets["stl"]), 100 * 1024 * 1024)
        await _save_uploaded_file(obj, str(targets["obj"]), 100 * 1024 * 1024)
        await _save_uploaded_file(glb, str(targets["glb"]), 100 * 1024 * 1024)
        stl_bytes = targets["stl"].read_bytes()
        obj_text = targets["obj"].read_text(encoding="utf-8", errors="replace")
        glb_bytes = targets["glb"].read_bytes()
        if not stl_bytes or not glb_bytes.startswith(b"glTF"):
            raise HTTPException(422, "导出的 STL 或 GLB 文件无效")
        if "v " not in obj_text or "f " not in obj_text:
            raise HTTPException(422, "导出的 OBJ 缺少顶点或三角面")
        try:
            mesh = await run_in_threadpool(_validate_edited_mesh, str(targets["stl"]))
        except Exception as exc:
            raise HTTPException(422, f"STL 网格验证失败：{exc}") from exc
        for fmt, destination in (("stl", model_dir / "mesh.stl"), ("obj", model_dir / "mesh.obj"), ("glb", model_dir / "mesh.glb")):
            os.replace(targets[fmt], destination)
        return {
            "ok": True,
            "session_id": sid,
            "faces": int(len(mesh.faces)),
            "extents_mm": [round(float(value), 2) for value in mesh.extents.tolist()],
        }
    finally:
        shutil.rmtree(temporary_dir, ignore_errors=True)


@router.api_route("/api/data/{sid}/{rest:path}", methods=["GET", "HEAD"])
def serve_data(sid: str, rest: str):
    p = os.path.join(DATA, sid, rest)
    if not os.path.isfile(p):
        raise HTTPException(404)
    ext = os.path.splitext(p)[1].lower()
    mt = EXT_MIME.get(ext, "application/octet-stream")
    return FileResponse(p, media_type=mt)
