"""notes/ git 同步层 + 冲突语义合并（用户区以本地为准）。"""

from __future__ import annotations

from app.core import db
from app.notes import service
from app.sync import gitnotes


def _rmtree_note(note_id: str) -> None:
    """模拟对端删除笔记：整个笔记目录（<标题>.md + 附件）从本机消失。"""
    import shutil

    d = service.note_path(note_id).parent
    if d.is_dir():
        shutil.rmtree(d, ignore_errors=True)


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
    md = service.note_path(note_id)
    (md.with_name(md.name + ".conflict-20260101")).write_text(theirs, encoding="utf-8")

    from app.sync import rebuild as sync_rebuild

    resolved = sync_rebuild.poll_conflicts()
    assert resolved, "应消解冲突"
    md_text = service.read_note(note_id)
    assert "用户内容ABC必须保留" in md_text  # 用户区本地优先
    assert not md.with_name(md.name + ".conflict-20260101").exists()
    assert db.one("SELECT 1 FROM events WHERE action='conflict-resolved'")
    assert db.one("SELECT 1 FROM note_sections WHERE note_id=? AND body_md LIKE '%远端概述%'", (note_id,))


def test_startup_sync_resolves_before_absorbing_uncommitted_ours():
    from app.core import paths
    from app.sync import rebuild as sync_rebuild

    note_id = service.create_note("合并顺序", [])
    base = "---\ntitle: 合并顺序\n---\n<!-- auto:begin:overview -->\nBASE\n<!-- auto:end:overview -->\n"
    service.persist_note(note_id, base, "ai")
    ours = base.replace("BASE", "OURS")
    service.write_note(note_id, ours)
    md = service.note_path(note_id)
    md.with_name(md.name + ".conflict-20260101").write_text(base.replace("BASE", "THEIRS"), encoding="utf-8")
    out = sync_rebuild.startup_sync()
    assert out["conflicts"]
    merged = service.read_note(note_id)
    assert "OURS" in merged and "THEIRS" in merged


def test_merge_docs_keeps_both_sides_when_head_is_not_common_base():
    from app.agents.sync_resolver import merge_docs

    ours = "---\ntitle: t\n---\n<!-- auto:begin:overview -->\nOURS\n<!-- auto:end:overview -->\n"
    theirs = ours.replace("OURS", "THEIRS")
    merged = merge_docs(ours, ours, theirs)
    assert "OURS" in merged and "THEIRS" in merged


def test_conflict_without_main_file_keeps_peer_note_contents():
    from app.core import paths
    from app.sync import rebuild as sync_rebuild

    d = paths.notes_dir()
    theirs = "---\ntitle: 对端纯用户笔记\nsource_ids: [src_peer]\n---\n## 我的批注\n远端正文\n"
    (d / "n_missing").mkdir(parents=True, exist_ok=True)
    (d / "n_missing" / "note.md.conflict-20260101").write_text(theirs, encoding="utf-8")
    resolved = sync_rebuild.poll_conflicts()
    assert resolved
    assert (d / "n_missing" / "note.md").read_text(encoding="utf-8") == theirs
    assert db.one("SELECT 1 FROM notes WHERE id='n_missing'")


def test_revert_file():
    note_id = service.create_note("T", [])
    service.write_note(note_id, "---\nid: " + note_id + "\ntitle: T\n---\nv1\n")
    gitnotes.init()
    gitnotes.commit("v1")
    service.write_note(note_id, "---\nid: " + note_id + "\ntitle: T\n---\nv2\n")
    gitnotes.commit("v2")
    rel = service.note_path(note_id).relative_to(gitnotes.repo_dir()).as_posix()
    assert gitnotes.revert_file(rel, 1)
    assert "v1" in service.read_note(note_id)


def test_import_peer_note_files_into_db():
    """对端经 Syncthing 带来的笔记文件必须注册进 notes 表（文件是事实来源，
    DB 是可重建缓存——A3 演练发现第二机/重建后对端笔记不可见的缺陷）。"""
    from app.core import paths

    d = paths.notes_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "n_peer01").mkdir(parents=True, exist_ok=True)
    (d / "n_peer01" / "note.md").write_text(
        "---\ntitle: 对端笔记\ntype: note\nsource_ids: [src_p1, src_p2]\ncategory: \n"
        "created: 2026-10-11T00:00:00+00:00\nupdated: 2026-10-11T01:00:00+00:00\n---\n"
        "<!-- auto:begin:overview -->\n对端内容\n<!-- auto:end:overview -->\n",
        encoding="utf-8",
    )
    # 本端已有笔记不被覆盖
    own = service.create_note("本端", [])
    assert service.import_note_files() == 1
    row = db.one("SELECT * FROM notes WHERE id='n_peer01'")
    assert row and row["title"] == "对端笔记"
    assert row["status"] == "ready"
    import json as _json

    assert _json.loads(row["source_ids"]) == ["src_p1", "src_p2"]
    assert row["created_at"] == "2026-10-11T00:00:00+00:00"
    # 幂等：再跑不重复、不覆盖已有行
    assert service.import_note_files() == 0
    assert db.one("SELECT title FROM notes WHERE id=?", (own,))["title"] == "本端"


