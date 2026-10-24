"""notes/ 目录的 git 同步层。

事实来源 = data/notes/（层级化：每笔记一个目录 <note_id>/note.md + 附件原件，
由外部 Syncthing 双机同步）。git 提供：
- 每次保存自动提交（审计 + 可回滚）
- 吸收对端（Syncthing）带来的未提交变更
- 冲突检测（Syncthing 生成 *.conflict-* 文件，可能在笔记子目录内）→ 交给 sync_resolver 语义合并
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.core import paths

CONFLICT_SUF = ".conflict-"


def repo_dir() -> Path:
    return paths.notes_dir()


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    # 显式 UTF-8：text=True 单独使用时按平台默认编码解码（中文 Windows 控制台下是 GBK），
    # git 输出含非 ASCII（中文提交信息/文件名）时会 UnicodeDecodeError
    return subprocess.run(
        ["git", *args], cwd=str(cwd or repo_dir()), capture_output=True, text=True, encoding="utf-8", timeout=60
    )


def _ensure_ident(d: Path) -> None:
    # 读写都用 --local：只关心本仓库作用域。若读全局，有全局身份的机器会跳过 local 写入，
    # 导致两机同步时 notes 仓库审计身份随各机用户不同而不一致。
    name = _git("config", "--local", "user.name", cwd=d).stdout.strip()
    if not name:
        _git("config", "--local", "user.name", "AKB Agent", cwd=d)
    email = _git("config", "--local", "user.email", cwd=d).stdout.strip()
    if not email:
        _git("config", "--local", "user.email", "akb@local", cwd=d)


def init() -> Path:
    d = repo_dir()
    d.mkdir(parents=True, exist_ok=True)
    gi = d / ".gitignore"
    if not gi.exists():
        # Syncthing 冲突残留（*.conflict-*）不进 git 历史，否则 add -A 会把它们提交进去
        gi.write_text("resolving.lock\n*.tmp\n*.conflict-*\n", encoding="utf-8")
    else:
        txt = gi.read_text(encoding="utf-8")
        if "*.conflict-*" not in txt:
            # 旧版本建的 .gitignore 缺冲突残留行 → 追加（无尾换行时先补一行）
            with gi.open("a", encoding="utf-8") as f:
                f.write(("\n" if txt and not txt.endswith("\n") else "") + "*.conflict-*\n")
    if not (d / ".git").exists():
        _git("init", "-b", "main", cwd=d)
    _ensure_ident(d)
    return d


def status_porcelain() -> str:
    init()
    return _git("status", "--porcelain").stdout.strip()


def commit(message: str) -> bool:
    init()
    _git("add", "-A")
    if not status_porcelain():
        return False
    _git("commit", "-m", message)
    return True


def absorb_peer_changes(message: str = "sync: absorb peer changes") -> bool:
    """工作区有非本进程产生的变更时对端变更提交（ Syncthing 拉取的文件）。"""
    init()
    if status_porcelain():
        return commit(message)
    return False


def detect_conflicts() -> list[Path]:
    """递归扫描（笔记层级化后，冲突文件可能出现在 <note_id>/ 子目录内）。"""
    init()
    return [p for p in repo_dir().rglob(f"*{CONFLICT_SUF}*") if p.is_file() and ".git" not in p.parts]


def main_path_of(conflict: Path) -> Path:
    return conflict.parent / conflict.name.split(CONFLICT_SUF)[0]


def base_content(rel: str) -> str:
    """某文件最近一次提交的版本（合并的 base）。"""
    init()
    r = _git("show", f"HEAD:{rel}")
    return r.stdout if r.returncode == 0 else ""


def log(limit: int = 50) -> list[dict]:
    init()
    r = _git("log", f"-{limit}", "--pretty=format:%H%x09%s%x09%an%x09%aI")
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4:
            out.append({"hash": parts[0], "subject": parts[1], "author": parts[2], "date": parts[3]})
    return out


def show(rel: str, commit_hash: str = "HEAD") -> str:
    init()
    r = _git("show", f"{commit_hash}:{rel}")
    return r.stdout if r.returncode == 0 else ""


def revert_file(rel: str, commits: int = 1) -> bool:
    init()
    r = _git("checkout", f"HEAD~{commits}", "--", rel)
    ok = r.returncode == 0
    if ok:
        commit(f"sync: revert {rel} ({commits})")
    return ok


def last_commit_hash() -> str:
    init()
    r = _git("rev-parse", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def has_repo() -> bool:
    return (repo_dir() / ".git").exists()
