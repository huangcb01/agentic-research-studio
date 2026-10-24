"""笔记 = frontmatter + 正文。

正文含「自动区」`<!-- auto:begin:KEY --> … <!-- auto:end:KEY -->`（AI 生成）与用户区（其余文本）。

核心策略——**外科式改写**：重新生成只替换目标 auto 块的“块内文本”，原文件其余字节一律不动，
从而从构造上保证用户内容逐字节不变（回归测试 test_notes 验证）。
`parse_note` 仅用于展示 / 入库 / 锚点提取，不参与重新生成。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

AUTO_RE = re.compile(r"<!--\s*auto:begin:([A-Za-z0-9_]+)\s*-->(.*?)<!--\s*auto:end:\1\s*-->", re.S)

# 规范 auto 键（顺序 + 中文标题）
CANONICAL_AUTO: list[tuple[str, str]] = [
    ("overview", "概述"),
    ("points", "核心要点"),
    ("method", "方法与结构"),
    ("results", "关键数据与结论"),
    ("terms", "术语"),
    ("connections", "与已有知识的联系"),
    ("open_questions", "遗留问题"),
]


@dataclass
class Block:
    kind: str  # 'auto' | 'user'
    key: str = ""
    body: str = ""


@dataclass
class NoteDoc:
    frontmatter: dict = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=list)

    def auto(self, key: str) -> Block | None:
        for b in self.blocks:
            if b.kind == "auto" and b.key == key:
                return b
        return None

    def user_text(self) -> str:
        return "\n".join(b.body for b in self.blocks if b.kind == "user")


# ---------------- frontmatter（轻量 YAML 子集）----------------

_FM_ORDER = ["id", "title", "type", "source_ids", "category", "tags", "external_id", "created", "updated"]


def parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 3)
    if end == -1:
        return {}, text
    raw, body = text[4:end], text[end + 5:]
    meta: dict = {}
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        else:
            meta[k] = v.strip("'\"")
    return meta, body


def dump_frontmatter(meta: dict) -> str:
    keys = [k for k in _FM_ORDER if k in meta] + [k for k in meta if k not in _FM_ORDER]
    lines = ["---"]
    for k in keys:
        v = meta[k]
        lines.append(f"{k}: [{', '.join(str(x) for x in v)}]" if isinstance(v, list) else f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines)


# ---------------- 解析（展示 / 入库 / 锚点用）----------------

def parse_note(md: str) -> NoteDoc:
    meta, body = parse_frontmatter(md)
    blocks: list[Block] = []
    pos = 0
    for m in AUTO_RE.finditer(body):
        if m.start() > pos:
            region = body[pos : m.start()]
            if region.strip():  # 纯空白区是结构分隔，不算用户内容
                blocks.append(Block(kind="user", body=region))
        blocks.append(Block(kind="auto", key=m.group(1), body=m.group(2)))
        pos = m.end()
    if pos < len(body) and body[pos:].strip():
        blocks.append(Block(kind="user", body=body[pos:]))
    if not blocks:
        blocks = [Block(kind="user", body="")]
    return NoteDoc(frontmatter=meta, blocks=blocks)


def auto_bodies(md: str) -> dict[str, str]:
    return {b.key: b.body for b in parse_note(md).blocks if b.kind == "auto"}


# ---------------- 外科式改写（重新生成用）----------------

def _pat(key: str) -> re.Pattern:
    return re.compile(r"(<!--\s*auto:begin:" + re.escape(key) + r"\s*-->)(.*?)(<!--\s*auto:end:" + re.escape(key) + r"\s*-->)", re.S)


def replace_auto(md: str, key: str, inner: str) -> str:
    """替换指定 auto 块内文本，其余字节不变；缺失则追加到文末。

    count=1 只替换首个匹配（真身块）：用户把 auto 标记粘进正文时，
    后出现的同款块属于用户内容，AI 永不覆盖。
    """
    inner = (inner or "").strip()
    pat = _pat(key)
    if pat.search(md):
        return pat.sub(lambda m: m.group(1) + "\n" + inner + "\n" + m.group(3), md, count=1)
    return md.rstrip("\n") + f"\n\n<!-- auto:begin:{key} -->\n{inner}\n<!-- auto:end:{key} -->\n"


def set_frontmatter(md: str, **fields) -> str:
    """更新 frontmatter 指定字段，其余不动。"""
    meta, body = parse_frontmatter(md)
    meta.update(fields)
    return dump_frontmatter(meta) + "\n" + body.lstrip("\n")


# ---------------- 新建笔记模板 ----------------

def build_note_md(title: str, source_ids: list[str], created: str, auto: dict[str, str], user_slot: str = "## 我的笔记\n") -> str:
    meta = {
        "title": title, "type": "note", "source_ids": source_ids, "category": "", "tags": [],
        "external_id": "", "created": created, "updated": created,
    }
    parts = [dump_frontmatter(meta), "\n"]
    for i, (key, _label) in enumerate(CANONICAL_AUTO):
        if i == 1:
            parts.append(f"\n{user_slot}\n")
        parts.append(f"<!-- auto:begin:{key} -->\n{(auto.get(key, '')).strip()}\n<!-- auto:end:{key} -->\n\n")
    return "".join(parts).rstrip("\n") + "\n"


def new_note_meta(title: str, source_ids: list[str], created: str) -> dict:
    return {
        "title": title, "type": "note", "source_ids": source_ids, "category": "", "tags": [],
        "external_id": "", "created": created, "updated": created,
    }
