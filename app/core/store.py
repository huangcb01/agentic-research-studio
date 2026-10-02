"""Content-addressed raw file store (sha256). Atomic writes: tmp + rename."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.config import settings


def raw_root() -> Path:
    p = Path(settings.data_dir) / "raw"
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_bytes(data: bytes, filename: str) -> tuple[str, bool]:
    """返回 (相对路径, 是否新写入)。"""
    h = hashlib.sha256(data).hexdigest()
    p = raw_root() / h[:2] / h
    if p.exists():
        return f"raw/{h[:2]}/{h}", False
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)
    return f"raw/{h[:2]}/{h}", True


def save_file(path: str | Path, filename: str) -> tuple[str, bool]:
    return save_bytes(Path(path).read_bytes(), filename)


def resolve(rel_path: str) -> Path:
    """把 data/ 相对路径解析为绝对路径（防穿越）。不存在的目录自动创建（与 paths._ensure 一致；文件路径不受影响）。"""
    base = Path(settings.data_dir).resolve()
    p = (base / rel_path).resolve()
    if not p.is_relative_to(base):
        raise ValueError(f"path escapes data dir: {rel_path}")
    if not p.exists():
        p.mkdir(parents=True, exist_ok=True)
    return p


def read_bytes(rel_path: str) -> bytes:
    return resolve(rel_path).read_bytes()
