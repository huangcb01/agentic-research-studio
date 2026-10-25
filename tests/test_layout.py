"""笔记层级化布局（migration v9/v10）：每笔记一个目录（<标题>.md + 附件原件）。

覆盖：布局迁移（幂等）、入库落位、磁盘改名自愈、删改时的原件搬移/清理、副本、
标题改名跟随搬家、命名 sanitize/碰撞。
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


def _note_dir(note_id: str):
    from app.notes import attachments

    return attachments.note_dir_of(note_id)


def _chash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------- 命名 ----------------

def test_friendly_name_sanitizes():
    from app.notes.service import _sanitize_dir_name, friendly_note_name

    assert _sanitize_dir_name("a/b\\c:d*e?f\"g<h>i|j") == "a-b-c-d-e-f-g-h-i-j"
    assert _sanitize_dir_name("///") == ""
    assert _sanitize_dir_name("CON") == "CON_"
    assert _sanitize_dir_name("CON.txt") == "CON_.txt"
    assert _sanitize_dir_name("CON 计划") == "CON 计划"  # 带空格不是保留名
    long = "x" * 200
    assert len(_sanitize_dir_name(long)) <= 80
    # 截在词中 → 退到上一个空格
    wordy = "word " * 30
    cut = _sanitize_dir_name(wordy)
    assert len(cut) <= 80 and not cut.endswith(" ")
    # 空标题退回 note_id
    assert friendly_note_name("///", "n_abcdef123456") == "n_abcdef123456"


def test_friendly_name_collision_gets_stable_suffix():
    from app.notes.service import friendly_note_name

    a = service.create_note("读书记录", [])
    b = service.create_note("读书记录", [])
    name_a = friendly_note_name("读书记录", a)
    name_b = friendly_note_name("读书记录", b)
    assert name_a == "读书记录"
    assert name_b == f"读书记录_{b[-6:]}"
    assert name_a != name_b


# ---------------- 布局迁移（旧平铺 + raw/ → 笔记目录层级 → 标题目录） ----------------

def test_layout_migration_full_chain():
    """旧平铺 + raw/ 内容寻址 →（v9）ID 目录 →（v10）标题目录，一次启动跑完。"""
    from app.core import layout

    data = b"FAKE-PDF-CONTENT"
    h = _chash(data)
    nd = paths.notes_dir()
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
    assert out["notes"] == 1 and out["files"] == 1 and out["title_dirs"] == 1
    # 最终布局：标题目录 + 标题文件 + 附件
    d = paths.notes_dir() / "旧笔记"
    assert (d / "旧笔记.md").is_file()
    assert (d / "old-paper.pdf").read_bytes() == data
    assert not (nd / "n_old1.md").exists() and not (nd / "n_old1").exists()
    assert not (store.data_root() / "raw").exists()
    # frontmatter 补了 id
    from app.notes import sections

    meta, _ = sections.parse_frontmatter((d / "旧笔记.md").read_text(encoding="utf-8"))
    assert meta.get("id") == "n_old1"
    # DB 更新
    row = db.one("SELECT raw_path, filename, sha256 FROM source_files WHERE id='f_old'")
    assert row["raw_path"] == "notes/旧笔记/old-paper.pdf"
    assert row["sha256"] == h
    assert db.one("SELECT md_path FROM notes WHERE id='n_old1'")["md_path"] == "notes/旧笔记/旧笔记.md"
    # 幂等：再跑零操作
    assert layout.migrate_layout() == {"notes": 0, "files": 0, "title_dirs": 0, "anchor_strip": 0}
    assert (d / "old-paper.pdf").is_file()


# ---------------- 迁移对竞态/过期 DB 的容忍 ----------------

def test_migration_tolerates_stale_db_and_consolidates_stray_dirs():
    """模拟并发竞态：磁盘已在标题目录，但 DB 的 md_path 被改指一个带后缀的
    不存在路径（目录里只剩附件副本、无带 id 的 md）→ 再跑 migrate_layout
    只修 DB 并合并清理残留目录，不新建带后缀的目录。"""
    from app.core import layout

    sid, note_id = _ingest_text()
    cur_dir = _note_dir(note_id)
    md_rel = db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))["md_path"]
    stale_name = cur_dir.name + "_zzzz99"
    stale_dir = paths.notes_dir() / stale_name
    stale_dir.mkdir(parents=True, exist_ok=True)
    (stale_dir / "layout-doc.md").write_bytes((cur_dir / "layout-doc.md").read_bytes())
    db.x("UPDATE notes SET md_path=? WHERE id=?", (md_rel.replace(cur_dir.name, stale_name), note_id))

    out = layout.migrate_layout()
    # DB 修回标题目录（文件实际位置）
    row = db.one("SELECT md_path, title FROM notes WHERE id=?", (note_id,))
    assert row["md_path"] == md_rel
    # 残留目录被合并清理（同哈希副本删除、空目录删除）
    assert not stale_dir.exists()
    assert (cur_dir / "layout-doc.md").is_file()
    # 没有新建“纯标题_后缀”目录（冲突判定认磁盘归属，不误判自己的目录）
    stray = paths.notes_dir() / (service.friendly_note_name(row["title"], note_id) + "_" + note_id[-6:])
    assert not stray.exists()
    # 幂等：再跑零操作
    assert layout.migrate_layout() == {"notes": 0, "files": 0, "title_dirs": 0, "anchor_strip": 0}
    assert out["title_dirs"] == 1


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
    d = _note_dir(note_id)
    # 目录名 = 笔记标题
    title = db.one("SELECT title FROM notes WHERE id=?", (note_id,))["title"]
    assert d.name == service.friendly_note_name(title, note_id)
    p = d / "layout-doc.md"
    assert p.is_file()
    assert p.read_bytes() == "# 布局测试 layout-doc.md\n\n正文内容。\n".encode("utf-8")
    # md 文件名 = 标题
    md = service.note_path(note_id)
    assert md.parent == d and md.suffix == ".md"
    row = db.one("SELECT raw_path, filename, sha256 FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/{d.name}/layout-doc.md"
    assert row["filename"] == "layout-doc.md"
    assert len(row["sha256"]) == 64
    # 暂存区干净
    inc = paths.notes_dir() / "_incoming"
    assert not (inc.exists() and any(inc.iterdir()))
    # frontmatter 带 id（路径↔ID 映射）
    from app.notes import sections

    meta, _ = sections.parse_frontmatter(md.read_text(encoding="utf-8"))
    assert meta.get("id") == note_id


def test_second_note_gets_attachment_copy():
    """引用同一来源的第二个笔记（研究/综合笔记）在自己目录有副本；canonical 行不变。"""
    sid, note_id = _ingest_text()
    note2 = service.create_note("综合笔记", [sid])
    copy = _note_dir(note2) / "layout-doc.md"
    assert copy.is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/{_note_dir(note_id).name}/layout-doc.md", "canonical 仍指 home 笔记"


def test_ingest_retry_idempotent_placement():
    """失败重跑（复用既有笔记）不破坏已落位的原件。"""
    from app.ingest import pipeline

    data = "# 重试\n\n正文。\n".encode("utf-8")
    prepared = pipeline.prepare(data, "retry-doc.md")
    sid = prepared["source_id"]
    note = service.create_note("重试笔记", [sid])
    pipeline.run_ingest(sid, prepared["parsed"], note_id=note)
    p1 = _note_dir(note) / "retry-doc.md"
    assert p1.is_file()
    # 再跑一次（模拟 retry）
    pipeline.run_ingest(sid, prepared["parsed"], note_id=note)
    assert p1.is_file()
    assert p1.read_bytes() == data


# ---------------- 标题改名 → 目录/文件跟随搬家 ----------------

def test_title_change_renames_dir_and_updates_source_files():
    from app.notes import attachments, sections

    sid, note_id = _ingest_text()
    old_dir = _note_dir(note_id)
    old_md = service.note_path(note_id)
    # 附件在旧目录里
    assert (old_dir / "layout-doc.md").is_file()

    md = old_md.read_text(encoding="utf-8")
    new_md = sections.set_frontmatter(md, title="改名后的新标题")
    service.persist_note(note_id, new_md, "user")

    new_dir = _note_dir(note_id)
    assert new_dir.name == "改名后的新标题"
    assert new_dir != old_dir and not old_dir.exists()
    # md 文件 = 新标题名
    assert service.note_path(note_id) == new_dir / "改名后的新标题.md"
    assert service.note_path(note_id).is_file()
    # 附件随目录走
    assert (new_dir / "layout-doc.md").is_file()
    # source_files 前缀改写 + sidecar
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == "notes/改名后的新标题/layout-doc.md"
    assert attachments.resolve_file(sid) is not None
    # 再存一次（标题不变）不再搬家
    before = new_dir
    service.persist_note(note_id, new_md, "user")
    assert _note_dir(note_id) == before


def test_title_change_collision_and_self_heal_name():
    """两个笔记标题相撞：后来者带后缀；撞名解除后名字自愈回纯标题。"""
    a = service.create_note("读书记录", [])
    service.persist_note(a, "---\ntitle: 读书记录\n---\nA\n", "user")
    b = service.create_note("读书记录", [])
    service.persist_note(b, "---\ntitle: 读书记录\n---\nB\n", "user")
    dir_a, dir_b = _note_dir(a), _note_dir(b)
    assert dir_a.name == "读书记录"
    assert dir_b.name == f"读书记录_{b[-6:]}"
    # A 改走 → B 的撞名解除，下次保存自愈回纯标题
    service.persist_note(b, "---\ntitle: 读书记录\n---\nB2\n", "user")  # 此时仍撞名（A 还在）
    service.persist_note(a, "---\ntitle: 另一本\n---\nA2\n", "user")
    service.persist_note(b, "---\ntitle: 读书记录\n---\nB3\n", "user")
    assert _note_dir(b).name == "读书记录"
    assert not (paths.notes_dir() / f"读书记录_{b[-6:]}").exists()


# ---------------- 磁盘改名自愈（用户指定名称） ----------------

def test_rename_on_disk_self_heals_db():
    from app.notes import attachments

    sid, note_id = _ingest_text()
    old_p = store.resolve(db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))["raw_path"])
    new_p = old_p.with_name("我自己起的名字.md")
    old_p.rename(new_p)
    resolved = attachments.resolve_file(sid)
    assert resolved, "按 sha256 应在笔记目录找到改名后的文件"
    row, p = resolved
    assert p == str(new_p)
    assert row["raw_path"] == f"notes/{_note_dir(note_id).name}/我自己起的名字.md"
    assert row["filename"] == "我自己起的名字.md"
    assert db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))["raw_path"] == row["raw_path"]


def test_deleted_file_not_self_healed():
    from app.core import store as st
    from app.notes import attachments

    sid, _ = _ingest_text()
    raw_path = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))["raw_path"]
    st.resolve(raw_path).unlink()
    assert attachments.resolve_file(sid) is None


# ---------------- 删除：原件搬移 / 清理 ----------------

def test_delete_home_note_relocates_file_to_other_note():
    sid, note_id = _ingest_text()
    note2 = service.create_note("另一个引用", [sid])
    service.persist_note(note2, f"---\ntitle: 另一个引用\nsource_ids: [{sid}]\n---\n正文\n", "user")
    service.delete_note(note_id)
    # home 笔记目录没了；原件搬到仍引用该来源的笔记
    assert not _note_dir(note_id).exists()
    moved = _note_dir(note2) / "layout-doc.md"
    assert moved.is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/{_note_dir(note2).name}/layout-doc.md"


def test_delete_home_note_without_other_note_goes_unfiled():
    sid, note_id = _ingest_text()
    service.delete_note(note_id)
    assert not _note_dir(note_id).exists()
    moved = paths.unfiled_dir(sid) / "layout-doc.md"
    assert moved.is_file()
    row = db.one("SELECT raw_path FROM source_files WHERE source_id=?", (sid,))
    assert row["raw_path"] == f"notes/_unfiled/{sid}/layout-doc.md"


def test_delete_source_cleans_files_everywhere():
    from app.ingest import pipeline

    sid, note_id = _ingest_text()
    note2 = service.create_note("副本笔记", [sid])
    assert (_note_dir(note2) / "layout-doc.md").is_file()
    pipeline.delete_source(sid)
    assert not (_note_dir(note_id) / "layout-doc.md").exists()
    assert not (_note_dir(note2) / "layout-doc.md").exists()
    inc = paths.notes_dir() / "_incoming"
    assert not (inc.exists() and any(inc.iterdir()))
    assert db.one("SELECT 1 FROM sources WHERE id=?", (sid,)) is None


def test_rename_then_delete_source_still_cleans():
    """用户改名后删除来源：按 sha256 也能清掉改名过的副本。"""
    from app.ingest import pipeline

    sid, note_id = _ingest_text()
    note2 = service.create_note("副本笔记2", [sid])
    (_note_dir(note2) / "layout-doc.md").rename(_note_dir(note2) / "改名副本.md")
    pipeline.delete_source(sid)
    assert not (_note_dir(note2) / "改名副本.md").exists()
    assert not (_note_dir(note_id) / "layout-doc.md").exists()


# ---------------- 同步：冲突检测递归（笔记子目录内） ----------------

def test_conflict_detection_finds_files_in_note_subdir():
    from app.sync import gitnotes

    note_id = service.create_note("冲突递归", [])
    service.write_note(note_id, "---\ntitle: 冲突递归\n---\n正文\n")
    md = service.note_path(note_id)
    conflict = md.with_name(md.name + ".conflict-20260101")
    conflict.write_text("对端内容", encoding="utf-8")
    found = gitnotes.detect_conflicts()
    assert conflict in found
    assert gitnotes.main_path_of(conflict) == md


def test_import_note_files_title_dir_with_id():
    """对端带来的标题目录笔记（frontmatter 带 id）：按 id 注册，md_path 跟随文件位置。"""
    nd = paths.notes_dir()
    d = nd / "对端层级笔记"
    d.mkdir(parents=True, exist_ok=True)
    (d / "对端层级笔记.md").write_text(
        "---\nid: n_peer09\ntitle: 对端层级笔记\nsource_ids: []\n---\n内容\n", encoding="utf-8")
    (d / "peer-paper.pdf").write_bytes(b"PEER-PDF")
    assert service.import_note_files() == 1
    row = db.one("SELECT * FROM notes WHERE id='n_peer09'")
    assert row and row["title"] == "对端层级笔记"
    assert row["md_path"] == "notes/对端层级笔记/对端层级笔记.md"
    assert (d / "peer-paper.pdf").is_file(), "附件不应被 import 动到"


def test_import_note_files_legacy_id_dir_fallback():
    """旧布局对端（目录名=ID + note.md、无 id 字段）也能注册。"""
    nd = paths.notes_dir()
    d = nd / "n_peer08"
    d.mkdir(parents=True, exist_ok=True)
    (d / "note.md").write_text("---\ntitle: 旧布局对端\nsource_ids: []\n---\n内容\n", encoding="utf-8")
    assert service.import_note_files() == 1
    row = db.one("SELECT md_path FROM notes WHERE id='n_peer08'")
    assert row["md_path"] == "notes/n_peer08/note.md"


def test_import_note_follows_peer_title_rename():
    """对端改标题（目录名变）同步过来后，本机 md_path 跟随文件实际位置。"""
    note_id = service.create_note("原标题", [])
    service.persist_note(note_id, "---\ntitle: 原标题\n---\n内容\n", "user")
    old_dir = _note_dir(note_id)
    new_dir = paths.notes_dir() / "对端改的新标题"
    new_dir.mkdir(parents=True, exist_ok=True)
    (new_dir / "对端改的新标题.md").write_text(
        f"---\nid: {note_id}\ntitle: 对端改的新标题\n---\n内容\n", encoding="utf-8")
    import shutil

    shutil.rmtree(old_dir)  # 对端是原子改名：新目录在、旧目录没了
    service.import_note_files()
    row = db.one("SELECT md_path, title FROM notes WHERE id=?", (note_id,))
    assert row["md_path"] == "notes/对端改的新标题/对端改的新标题.md"
    assert row["title"] == "对端改的新标题"
    assert service.read_note(note_id) != ""


def test_strip_note_anchors_migration_idempotent():
    """v11：笔记不再带来源片段锚点 → 剥离正文里已存在的历史锚点，幂等。"""
    from app.core import layout

    sid, note_id = _ingest_text()
    md = service.read_note(note_id) + f"\n\n见原文引用 `[[@src:{sid}#0]]`\n"
    service.persist_note(note_id, md, "user")  # 用户路径不剥离（可手动粘贴）
    assert layout._strip_note_anchors() == 1
    assert "[[@src:" not in service.read_note(note_id)
    assert db.q("SELECT id FROM anchors WHERE note_id=?", (note_id,)) == []
    # 幂等：再跑是零操作
    assert layout._strip_note_anchors() == 0
