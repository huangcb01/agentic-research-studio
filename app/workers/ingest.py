"""Worker：材料入库（本地文件或 URL → 解析 → 去重 → 建来源 → 分段+嵌入 → 笔记 → 分类）。

等价于 Web 的 /api/sources/upload 与 /api/sources/url，供 MCP kb_ingest_file 触发：
python -m app.workers.ingest --job-id J (--path FILE | --url URL) [--type T] [--external-id ID]
"""

from __future__ import annotations

import logging
from pathlib import Path


def _body(job_id: str, path: str, url: str, source_type: str, external_id: str) -> dict:
    from app.core import netguard, tasks
    from app.ingest import pipeline

    if path and url:
        raise ValueError("path 与 url 不能同时指定")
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
        raise ValueError("必须提供 path 或 url")

    tasks.set_progress(job_id, 0.05, f"解析 {filename}")
    res = pipeline.prepare(data, filename, source_type, external_id, furl)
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
    ap.add_argument("--type", default="", dest="source_type")
    ap.add_argument("--external-id", default="")
    a = ap.parse_args()

    def body(job_id: str = "") -> dict:
        return _body(job_id, a.path, a.url, a.source_type, a.external_id)

    base.run_job(a.job_id, body)


if __name__ == "__main__":
    main()
