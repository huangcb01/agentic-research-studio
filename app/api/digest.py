"""每日雷达 API：最新摘要 / 历史 / 手动触发 / 反馈 / 画像。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core import db, tasks, util
from app.discovery import digest, profile

router = APIRouter()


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
