"""PPT/PPTX 解析：python-pptx 逐页抽取文本（含表格）。"""

from __future__ import annotations

import io

from .base import ParseResult, Segment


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


def parse_pptx(data: bytes) -> ParseResult:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    title = (prs.core_properties.title or "").strip()
    segments: list[Segment] = []
    n_slides = 0
    n_img = 0
    for i, slide in enumerate(prs.slides, 1):
        n_slides += 1
        texts: list[str] = []
        for shape in slide.shapes:
            if shape.shape_type == 13:  # picture
                n_img += 1
            texts.extend(_shape_text(shape))
        body = "\n".join(texts).strip()
        if body:
            segments.append(Segment(kind="slide", text=body, heading_path=f"slide.{i}", locator={"slide": i}))
    if not title and segments:
        title = segments[0].text[:120]
    return ParseResult(
        title=title or "未命名幻灯片", authors="", segments=segments, meta={"slides": n_slides, "images": n_img}
    )
