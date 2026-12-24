"""按需从论文 PDF 提取图像/图注页面，供论文雷达折叠展示。"""

from __future__ import annotations

import base64
import html as html_lib
import json
import logging
import re
import shutil
import subprocess
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from app.agents.prompts import FIGURE_SELECT_SYS
from app.config import settings
from app.core import llm, paths, util

log = logging.getLogger("kb.figures")

_CAPTION_RE = re.compile(r"(?im)^\s*(?:figure|fig\.?|图)\s*\d+[.:：\s]")
_CAPTION_NUM_RE = re.compile(r"(?i)^\s*(?:figure|fig\.?|图)\s*(\d+)[.:：]")
_MAX_ITEMS = 80
_STALE_LOCK_SECONDS = 30 * 60
_EXTRACTOR_VERSION = "html-first-v34"


class _HtmlFigureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.figures: list[dict] = []
        self.current: dict | None = None
        self.in_caption = False
        self.caption: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_d = dict(attrs)
        if tag == "figure":
            self.current = {"src": "", "caption": "", "alt": attrs_d.get("aria-label", "") or ""}
        elif tag == "img" and self.current is not None and not self.current.get("src"):
            self.current["src"] = attrs_d.get("src", "") or ""
            self.current["alt"] = attrs_d.get("alt", "") or self.current.get("alt", "")
        elif tag == "figcaption" and self.current is not None:
            self.in_caption = True
            self.caption = []

    def handle_data(self, data: str) -> None:
        if self.in_caption:
            self.caption.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "figcaption":
            self.in_caption = False
            if self.current is not None:
                self.current["caption"] = " ".join("".join(self.caption).split())[:500]
        elif tag == "figure" and self.current is not None:
            if self.current.get("src"):
                self.figures.append(self.current)
            self.current = None


def dir_of(external_id: str) -> Path:
    """一篇论文的图缓存目录：只算路径，不创建。"""
    import hashlib

    key = hashlib.sha256(external_id.encode()).hexdigest()[:24]
    return paths.data_dir() / "cache" / "radar-figures" / key


def _dir(external_id: str) -> Path:
    out = dir_of(external_id)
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
    if manifest and manifest.get("extractor") == _EXTRACTOR_VERSION and (manifest.get("status") != "ready" or manifest.get("items")):
        _force_primary_figure(manifest.get("items", []))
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


def extract(external_id: str, pdf_url: str, rec_id: str, job_id: str = "", title: str = "", abstract: str = "") -> dict:
    """下载并提取一篇论文的候选图；重复任务安全退出。"""
    from app.core import tasks

    cached = _read_manifest(external_id)
    if cached and cached.get("extractor") == _EXTRACTOR_VERSION and (cached.get("status") != "ready" or cached.get("items")):
        return cached
    if not _take_lock(external_id):
        return {"status": "processing", "rec_id": rec_id}
    try:
        if job_id:
            tasks.set_progress(job_id, 0.1, "优先扫描 arXiv HTML 图像")
        try:
            result = _extract_html(external_id, rec_id, title, abstract)
        except Exception as e:
            log.info("arXiv HTML unavailable for %s, falling back to PDF: %s", external_id, e)
            result = {"status": "ready", "rec_id": rec_id, "items": []}
        # HTML 能提供独立 figure/img 资源时，避免下载和扫描 PDF。
        if result.get("items"):
            result = _heuristic_select(result)
            result["extractor"] = _EXTRACTOR_VERSION
            _write_manifest(external_id, result)
            return result
        if job_id:
            tasks.set_progress(job_id, 0.35, "HTML 无独立图像，下载论文 PDF")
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
        if not result.get("items"):
            result = _extract_pdf_caption_pages(r.content, external_id, rec_id)
        result = _heuristic_select(result)
        result["extractor"] = _EXTRACTOR_VERSION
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
    try:
        for pno, page in enumerate(doc):
            text = page.get_text("text") or ""
            captions = [line.strip() for line in text.splitlines() if _CAPTION_RE.match(line)]
            caption = " ".join(captions[:2])[:260]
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


