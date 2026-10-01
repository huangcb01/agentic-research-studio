"""Markdown / 纯文本 解析：按标题切小节，再切段落。"""

from __future__ import annotations

import re

from .base import ParseResult, Segment


def parse_text(data: bytes, filename: str = "") -> ParseResult:
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()

    title = ""
    heading_path = ""
    segments: list[Segment] = []
    buf: list[str] = []
    seq = 0

    def flush():
        nonlocal buf, seq
        body = "\n".join(buf).strip()
        if body:
            segments.append(Segment(kind="para", text=body, heading_path=heading_path, locator={"line": seq}))
            seq += 1
        buf = []

    for line in lines:
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            flush()
            heading_path = m.group(2).strip()
            if not title:
                title = heading_path
            continue
        if not line.strip():
            flush()  # 空行 = 段落边界
            continue
        buf.append(line)
    flush()

    if not segments:
        # 无结构：整体按空行分段
        for para in re.split(r"\n\s*\n", text):
            p = para.strip()
            if p:
                segments.append(Segment(kind="para", text=p, locator={"line": seq}))
                seq += 1
    if not title:
        title = re.sub(r"\.[a-zA-Z0-9]+$", "", filename) or "未命名单元"
    return ParseResult(title=title, authors="", segments=segments, meta={"lines": len(lines)})
