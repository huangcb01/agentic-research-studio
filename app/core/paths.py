"""统一的数据目录布局。

同步边界（外部 Syncthing 共享 `data/` 但忽略 `data/cache/`）：
- data/raw/     原始材料（内容寻址，sha256），事实来源，需同步
- data/notes/   markdown 笔记 + 内嵌 .git（冲突消解用），事实来源，需同步
- data/state/   状态 JSON（兴趣画像等），需同步
- data/cache/   可重建缓存（kb.db / vectors/），不同步，rebuild-index 可重建
"""

from __future__ import annotations

from pathlib import Path

from app.config import settings


def _ensure(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def data_dir() -> Path:
    return _ensure(Path(settings.data_dir))


def raw_dir() -> Path:
    return _ensure(data_dir() / "raw")


def notes_dir() -> Path:
    return _ensure(data_dir() / "notes")


def state_dir() -> Path:
    return _ensure(data_dir() / "state")
