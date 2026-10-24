"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from app import __version__
from app.config import settings
from app.core import auth, db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动护栏：非环回绑定必须启用认证
    if settings.bind_host not in {"127.0.0.1", "::1", "localhost"} and not settings.auth_enabled:
        raise RuntimeError("绑定非环回地址必须启用认证：设置 KB_AUTH_ENABLED=true 与 KB_AUTH_PASSWORD")
    from app.api import admin

    admin.load_overrides()
    db.init_db()
    # 迁移后启动维护：回填 notes.source_ids 列 + 清扫重启遗留的 running 任务（失败只记日志，不阻塞启动）
    try:
        from app.core import tasks
        from app.notes import service

        service.backfill_source_ids()
        tasks.sweep_stale_jobs()
    except Exception:
        logging.getLogger("kb").exception("startup maintenance failed")
    # 同步启动：初始化 notes 仓库 + 吸收对端变更 + 消解冲突
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.startup_sync()
    except Exception:
        logging.getLogger("kb").exception("startup_sync failed")
    from app.scheduler import jobs as sched

    sched.start()
    yield
    sched.shutdown()
    db.close_conn()


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if (
            settings.auth_enabled
            and request.url.path.startswith("/api")
            and request.url.path != "/api/admin/login"
        ):
            token = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
            if not token and request.url.path.endswith("/file"):
                # 子资源（PDF 内联查看/下载）无法携带 Authorization 头，仅 file 端点允许
                # ?token= 查询参数兜底；其余 /api 端点只认 header，避免 token 泄漏到
                # 访问日志 / 浏览器历史 / Referer
                token = request.query_params.get("token", "")
            if not auth.is_valid_token(token):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)


class NoCacheStaticMiddleware(BaseHTTPMiddleware):
    """本地 JS/CSS 每次强制重验证：改动立即生效，避免旧缓存让页面停在旧 UI。"""

    async def dispatch(self, request, call_next):
        resp = await call_next(request)
        if request.url.path.endswith((".js", ".css")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp


def create_app() -> FastAPI:
    app = FastAPI(title="Agentic Knowledge Base", version=__version__, lifespan=lifespan)
    app.add_middleware(NoCacheStaticMiddleware)
    app.add_middleware(AuthMiddleware)

    @app.get("/healthz")
    async def healthz() -> dict:
        from app.core import llm

        return {
            "status": "ok",
            "version": __version__,
            "llm_mode": "mock" if llm.is_mock_mode() else "api",
            "fts5": db.FTS_AVAILABLE,
            "embed_mode": settings.embed_mode,
            "is_primary": settings.is_primary,
        }

    from app.api import admin, categories, digest, export, jobs, lint, notes, qa, research, sources
    from app.api import compile as compile_api

    app.include_router(sources.router, prefix="/api/sources", tags=["sources"])
    app.include_router(notes.router, prefix="/api/notes", tags=["notes"])
    app.include_router(categories.router, prefix="/api/categories", tags=["categories"])
    app.include_router(qa.router, prefix="/api/qa", tags=["qa"])
    app.include_router(digest.router, prefix="/api/digest", tags=["digest"])
    app.include_router(export.router, prefix="/api/export", tags=["export"])
    app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
    app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
    app.include_router(lint.router, prefix="/api/lint", tags=["lint"])
    app.include_router(research.router, prefix="/api/research", tags=["research"])
    app.include_router(compile_api.router, prefix="/api/compile", tags=["compile"])

    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.exists():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    return app


app = create_app()