def test_startup_sync_imports_peer_notes():
    from app.core import paths
    from app.sync import rebuild as sync_rebuild

    d = paths.notes_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "n_peer02").mkdir(parents=True, exist_ok=True)
    (d / "n_peer02" / "note.md").write_text(
        "---\ntitle: 重启后同步笔记\nsource_ids: []\n---\n内容\n", encoding="utf-8")
    out = sync_rebuild.startup_sync()
    assert db.one("SELECT 1 FROM notes WHERE id='n_peer02'"), out
    assert out.get("notes_imported") == 1


def test_persist_note_auto_commits_to_git():
    """M5 要求 notes git 化、保存自动 commit（审计 + 回滚 + 三方合并 base）。
    A3 演练实证：创建时从未 commit → 首次冲突消解 base 为空 → LLM 合并把
    原文与本地编辑混杂。"""
    note_id = service.create_note("自动提交测试", [])
    md = ("---\ntitle: 自动提交测试\nsource_ids: []\n---\n"
          "<!-- auto:begin:overview -->\n第一次保存\n<!-- auto:end:overview -->\n")
    service.persist_note(note_id, md, "ai")
    assert gitnotes.has_repo()
    assert gitnotes.status_porcelain() == "", "保存后工作区应已提交（无未提交变更）"
    assert gitnotes.log(), "保存后应有 git 提交历史"
    # 再次保存 → 新增提交（可回滚基础）
    service.persist_note(note_id, md.replace("第一次保存", "第二次保存"), "user")
    hashes = [e["hash"] for e in gitnotes.log()]
    assert len(hashes) >= 2, f"两次保存应产生 ≥2 个提交: {hashes}"


def test_startup_sync_refreshes_existing_peer_note_cache():
    """对端修改既有笔记后，启动同步应刷新 metadata、section 和向量缓存。"""
    from app.core import paths

    note_id = service.create_note("旧标题", ["src_a"])
    service.persist_note(note_id, "---\ntitle: 旧标题\nsource_ids: [src_a]\n---\n旧内容\n", "user")
    old_section_id = db.one("SELECT id FROM note_sections WHERE note_id=?", (note_id,))["id"]
    p = service.note_path(note_id)
    p.write_text("---\ntitle: 新标题\nsource_ids: [src_b]\n---\n新内容\n", encoding="utf-8")
    out = service.import_note_files()
    assert out == 0
    row = db.one("SELECT title, source_ids FROM notes WHERE id=?", (note_id,))
    assert row and row["title"] == "新标题" and "src_b" in row["source_ids"]
    section = db.one("SELECT id FROM note_sections WHERE note_id=?", (note_id,))
    assert section and db.one("SELECT 1 FROM note_sections WHERE note_id=? AND body_md LIKE '%新内容%'", (note_id,))
    assert section["id"] != old_section_id, "正文已变化时旧引用不应静默指向新正文"


def test_note_auto_section_id_survives_user_block_insertion():
    note_id = service.create_note("稳定小节", [])
    md = "---\ntitle: 稳定小节\n---\n<!-- auto:begin:overview -->\n概述\n<!-- auto:end:overview -->\n"
    service.persist_note(note_id, md, "ai")
    old_id = db.one("SELECT id FROM note_sections WHERE note_id=? AND kind='auto' AND heading='overview'", (note_id,))["id"]
    service.persist_note(note_id, md.replace("<!-- auto:begin:overview -->", "## 新批注\n用户内容\n\n<!-- auto:begin:overview -->"), "user")
    new_id = db.one("SELECT id FROM note_sections WHERE note_id=? AND kind='auto' AND heading='overview'", (note_id,))["id"]
    assert new_id == old_id