def _extract_pdf_caption_pages(data: bytes, external_id: str, rec_id: str) -> dict:
    """矢量图没有嵌入位图时，按 PDF 图注定位并裁剪图所在区域。"""
    import fitz

    out_dir = _dir(external_id)
    doc = fitz.open(stream=data, filetype="pdf")
    items: list[dict] = []
    try:
        for pno, page in enumerate(doc):
            blocks = page.get_text("blocks")
            for block in blocks:
                text = " ".join((block[4] or "").split())
                match = _CAPTION_NUM_RE.match(text)
                if not match or len(items) >= _MAX_ITEMS:
                    continue
                number = int(match.group(1))
                y0 = float(block[1])
                # 用 PDF drawing 的连通区域定位图本身，避免把图上方的其他内容带进来。
                clip = _pdf_figure_rect(page, y0)
                if clip is None:
                    top = max(0.0, y0 - min(520.0, page.rect.height * 0.72))
                    clip = fitz.Rect(0, top, page.rect.width, max(top + 1, y0 - 6))
                pix = page.get_pixmap(matrix=fitz.Matrix(3.0, 3.0), clip=clip, alpha=False)
                filename = f"pdf-fig-{number}-{pno + 1}.png"
                pix.save(str(out_dir / filename))
                _trim_white_border(out_dir / filename)
                try:
                    from PIL import Image

                    with Image.open(out_dir / filename) as trimmed:
                        width, height = trimmed.width, trimmed.height
                except Exception:
                    width, height = pix.width, pix.height
                items.append({"kind": "pdf_crop", "page": pno + 1, "caption": text,
                              "filename": filename, "width": width, "height": height})
    finally:
        doc.close()
    return {"status": "ready", "rec_id": rec_id, "source": "arxiv-pdf", "items": items}


def _pdf_figure_rect(page, caption_y0: float):
    """选取紧邻图注上方的 PDF 绘图连通区域。"""
    import fitz

    rects = [d.get("rect") for d in page.get_drawings() if d.get("rect") and d["rect"].y1 < caption_y0 - 3]
    rects = [r for r in rects if r.y1 > max(0, caption_y0 - page.rect.height * 0.85)]
    if not rects:
        return None
    groups: list[list] = []
    for rect in rects:
        placed = False
        for group in groups:
            box = group[0]
            # 同一图的背景框、节点框和连线通常相交或相距很近。
            near = not (rect.x0 > box.x1 + 12 or rect.x1 < box.x0 - 12 or rect.y0 > box.y1 + 18 or rect.y1 < box.y0 - 18)
            if near:
                group.append(rect)
                group[0] = fitz.Rect(min(box.x0, rect.x0), min(box.y0, rect.y0), max(box.x1, rect.x1), max(box.y1, rect.y1))
                placed = True
                break
        if not placed:
            groups.append([rect])
    groups.sort(key=lambda g: (g[0].y1, g[0].get_area()), reverse=True)
    box = groups[0][0]
    return fitz.Rect(max(0, box.x0 - 6), max(0, box.y0 - 6), min(page.rect.width, box.x1 + 6), min(caption_y0 - 6, box.y1 + 6))


