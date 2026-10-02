"""PPT/PPTX 解析：python-pptx 逐页抽取文本（含表格）；
配置了 VLM（vision_*）时，对幻灯片内嵌图片生成图注并入 segment（P1，尽力而为）。"""

from __future__ import annotations

import base64
import io
import logging

from .base import ParseResult, Segment

log = logging.getLogger("kb.ingest.parsers.pptx")

MAX_VLM_IMAGES = 6  # 单次解析最多过 VLM 的图片数（控制成本）


def _shape_text(shape) -> list[str]:
    out: list[str] = []
    if shape.has_text_frame:
        for para in shape.text_frame.paragraphs:
            t = "".join(run.text for run in para.runs).strip()
            if t:
                out.append(t)
    if getattr(shape, "has_table", False) and shape.has_table:
        rows = []
        for row in shape.table.rows:
            cells = [c.text.strip() for c in row.cells]
            rows.append(" | ".join(cells))
        if any(rows):
            out.append("\n".join(rows))
    return out


def _vision_caption(blob: bytes, ext: str) -> str:
    """幻灯片截图/图表过 VLM 生成中文图注；未配置或失败返回 ''。"""
    from app.config import settings

    if not (settings.vision_base_url and settings.vision_api_key and settings.vision_model):
        return ""
    import httpx

    mime = "image/png" if ext in ("png", "PNG") else f"image/{ext or 'png'}"
    b64 = base64.b64encode(blob).decode()
    try:
        r = httpx.post(
            f"{settings.vision_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.vision_api_key}"},
            json={
                "model": settings.vision_model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "用一句中文概括这张幻灯片图表/图片的内容（图注），保留英文术语。只输出图注。"},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }],
                "max_tokens": 200,
            },
            timeout=120,
        )
        r.raise_for_status()
        return (r.json()["choices"][0]["message"].get("content") or "").strip()
    except Exception as e:
        log.debug("vlm caption skipped (best-effort): %s", e)
        return ""


def parse_pptx(data: bytes) -> ParseResult:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    title = (prs.core_properties.title or "").strip()
    segments: list[Segment] = []
    n_slides = 0
    n_img = 0
    vlm_used = 0
    for i, slide in enumerate(prs.slides, 1):
        n_slides += 1
        texts: list[str] = []
        for shape in slide.shapes:
            if shape.shape_type == 13:  # picture
                n_img += 1
                if vlm_used < MAX_VLM_IMAGES:
                    try:
                        blob = shape.image.blob
                        cap = _vision_caption(blob, (shape.image.ext or "png").lower())
                        if cap:
                            vlm_used += 1
                            texts.append(f"（图注：{cap}）")
                    except Exception as e:
                        log.debug("slide image skipped (best-effort): %s", e)
            texts.extend(_shape_text(shape))
        body = "\n".join(texts).strip()
        if body:
            segments.append(Segment(kind="slide", text=body, heading_path=f"slide.{i}", locator={"slide": i}))
    if not title and segments:
        title = segments[0].text[:120]
    return ParseResult(
        title=title or "未命名幻灯片", authors="", segments=segments,
        meta={"slides": n_slides, "images": n_img, "vlm_captions": vlm_used},
    )
