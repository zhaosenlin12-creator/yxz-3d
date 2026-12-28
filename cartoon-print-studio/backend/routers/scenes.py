"""场景（训练数据采集）路由。

P2 从 server.py 拆出：目前只有 /api/scenes/config。
"""
import os
from typing import List
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

import scene_jobs
from app_state import DATA, SCENE_STORE
from upload_utils import save_uploaded_file

router = APIRouter()


@router.get("/api/scenes/config")
def scene_config():
    return {
        "trainerConfigured": scene_jobs.trainer_configured(),
        "provider": scene_jobs.trainer_provider(),
        "localTrainer": scene_jobs.local_trainer_configured(),
        "captureRules": {"minimumImages": 12, "recommendedImages": 32, "maximumFiles": 80},
        "acceptedCaptures": sorted(scene_jobs.IMAGE_EXTENSIONS | scene_jobs.VIDEO_EXTENSIONS),
        "acceptedResults": sorted(scene_jobs.SPLAT_EXTENSIONS),
    }


@router.post("/api/scenes", status_code=201)
async def create_scene(title: str = Form("我的真实场景"), captures: List[UploadFile] = File(...)):
    if not captures:
        raise HTTPException(422, "请选择环绕照片或视频")
    if len(captures) > 80:
        raise HTTPException(422, "单个场景最多上传 80 个文件")
    validated = []
    for upload in captures:
        name = scene_jobs.safe_name(upload.filename or "capture")
        kind = scene_jobs.capture_kind(name)
        if not kind:
            raise HTTPException(415, f"不支持的采集文件：{name}")
        validated.append((upload, name, kind))

    record = SCENE_STORE.create(title, [])
    scene_id = record["sceneId"]
    saved = []
    for index, (upload, name, kind) in enumerate(validated, start=1):
        rel_path = f"scene/captures/{index:03d}_{name}"
        abs_path = os.path.join(DATA, scene_id, *rel_path.split("/"))
        size = await save_uploaded_file(upload, abs_path, scene_jobs.MAX_CAPTURE_BYTES)
        saved.append({
            "name": name,
            "kind": kind,
            "size": size,
            "contentType": upload.content_type or "application/octet-stream",
            "path": rel_path,
        })

    quality = scene_jobs.assess_capture(saved)
    record["captures"] = saved
    record["quality"] = quality
    record["status"] = "CAPTURE_READY" if quality["level"] != "NEEDS_MORE" else "NEEDS_MORE_CAPTURE"
    record["message"] = quality["message"]
    SCENE_STORE.save(record)
    return SCENE_STORE.public(record)


@router.get("/api/scenes/{scene_id}")
def get_scene(scene_id: str):
    record = SCENE_STORE.load(scene_id)
    if not record:
        raise HTTPException(404, "场景任务不存在")
    return SCENE_STORE.public(record)


@router.get("/api/scenes/{scene_id}/manifest")
def get_scene_manifest(scene_id: str):
    record = SCENE_STORE.load(scene_id)
    if not record:
        raise HTTPException(404, "场景任务不存在")
    public = SCENE_STORE.public(record)
    return {
        "sceneId": public["sceneId"],
        "title": public["title"],
        "quality": public["quality"],
        "captures": public["captures"],
    }


