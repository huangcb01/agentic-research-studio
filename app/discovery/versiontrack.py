"""arXiv 版本跟踪：已入库论文出新版 → 提醒（推荐流）+ 变更 diff 摘要（agent:VERSION_DIFF）。

版本信息存在 sources.meta["arxiv_version"]；对比 export API 的最新版本。
离线/无网时静默跳过（记录事件），不阻塞其他任务。
"""

from __future__ import annotations

import json
import logging
import re
import time

from app.agents.prompts import VERSION_DIFF_SYS
from app.core import db, llm, util
from app.discovery.sources import arxiv

log = logging.getLogger("kb.versiontrack")

# 兼容新式（2401.12345）与旧式（cs/0301001、hep-th/0301001、q-bio.NC/0301001）arXiv id
_ARXIV_ID = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})$", re.IGNORECASE)


def _tracked_sources() -> list[dict]:
    out = []
    for s in db.q("SELECT id, external_id, title, meta FROM sources"):
        if s["external_id"] and _ARXIV_ID.match(s["external_id"]):
            out.append(s)
    return out


def _stored_version(s: dict) -> int:
    meta = util.jloads(s.get("meta") or "", {})
    v = meta.get("arxiv_version")
    return int(v) if isinstance(v, int) else 0


def _ensure_paper(s: dict, info: dict) -> str:
    """papers 表是 recommendations 的 FK 上游：没有登记就补一条最小记录。"""
    prow = db.one("SELECT id FROM papers WHERE external_id=?", (s["external_id"],))
    if prow:
        return prow["id"]
    pid = util.new_id("p_")
    db.x(
        "INSERT INTO papers(id, external_id, origin, title, authors, abstract, url, pdf_url, venue, published, meta) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (pid, s["external_id"], "arxiv", s.get("title", ""), s.get("authors", ""), info.get("abstract", ""),
         f"https://arxiv.org/abs/{s['external_id']}", "", "arXiv", "", "{}"),
    )
    return pid


def check_all(job_id: str = "") -> dict:
    from app.core import tasks

    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    srcs = _tracked_sources()
    if not srcs:
        return {"checked": 0, "updated": 0, "failed": 0}
    prog(0.2, f"检查 {len(srcs)} 篇 arXiv 论文版本")

    updated: list[str] = []
    failed = 0
    for i, s in enumerate(srcs):
        if i > 0:
            time.sleep(3)  # arXiv 要求相邻请求 ~3s 间隔；最后一篇之后不再 sleep
        try:
            info = arxiv.version_info(s["external_id"])
        except Exception as e:
            log.warning("version check failed for %s: %s", s["external_id"], e)
            failed += 1
            continue
        if not info:
            continue
        latest = info.get("latest_version", 1)
        old = _stored_version(s)
        meta = util.jloads(s.get("meta") or "", {})
        if latest > old:
            diff = _diff_summary(s, info)
            meta["arxiv_version"] = latest
            db.x("UPDATE sources SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), s["id"]))
            paper_id = _ensure_paper(s, info)
            db.x(
                "INSERT INTO recommendations(id, run_id, paper_id, score, reasons, note_id, status, feedback, ts) "
                "VALUES (?,?,?,?,?, '', 'pushed', ?, ?)",
                (
                    util.new_id("rec_"), "version-check", paper_id, 100 + latest,
                    util.dumps({"tldr": f"版本更新 v{old or '?'} → v{latest}", "why_you": diff, "version": latest}),
                    "{}", util.utcnow(),
                ),
            )
            updated.append(s["external_id"])
            db.record_event("agent:versiontrack", "version-updated", s["id"], {"from": old, "to": latest})
        else:
            meta["arxiv_version"] = latest
            db.x("UPDATE sources SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), s["id"]))
        prog(0.2 + 0.7 * (i + 1) / len(srcs), f"已检查 {i + 1}/{len(srcs)}")
    prog(1.0, "完成")
    if failed:
        # 限流/失败时检查只完成一半，显式留事件，避免被误读为"无更新"
        db.record_event("agent:versiontrack", "version-check-failed", "", {"failed": failed, "of": len(srcs)})
    return {"checked": len(srcs), "updated": updated, "failed": failed}


def _diff_summary(s: dict, info: dict) -> str:
    """旧摘要（库内 papers 表或来源标题）vs 新版本摘要 → 2-3 句中文概括。"""
    old_abstract = (db.one("SELECT abstract FROM papers WHERE external_id=?", (s["external_id"],)) or {}).get("abstract", "")
    new_abstract = info.get("abstract", "")
    if not old_abstract or old_abstract == new_abstract:
        return "（新版本摘要未获取，无法对比）"
    user = f"OLD:\n{old_abstract[:800]}\nNEW:\n{new_abstract[:800]}\nEND"
    try:
        res = llm.get_cheap().chat(
            [{"role": "system", "content": VERSION_DIFF_SYS}, {"role": "user", "content": user}], temperature=0.2
        )
        if res.content and res.content.strip():
            return res.content.strip()
    except Exception as e:
        log.debug("LLM 版本 diff 摘要失败（回退固定文案）: %s", e)
    return "摘要有变化（详见新版 PDF）。"


def ensure_version_meta(source_id: str, external_id: str) -> None:
    """入库时为 arXiv 来源记录初始版本号（尽力而为）。"""
    if not external_id or not _ARXIV_ID.match(external_id):
        return
    info = arxiv.version_info(external_id)
    if not info:
        return
    s = db.one("SELECT meta FROM sources WHERE id=?", (source_id,))
    if not s:
        return
    meta = util.jloads(s.get("meta") or "", {})
    meta["arxiv_version"] = info.get("latest_version", 1)
    db.x("UPDATE sources SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), source_id))
