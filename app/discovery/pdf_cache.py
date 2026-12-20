"""论文 PDF 的本地缓存：要在 Paseo 的文件标签页里看 PDF，需要一份本地文件。

已入库的论文用来源原件，不经过这里；未入库的按需下载到
data/cache/radar-pdf/<key>/<external_id>.pdf（文件名即标签页标题）。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.core import paths
from app.discovery.sources import arxiv

log = logging.getLogger("kb.pdf_cache")

_TIMEOUT = httpx.Timeout(45.0, connect=10.0)


def _file_stem(external_id: str) -> str:
    """external_id → 可做文件名的形式；其余字符换成 -。"""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", external_id.strip()).strip("-.")
    return stem or "paper"


def cache_path(external_id: str) -> Path:
    key = hashlib.sha256(external_id.encode()).hexdigest()[:24]
    return paths.data_dir() / "cache" / "radar-pdf" / key / f"{_file_stem(external_id)}.pdf"


def _download(url: str) -> bytes:
    """下载论文 PDF。网络设置与论文图提取一致；arXiv 的请求排进雷达的节流队列。"""
    proxy = (settings.arxiv_proxy or "").strip() or None
    if urlparse(url).netloc.endswith("arxiv.org"):
        arxiv._throttle()
    r = httpx.get(
        url,
        headers={"User-Agent": settings.arxiv_user_agent},
        timeout=_TIMEOUT,
        follow_redirects=True,
        proxy=proxy,
        trust_env=not bool(proxy),
    )
    r.raise_for_status()
    if not r.content.startswith(b"%PDF"):
        raise ValueError("下载内容不是 PDF")
    return r.content


def local_pdf(external_id: str, pdf_url: str) -> Path:
    """本地 PDF：缓存里有就直接用，没有就下载。下载失败抛异常，由调用方转成 HTTP 错误。"""
    target = cache_path(external_id)
    if target.is_file() and target.stat().st_size > 0:
        return target
    content = _download(pdf_url)
    target.parent.mkdir(parents=True, exist_ok=True)
    # 先写临时文件再原子替换：并发点击也不会读到半截文件
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(content)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return target
