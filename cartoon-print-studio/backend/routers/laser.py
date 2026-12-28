"""激光卡路由：模板列表、模板预览、背景生成、设计字段抽取、卡片生成与读取。

P2 从 server.py 拆出。共享状态来自 app_state（DATA / SESSION_ID_RE / session_dir），
生成逻辑在 laser_card 模块。
"""
import json
import os
import re
import traceback
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

import api_image
import laser_card
import llm_client
from app_state import DATA, SESSION_ID_RE, session_dir

router = APIRouter()


class LaserCardReq(BaseModel):
    """User-editable fields for the front side; the back is a fixed template."""
    name: str = ""
    title: str = ""
    unit: str = ""
    contact: str = ""
    slogan: str = ""
    theme: str = "#0B5FA8"
    accent: str = "#F5A623"
    bg_style: str = "gradient"
    note: str = ""
    back_template: str = "activity_yichang"
    front_template: str = ""
    back_caption: str = "宜昌市第四届中小学生数理文化活动"
    back_title: str = ""
    back_subtitle: str = ""
    session_id: Optional[str] = None
    artwork_session_id: Optional[str] = None
    artwork_image_index: int = 0


class LaserBackgroundReq(BaseModel):
    """One-sentence description -> an AI generated card face.

    ``side`` picks which face the artwork belongs on: "back" is the activity
    background, "front" is the printed face that carries the visitor's name.
    """
    description: str
    name: Optional[str] = None
    side: str = "back"


class LaserDesignReq(BaseModel):
    """One-sentence description -> AI fills the card form fields."""
    description: str
    theme: str = "#0B5FA8"
    accent: str = "#F5A623"


def _resolve_laser_artwork(artwork_session_id: Optional[str], artwork_image_index: int) -> str:
    """Locate the visitor's own artwork (their model preview) for the card front.

    The laser card is the last step of the 创作 -> 3D -> 切割 chain, so its
    front carries the very preview the visitor designed.  An edited image
    wins over the generated one, because the 创作面板 writes it there.
    """
    sid = (artwork_session_id or "").strip()
    if not sid or not SESSION_ID_RE.fullmatch(sid):
        return ""

    try:
        index = max(0, min(9, int(artwork_image_index or 0)))
    except (TypeError, ValueError):
        index = 0

    previews = os.path.join(session_dir(sid), "previews")
    edited = os.path.join(previews, "custom_edit.png")
    if os.path.isfile(edited):
        return edited

    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        candidate = os.path.join(previews, f"img_{index}{ext}")
        if os.path.isfile(candidate):
            return candidate
    return ""


def _safe_template_slug(text: Optional[str]) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", (text or "").strip())
    return cleaned[:32]


def _laser_design_fallback(description: str, theme: str, accent: str) -> dict:
    """Rule-based extraction when the LLM is unavailable."""
    name = ""
    if "老师" in description or "师" in description:
        match = re.search(r"([\u4e00-\u9fa5]{1,3})老师", description)
        if match:
            name = match.group(1) + "老师"
    if not name:
        match = re.search(r"([\u4e00-\u9fa5]{2,4})老师|姓名[是为：:]([\u4e00-\u9fa5]{2,4})", description)
        if match:
            name = match.group(1) or match.group(2) or ""
    title = "老师" if "老师" in description else ""
    unit = "宜昌市数理文化活动组委会"
    if "学校" in description or "教育" in description:
        unit = "宜昌市中小学"
    contact = ""
    match = re.search(r"(1[3-9]\d{9})", description)
    if match:
        contact = match.group(1)
    slogan = "数理创未来 智慧启新程"
    if "科技" in description or "AI" in description.lower() or "智能" in description:
        slogan = "数理创未来 智慧启新程"
    return {
        "name": name, "title": title, "unit": unit,
        "contact": contact, "slogan": slogan,
        "theme": theme, "accent": accent, "note": "",
    }


@router.get("/api/laser/templates")
def laser_templates():
    """List available fixed back-side templates."""
    root = laser_card.ensure_templates(DATA)
    return {"templates": laser_card.list_templates(root)}


