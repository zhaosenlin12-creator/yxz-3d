"""语音路由：Edge TTS（合成 / 音色列表）与本地 ASR（状态 / 转写）。

P2 从 server.py 拆出。只依赖 edge_tts_api / asr_api，不依赖 server 的全局状态。
"""
import os
import shutil
import zipfile
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

import asr_api
import edge_tts_api
from app_state import VOICE_PACK_DIR

router = APIRouter()


class EdgeTtsReq(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    voice: Optional[str] = None
    rate: Optional[str] = None
    pitch: Optional[str] = None
    volume: Optional[str] = None


@router.get("/api/tts/edge/voices")
async def edge_tts_voices():
    """The free Microsoft Edge neural voices 宜小智 can fall back to."""
    try:
        voices = await edge_tts_api.list_voices()
    except Exception as exc:
        raise HTTPException(503, str(exc))
    return {"ok": True, "voices": voices}


@router.post("/api/tts/edge")
async def edge_tts_speak(req: EdgeTtsReq):
    """Render a line of speech with an Edge neural voice (free, no key)."""
    try:
        audio = await edge_tts_api.synthesize(
            req.text,
            voice=req.voice,
            rate=req.rate or edge_tts_api.DEFAULT_RATE,
            pitch=req.pitch or edge_tts_api.DEFAULT_PITCH,
            volume=req.volume or edge_tts_api.DEFAULT_VOLUME,
        )
    except Exception as exc:
        raise HTTPException(503, f"Edge 语音包合成失败：{exc}")
    return Response(content=audio, media_type="audio/mpeg")


@router.get("/api/asr/status")
async def asr_status():
    """Whether the local speech recognition engine is ready to be used."""
    return asr_api.status()


@router.post("/api/asr/transcribe")
async def asr_transcribe(request: Request):
    """Turn a recorded clip into text, on this machine, with no API key.

    The body is the raw audio the browser recorded (webm/opus, mp4/aac or
    wav).  A multipart upload with a ``file`` field is accepted too, so
    the endpoint is easy to try by hand.

    ``?partial=1`` returns a quick, provisional transcript: it uses the
    small model so a running caption can appear while the visitor is still
    speaking.  The final answer always goes through the accurate model.
    """
    content_type = (request.headers.get("content-type") or "").lower()
    data = b""
    language = request.query_params.get("language") or None
    partial = (request.query_params.get("partial") or "").lower() in ("1", "true", "yes")

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(400, "缺少音频文件（字段名 file）")
        data = await upload.read()
        language = form.get("language") or language
    else:
        data = await request.body()

    if not data:
        raise HTTPException(400, "没有收到音频数据")

    from starlette.concurrency import run_in_threadpool

    try:
        result = await run_in_threadpool(
            asr_api.transcribe, data, language=language, partial=partial
        )
    except Exception as exc:
        raise HTTPException(503, f"本地语音识别失败：{exc}")
    return result



# ---------------------------------------------------------------------------
# P3-C：可选语音包（本地 whisper 模型不再随主安装包分发）
# ---------------------------------------------------------------------------

class VoicePackInstallReq(BaseModel):
    path: str = ""


def _voice_pack_root() -> str:
    """Models live at <VOICE_PACK_DIR>/asr/faster-whisper-base."""
    return os.path.join(VOICE_PACK_DIR, "asr")


@router.get("/api/asr/pack/status")
def asr_pack_status():
    """主包不再带 141 MB 的 whisper 模型；这里告诉前端/菜单装没装。"""
    root = _voice_pack_root()
    status = asr_api.status()
    return {
        "installed": bool(status.get("model_present")),
        "pack_root": root,
        "model_dir": status.get("model_dir"),
        "loaded": bool(status.get("loaded")),
        "error": status.get("error"),
    }


@router.post("/api/asr/pack/install")
def asr_pack_install(req: VoicePackInstallReq):
    """Import Yixiaozhi-VoicePack.zip (chosen via the desktop menu).

    Only ``faster-whisper-base/...`` entries are accepted; paths are resolved
    under the pack root and checked with ``commonpath`` so a crafted zip can
    not write outside it.  After extracting, the engine is re-pointed at the
    new root and warmed up in the background -- no restart needed.
    """
    src = (req.path or "").strip().strip('"')
    if not src:
        raise HTTPException(400, "没有选择语音包文件")
    if not os.path.isfile(src):
        raise HTTPException(400, f"文件不存在：{src}")
    if not zipfile.is_zipfile(src):
        raise HTTPException(400, "不是有效的语音包（zip）文件")

    target_root = _voice_pack_root()
    os.makedirs(target_root, exist_ok=True)
    target_real = os.path.realpath(target_root)
    extracted: list = []
    try:
        with zipfile.ZipFile(src) as zf:
            infos = zf.infolist()
            if len(infos) > 500:
                raise HTTPException(400, "语音包文件数量异常")
            for info in infos:
                name = info.filename.replace("\\", "/")
                parts = [p for p in name.split("/") if p not in ("", ".")]
                if not parts:
                    continue
                if parts[0] != "faster-whisper-base" or any(p == ".." for p in parts):
                    raise HTTPException(400, "语音包结构不对：应只包含 faster-whisper-base/ 目录")
                if info.is_dir():
                    continue
                if info.file_size > 500 * 1024 * 1024:
                    raise HTTPException(400, "语音包内单个文件过大")
                dest = os.path.realpath(os.path.join(target_real, *parts))
                if os.path.commonpath([dest, target_real]) != target_real:
                    raise HTTPException(400, "语音包内路径非法")
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(info) as src_handle, open(dest, "wb") as dst_handle:
                    shutil.copyfileobj(src_handle, dst_handle)
                extracted.append(parts[-1])
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"语音包解压失败：{exc}") from exc

    model_dir = os.path.join(target_root, "faster-whisper-base")
    if not (os.path.isfile(os.path.join(model_dir, "model.bin"))
            and os.path.isfile(os.path.join(model_dir, "config.json"))):
        raise HTTPException(422, "语音包里缺少 faster-whisper-base/model.bin 或 config.json")

    asr_api.reload_model_root(target_root)
    asr_api.warm_up()
    status = asr_api.status()
    return {
        "ok": True,
        "installed": bool(status.get("model_present")),
        "model_dir": status.get("model_dir"),
        "files": len(extracted),
    }
