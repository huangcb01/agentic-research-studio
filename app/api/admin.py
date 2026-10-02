"""管理 API：设置（运行时覆盖 + 持久化）、重建索引、同步状态/消解/回滚、事件、登录。"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from app.config import settings
from app.core import auth, db, paths, tasks
from app.sync import gitnotes, rebuild

router = APIRouter()

_MASKED = {"llm_strong_api_key", "llm_cheap_api_key", "vision_api_key", "smtp_password", "auth_password"}
# 注意：is_primary 不可编辑——主从必须是每机 .env 配置，写进同步的 settings.json 会造成双主
_EDITABLE = {
    "arxiv_categories", "digest_size", "arxiv_daily_limit", "embed_mode", "embed_model",
    "radar_cron", "weekly_cron", "lint_cron", "s2_api_key",
    "radar_sources", "radar_ignore_globs", "push_feishu_webhook",
}
_OVERRIDE_PATH = None


def _override_file():
    return paths.state_dir() / "settings.json"


def load_overrides() -> None:
    p = _override_file()
    if p.exists():
        try:
            for k, v in json.loads(p.read_text()).items():
                if hasattr(settings, k):
                    setattr(settings, k, v)
        except Exception:
            pass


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
        if not isinstance(v, expected):
            raise HTTPException(400, f"bad type for {k}: expected {expected.__name__}")
        setattr(settings, k, v)
        changed.append(k)
    p = _override_file()
    existing = json.loads(p.read_text()) if p.exists() else {}
    existing.update({k: body[k] for k in changed})
    p.write_text(json.dumps(existing, ensure_ascii=False))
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
        "conflicts": [p.name for p in gitnotes.detect_conflicts()],
        "head": gitnotes.last_commit_hash(),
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
    """托管 Syncthing 实例状态（P2 一键同步体验的探活部分）。"""
    import shutil
    import subprocess

    exe = shutil.which("syncthing")
    running = False
    if exe:
        try:
            r = subprocess.run(["pgrep", "-f", "syncthing serve"], capture_output=True, timeout=5)
            running = r.returncode == 0
        except Exception:
            pass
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


@router.post("/login")
def login(body: dict):
    tok = auth.login(body.get("password", ""))
    if tok is None:
        raise HTTPException(401, "bad password")
    if tok == "disabled":
        return {"token": "", "note": "auth disabled"}
    return {"token": tok}