def _extract_html(external_id: str, rec_id: str, title: str, abstract: str) -> dict:
    """从 arXiv HTML 的 figure/img 资源提取矢量图和 HTML 生成图。"""
    html_url = f"https://arxiv.org/html/{external_id}"
    proxy = (settings.arxiv_proxy or "").strip() or None
    r = httpx.get(html_url, headers={"User-Agent": settings.arxiv_user_agent}, timeout=90,
                  follow_redirects=True, proxy=proxy, trust_env=not bool(proxy))
    r.raise_for_status()
    parser = _HtmlFigureParser()
    parser.feed(r.text)
    out_dir = _dir(external_id)
    items: list[dict] = []
    seen: set[str] = set()
    for i, fig in enumerate(parser.figures[:_MAX_ITEMS]):
        src = str(fig.get("src") or "")
        image_url = urljoin(html_url, src)
        if not image_url or image_url in seen or not urlparse(image_url).netloc.endswith("arxiv.org"):
            continue
        seen.add(image_url)
        try:
            ir = httpx.get(image_url, headers={"User-Agent": settings.arxiv_user_agent}, timeout=60,
                           follow_redirects=True, proxy=proxy, trust_env=not bool(proxy))
            ir.raise_for_status()
            ext = Path(urlparse(image_url).path).suffix.lower().lstrip(".") or "png"
            if ext not in {"png", "jpg", "jpeg", "webp", "svg"}:
                ext = "png"
            filename = f"html-{i}.{ext}"
            (out_dir / filename).write_bytes(ir.content)
            _trim_white_border(out_dir / filename)
            try:
                import fitz

                pix = fitz.Pixmap(str(out_dir / filename))
                width, height = pix.width, pix.height
            except Exception:
                width = height = 0
            items.append({"kind": "html_image", "page": 0, "caption": fig.get("caption") or fig.get("alt") or "",
                          "filename": filename, "source_url": image_url, "width": width, "height": height})
        except Exception as e:
            log.debug("skip HTML figure %s: %s", image_url, e)
    return {"status": "ready", "rec_id": rec_id, "source": "arxiv-html", "items": items}


def _find_chromium() -> str | None:
    """查找本机 Chromium / Chrome 可执行文件（兼容 Playwright 缓存目录）。"""
    found = shutil.which("chromium") or shutil.which("google-chrome")
    if found:
        return found
    pw_cache = Path.home() / ".cache" / "ms-playwright"
    if pw_cache.is_dir():
        for cand in sorted(pw_cache.glob("chromium-*/chrome-linux*/chrome"), reverse=True):
            if cand.is_file():
                return str(cand)
    return None


