"""系统探活路由（/api/ping）。

P2 从 server.py 拆出。这个端点必须立即返回：supervisor 用它判断后端是否存活，
不能碰网络或文件系统。
"""
import time

from fastapi import APIRouter

router = APIRouter()


@router.get("/api/ping")
def ping():
    """Cheapest possible liveness probe.

    The supervisor polls this to decide whether the backend is alive.
    It has to answer instantly and without touching the network or the
    filesystem: /api/software/detect scans the registry and the start
    menu, which takes seconds on a cold cache and used to make the
    supervisor declare a perfectly healthy backend dead.
    """
    return {"ok": True, "ts": time.time()}
