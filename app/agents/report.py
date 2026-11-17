"""每周回顾报告：汇总一周动态 + 画像漂移 → 生成可阅读的周报笔记（agent:weekly）。

机制角色：重建兴趣画像（只读取「论文」分类子树中的论文来源），漂移结果进入周报，喂给下周论文雷达。
产出角色：一条 type=report 的笔记（进 notes/ 目录，参与同步与导出）；同一周的周报幂等覆盖。
"""

from __future__ import annotations

import datetime

from app.agents.prompts import WEEKLY_REVIEW_SYS
from app.core import db, llm, tasks, util
from app.discovery import profile
from app.notes import service


def _week_label() -> str:
    iso = datetime.datetime.now(datetime.UTC).isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def _days_ago(n: int) -> str:
    return (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=n)).isoformat(timespec="seconds")


def _collect() -> dict:
    week_ago = _days_ago(7)
    data: dict = {
        "week": _week_label(),
        "new_sources": db.q("SELECT title, authors FROM sources WHERE created_at >= ? ORDER BY created_at", (week_ago,)),
        "new_notes": db.q("SELECT title, type FROM notes WHERE created_at >= ? ORDER BY updated_at", (week_ago,)),
        "updated_notes": db.q("SELECT title FROM notes WHERE updated_at >= ? AND created_at < ?", (week_ago, week_ago)),
        "feedback": db.q("SELECT action, target, ts FROM events WHERE ts >= ? AND action LIKE 'digest-%'", (week_ago,))[-30:],
        "lint": db.q("SELECT kind, COUNT(*) c FROM lint_issues WHERE status='open' GROUP BY kind"),
    }
    data["profile"] = profile.build_profile()  # 重建画像（周报触发长期窗口更新）
    data["drift"] = profile.drift()
    return data


def _llm_md(d: dict) -> str:
    def lines(items: list[dict], key: str = "title") -> str:
        return "\n".join(f"- {i.get(key, '')}" for i in items) or "（无）"

    fb_lines = "\n".join(f"- {i['action']} {i['target']} {i['ts'][:10]}" for i in d["feedback"]) or "（无）"
    user = (
        f"WEEK: {d['week']}\n"
        f"NEW_SOURCES:\n{lines(d['new_sources'])}\n"
        f"NEW_NOTES:\n{lines(d['new_notes'])}\n"
        f"UPDATED_NOTES:\n{lines(d['updated_notes'])}\n"
        f"FEEDBACK:\n{fb_lines}\n"
        f"PROFILE_KEYWORDS: {', '.join(d['profile']['keywords'][:15])}\n"
        f"RISING: {', '.join(d['drift']['rising']) or '（无）'}\n"
        f"STABLE: {', '.join(d['drift']['stable'][:10]) or '（无）'}\n"
        f"LINT_OPEN: {d['lint'] or '（无）'}\n"
    )
    res = llm.get_strong().chat(
        [{"role": "system", "content": WEEKLY_REVIEW_SYS}, {"role": "user", "content": user}], temperature=0.3
    )
    body = (res.content or "").strip() or "（mock）本周动态见上，画像已重建。"
    return f"# 周报 {d['week']}\n\n" + body + "\n"


def _report_md(title: str, body_md: str, created: str) -> str:
    now = util.utcnow()
    fm = (
        f"---\ntitle: {title}\ntype: report\nsource_ids: []\ncategory: \ntags: [周报]\n"
        f"external_id: \ncreated: {created}\nupdated: {now}\n---\n\n"
    )
    return fm + body_md


def run_weekly(job_id: str = "") -> dict:
    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    prog(0.2, "汇总一周动态")
    data = _collect()
    prog(0.6, "生成周报")
    title = f"周报 {data['week']}"
    body_md = _llm_md(data)
    prog(0.8, "写入周报笔记")

    old = db.one("SELECT id, created_at FROM notes WHERE title=? AND type='report'", (title,))
    if old:
        note_id, created = old["id"], old["created_at"]
    else:
        note_id = service.create_note(title, [], note_type="report")
        created = util.utcnow()
    service.persist_note(note_id, _report_md(title, body_md, created), "agent:weekly")
    db.record_event("agent:weekly", "weekly-report", note_id, {"week": data["week"]})
    prog(1.0, "完成")
    return {"note_id": note_id, "week": data["week"], "week_stats": {
        "new_sources": len(data["new_sources"]),
        "new_notes": len(data["new_notes"]),
        "updated_notes": len(data["updated_notes"]),
        "rising": data["drift"]["rising"][:5],
    }}