def _render_svg(svg: str, output: Path) -> None:
    """用 Chromium 渲染 SVG foreignObject 文本；无浏览器时回退 PyMuPDF。"""
    svg = _convert_svg_foreign_objects(svg)
    chrome = _find_chromium()
    if chrome and Path(chrome).is_file():
        import re as _re

        m = _re.search(r"viewBox=\"[^\"]*\s([0-9.]+)[ \t]+([0-9.]+)\"", svg)
        w0, h0 = (float(m.group(1)), float(m.group(2))) if m else (1200.0, 800.0)
        width = min(1600, max(600, int(w0)))
        height = min(3200, max(400, int(width * h0 / max(w0, 1))))
        html_path = output.with_suffix(".html")
        html_doc = (
            "<!doctype html><meta charset='utf-8'>"
            "<style>html,body{margin:0;padding:0;background:white;overflow:hidden}"
            f"svg{{display:block;width:100%;height:100%}}</style>{svg}"
        )
        html_path.write_text(html_doc, encoding="utf-8")
        try:
            subprocess.run(
                [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                 f"--window-size={width},{height}", f"--screenshot={output}", html_path.as_uri()],
                check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if output.is_file() and output.stat().st_size > 0:
                _trim_white_border(output)
                return
        except (OSError, subprocess.SubprocessError) as e:
            log.debug("Chromium SVG render unavailable: %s", e)
        finally:
            html_path.unlink(missing_ok=True)
    import fitz

    doc = fitz.open(stream=svg.encode(), filetype="svg")
    pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
    pix.save(str(output))
    doc.close()


def _render_html_figure(document: str, figure_html: str, output: Path, base_url: str) -> None:
    """用 Windows Edge 渲染带 arXiv CSS 的完整 figure 块。"""
    svg_match = re.search(r"<svg\b[\s\S]*?</svg>", figure_html, flags=re.IGNORECASE)
    if svg_match:
        # SVG foreignObject 在 Edge 的系统主题/父级 CSS 下容易变成深色或错位。
        # 直接按原始 foreignObject 框宽/高转成普通 SVG text，输出稳定的 PNG。
        _render_svg(svg_match.group(0), output)
        _trim_white_border(output)
        return
    edge = "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
    if not Path(edge).is_file():
        raise RuntimeError("Windows Edge not found")
    if _render_full_html_figure(edge, document, figure_html, output, base_url):
        return
    styles = "\n".join(re.findall(r"<style\b[^>]*>[\s\S]*?</style>", document, flags=re.IGNORECASE))
    proxy = (settings.arxiv_proxy or "").strip() or None
    for href in re.findall(r'<link\b[^>]*rel=["\']stylesheet["\'][^>]*href=["\']([^"\']+)', document, flags=re.IGNORECASE):
        if any(skip in href for skip in ("typekit.net", "design-system-components")):
            continue
        try:
            css_url = urljoin(base_url, href)
            css = httpx.get(css_url, headers={"User-Agent": settings.arxiv_user_agent}, timeout=30,
                             follow_redirects=True, proxy=proxy, trust_env=not bool(proxy))
            if css.is_success:
                styles += "\n<style>" + _absolutize_css(css.text, css_url) + "</style>"
                for imported in re.findall(r"@import\s+(?:url\()?['\"]([^'\"]+)", css.text, flags=re.IGNORECASE):
                    try:
                        imported_url = urljoin(css_url, imported)
                        nested = httpx.get(imported_url, headers={"User-Agent": settings.arxiv_user_agent}, timeout=30,
                                            follow_redirects=True, proxy=proxy, trust_env=not bool(proxy))
                        if nested.is_success:
                            styles += "\n<style>" + _absolutize_css(nested.text, imported_url) + "</style>"
                    except Exception as nested_error:
                        log.debug("nested HTML figure CSS skipped: %s", nested_error)
        except Exception as e:
            log.debug("HTML figure CSS fetch skipped: %s", e)
    html_path = output.with_suffix(".html")
    html_path.write_text(
        "<!doctype html><html data-theme='light'><head><meta charset='utf-8'>"
        "<style>html,body{margin:0;padding:0;background:#fff;color-scheme:light!important}"
        ":root,:root[data-theme=light]{color-scheme:light only!important;"
        "--background-color:#fff;--text-color:#292929;--image-background-color:#fff}"
        "figure{margin:0!important}.ltx_caption{display:none!important}"
        "svg foreignObject>.ltx_foreignobject_container{width:var(--ltx-fo-width)!important;"
        "height:100%!important;display:flex!important;align-items:center!important;"
        "justify-content:flex-start!important}"
        "svg foreignObject>.ltx_foreignobject_container>.ltx_foreignobject_content{display:block!important;"
        "width:100%!important;line-height:1.2!important;white-space:normal!important;"
        "overflow-wrap:anywhere!important}</style>"
        f"{styles}"
        "<style>html[data-theme=light],html[data-theme=light] body{color-scheme:light!important;"
        "background:#fff!important}</style></head><body>"
        f"{figure_html}</body></html>",
        encoding="utf-8",
    )

    def win_path(path: Path) -> str:
        s = path.resolve().as_posix()
        if s.startswith("/mnt/") and len(s) > 6:
            return f"{s[5].upper()}:{s[6:]}".replace("/", "\\")
        return s

    try:
        subprocess.run(
            [edge, "--headless", "--disable-gpu", "--disable-features=WebContentsForceDark", "--no-sandbox", "--hide-scrollbars",
             "--window-size=1600,1200", f"--screenshot={win_path(output)}", f"file:///{win_path(html_path)}"],
            check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("Edge produced no screenshot")
        _trim_white_border(output)
    finally:
        html_path.unlink(missing_ok=True)


def _render_full_html_figure(edge: str, document: str, figure_html: str, output: Path, base_url: str) -> bool:
    """保留完整 arXiv HTML 的父级 CSS/transform，只显示目标 figure。"""
    match = re.search(r'<figure\b[^>]*\bid=["\']([^"\']+)', figure_html, flags=re.IGNORECASE)
    if not match:
        return False
    figure_id = match.group(1).replace('"', "&quot;")
    base_tag = f"<base href=\"{html_lib.escape(base_url + '/') }\">"
    extra = (
        "<style>html[data-theme=light],html[data-theme=light] body{color-scheme:light!important;"
        "background:#fff!important}html[data-theme=light] svg.ltx_picture{filter:none!important}"
        "html[data-theme=light] [style*=\"--ltx-fill-color:\"]{fill:var(--ltx-fill-color)!important}"
        "html[data-theme=light] [style*=\"--ltx-stroke-color:\"]{stroke:var(--ltx-stroke-color)!important}"
        "html[data-theme=light] [style*=\"--ltx-fg-color:\"]{color:var(--ltx-fg-color)!important;"
        "-webkit-text-fill-color:var(--ltx-fg-color)!important}"
        f"[id=\"{figure_id}\"]{{display:block!important;margin:0!important}}"
        f"[id=\"{figure_id}\"] .ltx_caption{{display:none!important}}</style>"
    )
    full = document.replace("<head>", f"<head>{base_tag}", 1)
    script = (
        "<script>document.addEventListener('DOMContentLoaded',()=>{const f=document.querySelector('[id=\\\""
        + figure_id
        + "\\\"]');if(f){let n=f;while(n&&n.parentElement&&n.parentElement!==document.body){"
        "for(const c of Array.from(n.parentElement.children)){if(c!==n)c.style.display='none';}n=n.parentElement;"
        "}for(const c of Array.from(document.body.children)){if(!c.contains(f))c.style.display='none';}}});</script>"
    )
    full = full.replace("</head>", extra + script + "</head>", 1)
    full = re.sub(r"<html(\b)", r"<html data-theme='light'\1", full, count=1, flags=re.IGNORECASE)
    # 页面脚本会按系统主题重新写入 data-theme=dark；图像渲染只需要 CSS/SVG，移除脚本避免主题被改回深色。
    full = re.sub(r"<script\b[\s\S]*?</script>", "", full, flags=re.IGNORECASE)
    full = full.replace("</head>", script + "</head>", 1)
    html_path = output.with_suffix(".full.html")
    html_path.write_text(full, encoding="utf-8")

    def win_path(path: Path) -> str:
        s = path.resolve().as_posix()
        if s.startswith("/mnt/") and len(s) > 6:
            return f"{s[5].upper()}:{s[6:]}".replace("/", "\\")
        return s

    try:
        subprocess.run(
            [edge, "--headless", "--disable-gpu", "--disable-features=WebContentsForceDark", "--force-light-mode",
             "--no-sandbox", "--hide-scrollbars", "--virtual-time-budget=2000", "--window-size=1600,1200",
             f"--screenshot={win_path(output)}", f"file:///{win_path(html_path)}"],
            check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if output.is_file() and output.stat().st_size > 0:
            _trim_white_border(output)
            return True
    except (OSError, subprocess.SubprocessError) as e:
        log.debug("full HTML figure render unavailable: %s", e)
    finally:
        html_path.unlink(missing_ok=True)
    return False


def _absolutize_css(css: str, base_url: str) -> str:
    """把外部 CSS 的相对字体/资源 URL 改成绝对地址。"""
    def repl(match: re.Match[str]) -> str:
        quote = match.group(1) or ""
        value = match.group(2).strip()
        if value.startswith(("data:", "http://", "https://", "#")):
            return match.group(0)
        return f"url({quote}{urljoin(base_url, value)}{quote})"

    return re.sub(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", repl, css)


def _convert_svg_foreign_objects(svg: str) -> str:
    """把 arXiv LaTeXML 的 foreignObject 文本转成普通 SVG text。

    PyMuPDF/CairoSVG 不支持 foreignObject，直接渲染会只剩方框和连线；浏览器支持，
    但当前 WSL 没有可用的 Chromium 运行库，因此先做一个保守的文本降级。
    """
    pattern = re.compile(r"<foreignObject\b([^>]*)>([\s\S]*?)</foreignObject>", re.IGNORECASE)

    def repl(match: re.Match[str]) -> str:
        attrs, body = match.group(1), match.group(2)
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
        text = " ".join(text.split())
        if not text:
            return ""
        transform = re.search(r'transform="([^"]+)"', attrs)
        style = re.search(r'style="([^"]+)"', attrs)
        font = re.search(r"font-size\s*:\s*([^;]+)", style.group(1) if style else "")
        color = re.search(r"--ltx-fg-color\s*:\s*([^;]+)", body)
        attrs_out = []
        if transform:
            attrs_out.append(f'transform="{transform.group(1)}"')
        if font:
            attrs_out.append(f'font-size="{font.group(1).strip()}"')
        if color:
            attrs_out.append(f'fill="{color.group(1).strip()}"')
        width_match = re.search(r'width="([0-9.]+)', attrs)
        width = float(width_match.group(1)) if width_match else 240.0
        height_match = re.search(r'height="([0-9.]+)', attrs)
        height = float(height_match.group(1)) if height_match else 24.0
        font_match = re.search(r"([0-9.]+)", font.group(1) if font else "10")
        font_size = float(font_match.group(1)) if font_match else 10.0
        max_chars = max(6, int(width / max(1.0, font_size * 0.55)))
        words = text.split()
        lines: list[str] = []
        line = ""
        for word in words:
            # 长公式/标识符也要切开，避免单个 token 撑出 foreignObject 宽度。
            chunks = [word[i : i + max_chars] for i in range(0, len(word), max_chars)] or [word]
            for chunk in chunks:
                if line and len(line) + 1 + len(chunk) > max_chars:
                    lines.append(line)
                    line = ""
                line += (" " if line else "") + chunk
        if line:
            lines.append(line)
        max_lines = max(1, int(height / max(1.0, font_size * 1.2)))
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            if lines:
                lines[-1] = lines[-1][: max(1, max_chars - 1)] + "…"
        dy = "1.2em"
        tspans = "".join(
            f'<tspan x="0" dy="{0 if i == 0 else dy}">{html_lib.escape(value)}</tspan>'
            for i, value in enumerate(lines)
        )
        return f'<text {" ".join(attrs_out)}>{tspans}</text>'

    converted = pattern.sub(repl, svg)
    m = re.search(r'viewBox="[^"]*\s([0-9.]+)[ \t]+([0-9.]+)"', converted)
    if m:
        converted = converted.replace(">", f'><rect width="{m.group(1)}" height="{m.group(2)}" fill="white"/>', 1)
    return converted


def _trim_white_border(path: Path) -> None:
    """裁掉 HTML 图资源周围的纯白画布，减少侧栏中的无效留白。"""
    try:
        from PIL import Image, ImageChops

        with Image.open(path) as img:
            rgb = img.convert("RGB")
            bg = Image.new("RGB", rgb.size, "white")
            diff = ImageChops.difference(rgb, bg).convert("L")
            mask = diff.point(lambda p: 255 if p > 10 else 0)
            bbox = mask.getbbox()
            if not bbox:
                return
            left, top, right, bottom = bbox
            pad = 8
            bbox = (max(0, left - pad), max(0, top - pad), min(rgb.width, right + pad), min(rgb.height, bottom + pad))
            if bbox != (0, 0, rgb.width, rgb.height):
                rgb.crop(bbox).save(path)
    except Exception as e:
        log.debug("white border trim skipped for %s: %s", path, e)


def _select_main_figures(result: dict, title: str, abstract: str) -> dict:
    items = result.get("items", [])
    if not items:
        return result
    lines = [f"{i}. {x.get('caption') or x.get('alt') or '(无图注)'}" for i, x in enumerate(items, 1)]
    try:
        response = llm.get_cheap().chat(
            [{"role": "system", "content": FIGURE_SELECT_SYS},
             {"role": "user", "content": f"TITLE: {title}\nABSTRACT: {abstract[:1800]}\nCANDIDATES:\n" + "\n".join(lines)}],
            temperature=0.0, max_tokens=2048,
        )
        data = util.jloads(response.content or "{}", {})
        main = {int(x) for x in data.get("main", []) if str(x).isdigit()}
        method = {int(x) for x in data.get("method", []) if str(x).isdigit()}
        for i, item in enumerate(items, 1):
            item["main"] = i in main
            item["method"] = i in method
        _force_primary_figure(items)
        result["figure_reason"] = str(data.get("reason") or "")[:300]
    except Exception as e:
        log.debug("figure main selection degraded: %s", e)
    return result


def _heuristic_select(result: dict) -> dict:
    """先给出即时排序，避免等待 reasoning 模型阻塞图片展示。"""
    items = result.get("items", [])
    scored: list[tuple[int, int, dict]] = []
    for i, item in enumerate(items):
        caption = str(item.get("caption") or "").lower()
        score = 0
        if re.search(r"(?:figure|fig\.?|图)\s*1\b", caption):
            score += 8
        if any(w in caption for w in ("overview", "architecture", "pipeline", "method", "framework", "model")):
            score += 5
        if any(w in caption for w in ("attention", "qualitative", "ablation", "result", "benchmark")):
            score -= 1
        scored.append((score, -i, item))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best_score = scored[0][0] if scored else 0
    main = {id(item) for score, _, item in scored if score >= max(3, best_score - 2)}
    if not main and scored:
        main = {id(scored[0][2])}
    if len(main) > 3:
        main = {id(item) for _, _, item in scored[:3]}
    method = {id(item) for score, _, item in scored if score >= 5}
    for item in items:
        item["main"] = id(item) in main
        item["method"] = id(item) in method
    result["items"] = [x[2] for x in scored]
    _force_primary_figure(result["items"])
    result["figure_reason"] = "先按图号、overview/architecture/pipeline/method 等图注规则排序；LLM 判断在后台补充。"
    return result


def _force_primary_figure(items: list[dict]) -> None:
    """图一明确是 overview/pipeline/method 时，硬性保证它优先。"""
    primary = None
    for item in items:
        caption = str(item.get("caption") or "").lower()
        if re.search(r"(?:figure|fig\.?|图)\s*1\b", caption) and any(
            word in caption for word in ("overview", "pipeline", "architecture", "method", "framework")
        ):
            primary = item
            break
    if primary is not None:
        primary["main"] = True
        primary["method"] = True
    items.sort(key=lambda x: (not x.get("main", False), not x.get("method", False)))


def select_main(external_id: str, rec_id: str, title: str, abstract: str) -> dict:
    """后台 LLM 复核主图标记并更新 manifest。"""
    result = _read_manifest(external_id) or {"status": "ready", "rec_id": rec_id, "items": []}
    result = _select_main_figures(result, title, abstract)
    result["extractor"] = _EXTRACTOR_VERSION
    _write_manifest(external_id, result)
    return result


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
    if pix.width > 1600:
        scale = 1600 / pix.width
        pix = fitz.Pixmap(pix, 1600, max(1, int(pix.height * scale)))
    raw = pix.tobytes("jpeg", jpg_quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
