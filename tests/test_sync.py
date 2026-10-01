"""notes/ git 同步层 + 冲突语义合并（用户区以本地为准）。"""

from __future__ import annotations

from app.agents import sync_resolver
from app.core import db
from app.notes import service
from app.sync import gitnotes


def test_git_commit_and_log():
    note_id = service.create_note("T", [])
    service.write_note(note_id, "---\ntitle: T\n---\n<!-- auto:begin:overview -->\nx\n<!-- auto:end:overview -->\n")
    gitnotes.init()
    assert gitnotes.commit("note: test")
    assert any("note: test" in e["subject"] for e in gitnotes.log())


def test_conflict_resolution_preserves_user_and_removes_conflict():
    note_id = service.create_note("T", [])
    ours = (
        "---\ntitle: T\n---\n"
        "<!-- auto:begin:overview -->\n本地概述\n<!-- auto:end:overview -->\n\n"
        "## 我的笔记\n用户内容ABC必须保留\n"
    )
    service.write_note(note_id, ours)
    gitnotes.init()
    gitnotes.commit("base")

    theirs = "---\ntitle: T\n---\n<!-- auto:begin:overview -->\n远端概述\n<!-- auto:end:overview -->\n"
    d = gitnotes.repo_dir()
    (d / f"{note_id}.md.conflict-20260101").write_text(theirs, encoding="utf-8")

    resolved = sync_resolver.resolve_all()
    assert resolved, "应消解冲突"
    md = service.read_note(note_id)
    assert "用户内容ABC必须保留" in md  # 用户区本地优先
    assert not (d / f"{note_id}.md.conflict-20260101").exists()
    assert db.one("SELECT 1 FROM events WHERE action='conflict-resolved'")


def test_revert_file():
    note_id = service.create_note("T", [])
    service.write_note(note_id, "---\ntitle: T\n---\nv1\n")
    gitnotes.init()
    gitnotes.commit("v1")
    service.write_note(note_id, "---\ntitle: T\n---\nv2\n")
    gitnotes.commit("v2")
    assert gitnotes.revert_file(f"{note_id}.md", 1)
    assert "v1" in service.read_note(note_id)
