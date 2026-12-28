"""项目（projects）路由：CRUD 与项目内媒体。

P2 从 server.py 拆出。共享状态来自 app_state（PROJECT_STORE）。
"""
import re
from typing import Any, Dict

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

import project_store
from app_state import PROJECT_STORE

router = APIRouter()


@router.get("/api/projects/{project_id}/media/{filename}")
def read_project_media(project_id: str, filename: str):
    try:
        project_path = PROJECT_STORE._path(project_id)
    except project_store.ProjectValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not project_path.is_file() or not re.fullmatch(r"[a-f0-9]{32}\.(png|jpg|webp)", filename):
        raise HTTPException(404, "project image not found")
    candidate = (PROJECT_STORE.root / project_id / "media" / filename).resolve()
    if not candidate.is_file():
        raise HTTPException(404, "project image not found")
    media_type = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[filename.rsplit(".", 1)[1]]
    return FileResponse(candidate, media_type=media_type)


def _project_or_422(operation):
    try:
        return operation()
    except project_store.ProjectValidationError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/projects")
def list_projects():
    return {"projects": PROJECT_STORE.list()}


@router.post("/api/projects", status_code=201)
def create_project(payload: Dict[str, Any]):
    return _project_or_422(lambda: PROJECT_STORE.create(payload))


@router.get("/api/projects/{project_id}")
def read_project(project_id: str):
    project = _project_or_422(lambda: PROJECT_STORE.read(project_id))
    if project is None:
        raise HTTPException(404, "project not found")
    return project


@router.put("/api/projects/{project_id}")
def update_project(project_id: str, payload: Dict[str, Any]):
    project = _project_or_422(lambda: PROJECT_STORE.update(project_id, payload))
    if project is None:
        raise HTTPException(404, "project not found")
    return project


@router.delete("/api/projects/{project_id}", status_code=204)
def delete_project(project_id: str):
    deleted = _project_or_422(lambda: PROJECT_STORE.delete(project_id))
    if not deleted:
        raise HTTPException(404, "project not found")
