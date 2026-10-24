"""来源原件在笔记目录里的放置 / 副本 / 自愈 / 清理。

布局：
- canonical 原件：<home 笔记目录>/<filename>（home = 该来源的入库笔记；
  无笔记时落 _unfiled/<source_id>/）
- 副本：引用同一来源的其他笔记目录里各一份（DB 不跟踪，按 sha256 可识别、
  可从 canonical 重建）
- 用户可在磁盘上直接改名（用户指定名称）：resolve_file 读不到记录路径时
  按 sha256 扫描候选目录自愈 DB。

source_files.raw_path 始终指向 canonical；sha256 列（migration v9）支撑自愈。
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
from pathlib import Path

from app.core import db, paths, store

log = logging.getLogger("kb.attachments")


def _latest_file(source_id: str) -> dict | None:
    return db.one(
        "SELECT id, source_id, raw_path, filename, version, sha256 FROM source_files "
        "WHERE source_id=? ORDER BY version DESC LIMIT 1",
        (source_id,),
    )


def _chash_of(file_row: dict) -> str:
    if file_row.get("sha256"):
        return file_row["sha256"]
    # 旧行（migration 前）：raw/ 内容寻址路径 basename 即哈希；_incoming/<hash> 同理
    base = (file_row.get("raw_path") or "").rsplit("/", 1)[-1]
    if len(base) == 64 and all(c in "0123456789abcdef" for c in base):
        return base
    s = db.one("SELECT dedup_key FROM sources WHERE id=?", (file_row["source_id"],))
    return (s or {}).get("dedup_key") or ""


def _rewrite_sidecar(source_id: str) -> None:
    """按 DB 现状重写来源 sidecar（从机 rebuild 依赖 raw_path/sha256 字段）。"""
    try:
        from app.sync import sidecar

        row = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
        f = _latest_file(source_id)
        if row and f:
            sidecar.write_source(row, f["filename"], f["raw_path"], _chash_of(f))
    except Exception as e:
        log.debug("sidecar rewrite failed %s: %s", source_id, e)


def resolve_file(source_id: str) -> tuple[dict, str] | None:
    """取来源最新原件：返回 (file_row, 绝对路径)；读不到记录路径时按 sha256 自愈。

    候选目录：记录路径所在目录（笔记目录或 _unfiled/<sid>/）+ _incoming。
    自愈成功则更新 source_files.raw_path/filename 并重写 sidecar。
    找不到返回 None（调用方按"原件缺失"处理）。
    """
    f = _latest_file(source_id)
    if not f:
        return None
    p = store.resolve(f["raw_path"])
    if p.is_file():
        return f, str(p)
    chash = _chash_of(f)
    if not chash:
        return None
    candidates = [p.parent, store.incoming_dir()]
    un = paths.unfiled_dir(source_id)
    candidates.append(un)
    for d in candidates:
        hit = store.find_file_by_hash(d, chash)
        if hit:
            new_rel = store.rel_of(hit)
            db.x(
                "UPDATE source_files SET raw_path=?, filename=?, sha256=? WHERE id=?",
                (new_rel, hit.name, chash, f["id"]),
            )
            log.info("source file self-healed %s: %s -> %s", source_id, f["raw_path"], new_rel)
            _rewrite_sidecar(source_id)
            return {**f, "raw_path": new_rel, "filename": hit.name, "sha256": chash}, str(hit)
    return None


def place_to_note(source_id: str, note_id: str) -> bool:
    """把 canonical 原件移入 home 笔记目录（prepare 的 _incoming 暂存 → 笔记目录）。

    幂等：目标已存在且哈希一致 → 只更新 DB；暂存文件缺失但目标已在 → 只更新 DB。
    返回是否完成了落位（含"已经在位"）。
    """
    f = _latest_file(source_id)
    if not f:
        return False
    target_dir = paths.notes_dir() / note_id
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f["filename"] or f["source_id"].replace("src_", "src")
    target = target_dir / filename
    chash = _chash_of(f)

    if target.is_file() and (not chash or store.sha256_file(target) == chash):
        # 已在位（可能 ensure_note_attachments 先拷过）：校正 DB + 清掉暂存件
        if f["raw_path"].startswith("notes/_incoming/"):
            with contextlib.suppress(OSError):
                store.resolve(f["raw_path"]).unlink(missing_ok=True)
        if f["raw_path"] != store.rel_of(target) or f["filename"] != filename:
            db.x("UPDATE source_files SET raw_path=?, filename=? WHERE id=?",
                 (store.rel_of(target), filename, f["id"]))
            _rewrite_sidecar(source_id)
        return True

    src = store.resolve(f["raw_path"])
    if src.is_file() and src.resolve() != target.resolve():
        if target.exists():
            target.unlink()
        shutil.move(str(src), str(target))
    elif not src.is_file():
        # 暂存与目标都不在 → 无法落位（原件已丢失），保持现状让上层报缺失
        log.warning("place_to_note: source file missing for %s (raw_path=%s)", source_id, f["raw_path"])
        return False

    db.x("UPDATE source_files SET raw_path=?, filename=?, sha256=? WHERE id=?",
         (store.rel_of(target), filename, chash or f["sha256"], f["id"]))
    _rewrite_sidecar(source_id)
    return True


def copy_to_note(source_id: str, note_id: str) -> bool:
    """非 home 笔记目录的附件副本：从 canonical 复制。已存在（按名或按哈希）则跳过。"""
    resolved = resolve_file(source_id)
    if not resolved:
        return False
    f, src = resolved
    target_dir = paths.notes_dir() / note_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f["filename"]
    if target.is_file():
        return True
    # 目标已有同哈希但不同名的文件（用户改名过的副本）→ 不重复放
    chash = f.get("sha256") or ""
    if chash and store.find_file_by_hash(target_dir, chash):
        return True
    shutil.copy2(src, target)
    return True


def ensure_note_attachments(note_id: str) -> int:
    """保证笔记目录里齐了它引用来源的附件（home 来源落位、其他来源放副本）。返回动过的来源数。"""
    row = db.one("SELECT source_ids FROM notes WHERE id=?", (note_id,))
    if not row:
        return 0
    sids = json.loads(row.get("source_ids") or "[]")
    n = 0
    for sid in sids:
        if not db.one("SELECT 1 FROM sources WHERE id=?", (sid,)):
            continue
        f = _latest_file(sid)
        if not f:
            continue
        home_note = (f["raw_path"] or "").split("/")
        is_home = len(home_note) >= 2 and home_note[1] == note_id
        if is_home:
            if place_to_note(sid, note_id):
                n += 1
        elif copy_to_note(sid, note_id):
            n += 1
    return n


def relocate_canonical(note_id: str, source_id: str) -> None:
    """home 笔记将被删除：canonical 原件挪到仍引用该来源的笔记，否则落 _unfiled/。"""
    f = _latest_file(source_id)
    if not f:
        return
    p = store.resolve(f["raw_path"])
    home = (f["raw_path"] or "").split("/")
    if len(home) < 2 or home[1] != note_id:
        return  # 本笔记不是 canonical 家（只是副本）→ 随目录删除即可
    if not p.is_file():
        return
    other = db.one(
        "SELECT n.id FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je "
        "WHERE je.value = ? AND n.id != ? ORDER BY n.updated_at DESC LIMIT 1",
        (source_id, note_id),
    )
    if other:
        target_dir = paths.notes_dir() / other["id"]
    else:
        target_dir = paths.unfiled_dir(source_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f["filename"]
    if target.exists():
        target.unlink()
    shutil.move(str(p), str(target))
    db.x("UPDATE source_files SET raw_path=? WHERE id=?", (store.rel_of(target), f["id"]))
    _rewrite_sidecar(source_id)


def cleanup_source_files(source_id: str, note_ids: list[str] | None = None,
                         file_rows: list[dict] | None = None, chash: str = "") -> None:
    """来源删除/合并后清理原件：各版本原件 + _incoming 暂存 + 各笔记目录里的副本。

    副本按 sha256 识别（文件名可能是用户改过的）；note_ids 为空时扫全部笔记目录。
    file_rows / chash 应在 DELETE sources 之前取好（source_files 行随级联消失）。
    """
    if not file_rows:
        file_rows = db.q("SELECT * FROM source_files WHERE source_id=?", (source_id,))
    if not chash:
        for f in file_rows:
            c = _chash_of(f)
            if c:
                chash = c
                break
        if not chash:
            s = db.one("SELECT dedup_key FROM sources WHERE id=?", (source_id,))
            chash = (s or {}).get("dedup_key") or ""
    if not chash:
        return
    # 登记的原件路径（canonical 或旧 raw/ 路径）
    for f in file_rows:
        if not f.get("raw_path"):
            continue
        try:
            p = store.resolve(f["raw_path"])
        except ValueError:
            continue
        if p.is_file() and store.sha256_file(p) == chash:
            p.unlink()
    # _incoming 暂存
    inc = store.incoming_dir() / chash
    if inc.is_file():
        inc.unlink(missing_ok=True)
    # 各笔记目录里的副本（含 _unfiled/<sid>/ 家目录）
    dirs: list[Path] = [paths.unfiled_dir(source_id)]
    if note_ids:
        dirs += [paths.notes_dir() / nid for nid in note_ids]
    else:
        nd = paths.notes_dir()
        dirs += [d for d in nd.iterdir() if d.is_dir() and not d.name.startswith("_")]
    for d in dirs:
        if not d.is_dir():
            continue
        hit = store.find_file_by_hash(d, chash)
        if hit:
            hit.unlink(missing_ok=True)
    # _unfiled/<sid>/ 空目录清掉
    uf = paths.unfiled_dir(source_id)
    if uf.is_dir() and not any(uf.iterdir()):
        with contextlib.suppress(OSError):
            uf.rmdir()
