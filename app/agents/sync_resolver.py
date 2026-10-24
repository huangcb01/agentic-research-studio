"""冲突语义合并：user 区以本地(ours)为准，auto 区三方语义合并（LLM MERGE，离线则取并集）。

触发：Syncthing 在某一端产生 `X.md.conflict-<ts>` 文件时，由 sync/resolve 调用。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from pathlib import Path

from app.agents.prompts import MERGE_SYS
from app.core import db, llm
from app.notes import sections
from app.sync import gitnotes

RESOLVING_LOCK = "resolving.lock"
LOCK_STALE_SECONDS = 600  # 锁 TTL：超过 10 分钟视为陈旧（持锁进程已死/卡死），允许抢占

log = logging.getLogger("kb.sync_resolver")


def _llm_merge(ours: str, theirs: str) -> str:
    user = f"OURS:\n{ours}\nTHEIRS:\n{theirs}\nEND"
    try:
        res = llm.get_cheap().chat(
            [{"role": "system", "content": MERGE_SYS}, {"role": "user", "content": user}], temperature=0.2
        )
        if res.content and res.content.strip():
            return res.content.strip()
    except Exception as e:
        log.debug("LLM merge failed, using union fallback: %s", e)
    # 兜底：本地优先，追加远端新增（去重行）
    if ours.strip() == theirs.strip():
        return ours
    return _union(ours, theirs)


def _union(a: str, b: str) -> str:
    lines = a.splitlines()
    for ln in b.splitlines():
        if ln.strip() and ln not in lines:
            lines.append(ln)
    return "\n".join(lines)


def merge_docs(base_md: str, ours_md: str, theirs_md: str) -> str:
    """以 ours 为底稿做外科式合并：user 区本地优先（字节不动），auto 区三方合并。"""
    o_auto = {k: v.strip() for k, v in sections.auto_bodies(ours_md).items()}
    t_auto = {k: v.strip() for k, v in sections.auto_bodies(theirs_md).items()}
    b_auto = {k: v.strip() for k, v in sections.auto_bodies(base_md).items()} if base_md else {}
    # Syncthing 冲突副本通常没有远端 commit hash。若 HEAD 恰好已经包含 ours，
    # HEAD 不能作为共同祖先，否则 ob == bb 会把本地编辑误判为未修改并丢掉。
    unreliable_base = not base_md.strip() or base_md.strip() == ours_md.strip()

    out = ours_md
    for k in list(dict.fromkeys(list(o_auto) + list(t_auto))):
        ob, tb = o_auto.get(k, ""), t_auto.get(k, "")
        bb = "" if unreliable_base else b_auto.get(k, "")
        if k in o_auto and ob == tb:
            continue  # 两边一致，不动
        if tb == bb:
            body = ob  # 仅本地改动
        elif ob == bb:
            body = tb  # 仅远端改动
        elif not ob:
            body = tb  # 本地没有该块
        else:
            body = _llm_merge(ob, tb)
        out = sections.replace_auto(out, k, body)
    return out


def _lock_stale(lock: Path) -> bool:
    """仅当锁内容是可解析 JSON 且 ts 已超 LOCK_STALE_SECONDS 才判陈旧；
    无法解析 / 缺 ts 一律视为新鲜（保守，不抢别人正在用的锁）。"""
    try:
        data = json.loads(lock.read_text(encoding="utf-8"))
        ts = float(data["ts"])
    except Exception:
        return False
    return time.time() - ts > LOCK_STALE_SECONDS


def _acquire_lock() -> bool:
    lock = gitnotes.repo_dir() / RESOLVING_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            with lock.open("x", encoding="utf-8") as f:
                f.write(json.dumps({"pid": os.getpid(), "ts": time.time()}))
            return True
        except FileExistsError:
            if not _lock_stale(lock):
                return False  # 另一端正在消解，尊重新鲜锁
            with contextlib.suppress(FileNotFoundError):
                lock.unlink()  # 陈旧锁（持锁者已死），清掉重试；已被别的进程清掉则直接重试


def _release_lock() -> None:
    lock = gitnotes.repo_dir() / RESOLVING_LOCK
    if lock.exists():
        lock.unlink()


def resolve_all() -> list[dict]:
    resolved = []
    for conflict in gitnotes.detect_conflicts():
        main = gitnotes.main_path_of(conflict)
        if not _acquire_lock():
            break  # 另一端正在处理，避免重复消解
        try:
            ours = main.read_text(encoding="utf-8") if main.exists() else ""
            theirs = conflict.read_text(encoding="utf-8")
            # 相对仓库根的路径（笔记在子目录内，basename 会取不到 git 里的 base 版本）
            rel = main.relative_to(gitnotes.repo_dir()).as_posix()
            if not ours.strip():
                # 主文件可能被 Syncthing 删除/尚未落盘；此时没有本地用户内容可合并，
                # 直接保留冲突副本，避免纯用户笔记或 frontmatter 被合并成空文件。
                merged = theirs
            else:
                base = gitnotes.base_content(rel)
                merged = merge_docs(base, ours, theirs)
            tmp = main.with_name(main.name + ".tmp")
            tmp.write_text(merged, encoding="utf-8")
            tmp.replace(main)  # 原子替换，避免合并写一半被读到
            conflict.unlink()
            gitnotes.commit(f"sync: resolve conflict {rel}")
            db.record_event("agent:sync-resolver", "conflict-resolved", rel,
                            {"ours": len(ours), "theirs": len(theirs), "merged": len(merged)})
            resolved.append({"file": rel, "merged": len(merged)})
        finally:
            _release_lock()
    return resolved
