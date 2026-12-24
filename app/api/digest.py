"""每日雷达 API：最新摘要 / 历史 / 手动触发 / 反馈 / 画像。"""

from __future__ import annotations

import base64
import logging
import mimetypes

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.core import db, tasks, util
from app.discovery import digest, profile

router = APIRouter()
log = logging.getLogger("kb.api.digest")


@router.get("/latest")
def latest(limit: int = 20):
    return digest.latest(limit)


@router.get("/history")
def history(limit: int = 30):
    return {"items": digest.history(limit)}


@router.get("/updates")
def version_updates(limit: int = 20):
    """arXiv 版本更新提醒（versiontrack 产出）。"""
    rows = db.q(
        """SELECT r.id, r.reasons, r.score, r.ts, p.title, p.external_id, s.id AS source_id
           FROM recommendations r
           LEFT JOIN papers p ON p.id = r.paper_id
           LEFT JOIN sources s ON s.external_id = p.external_id
           WHERE r.run_id='version-check' ORDER BY r.ts DESC LIMIT ?""",
        (limit,),
    )
    items = []
    for r in rows:
        reasons = util.jloads(r["reasons"], {})
        items.append({"id": r["id"], "ts": r["ts"], "title": r.get("title") or "", "source_id": r.get("source_id") or "",
                      "tldr": reasons.get("tldr", ""), "why_you": reasons.get("why_you", "")})
    return {"updates": items}


@router.post("/run")
def run():
    jid = tasks.submit("radar", digest.run, agent="radar")
    return {"job_id": jid, "status": "processing"}


@router.post("/feedback")
def feedback(body: dict):
    if not body.get("rec_id") or not body.get("status"):
        raise HTTPException(400, "rec_id and status required")
    try:
        return digest.feedback(body["rec_id"], body["status"], body.get("terms"), body.get("note", ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/{rec_id}/figures")
def figures(rec_id: str):
    """按需提取论文 PDF 中的候选图，首次访问异步下载和解析。"""
    row = db.one(
        "SELECT r.id, p.external_id, p.pdf_url, p.title, p.abstract FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.id=?",
        (rec_id,),
    )
    if not row:
        raise HTTPException(404, "recommendation not found")
    from app.discovery import figures as figure_service

    state = figure_service.status(row["external_id"], rec_id)
    if state.get("status") == "idle":
        if not row.get("pdf_url"):
            return {"status": "error", "rec_id": rec_id, "error": "论文没有 PDF 地址", "items": []}
        from app.workers import base

        jid = base.launch("radar-figures", "--rec-id", rec_id, agent="radar-figures")
        return {"status": "processing", "rec_id": rec_id, "job_id": jid, "items": []}
    if state.get("status") == "ready":
        from app.discovery import figures as figure_service

        # 旧缓存可能包含“图注所在整页”的兜底项；雷达只展示真正提取出的图片。
        state["items"] = [x for x in state.get("items", []) if x.get("kind") in {"image", "html_image", "html_svg", "pdf_crop"}]
        preview_count = 0
        for item in state.get("items", []):
            item["url"] = f"/api/digest/{rec_id}/figures/file/{item['filename']}"
            if preview_count < 2:
                path = figure_service.file_path(row["external_id"], item["filename"])
                if path:
                    try:
                        item["preview_data_url"] = figure_service.preview_data_url(path)
                        preview_count += 1
                    except Exception as e:
                        log.debug("figure preview failed for %s: %s", item.get("filename"), e)
        # 图所在缓存目录的绝对路径：Paseo 插件据此用内置文件查看器打开原图（客户端再拼 filename）。
        state["dir"] = str(figure_service.dir_of(row["external_id"]))
    return state


@router.get("/{rec_id}/pdf")
def paper_pdf(rec_id: str):
    """论文 PDF 的本地副本路径：已入库给来源原件，否则按需下载到缓存。

    Paseo 的内置浏览器渲染不了 PDF，插件据此把本地文件放进文件标签页打开。"""
    from app.discovery import pdf_cache

    row = db.one(
        "SELECT p.external_id, p.pdf_url, s.id AS source_id FROM recommendations r "
        "JOIN papers p ON p.id=r.paper_id LEFT JOIN sources s ON s.external_id=p.external_id "
        "WHERE r.id=?",
        (rec_id,),
    )
    if not row:
        raise HTTPException(404, "recommendation not found")
    if row.get("source_id"):
        from app.notes import attachments

        resolved = attachments.resolve_file(row["source_id"])
        if resolved and resolved[1].lower().endswith(".pdf"):
            return {"path": resolved[1]}
    if not row.get("pdf_url"):
        raise HTTPException(404, "论文没有 PDF 地址")
    try:
        return {"path": str(pdf_cache.local_pdf(row["external_id"], row["pdf_url"]))}
    except Exception as e:
        log.warning("paper pdf download failed for %s: %s", rec_id, e)
        raise HTTPException(502, f"PDF 下载失败：{e}") from e


@router.get("/{rec_id}/figures/file/{filename}")
def figure_file(rec_id: str, filename: str):
    row = db.one(
        "SELECT p.external_id FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.id=?",
        (rec_id,),
    )
    if not row:
        raise HTTPException(404, "recommendation not found")
    from app.discovery import figures as figure_service

    path = figure_service.file_path(row["external_id"], filename)
    if not path:
        raise HTTPException(404, "figure not found")
    return FileResponse(path)


@router.get("/{rec_id}/figures/data/{filename}")
def figure_data(rec_id: str, filename: str):
    """返回 data URL，供跨 WSL/Windows 的 Paseo 客户端直接渲染。"""
    row = db.one(
        "SELECT p.external_id FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.id=?",
        (rec_id,),
    )
    if not row:
        raise HTTPException(404, "recommendation not found")
    from app.discovery import figures as figure_service

    path = figure_service.file_path(row["external_id"], filename)
    if not path:
        raise HTTPException(404, "figure not found")
    # Paseo 的 React Native Image 对超大的 PNG data URL 解码不稳定；返回 JPEG
    # 缩略数据，仍保留原始 PNG 文件接口供下载。
    try:
        import fitz

        pix = fitz.Pixmap(str(path))
        if pix.alpha:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        if pix.width > 1600:
            scale = 1600 / pix.width
            pix = fitz.Pixmap(pix, 1600, max(1, int(pix.height * scale)))
        raw = pix.tobytes("jpeg", jpg_quality=85)
        mime = "image/jpeg"
    except Exception:
        raw = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
    data = base64.b64encode(raw).decode("ascii")
    return {"data_url": f"data:{mime};base64,{data}"}


@router.get("/profile")
def get_profile():
    return {"profile": profile.get(), "drift": profile.drift()}


@router.post("/profile/pin")
def pin(body: dict):
    profile.set_pinned(body.get("terms", []))
    return {"ok": True, "profile": profile.get()}


@router.get("/{rec_id}/ask")
def paper_qa_session(rec_id: str):
    """取该推荐的论文问答会话（含历史），用于前端原地恢复对话。"""
    return digest.paper_qa_session(rec_id)


@router.post("/{rec_id}/ask")
def paper_qa_ask(rec_id: str, body: dict):
    """论文多轮追问：每条推荐一个持久会话，服务端维护历史。"""
    try:
        return digest.ask_paper(rec_id, body.get("question", ""), body.get("session_id", ""))
    except ValueError as e:
        raise HTTPException(404 if "not found" in str(e) else 400, str(e)) from e
