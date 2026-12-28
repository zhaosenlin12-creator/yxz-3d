"""进度查询路由（轮询 + SSE）。

P2 从 server.py 拆出。只依赖 progress 模块。
"""
import json
import time

from fastapi import APIRouter, Request

import progress

router = APIRouter()


@router.get("/api/progress/{sid}")
def get_progress(sid: str, since: float = 0.0):
    """Return new progress events since the given timestamp.
    Frontend polls this every 1.5s while a long task is running.
    """
    events = progress.read(sid, since_ts=since)
    latest = events[-1] if events else progress.latest(sid)
    return {"sid": sid, "events": events, "latest": latest}


@router.get("/api/progress/{sid}/stream")
async def stream_progress(sid: str, request: Request, since: float = 0.0):
    """Server-Sent Events 版进度（旧的 /api/progress/{sid} 轮询保留兼容）。

    每 0.4 s 读一次进度日志、只推新事件；10 s 没有事件发一次心跳注释行。
    收到终态事件（step=done/fail 或 stage=done/failed）后关闭流。
    """
    import asyncio
    from fastapi.responses import StreamingResponse

    async def gen():
        last = since
        last_beat = time.time()
        while True:
            if await request.is_disconnected():
                return
            events = progress.read(sid, since_ts=last)
            for e in events:
                ts = float(e.get("ts") or 0)
                if ts > last:
                    last = ts
                yield f"data: {json.dumps(e, ensure_ascii=False)}\n\n"
                if e.get("step") in ("done", "fail") or e.get("stage") in ("done", "failed"):
                    return
            now = time.time()
            if now - last_beat >= 10:
                last_beat = now
                yield ": keepalive\n\n"
            await asyncio.sleep(0.4)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
