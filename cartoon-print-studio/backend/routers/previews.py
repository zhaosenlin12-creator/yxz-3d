"""预览图路由（/api/previews、/api/previews/from-image、/api/previews_v2、
/api/refine、/api/session/from-image）及其私有 helper。

P2 从 server.py 拆出（依赖闭包自动提取）：共享状态来自 app_state。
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
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout, as_completed

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

import api_image
import keys_store
import llm_client
import local_preview
import mesh_postprocess
import model_versions
import provider_health
import progress
import tripo_api
from app_state import DATA, PROJECT_STORE, SCENE_STORE, SESSION_ID_RE, session_dir

router = APIRouter()


_PREVIEW_WORKERS = max(1, int(os.environ.get("BLUEAI_PREVIEW_WORKERS", "4") or 4))


_PREVIEW_POOL = ThreadPoolExecutor(max_workers=_PREVIEW_WORKERS, thread_name_prefix="preview")


def _save_preview_items(raw_items, pdir, captions, sub_prompts, sid, req_n, pg,
                        include_b64: bool = False):
    """Save preview PNGs to disk, skipping any None entries.

    Returns (items, n_saved, n_failed). Caller decides how to report
    failures to the frontend (typically via a progress event).
    """
    items = []
    n_failed = 0
    n_saved = 0
    for i, entry in enumerate(raw_items[:req_n]):
        blob, tag = entry
        if blob is None:
            n_failed += 1
            pg.emit(f"preview-skip-{i}", 90, f"第 {i+1} 张生成失败,跳过")
            continue
        path_i = os.path.join(pdir, f"img_{i}.png")
        with open(path_i, "wb") as f:
            f.write(blob)
        item = {
            "index": i,
            "path": f"/api/data/{sid}/previews/img_{i}.png",
            "caption": captions[i] if i < len(captions) else f"图 {i+1}",
            "sub_prompt": sub_prompts[i] if i < len(sub_prompts) else "",
            "tag": tag,
        }
        if include_b64:
            item["b64"] = base64.b64encode(blob).decode()
        items.append(item)
        n_saved += 1
    return items, n_saved, n_failed


class PreviewsReq(BaseModel):
    prompt: str
    n: int = 4
    seed: int = 42
    prefer: str = "auto"   # auto -> the configured chain (minimax -> aixj -> jojo -> local)
    session_id: str = ""
    # Inlining four 1024x1024 PNGs as base64 makes the response ~10 MB.
    # The chat flow only ever uses the `path`, so the bytes are opt-in.
    include_b64: bool = False


class PreviewsFromImageReq(BaseModel):
    """按访客上传的那张照片出预览图。"""
    session_id: str
    prompt: str
    n: int = 4
    prefer: str = "auto"


class RefineReq(BaseModel):
    """按批注修改一版：把带批注的预览图 + 指令发给 AI 图片编辑模型。"""
    session_id: str
    instruction: str = Field(min_length=1, max_length=1000)
    image_index: int = 0
    # Optional data URL / base64 PNG of the annotated canvas. When present it is
    # used as the edit reference; otherwise the stored preview img_N is used.
    image: Optional[str] = None


class PreviewsV2Req(BaseModel):
    prompt: str
    n: int = 4
    seed: int = 42
    prefer: str = "auto"   # auto -> the configured chain (minimax -> aixj -> jojo -> local)
    session_id: str = ""
    include_b64: bool = False


def _english_render_prompt(text: str, *, keep_change: bool = False) -> str:
    """Cloud image models draw Chinese glyphs as gibberish posters.

    Translate the product idea into one English sentence first.  If the LLM is
    unavailable, fall back to a keyword-derived English phrase rather than
    sending Chinese to the image model.

    ``keep_change`` is for the picture-upload flow: there the visitor asks
    for a *change* ("turn this robot into a lamp"), and the default wording
    ("describe only the object's shape, material, colors and style") would
    drop the change and the picture would come back unchanged.  In that mode
    the request is rewritten so the transformation survives.
    """
    if not any("\u4e00" <= c <= "\u9fff" for c in text):
        return text
    try:
        if keep_change:
            system = (
                "You rewrite product requests into short English prompts for an image model. "
                "Answer with the prompt text only -- no JSON, no quotes, no explanation."
            )
            instruction = (
                "Rewrite the following request for an image model that will also receive "
                "a reference picture. Write exactly two short sentences. The first says "
                "what the result must become, naming the new shape, material and colors "
                "in concrete words. The second says which parts of the reference must stay "
                "identical (character, proportions, pose, colors). Do not use abstract "
                "words like 'transform' or 'ornament'. "
                "Output English only, no quotes, no explanation, no Chinese.\n"
                f"Request: {text}"
            )
        else:
            system = (
                "You translate product ideas into short English prompts for an image model. "
                "Answer with the prompt text only -- no JSON, no quotes, no explanation."
            )
            instruction = (
                "Translate the following product idea into ONE concise English sentence "
                "for an image model. Describe only the object's shape, material, colors "
                "and style. Output English only, no quotes, no explanation, no Chinese.\n"
                f"Idea: {text}"
            )
        # llm_call returns (text, provider) -- unwrap it before cleaning.
        out, _provider = llm_client.llm_call(instruction, timeout=30, system=system)
        if out:
            line = _clean_english_prompt(out)
            if line and not any("\u4e00" <= c <= "\u9fff" for c in line):
                return line
    except Exception:
        pass
    p = text.lower()
    fallback = ""
    if any(k in p for k in ("齿轮", "徽章", "badge", "gear")):
        fallback = ("A round gear badge with a glowing gear at the center, thick rim, "
                    "metallic and translucent blue materials, cute product design")
    elif any(k in p for k in ("机器人", "robot", "宇航", "太空")):
        fallback = ("A cute white astronaut robot figurine, round helmet with glowing blue "
                    "visor, small wings, glossy plastic and metal, product design")
    elif any(k in p for k in ("太阳系", "行星", "planet", "宇宙")):
        fallback = ("A miniature solar system model with a glowing sun and eight colorful "
                    "planets on thin orbit rings, clean educational product design")
    else:
        fallback = ("A cute educational desktop object, rounded shapes, blue and white palette, "
                    "clean product design")
    if keep_change:
        # The visitor uploaded a picture and asked for a change: say so, so
        # the image model still treats the picture as the starting point.
        fallback = ("Transform the object in the reference picture as requested. " + fallback)
    return fallback


def _clean_english_prompt(reply: str) -> str:
    """Turn whatever the LLM answered into one plain English prompt line.

    Models answer in many shapes: bare text, a JSON object, a JSON object
    with a "sentence" field, or text wrapped in a <think> block.  The image
    model should only see the prompt itself, so everything around it is
    peeled off here.
    """
    if not reply:
        return ""
    text = reply.strip()
    # Reasoning models wrap their answer in <think>...</think>.
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1].strip()
    if text.startswith("<think>"):
        text = text.split("</think>", 1)[-1].strip()
    if not text:
        return ""

    # JSON answers: take the longest string value inside.
    if text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            best = ""
            for value in parsed.values():
                if isinstance(value, str) and len(value) > len(best):
                    best = value
            text = best or ""
        elif isinstance(parsed, list):
            best = ""
            for value in parsed:
                if isinstance(value, str) and len(value) > len(best):
                    best = value
            text = best or ""

    # One line, no wrapping quotes, no markdown.
    text = text.strip().splitlines()[0] if text.strip() else ""
    text = text.strip().strip('"').strip("'").strip()
    text = text.strip("*").strip()
    # Curly quotes and dashes confuse some image models -- make them plain.
    for fancy, plain in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'),
                         ("\u201d", '"'), ("\u2014", "-"), ("\u2013", "-"),
                         ("\u00a0", " ")):
        text = text.replace(fancy, plain)
    if text.lower().startswith(("prompt:", "sentence:", "answer:")):
        text = text.split(":", 1)[1].strip()
    return text.strip()


_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _placeholder_previews(prompt: str, out_dir: str, n: int = 4):
    """A picture the visitor can look at when every image service is down.

    Preview generation must never end in an error.  An error made the
    assistant describe a picture that did not exist, and the visitor was
    told "预览出来了" while the chat stayed empty.  A clearly labelled
    draft card is honest and still lets the conversation move on.
    """
    os.makedirs(out_dir, exist_ok=True)
    title = (prompt or "创意作品").strip().splitlines()[0][:36]
    results = []

    for i in range(max(1, n)):
        blob = None
        try:
            from PIL import Image, ImageDraw, ImageFont

            im = Image.new("RGB", (1024, 1024), (236, 243, 250))
            d = ImageDraw.Draw(im)
            d.rectangle([40, 40, 984, 984], outline=(120, 165, 200), width=4)
            font = None
            fonts = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
            for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"):
                try:
                    font = ImageFont.truetype(os.path.join(fonts, name), 44)
                    break
                except Exception:
                    font = None
            if font is None:
                font = ImageFont.load_default()
            d.text((90, 380), "概念草稿", font=font, fill=(64, 108, 148))
            d.text((90, 470), f"方案 {i + 1:02d}", font=font, fill=(64, 108, 148))
            d.text((90, 590), title, font=font, fill=(96, 140, 176))
            d.text((90, 880), "出图服务暂不可用，这张是本地草稿", font=font, fill=(140, 170, 195))
            buf = io.BytesIO()
            im.save(buf, "PNG")
            blob = buf.getvalue()
        except Exception:
            traceback.print_exc()
            blob = base64.b64decode(_TINY_PNG_B64)
        results.append((blob, "placeholder"))

    return "placeholder", results


def _save_preview_early(pg, pdir: str, sid: str, index: int, blob: bytes, tag: str) -> None:
    """把刚生成好的一张预览立刻落盘并广播，前端可以马上把它显示出来。

    NOTICE: 以前是等四张全好才一起写盘、一起返回，用户盯着冻结的气泡几十秒。
    现在每张一到就写 `img_<index>.png` 并发一条 `ready-<index>` 事件；最终返回
    的结构没变，晚到的那三张只是「已经被写过了」。
    """
    try:
        path = os.path.join(pdir, f"img_{int(index)}.png")
        with open(path, "wb") as handle:
            handle.write(blob)
        pg.emit(f"ready-{int(index)}", min(95, 25 * (int(index) + 1)), f"第 {int(index) + 1} 张已经出来了")
    except Exception as exc:  # noqa: BLE001 - 早落盘失败不能影响正常返回
        print(f"[previews] early save failed for img_{index}: {exc}", flush=True)


@router.post("/api/previews")
def previews(req: PreviewsReq):
    """Generate previews by walking the configured image chain.
    The local-sd fallback only triggers when every cloud provider fails;
    in the packaged build torch is not bundled so local-sd will raise.
    """
    if not req.prompt.strip():
        raise HTTPException(400, "empty prompt")
    sid = req.session_id or uuid.uuid4().hex[:12]
    sd = session_dir(sid)
    pdir = os.path.join(sd, "previews")
    os.makedirs(pdir, exist_ok=True)
    if (os.environ.get("BLUEAI_LOCAL_PREVIEW", "").lower() in ("1", "true", "yes")
            and not api_image.has_cloud_image_keys()):
        # Desktop build: cloud image credits are not guaranteed.  Draw the
        # concept board locally and return quickly instead of making the
        # conversation wait on a quota-limited provider.
        src, results = local_preview.render_previews(req.prompt, pdir, req.n)
        items = []
        for i, (blob, tag) in enumerate(results):
            path = os.path.join(pdir, f"img_{i}.png")
            with open(path, "wb") as f:
                f.write(blob)
            items.append({
                "index": i, "seed": i, "tag": tag, "source": src,
                "path": f"/api/data/{sid}/previews/img_{i}.png",
            })
        progress.Progress(sid, "previews").done(f"已生成 {len(items)} 张本地概念稿")
        return {"session_id": sid, "previews": items, "prompt": req.prompt, "source": src}
    pg = progress.Progress(sid, "previews")
    # 计时：出图「慢」得先量出慢在哪一段（提交 / 出图 / 落盘），
    # 日志里直接看 [previews] 那几行。
    _t_start = time.time()
    # MiniMax renders Chinese-only prompts as text posters ("thinking process")
    # instead of the object.  Add an English product-render suffix so every
    # preview is a single centered object on a clean background.
    render_prompt = _english_render_prompt(req.prompt.strip())
    if "product design render" not in render_prompt.lower():
        render_prompt += (
            " Product design render, single object centered, plain white background,"
            " soft studio lighting, no text, no letters, no diagram, no infographic,"
            " no chart, photorealistic"
        )
    try:
        # Four genuinely different views, not the same image four times.
        variants = [
            "front view, symmetrical composition",
            "three-quarter view, slight perspective",
            "close-up detail of the center, shallow depth of field",
            "alternate colorway, matte finish",
        ]
        prompts = [f"{render_prompt} {variants[i % len(variants)]}" for i in range(req.n)]
        future = _PREVIEW_POOL.submit(
            lambda: api_image.generate_previews(
                prompts, prefer=req.prefer or "auto",
                size="1024x1024", sid=sid,
                on_image=lambda index, blob, tag: _save_preview_early(pg, pdir, sid, index, blob, tag),
            )
        )
        print(f"[previews] submitted {req.n} prompts at +{time.time() - _t_start:.1f}s", flush=True)
        try:
            # The cloud chain budgets itself for 240s (see
            # api_image.generate_previews) and four AIXJ renders routinely
            # take 80-150s.  The old 90s outer wait gave up first and threw
            # away perfectly good renders, dropping the visitor onto the
            # flat "本地概念稿" placeholder -- which is exactly the
            # "预览质量很低 / 预览不出来" that kept coming back.
            # Wait long enough for the inner budget instead of racing it.
            preview_wait = float(os.environ.get("BLUEAI_PREVIEW_TIMEOUT", "300") or 300)
            src, results = future.result(timeout=max(60.0, preview_wait))
        except FutureTimeout:
            print("[previews] cloud image timed out; keeping the local concept fallback", flush=True)
            src, results = [], []
    except Exception as e:
        # No cloud credits / no local SD: draw an on-theme concept board so the
        # conversation can still hand off to the workbench.  This is explicitly
        # labelled "本地概念稿", never passed off as a provider render.
        print(f"[previews] cloud image chain failed ({e}); using local design render", flush=True)
        try:
            src, results = local_preview.render_previews(req.prompt, pdir, req.n)
        except Exception as e2:
            traceback.print_exc()
            # Even the local board failed.  Returning an error here means
            # the visitor is told "no preview" while the assistant keeps
            # talking about one -- so the only honest answer left is a
            # placeholder the visitor can actually look at.
            print(f"[previews] local design render failed too ({e2}); using a placeholder", flush=True)
            src, results = _placeholder_previews(req.prompt, pdir, req.n)
    if not results or all(blob is None for blob, _tag in results):
        print("[previews] no usable cloud image; using local design render", flush=True)
        try:
            src, results = local_preview.render_previews(req.prompt, pdir, req.n)
        except Exception:
            traceback.print_exc()
            results = []
    if not results:
        print("[previews] every provider came back empty; using a placeholder", flush=True)
        src, results = _placeholder_previews(req.prompt, pdir, req.n)
    items = []
    n_skipped = 0
    for i, (blob, tag) in enumerate(results):
        if blob is None:
            n_skipped += 1
            continue
        path = os.path.join(pdir, f"img_{i}.png")
        with open(path, "wb") as f:
            f.write(blob)
        item = {"index": i, "seed": i, "tag": tag, "source": src,
                "path": f"/api/data/{sid}/previews/img_{i}.png"}
        if req.include_b64:
            item["b64"] = base64.b64encode(blob).decode()
        items.append(item)
    if not items:
        print("[previews] every rendered picture was empty; using a placeholder", flush=True)
        src, results = _placeholder_previews(req.prompt, pdir, req.n)
        items = []
        for i, (blob, tag) in enumerate(results):
            path = os.path.join(pdir, f"img_{i}.png")
            with open(path, "wb") as f:
                f.write(blob)
            item = {"index": i, "seed": i, "tag": tag, "source": src,
                    "path": f"/api/data/{sid}/previews/img_{i}.png"}
            if req.include_b64:
                item["b64"] = base64.b64encode(blob).decode()
            items.append(item)
    pg.done(f"已生成 {len(items)} 张" + (f" ({n_skipped} 张跳过)" if n_skipped else ""))
    with open(os.path.join(sd, "prompt.txt"), "w", encoding="utf-8") as f:
        f.write(req.prompt)
    return {"session_id": sid, "previews": items, "prompt": req.prompt, "source": src}


@router.post("/api/previews/from-image")
def previews_from_image(req: PreviewsFromImageReq):
    """Make product previews that follow the picture the visitor uploaded.

    The uploaded picture is the shape reference; the prompt says what should
    become of it.  Image-to-image (AIXJ images/edits) is used when the
    provider supports it.  When it does not, the chain falls back to plain
    rendering with the same prompt -- the picture has already been described
    by the vision model, so the result still follows it -- and finally to the
    local concept board.  The visitor always gets something to look at.

    The generated pictures are written next to the upload as ``img_1`` ..
    ``img_n`` so the 3D step can pick them with the usual image index.
    """
    if not req.prompt.strip():
        raise HTTPException(400, "请说说你想要什么")
    sid = req.session_id or uuid.uuid4().hex[:12]
    sd = session_dir(sid)
    pdir = os.path.join(sd, "previews")
    os.makedirs(pdir, exist_ok=True)
    ref_path = os.path.join(pdir, "img_0.png")
    reference = b""
    reference_missing = False
    # The designs of a session that starts with an upload are numbered from
    # 1, because img_0.png is the picture the visitor uploaded.
    first_index = 1
    if os.path.isfile(ref_path):
        with open(ref_path, "rb") as handle:
            reference = handle.read()
    else:
        # The picture the visitor uploaded is gone: the session was cleaned
        # up, or the browser still remembers an upload from another day.
        # Answering "not found" would kill the whole turn and leave the
        # visitor with nothing at all, so the same prompt -- which still
        # describes the picture -- is rendered as a plain picture instead.
        reference_missing = True
        print(f"[previews/from-image] no uploaded picture in {sid}, "
              "rendering from the description instead", flush=True)
        # Writing those designs into the stale session would overwrite the
        # pictures the visitor already picked, and it would make the client
        # replace the card of the earlier turn instead of adding a new one.
        # The designs get a session of their own; nothing is uploaded there,
        # so they are numbered from 0.
        sid = uuid.uuid4().hex[:12]
        sd = session_dir(sid)
        pdir = os.path.join(sd, "previews")
        os.makedirs(pdir, exist_ok=True)
        first_index = 0

    pg = progress.Progress(sid, "previews", reset=True)
    n = max(1, min(int(req.n or 4), 4))
    render_prompt = _english_render_prompt(req.prompt.strip(), keep_change=True)
    if reference and "reference" not in render_prompt.lower():
        render_prompt = (
            "Keep the same character, proportions, pose and colors as the reference picture. "
            + render_prompt
        )
    # The reference is a 3D toy render, so the output is asked for as a 3D
    # product photo -- "photorealistic" would push it away from the design.
    render_prompt += (
        ". 3D product photo of the same design, single object centered,"
        " plain white background, soft studio lighting, no text, no letters"
    )
    # Four viewpoints of the SAME design.  The colours must not change here:
    # a different colourway would drift away from the uploaded picture.
    variants = [
        "Front view.",
        "Three-quarter view, slight perspective.",
        "Close-up of the center, shallow depth of field.",
        "Same design and colors, slightly different soft lighting.",
    ]
    prompts = [f"{render_prompt} {variants[i % len(variants)]}" for i in range(n)]

    items = []
    source = "aixj-image"

    def _store(blob, tag, index, src_label):
        if not blob:
            return None
        path = os.path.join(pdir, f"img_{index}.png")
        with open(path, "wb") as handle:
            handle.write(blob)
        return {
            "index": index, "seed": index, "tag": tag, "source": src_label,
            "path": f"/api/data/{sid}/previews/img_{index}.png",
        }

    try:
        if reference:
            # Use the shared, bounded pool. Publish each view as it lands and
            # leave slot zero untouched: it contains the student's photograph.
            pg.emit("edit-trying", 8, "正在参考你的图片画设计稿…")
            tasks = {
                _PREVIEW_POOL.submit(api_image.edit_previews, reference, [prompt]): i + first_index
                for i, prompt in enumerate(prompts)
            }
            for task in as_completed(tasks):
                index = tasks[task]
                try:
                    blob, tag = task.result()[0]
                    item = _store(blob, tag, index, tag)
                except Exception as exc:
                    print(f"[previews/from-image] view {index} failed: {type(exc).__name__}", flush=True)
                    continue
                if item:
                    items.append(item)
                    source = tag
                    pg.emit(f"ready-{index}", min(95, 25 * len(items)), f"第 {index + 1} 张已经出来了")
            items.sort(key=lambda item: item["index"])
    except Exception as e:
        print(f"[previews/from-image] image-to-image failed: {e}", flush=True)

    if not items:
        # 图生图这条路走不通，就用同一段提示词纯文字渲染：图片已经被识图
        # 模型描述过，结果照样贴合访客想要的东西。
        print("[previews/from-image] falling back to text rendering", flush=True)
        try:
            src, results = api_image.generate_previews(
                prompts, prefer=req.prefer or "auto", size="1024x1024", sid=sid,
                on_image=lambda i, blob, tag: _save_preview_early(pg, pdir, sid, i + first_index, blob, tag),
            )
            source = src
            for i, (blob, tag) in enumerate(results):
                item = _store(blob, tag, i + first_index, src)
                if item:
                    items.append(item)
        except Exception as e:
            print(f"[previews/from-image] text rendering failed: {e}", flush=True)

    if not items:
        print("[previews/from-image] using the local concept board", flush=True)
        try:
            src, results = local_preview.render_previews(req.prompt, pdir, n)
            source = src
            for i, (blob, tag) in enumerate(results):
                item = _store(blob, tag, i + first_index, src)
                if item:
                    items.append(item)
        except Exception:
            traceback.print_exc()

    if not items:
        # The last resort before giving up: a labelled draft card.  An
        # error here is what made the assistant claim a picture that was
        # never generated.
        print("[previews/from-image] using a placeholder draft", flush=True)
        src, results = _placeholder_previews(req.prompt, pdir, n)
        source = src
        for i, (blob, tag) in enumerate(results):
            item = _store(blob, tag, i + first_index, src)
            if item:
                items.append(item)

    pg.done(f"已按你的图片生成 {len(items)} 张设计稿")
    with open(os.path.join(sd, "prompt.txt"), "w", encoding="utf-8") as f:
        f.write(req.prompt)
    return {
        "session_id": sid,
        "previews": items,
        "prompt": req.prompt,
        "source": source,
        # The client drops its stored reference when this is set: the
        # picture it remembered is not there any more.
        "reference_missing": reference_missing,
    }


@router.post("/api/refine")
def refine_preview_endpoint(req: RefineReq):
    """Edit an existing preview following the annotated instruction.

    Body may carry either the annotated canvas (data URL / base64) or rely on
    the stored preview image. The result is saved as previews/refined_0.png so
    the frontend can swap it into the canvas / 3D pipeline.
    """
    if not req.instruction.strip():
        raise HTTPException(400, "修改指令不能为空")
    sid = req.session_id or uuid.uuid4().hex[:12]
    sd = session_dir(sid)
    pdir = os.path.join(sd, "previews")
    os.makedirs(pdir, exist_ok=True)
    pg = progress.Progress(sid, "previews")

    reference: Optional[bytes] = None
    if req.image:
        raw = req.image
        if raw.startswith("data:"):
            raw = raw.split(",", 1)[-1]
        try:
            reference = base64.b64decode(raw)
        except Exception as e:
            raise HTTPException(400, f"批注图无法解析：{e}")
        if not reference:
            raise HTTPException(400, "批注图内容为空")
    else:
        src = os.path.join(pdir, f"img_{req.image_index}.png")
        if not os.path.isfile(src):
            raise HTTPException(404, "预览图不存在，请先生成预览")
        with open(src, "rb") as f:
            reference = f.read()

    try:
        blob, tag = api_image.refine_preview(reference, req.instruction, sid=sid)
    except RuntimeError as e:
        pg.fail("这次没能按批注修改成功，请再试一次")
        raise HTTPException(502, "这次没能按批注修改成功，请再试一次")
    except Exception as e:
        traceback.print_exc()
        pg.fail("这次没能按批注修改成功，请再试一次")
        raise HTTPException(500, "这次没能按批注修改成功，请再试一次")

    out_path = os.path.join(pdir, "refined_0.png")
    with open(out_path, "wb") as f:
        f.write(blob)
    pg.done("AI 已按批注修改完成")
    return {
        "session_id": sid,
        "source": tag,
        "instruction": req.instruction,
        "previews": [{
            "index": 0,
            "b64": base64.b64encode(blob).decode(),
            "path": f"/api/data/{sid}/previews/refined_0.png",
        }],
    }


def _previews_v2_worker(req: PreviewsV2Req, sid: str):
    """Background worker that does all the heavy work for /api/previews_v2.
    Writes progress events under data/{sid}/_progress.log so the frontend can poll
    them in real time while this runs in a thread.
    """
    import llm_client, api_image
    sd = session_dir(sid)
    pdir = os.path.join(sd, "previews")
    os.makedirs(pdir, exist_ok=True)
    t_total = time.time()
    specs, source, info = llm_client.elaborate(req.prompt, n=max(2, min(req.n, 8)))
    sub_prompts = [s.sub_prompt for s in specs]
    captions = [s.caption for s in specs]
    thinking = list(info["thinking"])
    thinking.append(f"开始生成 {req.n} 张预览 (prefer={req.prefer})")
    pg = progress.Progress(sid, 'previews')
    pg.emit('thinking', 5, f'规则增强完成，准备生成 {req.n} 张预览')
    try:
        img_source, raw_items = api_image.generate_previews(
            sub_prompts, prefer=req.prefer if req.prefer else 'auto',
            size='1024x1024', sid=sid,
        )
    except Exception as e:
        pg.fail('这次没能生成出预览图，请再试一次')
        return
    if not raw_items:
        pg.fail('这次没能生成出预览图，请再试一次')
        return
    items, n_saved, n_failed = _save_preview_items(
        raw_items, pdir, captions, sub_prompts, sid, req.n, pg,
        include_b64=req.include_b64)
    if not items:
        pg.fail('图片服务暂时不可用，请稍后再试')
        return
    if n_failed:
        thinking.append(f"图片来源: {img_source} ({n_saved}/{req.n} 张成功,{n_failed} 张失败)")
        pg.emit('preview-partial', 95, f'{n_saved}/{req.n} 张可用,{n_failed} 张失败')
    else:
        thinking.append(f"图片来源: {img_source} ({n_saved}/{req.n})")
    thinking.append(f"全部完成，耗时 {int((time.time()-t_total)*1000)/1000:.1f}s")
    with open(os.path.join(sd, "prompt.txt"), "w", encoding="utf-8") as f:
        f.write(req.prompt + "\n\n--- thinking ---\n" + "\n".join(thinking))
    with open(os.path.join(sd, "specs.json"), "w", encoding="utf-8") as f:
        json.dump([{"caption": c, "sub_prompt": p} for c, p in zip(captions, sub_prompts)],
                  f, ensure_ascii=False, indent=2)
    pg.done(f'预览 {len(items)}/{req.n} 张完成')


@router.post("/api/previews_v2")
def previews_v2(req: PreviewsV2Req):
    """Stage 2: 先 think，再批量出图。立刻返回 sid，后续进度通过 /api/progress/{sid} 拉取。"""
    if not req.prompt.strip():
        raise HTTPException(400, "empty prompt")
    sid = req.session_id or uuid.uuid4().hex[:12]
    # Reserve the session folder so the frontend can poll even before worker
    # touches it. The Progress() inside the worker will append to this log.
    sd = session_dir(sid)
    os.makedirs(sd, exist_ok=True)
    # Write a placeholder so the poller sees *something* immediately.
    progress.Progress(sid, 'previews')
    # Fire the real work on a thread. Uvicorn workers are sync, so we use a
    # background thread; daemon=True so it dies with the process.
    threading.Thread(target=_previews_v2_worker, args=(req, sid), daemon=True).start()
    return {
        "session_id": sid,
        "thinking": [],
        "think_source": "queued",
        "previews": [],
        "queued": True,
    }


class FromImageReq(BaseModel):
    image: str
    svg: Optional[str] = None
    prompt: str = ""
    source: str = "canvas"


def _decode_data_url_image(data_url: str) -> bytes:
    if not data_url.startswith("data:image/") or "," not in data_url:
        raise HTTPException(400, "图片必须是 image data URL")
    _, encoded = data_url.split(",", 1)
    if len(encoded) > 24_000_000:
        raise HTTPException(413, "图片过大")
    try:
        return base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise HTTPException(400, f"图片数据无效：{exc}") from exc


@router.post("/api/session/from-image", status_code=201)
def session_from_image(req: FromImageReq):
    """Store a composed canvas image as a fresh modelling session.

    The canvas composite becomes the real image-to-3D input: it is written as
    `previews/img_0.png` so every existing engine can consume it unchanged.
    """
    blob = _decode_data_url_image(req.image)
    try:
        from io import BytesIO
        from PIL import Image as PILImage

        with PILImage.open(BytesIO(blob)) as decoded:
            decoded.load()
            if max(decoded.size) > 4096:
                raise HTTPException(413, "图片尺寸过大")
            if decoded.mode not in ("RGBA", "RGB"):
                decoded = decoded.convert("RGBA")
            sid = uuid.uuid4().hex[:12]
            previews = os.path.join(session_dir(sid), "previews")
            os.makedirs(previews, exist_ok=True)
            decoded.save(os.path.join(previews, "img_0.png"), "PNG")
            width, height = decoded.size
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"图片无法读取：{exc}") from exc

    if req.svg:
        svg = req.svg.strip()
        if len(svg) > 24_000_000:
            raise HTTPException(413, "SVG 过大")
        if "<svg" not in svg.lower():
            raise HTTPException(400, "SVG 内容无效")
        lowered = svg.lower()
        if "<script" in lowered or "onload=" in lowered or "onclick=" in lowered:
            raise HTTPException(400, "SVG 含有不允许的脚本内容")
        with open(os.path.join(previews, "img_0.svg"), "w", encoding="utf-8") as handle:
            handle.write(svg)

    if req.prompt:
        with open(os.path.join(DATA, sid, "prompt.txt"), "w", encoding="utf-8") as handle:
            handle.write(req.prompt)
    with open(os.path.join(DATA, sid, "_source.json"), "w", encoding="utf-8") as handle:
        json.dump({"source": req.source, "created_at": int(time.time())}, handle, ensure_ascii=False)
    return {
        "session_id": sid,
        "preview_url": f"/api/data/{sid}/previews/img_0.png",
        "svg_url": f"/api/data/{sid}/previews/img_0.svg" if req.svg else None,
        "width": width,
        "height": height,
    }
