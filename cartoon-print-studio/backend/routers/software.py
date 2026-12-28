"""设计 / 切片 / 切割软件发现与路径覆盖路由。

P2 从 server.py 拆出（/api/software/detect、/api/software/path 的增删）。
``/api/software/open``（需要 DATA 与预设根目录）暂时仍留在 server.py。
"""
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import software_integrations

router = APIRouter()


@router.get("/api/software/detect")
def software_detect():
    """Detect local design, slicer and laser tools without launching anything."""
    return {"tools": software_integrations.detect_software()}


class SoftwarePathReq(BaseModel):
    software_id: str
    path: str


@router.post("/api/software/path")
def software_path_set(req: SoftwarePathReq):
    """Store a user-corrected executable path for one of the known tools."""
    tool_id = (req.software_id or "").strip()
    known = {item["id"] for item in software_integrations.detect_software()}
    if tool_id not in known:
        raise HTTPException(404, f"未知的软件标识：{tool_id}")
    raw = (req.path or "").strip().strip('"')
    if not raw:
        raise HTTPException(400, "请填写软件可执行文件的完整路径")
    expanded = os.path.abspath(os.path.expandvars(os.path.expanduser(raw)))
    if not os.path.isfile(expanded):
        raise HTTPException(400, f"文件不存在：{expanded}")
    if not expanded.lower().endswith(".exe"):
        raise HTTPException(400, "请填写 .exe 可执行文件的路径")
    if not software_integrations.is_plausible_executable(expanded):
        raise HTTPException(400, "这是一个命令行外壳程序，不是切片 / 切割软件，请填写软件自己的 exe 路径")
    software_integrations.save_override(tool_id, expanded)
    tool = next(
        (item for item in software_integrations.detect_software() if item["id"] == tool_id),
        None,
    )
    return {"ok": True, "tool": tool, "tools": software_integrations.detect_software()}


@router.delete("/api/software/path/{software_id}")
def software_path_reset(software_id: str):
    """Drop a corrected path and fall back to automatic detection."""
    software_integrations.clear_override(software_id)
    tools = software_integrations.detect_software()
    tool = next((item for item in tools if item["id"] == software_id), None)
    return {"ok": True, "tool": tool, "tools": tools}
