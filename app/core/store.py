"""来源原件文件层。

原件不再用独立的内容寻址目录（旧 data/raw/ 已取消）：canonical 原件放在
来源入库笔记的目录里（data/notes/<note_id>/<原始文件名>），无笔记的来源放
data/notes/_unfiled/<source_id>/。prepare 阶段笔记尚未建立，原件先落到
临时暂存区 data/notes/_incoming/<sha256>，run_ingest 建好笔记后移入笔记目录。

文件在盘上可以用任意人类可读名字（原始名或用户改名）：DB 记 sha256，
读取时按哈希在候选目录自愈定位（见 notes/attachments.resolve_file）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.config import settings


def data_root() -> Path:
    return Path(settings.data_dir)


def resolve(rel_path: str) -> Path:
    """把 data/ 相对路径解析为绝对路径（防穿越）。只解析，不创建任何东西。"""
    base = data_root().resolve()
    p = (base / rel_path).resolve()
    if not p.is_relative_to(base):
        raise ValueError(f"path escapes data dir: {rel_path}")
    return p


def read_bytes(rel_path: str) -> bytes:
    return resolve(rel_path).read_bytes()


def rel_of(p: Path) -> str:
    """绝对路径 → data/ 相对路径（posix 风格）。"""
    return p.resolve().relative_to(data_root().resolve()).as_posix()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_file_by_hash(directory: Path, sha: str) -> Path | None:
    """在目录内（非递归）找 sha256 匹配的文件（用户改名的自愈定位用）。"""
    if not sha or not directory.is_dir():
        return None
    for p in sorted(directory.iterdir()):
        if not p.is_file() or p.suffix in (".tmp",):
            continue
        if ".conflict-" in p.name:
            continue
        try:
            if sha256_file(p) == sha:
                return p
        except OSError:
            continue
    return None


# ---------------- 临时暂存区（prepare → run_ingest 之间） ----------------

def incoming_dir() -> Path:
    from app.core import paths

    d = paths.notes_dir() / "_incoming"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_incoming(data: bytes) -> tuple[str, bool]:
    """原件落暂存区，按 sha256 命名（天然去重）。返回 (相对路径, 是否新写入)。"""
    h = hashlib.sha256(data).hexdigest()
    p = incoming_dir() / h
    if p.exists():
        return f"notes/_incoming/{h}", False
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)
    return f"notes/_incoming/{h}", True
