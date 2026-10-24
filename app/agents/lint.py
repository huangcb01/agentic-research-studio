"""知识库体检（agent:lint，定时 + 手动）：

确定性检查（离线可跑）：
- dead-anchor    笔记锚点指向不存在的片段
- orphan-note    笔记引用了不存在的来源 / 来源没有任何笔记
- empty-section  自动区为空（AI 没写出内容）
- stale-index    段落已入库但向量缺失（可重建）
- file-missing   来源原件读不到（记录路径与 sha256 自愈都落空）

LLM 检查：contradiction（跨来源论断矛盾）+ dup-suspect（疑似重复；独立 kind，避免被确定性 duplicate 对账误标 fixed）。
结果落 lint_issues 表；确定性检查做“消失即修复”的对账。
"""

from __future__ import annotations

import hashlib
import json
import re

from app.agents.prompts import LINT_SYS
from app.core import db, llm, util
from app.notes import sections

ANCHOR_RE = re.compile(r"\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]")


def _issue(kind: str, target_kind: str, target_id: str, detail: str, severity: str = "warn", payload: dict | None = None) -> dict:
    fp = hashlib.sha1(f"{kind}|{target_kind}|{target_id}|{detail}".encode()).hexdigest()[:16]
    return {"id": f"li_{fp}", "kind": kind, "severity": severity, "target_kind": target_kind,
            "target_id": target_id, "detail": detail, "payload": payload or {}}


def _reconcile(kind: str, fresh: list[dict]) -> int:
    """确定性检查对账：消失的 open 标 fixed；已存在的保持 open/ignored（fixed 再现则重开）；新指纹插 open。"""
    ids = [i["id"] for i in fresh]
    for row in db.q("SELECT id FROM lint_issues WHERE kind=? AND status='open'", (kind,)):
        if row["id"] not in ids:
            db.x("UPDATE lint_issues SET status='fixed' WHERE id=?", (row["id"],))
    for i in fresh:
        existing = db.one("SELECT status FROM lint_issues WHERE id=?", (i["id"],))
        if existing:
            status = existing["status"] if existing["status"] in ("open", "ignored") else "open"
            db.x("UPDATE lint_issues SET status=?, detail=?, ts=? WHERE id=?",
                 (status, i["detail"], util.utcnow(), i["id"]))
        else:
            db.x(
                "INSERT INTO lint_issues(id, kind, severity, target_kind, target_id, detail, payload, status, ts) "
                "VALUES (?,?,?,?,?,?,?,'open',?)",
                (i["id"], i["kind"], i["severity"], i["target_kind"], i["target_id"], i["detail"],
                 json.dumps(i["payload"], ensure_ascii=False), util.utcnow()),
            )
    return len(fresh)


# ---------------- 确定性检查 ----------------

def check_dead_anchors() -> list[dict]:
    out: list[dict] = []
    for n in db.q("SELECT id, md_path FROM notes"):
        try:
            with open(_md_path(n["md_path"]), encoding="utf-8") as f:
                md = f.read()
        except OSError:
            continue
        for sid, seq in set(ANCHOR_RE.findall(md)):
            if not db.one("SELECT id FROM segments WHERE source_id=? AND seq=?", (sid, int(seq))):
                out.append(_issue("dead-anchor", "note", n["id"], f"锚点指向不存在的片段 {sid}#{seq}"))
    return out


def _md_path(rel: str):
    from app.core import paths

    root = paths.notes_dir().parent
    return root / rel


def check_orphan_notes() -> list[dict]:
    out: list[dict] = []
    referenced: set[str] = set()
    for n in db.q("SELECT id, md_path FROM notes WHERE type='note'"):
        try:
            with open(_md_path(n["md_path"]), encoding="utf-8") as f:
                meta, _ = sections.parse_frontmatter(f.read())
        except OSError:
            meta = {}
        for sid in meta.get("source_ids", []) or []:
            referenced.add(sid)
            if not db.one("SELECT id FROM sources WHERE id=?", (sid,)):
                out.append(_issue("orphan-note", "note", n["id"], f"引用了不存在的来源 {sid}"))
    for s in db.q("SELECT id, title FROM sources"):
        if s["id"] not in referenced:
            out.append(_issue("orphan-note", "source", s["id"], f"来源没有任何笔记引用：{s['title'][:40]}", "info"))
    return out


def check_empty_sections() -> list[dict]:
    out: list[dict] = []
    rows = db.q("SELECT note_id, heading, kind, body_md FROM note_sections WHERE kind='auto'")
    by_note: dict[str, set] = {}
    for r in rows:
        by_note.setdefault(r["note_id"], set()).add(r["heading"])
        if r["heading"] and not (r["body_md"] or "").strip():
            out.append(_issue("empty-section", "note", r["note_id"], f"自动区「{r['heading']}」为空"))
    for n in db.q("SELECT id FROM notes WHERE type='note'"):
        have = by_note.get(n["id"], set())
        if "overview" not in have:
            out.append(_issue("empty-section", "note", n["id"], "缺少「概述」自动区"))
    return out