def test_duplicate_auto_blocks_keep_distinct_section_ids():
    note_id = service.create_note("重复自动块", [])
    md = (
        "---\ntitle: 重复自动块\n---\n"
        "<!-- auto:begin:overview -->\n第一块\n<!-- auto:end:overview -->\n"
        "<!-- auto:begin:overview -->\n第二块\n<!-- auto:end:overview -->\n"
    )
    service.persist_note(note_id, md, "user")
    rows = db.q("SELECT id, body_md FROM note_sections WHERE note_id=? ORDER BY seq", (note_id,))
    assert len(rows) == 2 and len({r["id"] for r in rows}) == 2
    service.persist_note(note_id, md, "user")
    rows = db.q("SELECT id, body_md FROM note_sections WHERE note_id=? ORDER BY seq", (note_id,))
    assert len(rows) == 2 and {r["body_md"].strip() for r in rows} == {"第一块", "第二块"}


def test_import_note_files_removes_peer_deleted_note_cache():
    note_id = service.create_note("待删除", [])
    service.persist_note(note_id, "---\ntitle: 待删除\n---\n正文\n", "user")
    _rmtree_note(note_id)
    assert service.import_note_files() == 0
    assert db.one("SELECT 1 FROM notes WHERE id=?", (note_id,)) is None
    assert db.q("SELECT id FROM note_sections WHERE note_id=?", (note_id,)) == []


def test_delete_note_commits_git_deletion(client):
    note_id = service.create_note("提交删除", [])
    service.persist_note(note_id, "---\ntitle: 提交删除\n---\n正文\n", "user")
    response = client.delete(f"/api/notes/{note_id}")
    assert response.status_code == 200
    assert not service.note_path(note_id).exists()
    assert any("note: delete" in row["subject"] for row in gitnotes.log())


def test_deleted_note_cleanup_removes_category_item():
    note_id = service.create_note("分类删除", [])
    service.persist_note(note_id, "---\ntitle: 分类删除\n---\n正文\n", "user")
    db.x("INSERT INTO categories(id, name, slug, ts) VALUES ('cat_del','删除测试','delete-test',?)", (db.utcnow(),))
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, origin) VALUES ('cat_del','note',?, 'user')", (note_id,))
    _rmtree_note(note_id)
    service.import_note_files()
    assert db.one("SELECT 1 FROM category_items WHERE item_kind='note' AND item_id=?", (note_id,)) is None


def test_note_import_preserves_db_category_when_frontmatter_is_empty():
    note_id = service.create_note("保留分类", [])
    service.persist_note(note_id, "---\ntitle: 保留分类\ncategory: \n---\n正文\n", "user")
    db.x("INSERT INTO categories(id, name, slug, ts) VALUES ('cat_keep','保留测试','keep-test',?)", (db.utcnow(),))
    db.x("UPDATE notes SET category_id='cat_keep' WHERE id=?", (note_id,))
    service.import_note_files()
    assert db.one("SELECT category_id FROM notes WHERE id=?", (note_id,))["category_id"] == "cat_keep"


def test_delete_source_removes_category_item(client):
    from app.ingest import pipeline

    prepared = pipeline.prepare("# 来源删除\n\n内容\n".encode(), "delete-source.md")
    out = pipeline.run_ingest(prepared["source_id"], prepared["parsed"])
    sid = out["source_id"]
    note_id = service.create_note("来源引用", [sid])
    service.persist_note(note_id, f"---\ntitle: 来源引用\nsource_ids: [{sid}]\n---\n笔记\n", "user")
    db.x("INSERT INTO categories(id, name, slug, ts) VALUES ('cat_src','来源删除测试','source-delete-test',?)", (db.utcnow(),))
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, origin) VALUES ('cat_src','source',?, 'user')", (sid,))
    assert client.delete(f"/api/sources/{sid}").status_code == 200
    assert db.one("SELECT 1 FROM category_items WHERE item_kind='source' AND item_id=?", (sid,)) is None
    assert sid not in (service.source_ids_of(note_id) or [])


def test_source_delete_tombstone_removes_peer_cache():
    from app.ingest import pipeline
    from app.sync import rebuild as sync_rebuild
    from app.sync import sidecar

    prepared = pipeline.prepare("# tombstone\n\n正文\n".encode(), "tombstone.md")
    out = pipeline.run_ingest(prepared["source_id"], prepared["parsed"])
    sid = out["source_id"]
    sidecar.delete_source(sid)
    assert sync_rebuild.apply_source_deletions() == 1
    assert db.one("SELECT 1 FROM sources WHERE id=?", (sid,)) is None
    assert db.q("SELECT id FROM segments WHERE source_id=?", (sid,)) == []
