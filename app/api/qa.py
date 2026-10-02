"""QA API：会话 + SSE 流式问答（步骤时间线 + 最终答案 + 已核验引用）。"""

from __future__ import annotations

import asyncio
import threading

from fastapi import APIRouter, HTTPException
from sse_starlette.sse import EventSourceResponse

from app.core import db, util
from app.qa import agent

router = APIRouter()


@router.post("/sessions")
def create_session(body: dict | None = None):
    sid = util.new_id("q_")
    title = (body or {}).get("title", "")
    db.x("INSERT INTO qa_sessions(id, title, created_at) VALUES (?,?,?)", (sid, title, util.utcnow()))
    return {"session_id": sid}


@router.get("/sessions")
def list_sessions():
    return {"sessions": db.q("SELECT id, title, created_at FROM qa_sessions ORDER BY created_at DESC")}


@router.get("/sessions/{sid}")
def get_session(sid: str):
    s = db.one("SELECT * FROM qa_sessions WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "session not found")
    # ts 为秒级精度，同秒多条消息排序不确定，rowid（插入序）兜底保证稳定
    msgs = db.q("SELECT role, content, citations, steps, ts FROM qa_messages WHERE session_id=? ORDER BY ts, rowid", (sid,))
    return {**s, "messages": msgs}


@router.post("/sessions/{sid}/ask")
def ask(sid: str, body: dict):
    if not db.one("SELECT id FROM qa_sessions WHERE id=?", (sid,)):
        raise HTTPException(404, "session not found")
    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(400, "question required")
    scope = body.get("scope") or {}
    depth = body.get("depth", "fast")
    max_turns = 4 if depth == "fast" else 12

    db.x(
        "INSERT INTO qa_messages(id,session_id,role,scope,content,citations,steps,ts) VALUES (?,?,?,?,?,?,?,?)",
        (util.new_id("m_"), sid, "user", util.dumps(scope), question, "[]", "[]", util.utcnow()),
    )
    if not (db.one("SELECT title FROM qa_sessions WHERE id=?", (sid,)) or {}).get("title"):
        db.x("UPDATE qa_sessions SET title=? WHERE id=?", (question[:40], sid))
    return EventSourceResponse(_stream(sid, question, scope, max_turns))


async def _stream(sid: str, question: str, scope: dict, max_turns: int):
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    cancel = threading.Event()

    def on_event(ev: dict) -> None:
        loop.call_soon_threadsafe(q.put_nowait, {"event": "step", "data": util.dumps(ev)})

    def worker() -> None:
        try:
            result = agent.ask(question, scope, max_turns, on_event=on_event, cancel=cancel)
            db.x(
                "INSERT INTO qa_messages(id,session_id,role,scope,content,citations,steps,ts) VALUES (?,?,?,?,?,?,?,?)",
                (util.new_id("m_"), sid, "assistant", util.dumps(scope), result.get("answer", ""),
                 util.dumps(result.get("citations", [])), util.dumps(result.get("steps", [])), util.utcnow()),
            )
            done = {"answer": result.get("answer", ""), "citations": result.get("citations", []),
                    "truncated": result.get("truncated", False)}
            loop.call_soon_threadsafe(q.put_nowait, {"event": "done", "data": util.dumps(done)})
        except Exception as e:
            loop.call_soon_threadsafe(q.put_nowait, {"event": "error", "data": str(e)})
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    fut = loop.run_in_executor(None, worker)
    try:
        while True:
            ev = await q.get()
            if ev is None:
                break
            yield ev
    except asyncio.CancelledError:
        # 客户端断开 → 通知 worker 在下一轮工具循环前退出（部分结果仍入库）
        cancel.set()
        raise
    finally:
        cancel.set()
    await fut


@router.post("/global")
def ask_global(body: dict):
    """全局型问答：分类树 map-reduce 的库级综合（不进范围约束）。"""
    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(400, "question required")
    sid = util.new_id("q_")
    db.x("INSERT INTO qa_sessions(id, title, created_at) VALUES (?,?,?)", (sid, "全局：" + question[:32], util.utcnow()))
    db.x(
        "INSERT INTO qa_messages(id,session_id,role,scope,content,citations,steps,ts) VALUES (?,?,?,?,?,?,?,?)",
        (util.new_id("m_"), sid, "user", "{}", question, "[]", "[]", util.utcnow()),
    )
    return EventSourceResponse(_stream_global(sid, question))


async def _stream_global(sid: str, question: str):
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    cancel = threading.Event()

    def on_event(ev: dict) -> None:
        loop.call_soon_threadsafe(q.put_nowait, {"event": "step", "data": util.dumps(ev)})

    def worker() -> None:
        try:
            result = agent.global_ask(question, on_event=on_event, cancel=cancel)
            db.x(
                "INSERT INTO qa_messages(id,session_id,role,scope,content,citations,steps,ts) VALUES (?,?,?,?,?,?,?,?)",
                (util.new_id("m_"), sid, "assistant", '{"global": true}', result.get("answer", ""),
                 util.dumps(result.get("citations", [])), util.dumps(result.get("steps", [])), util.utcnow()),
            )
            done = {"answer": result.get("answer", ""), "citations": result.get("citations", []),
                    "truncated": result.get("truncated", False)}
            loop.call_soon_threadsafe(q.put_nowait, {"event": "done", "data": util.dumps(done)})
        except Exception as e:
            loop.call_soon_threadsafe(q.put_nowait, {"event": "error", "data": str(e)})
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    fut = loop.run_in_executor(None, worker)
    try:
        while True:
            ev = await q.get()
            if ev is None:
                break
            yield ev
    except asyncio.CancelledError:
        # 客户端断开 → 通知 worker 在下一轮 map 前退出（部分步骤仍入库）
        cancel.set()
        raise
    finally:
        cancel.set()
    await fut
