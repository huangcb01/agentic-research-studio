"""一次性数据布局迁移（幂等，启动时执行）：平铺笔记 + raw/ 内容寻址 → 标题目录层级。

- data/notes/<id>.md            → data/notes/<id>/note.md          （v9）
- data/raw/<2>/<sha256>         → data/notes/<home 笔记>/<原始文件名>
                                  或 data/notes/_unfiled/<source_id>/<原始文件名>
- data/notes/<id>/note.md       → data/notes/<标题>/<标题>.md       （v10，frontmatter 补 id）
- 笔记正文 `[[@src:SID#SEQ]]`   → 剥离（v11，笔记不再插入来源片段锚点）
同步更新 notes.md_path 与 source_files.raw_path/sha256。

以磁盘为权威（frontmatter id 判定笔记文件与目录归属）：DB 的 md_path 可能因
部分迁移 / 并发进程过期，迁移按文件实际位置收敛，并对同一笔记的重复目录做合并。
幂等：已迁移的库再跑是零操作。
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("kb.layout")


def _migrate_flat_notes() -> int:
    from app.core import db, paths

    nd = paths.notes_dir()
    n = 0
    for p in sorted(nd.glob("*.md")):
        if not p.is_file():
            continue  # 标题带 .md 后缀的笔记目录会匹配此 glob，绝不能动
        nid = p.stem
        d = nd / nid
        target = d / "note.md"
        if target.exists():
            # 目标已在：内容一致才清理平铺残留，否则保留并告警（不丢数据）
            if p.read_bytes() == target.read_bytes():
                p.unlink()
            else:
                log.warning("layout migration: flat %s differs from %s, flat kept", p.name, target)
            continue
        d.mkdir(parents=True, exist_ok=True)
        p.rename(target)
        db.x("UPDATE notes SET md_path=? WHERE id=?", (f"notes/{nid}/note.md", nid))
        n += 1
    return n


def _home_note_of(source_id: str) -> str | None:
    from app.core import db

    row = db.one(
        "SELECT n.id FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je "
        "WHERE je.value = ? ORDER BY n.updated_at DESC LIMIT 1",
        (source_id,),
    )
    return row["id"] if row else None


def _migrate_raw_files() -> int:
    from app.core import db, paths, store

    raw_root = Path(store.data_root()) / "raw"
    rows = db.q("SELECT * FROM source_files")
    n = 0
    for f in rows:
        if not (f["raw_path"] or "").startswith("raw/"):
            # 非 raw/ 路径也回填 sha256（若缺）
            if not f.get("sha256") and f["raw_path"]:
                p = store.resolve(f["raw_path"])
                if p.is_file():
                    db.x("UPDATE source_files SET sha256=? WHERE id=?", (store.sha256_file(p), f["id"]))
            continue
        chash = f["raw_path"].rsplit("/", 1)[-1]
        src = raw_root / chash[:2] / chash
        if not src.is_file():
            log.warning("layout migration: raw file missing on disk %s", f["raw_path"])
            db.x("UPDATE source_files SET sha256=? WHERE id=?", (chash, f["id"]))
            continue
        home = _home_note_of(f["source_id"])
        if home:
            target_dir = paths.notes_dir() / home
        else:
            target_dir = paths.unfiled_dir(f["source_id"])
        target_dir.mkdir(parents=True, exist_ok=True)
        filename = f["filename"] or chash
        target = target_dir / filename
        if target.is_file():
            if store.sha256_file(target) == chash:
                src.unlink()
            else:
                log.warning("layout migration: %s hash mismatch, raw kept: %s", target, f["raw_path"])
                continue
        else:
            src.rename(target)
        db.x("UPDATE source_files SET raw_path=?, filename=?, sha256=? WHERE id=?",
             (store.rel_of(target), filename, chash, f["id"]))
        n += 1
    # 清掉搬空的 raw/
    if raw_root.is_dir():
        for d in sorted(raw_root.rglob("*"), reverse=True):
            if d.is_dir():
                with _suppress():
                    d.rmdir()
        with _suppress():
            raw_root.rmdir()
    return n


def _ensure_frontmatter_id(p: Path, note_id: str) -> None:
    """笔记文件 frontmatter 缺 id 时补上（目录名=标题后，路径↔ID 映射靠它）。"""
    from app.core import db
    from app.notes import sections

    if not p.is_file():
        return
    md = p.read_text(encoding="utf-8")
    meta, _ = sections.parse_frontmatter(md)
    if not meta:
        import json as _json

        row = db.one("SELECT title, type, source_ids FROM notes WHERE id=?", (note_id,)) or {}
        meta = {
            "id": note_id,
            "title": row.get("title", ""),
            "type": row.get("type", "note") or "note",
            "source_ids": _json.loads(row.get("source_ids") or "[]"),
        }
        p.write_text(sections.dump_frontmatter(meta) + "\n\n" + md.lstrip("\n"), encoding="utf-8")
    elif not meta.get("id"):
        p.write_text(sections.set_frontmatter(md, id=note_id), encoding="utf-8")


def _migrate_title_dirs() -> int:
    """ID 目录布局 → 标题目录布局：notes/<id>/note.md → notes/<标题>/<标题>.md。

    以磁盘为权威（frontmatter id 判定目录归属），不信任 DB 的 md_path：
    DB 可能过期（部分迁移 / 并发进程竞态），文件实际在哪以磁盘为准。
    搬家复用 service._relocate_note_dir（附件随目录走、source_files 前缀同步改写）；
    收尾合并同一笔记的遗留重复目录（只含副本的残目录会被清掉）。
    """
    from app.core import db, paths
    from app.notes import service

    n = 0
    stale_dirs: dict[str, Path] = {}  # note id → 旧 DB 路径指的目录（可能只剩副本）
    for row in db.q("SELECT id, md_path, title FROM notes"):
        nid, title = row["id"], row["title"] or ""
        before = row["md_path"] or ""
        try:
            service._relocate_note_dir(nid, {"title": title})
        except Exception as e:
            log.warning("title-dir migration failed for %s: %s", nid, e)
            continue
        after = (db.one("SELECT md_path FROM notes WHERE id=?", (nid,)) or {}).get("md_path") or ""
        if after and after != before:
            n += 1
            b_parts, a_parts = before.split("/"), after.split("/")
            if (
                len(b_parts) >= 3
                and b_parts[0] == "notes"
                and len(a_parts) >= 3
                and b_parts[1] != a_parts[1]
            ):
                stale_dirs[nid] = paths.notes_dir() / b_parts[1]
        if after:
            _ensure_frontmatter_id(paths.data_dir() / after, nid)
    if _consolidate_stale_dirs(stale_dirs):
        log.info("title-dir migration: consolidated stray note dirs")
    return n


def _merge_dir_into(src: Path, target: Path) -> int:
    """把遗留目录的文件并入目标目录（同名同哈希 → 删；唯一 → 搬；内容冲突 → 保留告警），
    清空后删目录。返回搬走的文件数。"""
    from app.core import store

    if not src.is_dir() or not target.is_dir():
        return 0
    moved = 0
    for f in sorted(src.rglob("*")):
        if f.is_dir():
            continue
        dest = target / f.name
        if dest.is_file():
            if store.sha256_file(dest) == store.sha256_file(f):
                f.unlink()
            else:
                log.warning("stray note dir %s: %s content conflicts with target, kept", src.name, f.name)
        else:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.rename(dest)
            moved += 1
    try:
        for d in sorted((x for x in src.rglob("*") if x.is_dir()), reverse=True):
            if not any(d.iterdir()):
                d.rmdir()
        src.rmdir()
    except OSError:
        log.warning("stray note dir %s not empty after merge, kept", src.name)
    return moved


def _consolidate_stale_dirs(stale_dirs: dict[str, Path]) -> int:
    """清理同一笔记的重复目录：① 带 frontmatter id 但非当前目录的目录；
    ② 旧 DB 路径曾指向、现在只剩副本（无 id）的目录。文件级并入当前目录后删空目录。"""
    from app.core import db, paths
    from app.notes import service

    nd_root = paths.notes_dir()
    if not nd_root.is_dir():
        return 0
    home: dict[str, Path] = {}
    for row in db.q("SELECT id, md_path FROM notes"):
        parts = (row["md_path"] or "").split("/")
        if len(parts) >= 3 and parts[0] == "notes":
            home[row["id"]] = nd_root / parts[1]
    merged = 0
    for entry in sorted(nd_root.iterdir()):
        if not entry.is_dir() or entry.name.startswith(("_", ".")):
            continue
        owner = service._dir_owner(entry)
        if owner and owner in home and entry != home[owner]:
            merged += _merge_dir_into(entry, home[owner])
    for nid, old_dir in stale_dirs.items():
        target = home.get(nid)
        if old_dir.is_dir() and target and old_dir != target and service._dir_owner(old_dir) in (None, nid):
            merged += _merge_dir_into(old_dir, target)
    return merged


def _strip_note_anchors() -> int:
    """v11：笔记不再插入来源片段锚点 → 剥离历史笔记正文里已存在的 `[[@src:...]]`。

    幂等：干净的库零操作。对端机器升级后重启自愈（同步来的旧版再生成内容也会被清）。
    走 persist_note 全路径（重解析段落/锚点表 + 版本记录 + git commit）。
    """
    from app.core import db

    from app.notes import anchors, service

    n = 0
    for r in db.q("SELECT id FROM notes"):
        md = service.read_note(r["id"])
        if not md or not anchors.ANCHOR_RE.search(md):
            continue
        service.persist_note(r["id"], anchors.strip(md), "agent:anchor-strip")
        n += 1
    return n


def migrate_layout() -> dict:
    from app.core import db, store

    out = {"notes": 0, "files": 0, "title_dirs": 0, "anchor_strip": 0}
    if not db.one("SELECT 1 FROM notes LIMIT 1") and not (store.data_root() / "raw").is_dir():
        return out
    out["notes"] = _migrate_flat_notes()
    out["files"] = _migrate_raw_files()
    out["title_dirs"] = _migrate_title_dirs()
    out["anchor_strip"] = _strip_note_anchors()
    if any(out.values()):
        log.info("layout migration done: %s", out)
    return out


def _suppress():
    import contextlib

    return contextlib.suppress(OSError)