def check_stale_index() -> list[dict]:
    out: list[dict] = []
    try:
        from app.core.vectors import get_vector_store

        vs = get_vector_store()
        titled = set()
        if vs.has_table("titles"):
            titled = set(vs.table_ids("titles"))
        vec_notes = set()
        if vs.has_table("notes"):
            vec_notes = set(vs.table_ids("notes"))
        for s in db.q("SELECT id FROM sources"):
            if s["id"] not in titled:
                out.append(_issue("stale-index", "source", s["id"], "标题向量缺失（可重建）", "info"))
        for n in db.q("SELECT id FROM notes"):
            if n["id"] not in vec_notes:
                out.append(_issue("stale-index", "note", n["id"], "笔记向量缺失（可重建）", "info"))
    except Exception as e:  # 向量库不可用时跳过
        db.record_event("agent:lint", "lint-skip-vectors", "", {"error": str(e)[:200]})
    return out


def check_duplicates() -> list[dict]:
    out: list[dict] = []
    seen: dict[str, str] = {}
    for s in db.q("SELECT id, title, authors FROM sources"):
        key = re.sub(r"\W+", "", (s["title"] or "").lower())
        if len(key) < 8:
            continue
        if key in seen and seen[key] != s["id"]:
            out.append(_issue("duplicate", "source", s["id"], f"标题与 {seen[key]} 相同：{s['title'][:50]}"))
        else:
            seen[key] = s["id"]
    return out


# ---------------- LLM 检查 ----------------

def _llm_contradictions() -> list[dict]:
    segs = db.q(
        "SELECT s.id, s.source_id, s.text FROM segments s "
        "JOIN (SELECT source_id, MAX(seq) AS mx FROM segments GROUP BY source_id) m ON m.source_id = s.source_id "
        "WHERE s.seq > m.mx - 15 ORDER BY s.source_id, s.seq LIMIT 60"
    )
    if len(segs) < 2:
        return []
    body = "\n".join(f"{s['id']}|{s['text'][:160]}" for s in segs)
    try:
        res = llm.get_cheap().chat(
            [{"role": "system", "content": LINT_SYS}, {"role": "user", "content": f"SEGMENTS:\n{body}"}],
            temperature=0.1,
        )
        data = json.loads(res.content or "{}")
    except Exception:
        return []
    out: list[dict] = []
    for c in data.get("contradictions") or data.get("findings") or []:
        a, b = c.get("a", ""), c.get("b", "")
        if a and b:
            out.append(_issue("contradiction", "segment", a, f"与 {b} 可能矛盾：{c.get('why', '')[:120]}", "warn",
                              {"a": a, "b": b}))
    for dpl in data.get("duplicates") or []:
        a, b = dpl.get("a", ""), dpl.get("b", "")
        if a and b:
            # kind 用独立的 dup-suspect：若沿用 "duplicate"，确定性检查的对账会把 LLM 的行全标成 fixed
            out.append(_issue("dup-suspect", "segment", a, f"与 {b} 疑似重复", "info", {"a": a, "b": b}))
    return out


def check_missing_files() -> list[dict]:
    """来源原件缺失：canonical 路径与 sha256 自愈（用户改名场景）都读不到。"""
    from app.notes import attachments

    out = []
    for s in db.q("SELECT id, title FROM sources"):
        if not attachments.resolve_file(s["id"]):
            out.append(_issue("file-missing", "source", s["id"], f"来源原件读不到（重新上传或重新同步）：{s['title'][:40]}"))
    return out


# ---------------- 入口 ----------------

def run(job_id: str = "") -> dict:
    from app.core import tasks

    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    prog(0.1, "死链 / 孤儿")
    n1 = _reconcile("dead-anchor", check_dead_anchors())
    n2 = _reconcile("orphan-note", check_orphan_notes())
    prog(0.3, "空章节 / 索引 / 原件")
    n3 = _reconcile("empty-section", check_empty_sections())
    n4 = _reconcile("stale-index", check_stale_index())
    n4b = _reconcile("file-missing", check_missing_files())
    prog(0.5, "重复 / 矛盾")
    n5 = _reconcile("duplicate", check_duplicates())
    llm_fresh = _llm_contradictions()  # 单次 LLM 调用，两类 issue 分开对账
    n6 = _reconcile("contradiction", [i for i in llm_fresh if i["kind"] == "contradiction"])
    n7 = _reconcile("dup-suspect", [i for i in llm_fresh if i["kind"] == "dup-suspect"])
    open_ = db.q("SELECT kind, COUNT(*) c FROM lint_issues WHERE status='open' GROUP BY kind")
    prog(1.0, "完成")
    db.record_event("agent:lint", "lint-run", "", {"found": {r["kind"]: r["c"] for r in open_}})
    return {"open": {r["kind"]: r["c"] for r in open_},
            "fresh": {"dead-anchor": n1, "orphan-note": n2, "empty-section": n3,
                      "stale-index": n4, "duplicate": n5, "file-missing": n4b,
                      "contradiction": n6, "dup-suspect": n7}}
