"""管理 API：设置（运行时覆盖 + 持久化）、重建索引、同步状态/消解/回滚与事件。"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException

from app.config import settings
from app.core import db, paths, tasks
from app.sync import gitnotes, rebuild

router = APIRouter()
log = logging.getLogger("kb.admin")

# 敏感键：含凭据的键一律脱敏后返回，防明文经 API 响应外泄
_MASKED = {
    "llm_strong_api_key", "llm_cheap_api_key", "vision_api_key", "smtp_password",
    "s2_api_key", "push_feishu_webhook",
}
# 注意：is_primary 不可编辑——主从必须是每机 .env 配置，写进同步的 settings.json 会造成双主
_EDITABLE = {
    "arxiv_categories", "digest_size", "arxiv_daily_limit", "radar_figure_prefetch_limit", "radar_lookback_days", "arxiv_proxy", "arxiv_min_interval",
    "arxiv_retry_attempts", "arxiv_retry_max_delay", "arxiv_user_agent", "embed_mode", "embed_model", "rerank_candidates",
    "radar_cron", "weekly_cron", "lint_cron", "version_check_cron", "s2_api_key",
    "radar_sources", "radar_ignore_globs", "push_feishu_webhook",
}
_OVERRIDE_PATH = None


def _override_file():
    return paths.state_dir() / "settings.json"


def load_overrides() -> None:
    """只应用 _EDITABLE 白名单内的运行时覆盖。

    settings.json 参与同步（Syncthing 可能带回对端版本），data_dir / is_primary
    等非白名单键不得借此生效，避免同步文件改变每台机器的本地运行边界。
    """
    p = _override_file()
    if not p.exists():
        return
    try:
        data = json.loads(p.read_text())
    except Exception as e:
        log.warning("settings override ignored (unparseable): %s", e)
        return
    for k, v in data.items():
        if k not in _EDITABLE or not hasattr(settings, k):
            log.warning("settings override ignored (not editable): %s", k)
            continue
        setattr(settings, k, v)


def _mask(val: str) -> str:
    return (val[:3] + "…" + val[-2:]) if len(val) > 8 else ("…" if val else "")


@router.get("/settings")
def get_settings():
    out = {}
    for k, v in settings.model_dump().items():
        out[k] = _mask(v) if k in _MASKED and isinstance(v, str) else v
    return {"settings": out}


@router.put("/settings")
def put_settings(body: dict):
    changed = []
    for k, v in body.items():
        if k not in _EDITABLE:
            raise HTTPException(400, f"not editable: {k}")
        expected = type(getattr(settings, k))
        if type(v) is not expected:
            raise HTTPException(400, f"bad type for {k}: expected {expected.__name__}")
        setattr(settings, k, v)
        changed.append(k)
    p = _override_file()
    existing = json.loads(p.read_text()) if p.exists() else {}
    existing.update({k: body[k] for k in changed})
    p.write_text(json.dumps(existing, ensure_ascii=False))
    if any(k.endswith("_cron") for k in changed):
        from app.scheduler import jobs as sched

        sched.reschedule()  # cron 保存即生效，不用重启
    return {"ok": True, "changed": changed}


@router.post("/rebuild")
def rebuild_index():
    jid = tasks.submit("rebuild", rebuild.rebuild_all, agent="rebuild")
    return {"job_id": jid, "status": "processing"}


@router.get("/sync/status")
def sync_status():
    gitnotes.init()
    return {
        "has_repo": gitnotes.has_repo(),
        "dirty": bool(gitnotes.status_porcelain()),
        "conflicts": [p.relative_to(gitnotes.repo_dir()).as_posix() for p in gitnotes.detect_conflicts()],
        "head": gitnotes.last_commit_hash(),
    }


@router.get("/sync/conflict")
def sync_conflict(rel: str = ""):
    """返回单个 Syncthing 冲突的三方文本，供 Paseo 面板预览。"""
    from pathlib import Path

    rel = (rel or "").lstrip("/")
    if not rel or ".." in Path(rel).parts:
        raise HTTPException(400, "invalid conflict path")
    repo = gitnotes.repo_dir().resolve()
    conflict = (repo / rel).resolve()
    if repo not in conflict.parents or not conflict.is_file() or ".git" in conflict.parts:
        raise HTTPException(404, "conflict not found")
    main = gitnotes.main_path_of(conflict)
    if not main.is_file():
        raise HTTPException(404, "conflict main file not found")
    main_rel = main.relative_to(repo).as_posix()
    return {
        "rel": rel,
        "main_rel": main_rel,
        "base": gitnotes.base_content(main_rel),
        "ours": main.read_text(encoding="utf-8", errors="replace"),
        "theirs": conflict.read_text(encoding="utf-8", errors="replace"),
    }
@router.post("/sync/absorb")
def sync_absorb():
    return {"absorbed": gitnotes.absorb_peer_changes()}


@router.post("/sync/resolve")
def sync_resolve():
    return {"resolved": rebuild.poll_conflicts()}


@router.get("/sync/log")
def sync_log(limit: int = 50):
    return {"log": gitnotes.log(limit)}


@router.post("/sync/revert")
def sync_revert(body: dict):
    rel = (body.get("rel") or "").strip()
    if not rel:
        raise HTTPException(400, "rel required")
    return {"ok": gitnotes.revert_file(rel, int(body.get("commits", 1)))}


@router.get("/sync/syncthing")
def syncthing_status():
    """托管 Syncthing 实例状态（P2 一键同步体验的探活部分）。跨平台探活：直接探测本地 8384 端口（不依赖平台进程工具）。"""
    import shutil
    import socket

    exe = shutil.which("syncthing")
    running = False
    try:
        socket.create_connection(("127.0.0.1", 8384), timeout=2)
        running = True
    except OSError:
        running = False
    return {
        "installed": bool(exe),
        "running": running,
        "webui": "http://127.0.0.1:8384",
        "hint": (
            "未安装 syncthing 二进制。手动同步：在两端机器用 Syncthing 同步整个 data/ 目录（忽略 data/cache 子目录）；"
            "两机各自在 .env 设 KB_IS_PRIMARY（一主一从）。"
            if not exe
            else "可点「启动」在本机拉起 syncthing serve（WebUI 8384）。"
        ),
    }


@router.post("/sync/syncthing/start")
def syncthing_start():
    import shutil
    import subprocess

    exe = shutil.which("syncthing")
    if not exe:
        raise HTTPException(400, "syncthing binary not found in PATH")
    try:
        subprocess.Popen([exe, "serve", "--no-browser"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        raise HTTPException(500, f"start failed: {e}") from e
    return {"ok": True, "webui": "http://127.0.0.1:8384"}


@router.get("/events")
def events(limit: int = 100):
    return {"events": db.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))}


@router.get("/stats")
def stats():
    """库规模计数（Paseo 插件总览面板 HTTP 快路径用；与 kbstat.snapshot 的 counts 同逻辑）。"""
    src_by_status = {r["status"]: r["c"] for r in db.q("SELECT status, COUNT(*) c FROM sources GROUP BY status")}
    notes_dir = paths.notes_dir()
    return {
        "counts": {
            "sources": sum(src_by_status.values()),
            "sources_by_status": src_by_status,
            "notes": (db.one("SELECT COUNT(*) c FROM notes") or {}).get("c", 0),
            "segments": (db.one("SELECT COUNT(*) c FROM segments") or {}).get("c", 0),
            "categories": (db.one("SELECT COUNT(*) c FROM categories") or {}).get("c", 0),
            "conflict_files": len([p for p in notes_dir.rglob("*.conflict-*") if p.is_file()]) if notes_dir.exists() else 0,
        }
    }
