"""PDF 解析：PyMuPDF 逐页抽取 → 段落/小节片段（带页码定位）。"""

from __future__ import annotations

import re

from .base import ParseResult, Segment

MAX_SEG = 700  # 单段上限（字符）


def _chunk(text: str, limit: int = MAX_SEG) -> list[str]:
    """按句子切分到 limit 以内。"""
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) <= limit:
        return [text] if text else []
    parts, buf = [], ""
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        # 句子级再切
        for sent in re.split(r"(?<=[。！？.!?])\s+", line):
            if buf and len(buf) + len(sent) > limit:
                parts.append(buf.strip())
                buf = ""
            buf += sent
            if len(buf) >= limit:
                parts.append(buf.strip())
                buf = ""
    if buf.strip():
        parts.append(buf.strip())
    return [p for p in (p.strip() for p in parts) if p]


def parse_pdf(data: bytes) -> ParseResult:
    import fitz  # PyMuPDF

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        # 不是合法 PDF（误标扩展名等）→ 按纯文本兜底
        from .mdtext import parse_text

        return parse_text(data, "upload.pdf")
    meta = dict(doc.metadata or {})
    title = (meta.get("title") or "").strip()
    authors = (meta.get("author") or "").strip()
    n_pages = len(doc)

    segments: list[Segment] = []
    for pno, page in enumerate(doc):
        blocks = [b for b in page.get_text("blocks") if b[6] == 0]  # type==0 文本块
        blocks.sort(key=lambda b: (round(b[1] / 8), b[0]))  # 近似阅读顺序
        page_text = "\n".join(b[4].strip() for b in blocks if b[4].strip())
        if not page_text.strip():
            continue
        for para in _chunk(page_text):
            segments.append(
                Segment(kind="para", text=para, heading_path=f"p.{pno + 1}", locator={"page": pno + 1})
            )
    doc.close()

    if not title and segments:
        title = segments[0].text[:120]
    if not authors:
        m = re.search(r"authors?\s*[:：]\s*(.+)", (meta.get("title") or ""), re.IGNORECASE)
        if m:
            authors = m.group(1).strip()
    return ParseResult(title=title or "未命名 PDF", authors=authors, segments=segments, meta={"pages": n_pages})


def export_page_image(data: bytes, page_no: int) -> bytes | None:
    """渲染指定页为 PNG（PDF 阅读器 / 图理解用）。"""

    import fitz

    doc = fitz.open(stream=data, filetype="pdf")
    if page_no < 1 or page_no > len(doc):
        doc.close()
        return None
    pix = doc[page_no - 1].get_pixmap(dpi=110)
    img = pix.tobytes("png")
    doc.close()
    return img
