"""按需从论文 PDF 提取图像/图注页面，供论文雷达折叠展示。"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from pathlib import Path

import httpx

from app.config import settings
from app.core import paths

log = logging.getLogger("kb.figures")

_CAPTION_RE = re.compile(r"(?im)^\s*(?:figure|fig\.?|图)\s*\d+[.:：\s]")
_MAX_ITEMS = 80
_STALE_LOCK_SECONDS = 30 * 60


def _dir(external_id: str) -> Path:
    import hashlib

    key = hashlib.sha256(external_id.encode()).hexdigest()[:24]
    out = paths.data_dir() / "cache" / "radar-figures" / key
    out.mkdir(parents=True, exist_ok=True)
    return out


def _manifest_path(external_id: str) -> Path:
    return _dir(external_id) / "manifest.json"


def _lock_path(external_id: str) -> Path:
    return _dir(external_id) / "extract.lock"


def _read_manifest(external_id: str) -> dict | None:
    p = _manifest_path(external_id)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def status(external_id: str, rec_id: str) -> dict:
    manifest = _read_manifest(external_id)
    if manifest:
        return {**manifest, "rec_id": rec_id}
    lock = _lock_path(external_id)
    if lock.exists():
        try:
            if time.time() - lock.stat().st_mtime > _STALE_LOCK_SECONDS:
                lock.unlink(missing_ok=True)
            else:
                return {"status": "processing", "rec_id": rec_id}
        except OSError:
            return {"status": "processing", "rec_id": rec_id}
    return {"status": "idle", "rec_id": rec_id}


def _write_manifest(external_id: str, data: dict) -> None:
    p = _manifest_path(external_id)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _take_lock(external_id: str) -> bool:
    p = _lock_path(external_id)
    try:
        p.touch(exist_ok=False)
        return True
    except FileExistsError:
        try:
            if time.time() - p.stat().st_mtime > _STALE_LOCK_SECONDS:
                p.unlink(missing_ok=True)
                p.touch(exist_ok=False)
                return True
        except OSError:
            pass
        return False


def _release_lock(external_id: str) -> None:
    _lock_path(external_id).unlink(missing_ok=True)


def extract(external_id: str, pdf_url: str, rec_id: str, job_id: str = "") -> dict:
    """下载并提取一篇论文的候选图；重复任务安全退出。"""
    from app.core import tasks

    if _read_manifest(external_id):
        return _read_manifest(external_id) or {"status": "ready", "rec_id": rec_id}
    if not _take_lock(external_id):
        return {"status": "processing", "rec_id": rec_id}
    try:
        if job_id:
            tasks.set_progress(job_id, 0.1, "下载论文 PDF")
        proxy = (settings.arxiv_proxy or "").strip() or None
        r = httpx.get(
            pdf_url,
            headers={"User-Agent": settings.arxiv_user_agent},
            timeout=120,
            follow_redirects=True,
            proxy=proxy,
            trust_env=not bool(proxy),
        )
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise ValueError("下载内容不是 PDF")
        if job_id:
            tasks.set_progress(job_id, 0.35, "扫描 PDF 图像与图注")
        result = _extract_pdf(r.content, external_id, rec_id)
        _write_manifest(external_id, result)
        return result
    except Exception as e:
        log.warning("figure extraction failed for %s: %s", external_id, e)
        result = {"status": "error", "rec_id": rec_id, "error": str(e)[:300], "items": []}
        _write_manifest(external_id, result)
        return result
    finally:
        _release_lock(external_id)


def _extract_pdf(data: bytes, external_id: str, rec_id: str) -> dict:
    import fitz

    out_dir = _dir(external_id)
    doc = fitz.open(stream=data, filetype="pdf")
    items: list[dict] = []
    seen_xrefs: set[int] = set()
    image_index = 0
    page_index = 0
    try:
        for pno, page in enumerate(doc):
            text = page.get_text("text") or ""
            captions = [line.strip() for line in text.splitlines() if _CAPTION_RE.match(line)]
            caption = " ".join(captions[:2])[:260]
            if caption and page_index < 30:
                pix = page.get_pixmap(matrix=fitz.Matrix(1.35, 1.35), alpha=False)
                filename = f"page-{pno + 1}.png"
                pix.save(str(out_dir / filename))
                items.append({
                    "kind": "page", "page": pno + 1, "caption": caption,
                    "filename": filename, "width": pix.width, "height": pix.height,
                })
                page_index += 1
            for image in page.get_images(full=True):
                if len(items) >= _MAX_ITEMS:
                    break
                xref = int(image[0])
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                try:
                    blob = doc.extract_image(xref)
                    width, height = int(blob.get("width", 0)), int(blob.get("height", 0))
                    if width < 180 or height < 120 or width * height < 50_000:
                        continue
                    ext = blob.get("ext") or "png"
                    filename = f"image-{image_index}.{ext}"
                    (out_dir / filename).write_bytes(blob["image"])
                    items.append({
                        "kind": "image", "page": pno + 1, "caption": caption,
                        "filename": filename, "width": width, "height": height,
                    })
                    image_index += 1
                except Exception as e:
                    log.debug("skip PDF image xref=%s: %s", xref, e)
    finally:
        doc.close()
    return {"status": "ready", "rec_id": rec_id, "items": items}


def file_path(external_id: str, filename: str) -> Path | None:
    """只允许返回 manifest 中已登记的文件，防止路径穿越。"""
    manifest = _read_manifest(external_id) or {}
    allowed = {str(x.get("filename")) for x in manifest.get("items", []) if isinstance(x, dict)}
    if filename not in allowed or Path(filename).name != filename:
        return None
    p = _dir(external_id) / filename
    return p if p.is_file() else None


def preview_data_url(path: Path) -> str:
    """返回小尺寸 JPEG data URL，适合直接随面板列表传输。"""
    import fitz

    pix = fitz.Pixmap(str(path))
    if pix.alpha:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    if pix.width > 320:
        scale = 320 / pix.width
        pix = fitz.Pixmap(pix, 320, max(1, int(pix.height * scale)))
    raw = pix.tobytes("jpeg", jpg_quality=50)
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
