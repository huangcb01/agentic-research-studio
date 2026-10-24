"""笔记层级化布局（migration v9）：每笔记一个目录（note.md + 附件原件）。

覆盖：布局迁移（幂等）、入库落位、磁盘改名自愈、删除时的原件搬移/清理、副本。
"""

from __future__ import annotations

import hashlib

from app.core import db, paths
from app.core import store
from app.notes import service


def _ingest_text(name: str = "layout-doc.md") -> tuple[str, str]:
    """走一遍 prepare + run_ingest（text 解析），返回 (source_id, note_id)。"""
    from app.ingest import pipeline

    data = f"# 布局测试 {name}\n\n正文内容。\n"
    prepared = pipeline.prepare(data.encode("utf-8"), name)
    out = pipeline.run_ingest(prepared["source_id"], prepared["parsed"])
    return out["source_id"], out["note_id"]


def _chash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------- 布局迁移（旧平铺 + raw/ → 笔记目录层级） ----------------

def test_layout_migration_flat_note_and_raw_file():
    from app.core import layout

    data = b"FAKE-PDF-CONTENT"
    h = _chash(data)
    nd = paths.notes_dir()
    # 旧布局：平铺笔记 + raw/ 内容寻址
    (nd / "n_old1.md").write_text("---\ntitle: 旧笔记\nsource_ids: [src_old]\n---\n内容\n", encoding="utf-8")
    db.x(
        "INSERT INTO notes(id,title,md_path,type,category_id,source_ids,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("n_old1", "旧笔记", "notes/n_old1.md", "note", "", '["src_old"]', "ready", db.utcnow(), db.utcnow()),
    )
    raw = store.data_root() / "raw" / h[:2] / h
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(data)
    db.x(
        "INSERT INTO sources(id,type,title,authors,external_id,dedup_key,url,status,meta,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("src_old", "paper", "旧论文", "", "", h, "", "ready", "{}", db.utcnow()),
    )
    db.x(
        "INSERT INTO source_files(id,source_id,raw_path,filename,version,ts) VALUES (?,?,?,?,1,?)",
        ("f_old", "src_old", f"raw/{h[:2]}/{h}", "old-paper.pdf", db.utcnow()),
    )

    out = layout.migrate_layout()
    assert out == {"notes": 1, "files": 1}
    # 文件搬家
    assert (nd / "n_old1" / "note.md").is_file()
    assert not (nd / "n_old1.md").exists()
    assert (nd / "n_old1" / "old-paper.pdf").read_bytes() == data
    assert not (store.data_root() / "raw").exists()
    # DB 更新
    row = db.one("SELECT raw_path, filename, sha256 FROM source_files WHERE id='f_old'")
    assert row["raw_path"] == "notes/n_old1/old-paper.pdf"
    assert row["filename"] == "old-paper.pdf"
    assert row["sha256"] == h
    assert db.one("SELECT md_path FROM notes WHERE id='n_old1'")["md_path"] == "notes/n_old1/note.md"
    # 幂等：再跑零操作
    assert layout.migrate_layout() == {"notes": 0, "files": 0}
    assert (nd / "n_old1" / "old-paper.pdf").is_file()


def test_layout_migration_raw_without_home_note_goes_unfiled():
    from app.core import layout

    data = b"FAKE-ORPHAN"
    h = _chash(data)
    raw = store.data_root() / "raw" / h[:2] / h
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(data)
    db.x(
        "INSERT INTO sources(id,type,title,authors,external_id,dedup_key,url,status,meta,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("src_lonely", "paper", "无主论文", "", "", h, "", "ready", "{}", db.utcnow()),
    )
    db.x(
        "INSERT INTO source_files(id,source_id,raw_path,filename,version,ts) VALUES (?,?,?,?,1,?)",
        ("f_lonely", "src_lonely", f"raw/{h[:2]}/{h}", "lonely.pdf", db.utcnow()),
    )
    out = layout.migrate_layout()
    assert out["files"] == 1
    assert (paths.unfiled_dir("src_lonely") / "lonely.pdf").is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE id='f_lonely'")
    assert row["raw_path"] == "notes/_unfiled/src_lonely/lonely.pdf"


# ---------------- 入库落位 ----------------

