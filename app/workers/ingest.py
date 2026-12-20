"""Worker：材料入库（本地文件 / URL / arXiv ID → 解析 → 去重 → 建来源 → 分段+嵌入 → 笔记 → 分类）。

等价于 Web 的 /api/sources/upload、/api/sources/url 与 /api/sources/arxiv，供 MCP kb_ingest_file 触发：
python -m app.workers.ingest --job-id J (--path FILE | --url URL | --arxiv-id ID) [--type T] [--external-id ID]
"""

from __future__ import annotations

import logging
import re
from pathlib import Path


def _fetch_arxiv(arxiv_id: str) -> tuple[bytes, str, str, str, str, str]:
    import xml.etree.ElementTree as ET

    import httpx

    aid = re.sub(r"(?i)^arxiv:", "", arxiv_id.strip())
    aid = re.sub(r"v\d+$", "", aid)
    if not aid:
        raise ValueError("arxiv_id 不能为空")

    title, authors = "", ""
    try:
        meta = httpx.get(f"https://export.arxiv.org/api/query?id_list={aid}", timeout=30).text
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entry = ET.fromstring(meta).find("a:entry", ns)
        if entry is not None:
            title = " ".join((entry.findtext("a:title", default="", namespaces=ns) or "").split())
            authors = "; ".join(a.findtext("a:name", default="", namespaces=ns) for a in entry.findall("a:author", ns))
    except Exception as e:
        logging.getLogger(__name__).debug("arxiv metadata fetch failed (best-effort): %s", e)

    pdf = httpx.get(f"https://export.arxiv.org/pdf/{aid}", timeout=90, follow_redirects=True)
    pdf.raise_for_status()
    return pdf.content, f"{aid}.pdf", aid, f"https://arxiv.org/abs/{aid}", title, authors


def _body(job_id: str, path: str, url: str, source_type: str, external_id: str, arxiv_id: str = "") -> dict:
    from app.core import db, netguard, tasks
    from app.ingest import pipeline

    given = [bool(path), bool(url), bool(arxiv_id)]
    if sum(given) != 1:
        raise ValueError("必须且只能提供 path、url、arxiv_id 之一")

    arxiv_title, arxiv_authors, norm_aid = "", "", ""
    if path:
        p = Path(path).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"文件不存在: {path}")
        data, filename, furl = p.read_bytes(), p.name, ""
    elif url:
        netguard.assert_public_url(url)
        r = netguard.fetch_public(url)
        ct = r.headers.get("content-type", "")
        filename = (url.rstrip("/").split("/")[-1] or "page")[:120]
        data, furl = r.content, url
        if not source_type:
            source_type = "paper" if (ct.startswith("application/pdf") or filename.lower().endswith(".pdf")) else "text"
    else:
        tasks.set_progress(job_id, 0.02, f"下载 arXiv:{arxiv_id}")
        data, filename, norm_aid, furl, arxiv_title, arxiv_authors = _fetch_arxiv(arxiv_id)
        source_type = source_type or "paper"
        external_id = external_id or norm_aid

    tasks.set_progress(job_id, 0.05, f"解析 {filename}")
    res = pipeline.prepare(data, filename, source_type, external_id, furl)
    if arxiv_title:
        target_id = res.get("source_id") or res.get("duplicate_of")
        if target_id:
            db.x("UPDATE sources SET title=?, authors=? WHERE id=?", (arxiv_title, arxiv_authors, target_id))
            res["title"] = arxiv_title
    if norm_aid and "duplicate_of" not in res:
        from app.discovery import versiontrack

        versiontrack.ensure_version_meta(res["source_id"], norm_aid)
    if "duplicate_of" in res:
        return {
            "duplicate_of": res["duplicate_of"],
            "title": res.get("title", ""),
            "note_id": "",
            "segments": 0,
            "note": "重复内容，未重新入库",
        }
    tasks.set_progress(job_id, 0.1, "分段 + 笔记生成")
    out = pipeline.run_ingest(res["source_id"], res["parsed"], job_id=job_id)
    return {"source_id": res["source_id"], "title": res.get("title", ""), **out}


def main() -> None:
    import argparse

    from app.workers import base

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="app.workers.ingest")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--path", default="")
    ap.add_argument("--url", default="")
    ap.add_argument("--arxiv-id", default="")
    ap.add_argument("--type", default="", dest="source_type")
    ap.add_argument("--external-id", default="")
    a = ap.parse_args()

    def body(job_id: str = "") -> dict:
        return _body(job_id, a.path, a.url, a.source_type, a.external_id, a.arxiv_id)

    base.run_job(a.job_id, body)


if __name__ == "__main__":
    main()
