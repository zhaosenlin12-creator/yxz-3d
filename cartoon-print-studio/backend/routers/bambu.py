"""Bambu Studio 路径设置路由（/api/bambu）。

P2 从 server.py 拆出。只依赖 bambu 模块。
"""
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import bambu

router = APIRouter()


@router.get("/api/bambu")
def bambu_status():
    p = bambu.find_bambu_path()
    return {"found": bool(p), "path": p}


class BambuSetReq(BaseModel):
    path: str


@router.post("/api/bambu")
def bambu_set(req: BambuSetReq):
    p = (req.path or "").strip()
    if not p or not os.path.isfile(p):
        raise HTTPException(404, f"file not found: {p}")
    os.environ["BAMBU_STUDIO_EXE"] = p
    return {"ok": True, "path": p, "saved_to": "env:BAMBU_STUDIO_EXE"}