def test_ingest_places_file_in_note_dir_with_original_name():
    sid, note_id = _ingest_text()
    p = paths.notes_dir() / note_id / "layout-doc.md"
    assert p.is_file()
    assert p.read_bytes() == "# 布局测试 layout-doc.md\n\n正文内容。\n".encode("utf-8")
    row = db.one("SELECT raw_path, filename, sha256 FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/{note_id}/layout-doc.md"
    assert row["filename"] == "layout-doc.md"
    assert len(row["sha256"]) == 64
    # 暂存区干净
    inc = paths.notes_dir() / "_incoming"
    assert not (inc.exists() and any(inc.iterdir()))


def test_second_note_gets_attachment_copy():
    """引用同一来源的第二个笔记（研究/综合笔记）在自己目录有副本；canonical 行不变。"""
    sid, note_id = _ingest_text()
    note2 = service.create_note("综合笔记", [sid])
    copy = paths.notes_dir() / note2 / "layout-doc.md"
    assert copy.is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/{note_id}/layout-doc.md", "canonical 仍指 home 笔记"


def test_ingest_retry_idempotent_placement():
    """失败重跑（复用既有笔记）不破坏已落位的原件。"""
    from app.ingest import pipeline

    data = "# 重试\n\n正文。\n".encode("utf-8")
    prepared = pipeline.prepare(data, "retry-doc.md")
    sid = prepared["source_id"]
    note = service.create_note("重试笔记", [sid])
    pipeline.run_ingest(sid, prepared["parsed"], note_id=note)
    p1 = paths.notes_dir() / note / "retry-doc.md"
    assert p1.is_file()
    # 再跑一次（模拟 retry）
    pipeline.run_ingest(sid, prepared["parsed"], note_id=note)
    assert p1.is_file()
    assert p1.read_bytes() == data


# ---------------- 磁盘改名自愈（用户指定名称） ----------------

def test_rename_on_disk_self_heals_db():
    from app.notes import attachments

    sid, note_id = _ingest_text()
    old_p = paths.notes_dir() / note_id / "layout-doc.md"
    new_p = old_p.with_name("我自己起的名字.md")
    old_p.rename(new_p)
    resolved = attachments.resolve_file(sid)
    assert resolved, "按 sha256 应在笔记目录找到改名后的文件"
    row, p = resolved
    assert p == str(new_p)
    assert row["raw_path"] == f"notes/{note_id}/我自己起的名字.md"
    assert row["filename"] == "我自己起的名字.md"
    assert db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))["raw_path"] == row["raw_path"]


def test_deleted_file_not_self_healed():
    from app.core import store
    from app.notes import attachments

    sid, _ = _ingest_text()
    raw_path = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))["raw_path"]
    store.resolve(raw_path).unlink()
    assert attachments.resolve_file(sid) is None


# ---------------- 删除：原件搬移 / 清理 ----------------

def test_delete_home_note_relocates_file_to_other_note():
    sid, note_id = _ingest_text()
    note2 = service.create_note("另一个引用", [sid])
    service.persist_note(note2, f"---\ntitle: 另一个引用\nsource_ids: [{sid}]\n---\n正文\n", "user")
    service.delete_note(note_id)
    # home 笔记目录没了；原件搬到仍引用该来源的笔记
    assert not (paths.notes_dir() / note_id).exists()
    moved = paths.notes_dir() / note2 / "layout-doc.md"
    assert moved.is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/{note2}/layout-doc.md"


def test_delete_home_note_without_other_note_goes_unfiled():
    sid, note_id = _ingest_text()
    service.delete_note(note_id)
    assert not (paths.notes_dir() / note_id).exists()
    moved = paths.unfiled_dir(sid) / "layout-doc.md"
    assert moved.is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/_unfiled/{sid}/layout-doc.md"


def test_delete_source_cleans_files_everywhere():
    from app.ingest import pipeline

    sid, note_id = _ingest_text()
    note2 = service.create_note("副本笔记", [sid])
    assert (paths.notes_dir() / note2 / "layout-doc.md").is_file()
    pipeline.delete_source(sid)
    assert not (paths.notes_dir() / note_id / "layout-doc.md").exists()
    assert not (paths.notes_dir() / note2 / "layout-doc.md").exists()
    inc = paths.notes_dir() / "_incoming"
    assert not (inc.exists() and any(inc.iterdir()))
    assert db.one("SELECT 1 FROM sources WHERE id=?", (sid,)) is None


def test_rename_then_delete_source_still_cleans():
    """用户改名后删除来源：按 sha256 也能清掉改名过的副本。"""
    from app.ingest import pipeline

    sid, note_id = _ingest_text()
    note2 = service.create_note("副本笔记2", [sid])
    (paths.notes_dir() / note2 / "layout-doc.md").rename(paths.notes_dir() / note2 / "改名副本.md")
    pipeline.delete_source(sid)
    assert not (paths.notes_dir() / note2 / "改名副本.md").exists()
    assert not (paths.notes_dir() / note_id / "layout-doc.md").exists()


# ---------------- 同步：冲突检测递归（笔记子目录内） ----------------

def test_conflict_detection_finds_files_in_note_subdir():
    from app.sync import gitnotes

    note_id = service.create_note("冲突递归", [])
    service.write_note(note_id, "---\ntitle: 冲突递归\n---\n正文\n")
    conflict = paths.notes_dir() / note_id / "note.md.conflict-20260101"
    conflict.write_text("对端内容", encoding="utf-8")
    found = gitnotes.detect_conflicts()
    assert conflict in found
    assert gitnotes.main_path_of(conflict) == paths.notes_dir() / note_id / "note.md"


def test_import_note_files_new_layout():
    """对端带来的新布局笔记目录（含附件）注册进 notes 表。"""
    nd = paths.notes_dir()
    d = nd / "n_peer09"
    d.mkdir(parents=True, exist_ok=True)
    (d / "note.md").write_text(
        "---\ntitle: 对端层级笔记\nsource_ids: []\n---\n内容\n", encoding="utf-8")
    (d / "peer-paper.pdf").write_bytes(b"PEER-PDF")
    assert service.import_note_files() == 1
    row = db.one("SELECT * FROM notes WHERE id='n_peer09'")
    assert row and row["title"] == "对端层级笔记"
    assert (d / "peer-paper.pdf").is_file(), "附件不应被 import 动到"