@router.post("/api/scenes/{scene_id}/submit", status_code=202)
def submit_scene(scene_id: str):
    record = SCENE_STORE.load(scene_id)
    if not record:
        raise HTTPException(404, "场景任务不存在")
    if record.get("status") == "NEEDS_MORE_CAPTURE":
        raise HTTPException(422, record.get("message") or "采集素材不足")
    try:
        if scene_jobs.local_trainer_configured():
            result = scene_jobs.start_local_training(record, os.path.join(DATA, scene_id), SCENE_STORE)
        else:
            result = scene_jobs.submit_to_trainer(record, os.path.join(DATA, scene_id))
    except RuntimeError as exc:
        record["status"] = "WAITING_FOR_TRAINER"
        record["message"] = str(exc)
        SCENE_STORE.save(record)
        raise HTTPException(503, str(exc))
    # A local worker can finish before this request handler returns.  Preserve
    # that terminal state instead of writing CLOUD_QUEUED over a READY/FAILED
    # result, then return the freshest persisted record to the client.
    if record.get("status") not in {"READY", "FAILED"}:
        record["status"] = "CLOUD_QUEUED"
        record["cloud"] = {
            "provider": scene_jobs.trainer_provider(),
            "remoteJobId": result["remoteJobId"],
            "statusUrl": result.get("statusUrl"),
        }
        record["message"] = str(result.get("message") or "云端训练任务已提交")[:240]
        SCENE_STORE.save(record)
    return SCENE_STORE.public(SCENE_STORE.load(scene_id) or record)


@router.post("/api/scenes/import", status_code=201)
async def import_scene_asset(asset: UploadFile = File(...), title: str = Form("导入的真实场景")):
    """Load an existing Gaussian Splat result without running a training job.

    GraphDECO / gsplat produce a ``.ply`` or ``.splat`` file. Training one on
    this machine needs a GPU worker, but *loading* a result that was trained
    elsewhere (or exported by another tool) has to work everywhere, so the
    file goes straight into the SuperSplat viewer.
    """
    original = scene_jobs.safe_name(asset.filename or "scene.ply", "scene.ply")
    lower = original.lower()
    if not any(lower.endswith(ext) for ext in scene_jobs.SPLAT_EXTENSIONS):
        raise HTTPException(415, "仅支持 .ply / .splat / .sog / .spz 场景成果")

    record = SCENE_STORE.create(title, [])
    scene_id = record["sceneId"]
    rel_path = f"scene/result/{original}"
    abs_path = os.path.join(DATA, scene_id, *rel_path.split("/"))
    size = await save_uploaded_file(asset, abs_path, scene_jobs.MAX_ASSET_BYTES)
    asset_url = f"/api/data/{scene_id}/{rel_path}"
    viewer_url = (
        f"/vendor/supersplat/index.html?content={quote(asset_url, safe='/:')}"
        "&settings=/vendor/supersplat/settings.json&lang=zh-CN"
    )
    record["status"] = "READY"
    record["message"] = "真实场景已经可以探索"
    record["result"] = {
        "name": original,
        "format": os.path.splitext(lower)[1].lstrip("."),
        "size": size,
        "assetUrl": asset_url,
        "viewerUrl": viewer_url,
    }
    SCENE_STORE.save(record)
    return SCENE_STORE.public(record)


@router.post("/api/scenes/{scene_id}/asset")
async def attach_scene_asset(scene_id: str, asset: UploadFile = File(...)):
    record = SCENE_STORE.load(scene_id)
    if not record:
        raise HTTPException(404, "场景任务不存在")
    original = scene_jobs.safe_name(asset.filename or "scene.ply", "scene.ply")
    lower = original.lower()
    if not any(lower.endswith(ext) for ext in scene_jobs.SPLAT_EXTENSIONS):
        raise HTTPException(415, "仅支持 .ply / .splat / .sog / .spz 场景成果")
    rel_path = f"scene/result/{original}"
    abs_path = os.path.join(DATA, scene_id, *rel_path.split("/"))
    size = await save_uploaded_file(asset, abs_path, scene_jobs.MAX_ASSET_BYTES)
    asset_url = f"/api/data/{scene_id}/{rel_path}"
    viewer_url = (
        f"/vendor/supersplat/index.html?content={quote(asset_url, safe='/:')}"
        "&settings=/vendor/supersplat/settings.json&lang=zh-CN"
    )
    record["status"] = "READY"
    record["message"] = "真实场景已经可以探索"
    record["result"] = {
        "name": original,
        "format": os.path.splitext(lower)[1].lstrip("."),
        "size": size,
        "assetUrl": asset_url,
        "viewerUrl": viewer_url,
    }
    SCENE_STORE.save(record)
    return SCENE_STORE.public(record)
