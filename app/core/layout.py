"""一次性数据布局迁移（幂等，启动时执行）：平铺笔记 + raw/ 内容寻址 → 笔记目录层级。

- data/notes/<id>.md            → data/notes/<id>/note.md
- data/raw/<2>/<sha256>         → data/notes/<home 笔记>/<原始文件名>
                                  或 data/notes/_unfiled/<source_id>/<原始文件名>
同步更新 notes.md_path 与 source_files.raw_path/sha256。

幂等：已迁移的库再跑是零操作（平铺文件与 raw/ 都不存在时直接返回）。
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
    # 目录已存在但 md_path 还是旧值（部分迁移）→ 校正
    for row in db.q("SELECT id, md_path FROM notes"):
        want = f"notes/{row['id']}/note.md"
        if row["md_path"] != want:
            db.x("UPDATE notes SET md_path=? WHERE id=?", (want, row["id"]))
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


def migrate_layout() -> dict:
    from app.core import db, store

    out = {"notes": 0, "files": 0}
    if not db.one("SELECT 1 FROM notes LIMIT 1") and not (store.data_root() / "raw").is_dir():
        return out
    out["notes"] = _migrate_flat_notes()
    out["files"] = _migrate_raw_files()
    if out["notes"] or out["files"]:
        log.info("layout migration done: %s", out)
    return out


def _suppress():
    import contextlib

    return contextlib.suppress(OSError)
