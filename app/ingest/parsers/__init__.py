"""解析器注册表：按扩展名/类型分发。"""

from __future__ import annotations

from . import mdtext, pdf, pptx
from .base import ParseResult, Segment  # noqa: F401

_EXT = {
    ".pdf": "pdf",
    ".ppt": "pptx",
    ".pptx": "pptx",
    ".md": "text",
    ".markdown": "text",
    ".txt": "text",
    ".mdown": "text",
}


def detect_type(filename: str, source_type: str = "") -> str:
    if source_type in {"pdf", "pptx", "text", "slides", "paper"}:
        # 显式类型优先，但按扩展名兜底到具体解析器
        pass
    for ext, t in _EXT.items():
        if filename.lower().endswith(ext):
            return t
    if source_type == "slides":
        return "pptx"
    if source_type in {"paper", "textbook", "note"}:
        return "text"
    return "text"


def parse(data: bytes, filename: str, source_type: str = "") -> ParseResult:
    t = detect_type(filename, source_type)
    if t == "pdf":
        return pdf.parse_pdf(data)
    if t == "pptx":
        return pptx.parse_pptx(data)
    return mdtext.parse_text(data, filename)
