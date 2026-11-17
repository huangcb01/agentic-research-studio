"""笔记落盘 + 持久化：文件是唯一事实来源，DB 段落/锚点/向量是可重建缓存。"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from pathlib import Path

from app.core import db, paths, store, util
from app.core.vectors import get_embedder, get_vector_store
from app.notes import anchors, sections, versions

log = logging.getLogger("kb.notes")

# ---------------- 文件 IO ----------------

# 目录名 / 文件名 = 笔记标题（sanitize 后）；上限 80 字符（Windows 260 路径预算）
_MAX_NAME_LEN = 80
_INVALID_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
_RESERVED_DIR_NAMES = {"incoming", "_incoming", "unfiled", "_unfiled"}


def _note_dir_name(note_id: str) -> str | None:
    """笔记当前目录名（md_path 第二段）；无行/旧平铺路径返回 None。"""
    row = db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))
    rel = (row or {}).get("md_path") or ""
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0] == "notes":
        return parts[1]
    return None


def _dir_owner(dirpath: Path) -> str | None:
    """目录里笔记文件的 frontmatter id（磁盘上判断目录归属的权威依据；
    DB 状态可能过期/并发不一致，磁盘 + frontmatter id 才是事实）。"""
    if not dirpath.is_dir():
        return None
    for p in sorted(dirpath.glob("*.md")):
        if not p.is_file():
            continue
        try:
            meta, _ = sections.parse_frontmatter(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if meta.get("id"):
            return str(meta["id"])
    return None


def find_note_file_on_disk(note_id: str) -> Path | None:
    """在 notes/ 下按 frontmatter id 找笔记文件（磁盘上的唯一权威）。

    顺序：frontmatter 带 id 的 md > 旧布局 <id>/note.md（目录名=ID）> 平铺 <id>.md。
    DB 的 md_path 可能过期（部分迁移/并发进程），文件实际在哪以这里为准。
    """
    nd = paths.notes_dir()
    if not nd.is_dir():
        return None
    for entry in sorted(nd.iterdir()):
        if not entry.is_dir() or entry.name.startswith(("_", ".")):
            continue
        for p in sorted(entry.glob("*.md")):
            if not p.is_file():
                continue
            try:
                meta, _ = sections.parse_frontmatter(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if meta.get("id") == note_id:
                return p
    legacy = nd / note_id / "note.md"
    if legacy.is_file():
        return legacy
    flat = nd / f"{note_id}.md"
    if flat.is_file():
        return flat
    return None


def _sanitize_dir_name(title: str) -> str:
    name = _INVALID_NAME_CHARS.sub("-", title or "")
    name = re.sub(r"\s+", " ", name).strip(" .-")
    if not name:
        return ""
    stem, dot, ext = name.partition(".")
    if stem.upper() in _WINDOWS_RESERVED:
        name = stem + "_" + ("." + ext if dot else "")
    if len(name) > _MAX_NAME_LEN:
        cut = name[:_MAX_NAME_LEN]
        if not name[_MAX_NAME_LEN].isspace():  # 截在词中 → 退到上一个空格
            sp = cut.rfind(" ")
            if sp > _MAX_NAME_LEN // 2:
                cut = cut[:sp]
        name = cut.rstrip(" .-")
    return name


def friendly_note_name(title: str, note_id: str) -> str:
    """笔记目录名 = 标题（sanitize）；空标题退回 note_id；重名加稳定后缀。

    冲突判定以磁盘目录归属（frontmatter id）为准：自己已迁移好的目录
    （即使 DB 还指着旧路径）不算冲突，避免误判出带后缀的新目录。
    """
    name = _sanitize_dir_name(title) or note_id
    if name.lower() in _RESERVED_DIR_NAMES:
        return f"{name}_{note_id[-6:]}"
    mine = _note_dir_name(note_id)
    if mine == name:
        return name
    taken = {
        d
        for d in (
            _note_dir_name(r["id"])
            for r in db.q("SELECT id FROM notes WHERE id != ?", (note_id,))
        )
        if d
    }
    if name in taken:
        return f"{name}_{note_id[-6:]}"
    cand = paths.notes_dir() / name
    if cand.is_dir() and _dir_owner(cand) != note_id:
        return f"{name}_{note_id[-6:]}"
    return name


def note_rel(note_id: str) -> str:
    row = db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))
    return (row or {}).get("md_path") or f"notes/{note_id}/note.md"


def note_path(note_id: str):
    return paths.data_dir() / note_rel(note_id)


def read_note(note_id: str) -> str:
    p = note_path(note_id)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def note_files(note_id: str) -> list[dict]:
    """笔记目录顶层文件列表（笔记本体 + 附件原件），层级化展示用。

    kind=note 是笔记本体（md_path 指向的文件）；其余是附件。笔记本体缺失时
    仍占一行（size=0），保证树形展示稳定。
    """
    p = note_path(note_id)
    d = p.parent
    files: list[dict] = []
    if d.is_dir():
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.name.startswith("."):
                continue
            try:
                size = f.stat().st_size
            except OSError:
                size = 0
            files.append({"name": f.name, "size": size, "kind": "note" if f == p else "attachment"})
    if not any(x["kind"] == "note" for x in files):
        files.insert(0, {"name": p.name, "size": 0, "kind": "note"})
    return files


def write_note(note_id: str, md: str) -> None:
    p = note_path(note_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".md.tmp")
    tmp.write_text(md, encoding="utf-8")
    tmp.replace(p)


# ---------------- 持久化 ----------------

def persist_sections(note_id: str, doc: sections.NoteDoc) -> None:
    old_ids = [r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (note_id,))]
    try:
        get_vector_store().delete_note_sections(old_ids)
    except Exception as e:
        log.warning("old note section vector cleanup failed %s: %s", note_id, e)
    db.x("DELETE FROM anchors WHERE note_id=?", (note_id,))
    old_rows = db.q("SELECT id, kind, heading, body_md FROM note_sections WHERE note_id=?", (note_id,))
    old_auto: dict[tuple[str, str], list[str]] = {}
    for row in old_rows:
        if row["kind"] == "auto":
            old_auto.setdefault((row["kind"], row["heading"]), []).append(row["id"])
    old_user = [r for r in old_rows if r["kind"] == "user"]
    used_ids = []
    for i, b in enumerate(doc.blocks):
        if b.kind == "auto":
            candidates = old_auto.get((b.kind, b.key), [])
            sid = candidates.pop(0) if candidates else None
        else:
            sid = next((r["id"] for r in old_user if r["body_md"] == b.body and r["id"] not in used_ids), None)
        sid = sid or util.new_id("ns_")
        used_ids.append(sid)
        db.x(
            "INSERT OR REPLACE INTO note_sections(id, note_id, seq, kind, heading, body_md, status) VALUES (?,?,?,?,?,?,?)",
            (sid, note_id, i, b.kind, b.key, b.body, "ok"),
        )
        if b.kind == "auto":
            anchors.sync_anchors(note_id, sid, b.body)
    if used_ids:
        marks = ",".join("?" * len(used_ids))
        db.x(f"DELETE FROM note_sections WHERE note_id=? AND id NOT IN ({marks})", (note_id, *used_ids))
    else:
        db.x("DELETE FROM note_sections WHERE note_id=?", (note_id,))


def persist_vector(note_id: str, doc: sections.NoteDoc) -> None:
    try:
        ov = doc.auto("overview")
        text = f"{doc.frontmatter.get('title','')}\n{(ov.body if ov else '')}"
        vec = get_embedder().embed([text])[0]
        vs = get_vector_store()
        vs.delete_notes([note_id])
        vs.upsert_notes([{"id": note_id, "vector": [float(x) for x in vec], "title": doc.frontmatter.get("title", "")}])
        rows = db.q("SELECT id, seq, body_md FROM note_sections WHERE note_id=? AND trim(body_md) != ''", (note_id,))
        if rows:
            vecs = get_embedder().embed([f"{doc.frontmatter.get('title', '')}\n{r['body_md']}" for r in rows])
            vs.upsert_note_sections([
                {"id": r["id"], "source_id": note_id, "seq": r["seq"], "vector": [float(x) for x in v]}
                for r, v in zip(rows, vecs, strict=True)
            ])
    except Exception as e:
        log.warning("note vector persist failed %s: %s", note_id, e)


def _relocate_note_dir(note_id: str, meta: dict) -> None:
    """标题变化 → 目录名/文件名跟着改（附件随目录整体走）。

    顺序：磁盘先动、DB 后动；任一步失败则抛错（DB 路径保持旧值，状态一致，
    下次保存按当前 meta 重试）。目标目录已被占用（非本笔记）→ 视为失败。
    """
    row = db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))
    if not row:
        return
    cur_rel = row["md_path"]
    new_name = friendly_note_name(meta.get("title") or "", note_id)
    new_rel = f"notes/{new_name}/{new_name}.md"
    if cur_rel == new_rel:
        return
    nd_root = paths.notes_dir()
    cur = paths.data_dir() / cur_rel
    if not cur.is_file():
        # DB 路径可能过期（磁盘已搬家但 DB 写入未生效 / 并发进程竞态）：
        # 按 frontmatter id 在磁盘上找实际位置接管；确实哪都没有 → 不动 DB
        cur = find_note_file_on_disk(note_id)
        if cur is None:
            return
    def _clear_empty(d: Path) -> None:
        if d.exists() and not any(d.iterdir()):
            with contextlib.suppress(OSError):
                d.rmdir()  # 空目录残留（上次搬迁中断）→ 清掉继续

    if cur.parent == nd_root:
        # 旧平铺 <id>.md → 迁入 <title>/ 目录
        nd = nd_root / new_name
        _clear_empty(nd)
        target_md = nd / f"{new_name}.md"
        if nd.exists():
            if _dir_owner(nd) != note_id or not target_md.is_file():
                raise FileExistsError(f"target dir exists: {nd}")
            # 自己的目标目录已存在（旧平铺 + 新布局并存）→ 接管目标目录，丢弃平铺副本
            if target_md.read_bytes() != cur.read_bytes():
                if target_md.stat().st_mtime >= cur.stat().st_mtime:
                    cur.unlink()
                else:
                    target_md.write_bytes(cur.read_bytes())
                    cur.unlink()
            old_dir = None
        else:
            nd.mkdir(parents=True, exist_ok=True)
            if target_md.exists():
                raise FileExistsError(f"target file exists: {target_md}")
            cur.rename(target_md)
            old_dir = None
    else:
        old_dir = cur.parent
        nd = nd_root / new_name
        _clear_empty(nd)
        if old_dir == nd:
            # 同目录、仅文件名变化
            target_md = nd / f"{new_name}.md"
            if cur.name != target_md.name:
                if target_md.exists():
                    if target_md.read_bytes() != cur.read_bytes():
                        target_md.write_bytes(cur.read_bytes())
                    cur.unlink()
                else:
                    cur.rename(target_md)
        else:
            if nd.exists() and _dir_owner(nd) != note_id:
                raise FileExistsError(f"target dir exists: {nd}")
            if not nd.exists():
                old_dir.rename(nd)
            inner = nd / cur.name
            target_md = nd / f"{new_name}.md"
            if inner.name != target_md.name:
                if inner.exists() and target_md.exists():
                    if target_md.read_bytes() != inner.read_bytes():
                        target_md.write_bytes(inner.read_bytes())
                    inner.unlink()
                elif inner.exists():
                    inner.rename(target_md)
    db.x("UPDATE notes SET md_path=? WHERE id=?", (new_rel, note_id))
    if old_dir is not None and old_dir.name != new_name:
        from app.notes import attachments

        attachments.rename_note_dir_prefix(old_dir.name, new_name)
    log.info("note dir renamed %s -> %s (%s)", note_id, cur_rel, new_rel)


def persist_note(note_id: str, md: str, actor: str) -> str:
    """把 md 全文落盘 + 写 DB（段落/锚点/向量/版本）。假定 notes 行已存在。

    落盘前确保 frontmatter 带 id（目录名=标题后，路径↔ID 映射靠它，
    DB 重建 / 对端同步都从文件自恢复）；无 frontmatter 的 md 补最小
    frontmatter（保留现有 title/source_ids，避免 import 时丢映射）；
    标题变化时目录与文件名跟着搬家。
    """
    meta, _ = sections.parse_frontmatter(md)
    if not meta:
        row = db.one("SELECT title, type, source_ids FROM notes WHERE id=?", (note_id,)) or {}
        meta = {
            "id": note_id,
            "title": row.get("title", ""),
            "type": row.get("type", "note") or "note",
            "source_ids": json.loads(row.get("source_ids") or "[]"),
        }
        md = sections.dump_frontmatter(meta) + "\n\n" + md.lstrip("\n")
    elif not meta.get("id"):
        md = sections.set_frontmatter(md, id=note_id)
    write_note(note_id, md)
    meta, _ = sections.parse_frontmatter(md)
    db.x(
        "UPDATE notes SET title=?, source_ids=?, status='ready', updated_at=? WHERE id=?",
        (meta.get("title", ""), json.dumps(meta.get("source_ids", []) or [], ensure_ascii=False), db.utcnow(), note_id),
    )
    # 标题 → 目录名/文件名搬家（best-effort：失败不动 DB 路径，下次保存重试）
    try:
        _relocate_note_dir(note_id, meta)
    except Exception as e:
        log.warning("note dir rename failed (%s): %s", note_id, e)
    doc = sections.parse_note(md)
    persist_sections(note_id, doc)
    persist_vector(note_id, doc)
    versions.save_version(note_id, md, actor)
    # git 化：保存自动 commit（M5：审计 + 回滚 + 冲突三方合并的 base）。
    # 创建/保存/再生成/加来源都走这里；失败不阻塞保存（降级为仅本地文件）
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.note_file_sync_hook(note_id, f"note: {actor} save {note_id}")
    except Exception as e:
        log.warning("note git commit failed (%s): %s", note_id, e)
    return md


def create_note(title: str, source_ids: list[str], note_type: str = "note") -> str:
    note_id = util.new_id("n_")
    name = friendly_note_name(title, note_id)
    db.x(
        "INSERT INTO notes(id, title, md_path, type, category_id, source_ids, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (note_id, title, f"notes/{name}/{name}.md", note_type, "", json.dumps(source_ids or [], ensure_ascii=False), "draft", db.utcnow(), db.utcnow()),
    )
    # 建笔记即补齐附件（home 来源从暂存落位、其他来源放副本）；失败不阻塞建笔记
    try:
        from app.notes import attachments

        attachments.ensure_note_attachments(note_id)
    except Exception as e:
        log.warning("ensure_note_attachments failed %s: %s", note_id, e)
    return note_id


def _find_note_file(dirpath: Path) -> tuple[str, Path] | None:
    """在笔记目录里找笔记本体：优先 frontmatter 带 id 的 md（目录名=标题后
    路径不再编码 ID，文件自带 ID 才是可靠映射）；回退 note.md（目录名=ID 布局）。
    附件（PDF 等）与用户自加的无 id md 自然被排除。"""
    cands = [p for p in sorted(dirpath.glob("*.md")) if p.is_file()]
    for p in cands:
        try:
            meta, _ = sections.parse_frontmatter(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if meta.get("id"):
            return str(meta["id"]), p
    nm = dirpath / "note.md"
    if nm.is_file():
        return dirpath.name, nm
    return None


def import_note_files() -> int:
    """扫描 notes/ 目录，把同步带来的对端笔记文件注册进 notes 表。

    布局：每笔记一个目录（目录名=标题，md 文件名=标题，frontmatter 带 id）；
    兼容旧布局（目录名=ID + note.md）与更旧的平铺 <id>.md。
    文件是唯一事实来源，DB 是可重建缓存：第二机首启 / DB 重建 / rebuild 后，
    对端笔记必须能从文件变可见（A3 演练发现此前缺失此路径）。
    已存在的行也刷新 metadata、sections 和向量；返回新注册条数。
    """
    d = paths.notes_dir()
    files: list[tuple[str, Path]] = []
    if d.exists():
        for entry in sorted(d.iterdir()):
            if not entry.is_dir() or entry.name.startswith(("_", ".")):
                continue
            found = _find_note_file(entry)
            if found:
                files.append(found)
                continue
            # 兜底：文件丢了 frontmatter id（手工改过）→ 按 DB 行的 md_path 找回
            for row in db.q("SELECT id, md_path FROM notes"):
                parts = (row["md_path"] or "").split("/")
                if len(parts) >= 3 and parts[1] == entry.name:
                    p = d / parts[1] / parts[2]
                    if p.is_file():
                        files.append((row["id"], p))
                    break
        for p in sorted(d.glob("*.md")):  # 旧版对端同步来的平铺文件
            if p.parent == d and p.is_file():
                files.append((p.stem, p))
    file_ids = {nid for nid, _ in files}
    # 文件是事实来源：对端删除同步到本机后，清理 DB、sections 和向量缓存。
    # startup_sync 会先消解 *.conflict-*，因此这里不会误删尚未合并的冲突主文件。
    for row in db.q("SELECT id, status FROM notes"):
        if row["status"] == "draft":
            continue
        if row["id"] in file_ids:
            continue
        old_ids = [r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (row["id"],))]
        try:
            get_vector_store().delete_note_sections(old_ids)
            get_vector_store().delete_notes([row["id"]])
        except Exception as e:
            log.warning("deleted note vector cleanup failed %s: %s", row["id"], e)
        db.x("DELETE FROM category_items WHERE item_kind='note' AND item_id=?", (row["id"],))
        db.x("DELETE FROM notes WHERE id=?", (row["id"],))
    n = 0
    for nid, p in files:
        try:
            md = p.read_text(encoding="utf-8")
            meta, _ = sections.parse_frontmatter(md)
        except Exception as e:
            log.warning("note file import skipped %s: %s", p, e)
            continue
        existing = db.one("SELECT id, category_id FROM notes WHERE id=?", (nid,))
        rel = store.rel_of(p)  # 文件实际位置是事实来源（对端改标题后目录名会变）
        if existing:
            category_id = meta.get("category") or existing["category_id"] or ""
            db.x(
                "UPDATE notes SET title=?, type=?, category_id=?, source_ids=?, status='ready', updated_at=?, md_path=? WHERE id=?",
                (meta.get("title", ""), meta.get("type", "note") or "note", category_id,
                 json.dumps(meta.get("source_ids", []) or [], ensure_ascii=False),
                 meta.get("updated") or db.utcnow(), rel, nid),
            )
        else:
            db.x(
                "INSERT INTO notes(id, title, md_path, type, category_id, source_ids, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (nid, meta.get("title", ""), rel, meta.get("type", "note") or "note",
                 meta.get("category", "") or "",
                 json.dumps(meta.get("source_ids", []) or [], ensure_ascii=False),
                 "ready", meta.get("created") or db.utcnow(), meta.get("updated") or db.utcnow()),
            )
            n += 1
        # 同步文件是事实来源：已有笔记也必须重建小节和向量缓存。
        doc = sections.parse_note(md)
        persist_sections(nid, doc)
        persist_vector(nid, doc)
        # 附件补齐：对端笔记引用本机来源（或反向）时，确保该笔记目录有附件副本
        try:
            from app.notes import attachments

            attachments.ensure_note_attachments(nid)
        except Exception as e:
            log.warning("ensure_note_attachments failed %s: %s", nid, e)
    return n


def delete_note(note_id: str, actor: str = "user") -> None:
    """删除笔记：目录（<标题>.md + 附件副本）+ DB + 向量 + 分类 + git（Web 与 MCP 共用）。

    canonical 原件不随目录丢：本笔记是某来源的 home 时，原件先挪到仍引用
    该来源的其他笔记，或 _unfiled/<source_id>/。
    """
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        raise ValueError("note not found")
    try:
        get_vector_store().delete_note_sections(
            [r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (note_id,))]
        )
        get_vector_store().delete_notes([note_id])
    except Exception as e:
        log.warning("note vector cleanup failed %s: %s", note_id, e)
    from app.notes import attachments

    row = db.one("SELECT source_ids FROM notes WHERE id=?", (note_id,))
    for sid in json.loads((row or {}).get("source_ids") or "[]"):
        attachments.relocate_canonical(note_id, sid)
    d = note_path(note_id).parent
    if d.is_dir() and d.parent == paths.notes_dir():
        import shutil

        shutil.rmtree(d, ignore_errors=True)
    db.x("DELETE FROM note_sections WHERE note_id=?", (note_id,))
    db.x("DELETE FROM anchors WHERE note_id=?", (note_id,))
    db.x("DELETE FROM category_items WHERE item_kind='note' AND item_id=?", (note_id,))
    db.x("DELETE FROM notes WHERE id=?", (note_id,))
    db.record_event(actor, "note-deleted", note_id)
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.note_file_sync_hook(note_id, f"note: delete {note_id}")
    except Exception as e:
        log.warning("note git commit failed (%s): %s", note_id, e)


def get_doc(note_id: str) -> sections.NoteDoc | None:
    row = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    if not row:
        return None
    md = read_note(note_id)
    doc = sections.parse_note(md) if md else sections.NoteDoc()
    return doc


def source_ids_of(note_id: str) -> list[str]:
    doc = get_doc(note_id)
    if not doc:
        return []
    return doc.frontmatter.get("source_ids", []) or []


def backfill_source_ids() -> int:
    """从 frontmatter 文件回填 notes.source_ids 列（migration v6 后的一次性维护）。"""
    n = 0
    for row in db.q("SELECT id FROM notes WHERE COALESCE(source_ids, '[]') IN ('', '[]')"):
        ids = source_ids_of(row["id"])
        if ids:
            db.x("UPDATE notes SET source_ids=? WHERE id=?", (json.dumps(ids, ensure_ascii=False), row["id"]))
            n += 1
    return n


def rewrite_source_refs(source_id: str, replacement: str | None = None) -> int:
    """删除或合并来源时同步更新笔记 frontmatter，避免 source_ids 残留。"""
    changed = 0
    for row in db.q("SELECT id FROM notes"):
        doc = get_doc(row["id"])
        if not doc:
            continue
        ids = list(doc.frontmatter.get("source_ids", []) or [])
        if source_id not in ids:
            continue
        new_ids: list[str] = []
        for sid in ids:
            value = replacement if sid == source_id else sid
            if value and value not in new_ids:
                new_ids.append(value)
        md = sections.set_frontmatter(read_note(row["id"]), source_ids=new_ids, updated=db.utcnow())
        persist_note(row["id"], md, "user")
        changed += 1
    return changed