@router.get("/api/laser/template-preview/{slug}")
def laser_template_preview(slug: str):
    """The back face of one template, rendered with the activity theme.

    The studio shows this in the picker so the visitor sees the real card
    back -- theme title included -- instead of a bare background.
    """
    root = laser_card.ensure_templates(DATA)
    payload = laser_card.render_template_preview(
        root,
        slug,
        title=laser_card.DEFAULT_BACK_TITLE,
        subtitle=laser_card.DEFAULT_BACK_SUBTITLE,
    )
    if not payload:
        raise HTTPException(404, f"找不到卡片背景模板：{slug}")
    return Response(
        content=payload,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.post("/api/laser/background")
def laser_background(req: LaserBackgroundReq):
    """Generate a card back background from a one-line description.

    The visitor describes the look they want ("深蓝科技感、星辰与电路板…")
    and the image service produces the artwork.  The result is stored as a
    normal back template, so the cutting pipeline itself stays untouched and
    the card can still be opened in xTool straight away.
    """
    description = (req.description or "").strip()
    if not description:
        raise HTTPException(422, "请先描述你想要的背景，例如：深蓝科技感，星辰与电路板")

    side = "front" if (req.side or "back").strip().lower() == "front" else "back"
    root = laser_card.ensure_templates(DATA)
    if side == "front":
        prompt = (
            "激光切割卡片的正面主视觉，横向 16:9 横幅构图，主体集中在画面中部的横向带状区域。"
            f"风格要求：{description}。"
            "画面要求：现代科技感与卡通插画风结合，明亮通透、色彩干净、层次分明，"
            "画面上下边缘留白，主体不要贴边；"
            "不要出现任何文字、字母、数字、水印或人物脸部特写，适合印刷。"
        )
    else:
        prompt = (
            "活动主视觉背景，横向 16:9 横幅构图，用作激光切割卡片的背面。"
            f"风格要求：{description}。"
            "画面要求：现代科技感与卡通插画风结合，明亮通透、色彩干净、层次分明，"
            "画面上半部分的中部保持干净以便叠加活动主题大字；"
            "不要出现任何文字、字母、数字、水印或人物脸部特写，适合印刷。"
        )
    try:
        source, items = api_image.generate_previews([prompt], prefer="auto", size="1024x1024")
        blob = next((b for b, _ in items if b), None)
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(500, f"背景生成失败：{exc}") from exc
    if not blob:
        raise HTTPException(502, "背景生成服务暂时不可用，请稍后再试")

    try:
        import io as _io
        from PIL import Image as _PILImage

        with _PILImage.open(_io.BytesIO(blob)) as handle:
            image = handle.convert("RGB")
            # The image service answers with a square; a card back is 16:9.
            ratio = 16 / 9
            width, height = image.size
            if width / height > ratio:
                new_width = int(height * ratio)
                left = (width - new_width) // 2
                image = image.crop((left, 0, left + new_width, height))
            else:
                new_height = int(width / ratio)
                top = (height - new_height) // 2
                image = image.crop((0, top, width, top + new_height))
            image = image.resize((1600, 900), _PILImage.LANCZOS)
    except Exception as exc:
        raise HTTPException(500, f"背景处理失败：{exc}") from exc

    slug = _safe_template_slug(req.name) or f"custom_{uuid.uuid4().hex[:8]}"
    if side == "front" and not slug.startswith("front_"):
        slug = f"front_{slug}"
    target = os.path.join(root, f"{slug}.png")
    image.save(target, "PNG", optimize=True)
    label = (req.name or description).strip()[:20] or ("我的正面" if side == "front" else "我的背景")
    laser_card.register_template(root, slug, label, 100.0, 56.25, side=side)
    return {
        "id": slug,
        "name": label,
        "url": f"/api/data/laser/template/{slug}.png",
        "size_mm": {"width": 100.0, "height": 56.25},
        "side": side,
        "source": source,
        "message": "正面已生成，可以直接用在卡片正面" if side == "front" else "背景已生成，可以直接用在卡片背面",
    }


@router.post("/api/laser/design")
def laser_design(req: LaserDesignReq):
    """Turn a one-line description into a pre-filled laser card form.

    Uses the same LLM adapter as the thinking pipeline (MiniMax -> DeepSeek,
    rule-based fallback), so it never blocks even when the LLM is down.
    """
    import json as _json
    description = (req.description or "").strip()
    if not description:
        raise HTTPException(422, "请先描述你想要的名片，例如：张老师的科技课名片，蓝色主题")

    prompt = (
        "你是一名名片排版设计师。根据用户的描述，为一张激光切割名片（正面自由编辑、"
        "背面固定活动背景）提取以下 JSON 字段（全部用中文或原文，字符串）："
        '{"name": 姓名, "title": 职位/身份, "unit": 单位/学校, "contact": 联系方式'
        '（如电话/微信，用换行分隔多条）, "slogan": 一句标语（8~14字，简洁有力）}。\n'
        f"用户描述：{description}\n"
        "只输出 JSON，不要多余文字。"
    )
    fallback = _laser_design_fallback(description, req.theme, req.accent)
    try:
        llm_result = llm_client.llm_call(prompt, timeout=35)
    except Exception:
        return fallback
    if not llm_result or not llm_result[0]:
        return fallback
    raw = llm_result[0]
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return fallback
    try:
        parsed = _json.loads(cleaned[start:end + 1])
    except Exception:
        return fallback
    if not isinstance(parsed, dict):
        return fallback

    def _pick(keys, default=""):
        for key in keys:
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return default

    name = _pick(["name", "姓名"], fallback.get("name", ""))
    return {
        "name": name[:12],
        "title": _pick(["title", "职位"], fallback.get("title", ""))[:20],
        "unit": _pick(["unit", "单位", "school"], fallback.get("unit", ""))[:30],
        "contact": _pick(["contact", "联系方式", "phone"], fallback.get("contact", ""))[:120],
        "slogan": _pick(["slogan", "标语"], fallback.get("slogan", "数理创未来 智慧启新程"))[:30],
        "theme": req.theme,
        "accent": req.accent,
        "note": "",
    }


@router.post("/api/laser_card", status_code=201)
def laser_card_generate(req: LaserCardReq):
    """Render a pre-made laser-cut business card (front editable / back fixed)
    and produce the cut SVG + PNG previews. Fully offline and deterministic."""
    try:
        spec = req.model_dump()
        artwork_path = _resolve_laser_artwork(req.artwork_session_id, req.artwork_image_index)
        if artwork_path:
            spec["artwork_path"] = artwork_path
        result = laser_card.generate(spec, DATA)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(500, f"名片生成失败：{exc}") from exc

    sid = result["session_id"]
    # The card keeps its settings next to the files, so the workbench can
    # show the card again after a reload instead of an empty panel.
    try:
        meta_dir = os.path.join(DATA, "laser", sid)
        os.makedirs(meta_dir, exist_ok=True)
        # The renderer reports the card size as {"width": .., "height": ..};
        # older callers handed over a plain tuple.  Both are accepted here.
        raw_size = result.get("size_mm")
        if isinstance(raw_size, dict):
            card_width = float(raw_size.get("width") or 100.0)
            card_height = float(raw_size.get("height") or 56.25)
        elif isinstance(raw_size, (list, tuple)) and len(raw_size) >= 2:
            card_width = float(raw_size[0] or 100.0)
            card_height = float(raw_size[1] or 56.25)
        else:
            card_width, card_height = 100.0, 56.25
        # The payload is built before the file is opened: a broken field
        # must not leave an empty meta.json behind, because that would
        # wipe the settings of a card that was already made.
        payload = {
            "name": req.name,
            "title": req.title,
            "unit": req.unit,
            "contact": req.contact,
            "slogan": req.slogan,
            "back_template": req.back_template,
            "front_template": req.front_template,
            "size_mm": {
                "width": card_width,
                "height": card_height,
            },
            "has_artwork": bool(result.get("has_artwork")),
            "has_front_art": bool(result.get("has_front_art")),
        }
        meta_path = os.path.join(meta_dir, "meta.json")
        temp_path = meta_path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(temp_path, meta_path)
    except Exception as exc:
        print(f"[laser_card] could not save the card settings: {exc}", flush=True)
    # The card keeps a stable file name for the session, so a second
    # generation (the visitor typed a name and pressed the button again)
    # would be answered from the browser's cache and the preview would
    # keep showing the first card.  Stamp the URLs with the revision of
    # the files that were just written, so the preview always shows what
    # was actually produced.
    revision = int(max(
        os.path.getmtime(result["front_path"]),
        os.path.getmtime(result["back_path"]),
        os.path.getmtime(result["svg_path"]),
    ) * 1000)
    return {
        "session_id": sid,
        "svg_url": f"/api/data/laser/{sid}/card.svg?v={revision}",
        "png_url": f"/api/data/laser/{sid}/card.png?v={revision}",
        "front_url": f"/api/data/laser/{sid}/card_front.png?v={revision}",
        "back_url": f"/api/data/laser/{sid}/card_back.png?v={revision}",
        "revision": revision,
        "size_mm": result["size_mm"],
        "back_template": result["back_template"],
        "front_template": result.get("front_template") or "",
        "has_artwork": bool(result.get("has_artwork")),
        "has_front_art": bool(result.get("has_front_art")),
        "message": "名片已生成，可打开 SVG/PNG 交给激光软件切割",
    }


@router.get("/api/laser/card/{sid}")
def laser_card_existing(sid: str):
    """Report the card a session already has.

    The workbench is opened straight from the chat, where the card was made
    a moment ago.  A reload must not leave the visitor with an empty card
    panel while the card is still sitting on the server.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid or ""):
        raise HTTPException(404, "这张卡片还没生成")
    out_dir = os.path.join(DATA, "laser", sid)
    front = os.path.join(out_dir, "card_front.png")
    back = os.path.join(out_dir, "card_back.png")
    png = os.path.join(out_dir, "card.png")
    svg = os.path.join(out_dir, "card.svg")
    if not (os.path.isfile(front) and os.path.isfile(back)):
        raise HTTPException(404, "这张卡片还没生成")
    meta: Dict[str, Any] = {}
    try:
        with open(os.path.join(out_dir, "meta.json"), "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if isinstance(loaded, dict):
            meta = loaded
    except Exception:
        meta = {}
    revision = int(max(os.path.getmtime(front), os.path.getmtime(back)) * 1000)
    raw_size = meta.get("size_mm")
    if isinstance(raw_size, dict):
        size_width = float(raw_size.get("width") or 100)
        size_height = float(raw_size.get("height") or 56.25)
    elif isinstance(raw_size, (list, tuple)) and len(raw_size) >= 2:
        size_width = float(raw_size[0] or 100)
        size_height = float(raw_size[1] or 56.25)
    else:
        size_width, size_height = 100.0, 56.25
    return {
        "session_id": sid,
        "svg_url": f"/api/data/laser/{sid}/card.svg?v={revision}" if os.path.isfile(svg) else None,
        "png_url": f"/api/data/laser/{sid}/card.png?v={revision}" if os.path.isfile(png) else None,
        "front_url": f"/api/data/laser/{sid}/card_front.png?v={revision}",
        "back_url": f"/api/data/laser/{sid}/card_back.png?v={revision}",
        "revision": revision,
        "size_mm": {
            "width": size_width,
            "height": size_height,
        },
        "back_template": meta.get("back_template") or "activity_yichang",
        "front_template": meta.get("front_template") or "",
        "has_artwork": bool(meta.get("has_artwork")),
        "has_front_art": bool(meta.get("has_front_art")),
        "name": meta.get("name") or "",
        "title": meta.get("title") or "",
        "unit": meta.get("unit") or "",
        "contact": meta.get("contact") or "",
        "message": "已载入这张卡片",
    }
