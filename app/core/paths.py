"""统一的数据目录布局。

同步边界（外部 Syncthing 共享 `data/` 但忽略 `data/cache/`）：
- data/notes/   层级化笔记区 + 内嵌 .git（冲突消解用），事实来源，需同步
  - <note_id>/note.md            每笔记一个目录，固定文件名（稳定引用）
  - <note_id>/<附件>             该笔记引用来源的原件（原始名或用户指定名）
  - _incoming/<sha256>           入库暂存（prepare 落盘 → run_ingest 移入笔记目录）
  - _unfiled/<source_id>/<名>    无笔记来源的原件 canonical 家
- data/state/   状态 JSON（兴趣画像、来源 sidecar 等），需同步
- data/cache/   可重建缓存（kb.db / vectors/），不同步，rebuild-index 可重建

（旧 data/raw/ 内容寻址目录已取消，见 migration v9 布局迁移。）
"""

from __future__ import annotations

from pathlib import Path

from app.config import settings


def _ensure(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def data_dir() -> Path:
    return _ensure(Path(settings.data_dir))


def notes_dir() -> Path:
    return _ensure(data_dir() / "notes")


def unfiled_dir(source_id: str) -> Path:
    """无笔记来源的原件家：data/notes/_unfiled/<source_id>/。"""
    return _ensure(notes_dir() / "_unfiled" / source_id)


def state_dir() -> Path:
    return _ensure(data_dir() / "state")
