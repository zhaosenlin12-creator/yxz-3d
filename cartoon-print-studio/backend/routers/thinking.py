"""提示词打磨 / 创意拆解路由（/api/prompt/polish、/api/think）。

P2 从 server.py 拆出。只依赖 llm_client。
"""
import json
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import llm_client

router = APIRouter()


class PromptPolishReq(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


@router.post("/api/prompt/polish")
def polish_prompt(req: PromptPolishReq):
    original = req.text.strip()
    if not original:
        raise HTTPException(422, "提示词不能为空")
    local = llm_client.polish_prompt_local(original)
    if not llm_client.has_provider():
        return {
            "ok": False,
            "text": original,
            "reason": "provider_not_configured",
            "fallback": {"text": local, "source": "local_rules"},
        }
    try:
        reply, _provider = llm_client.llm_call(
            "请优化以下用于生成单个、适合 3D 打印的卡通模型的提示词。保留用户的主体、颜色和明确要求，"
            "补足形态、姿势、材质与纯色背景描述。只返回 JSON："
            '{"suggestion":"润色后的提示词"}。原文：' + json.dumps(original, ensure_ascii=False),
            timeout=8,
            # The UI waits on this request; an unreachable provider must not
            # hold the button disabled for longer than the user tolerates.
            deadline=time.time() + 8,
        )
        if not reply:
            raise ValueError("provider returned no suggestion")
        suggestion = reply.strip().strip("`").strip()
        if suggestion.startswith("json"):
            suggestion = suggestion[4:].strip()
        try:
            parsed = json.loads(suggestion)
            if isinstance(parsed, dict):
                suggestion = parsed.get("suggestion") or parsed.get("text") or ""
        except json.JSONDecodeError:
            pass
        suggestion = str(suggestion).strip().strip('"')
        if not suggestion or len(suggestion) > 20_000:
            raise ValueError("provider returned an invalid suggestion")
        return {"ok": True, "text": original, "suggestion": suggestion}
    except Exception:
        return {
            "ok": False,
            "text": original,
            "reason": "provider_unavailable",
            "fallback": {"text": local, "source": "local_rules"},
        }


class ThinkReq(BaseModel):
    prompt: str
    n: int = 6


@router.post("/api/think")
def think(req: ThinkReq):
    """Stage 1: 把客户的口语化描述拆成 N 个差异化 sub-prompt。"""
    if not req.prompt.strip():
        raise HTTPException(400, "empty prompt")
    specs, source, info = llm_client.elaborate(req.prompt, n=req.n)
    return {
        "thinking": info["thinking"],
        "source": source,
        "model": info["model"],
        "elapsed_ms": info["elapsed_ms"],
        "fallback_reason": info["fallback_reason"],
        "specs": [
            {"pose": s.pose, "style": s.style, "sub_prompt": s.sub_prompt, "caption": s.caption}
            for s in specs
        ],
    }
